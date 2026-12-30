"""Safe page-level PDF validation and orchestration."""

from __future__ import annotations

import hashlib
import io
import re
from contextlib import ExitStack
from pathlib import Path
from typing import BinaryIO

from adaptive_document_agent.models import DocumentPage, PageImage, ParsedDocument
from adaptive_document_agent.utils.ids import stable_id

from .table_extractor import TableExtractor


class PDFValidationError(ValueError):
    """Raised for invalid or unreadable PDF input without leaking internals."""


class PDFParser:
    def __init__(self, *, min_text_characters: int = 30, max_upload_mb: int = 200) -> None:
        self.min_text_characters = min_text_characters
        self.max_bytes = max_upload_mb * 1024 * 1024
        self.table_extractor = TableExtractor()

    def parse(
        self,
        source: bytes | bytearray | str | Path | BinaryIO,
        *,
        filename: str | None = None,
        extract_tables: bool = True,
        table_pages: set[int] | None = None,
        table_workers: int = 1,
    ) -> ParsedDocument:
        data, supplied_name = self._read_bytes(source)
        filename = filename or supplied_name or "uploaded.pdf"
        self._validate_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        document_id = stable_id("document", digest)
        safe_name = f"{document_id}.pdf"

        try:
            import pymupdf

            pdf = pymupdf.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise PDFValidationError("The uploaded file is not a readable PDF.") from exc

        resources = ExitStack()
        jobs = []
        try:
            if pdf.needs_pass:
                raise PDFValidationError("The PDF is encrypted and requires a password. Upload an unlocked PDF.")
            if pdf.page_count == 0:
                raise PDFValidationError("The PDF contains no pages.")
            if extract_tables and table_workers > 1:
                from .parallel_tables import start_tables
                jobs = start_tables(resources, data, pdf.page_count, table_pages, table_workers)
            pages = [self._parse_page(page, number) for number, page in enumerate(pdf, start=1)]
            from .rotated_page_reading import restore_rotated_reading
            restore_rotated_reading(data, pdf, pages)
            from adaptive_document_agent.models.coverage import SourceSection
            entries = [entry for entry in pdf.get_toc() if 1 <= entry[2] <= len(pages)]
            outline = []
            for index, (level, title, start) in enumerate(entries):
                end = next((entry[2] - 1 for entry in entries[index + 1:]
                            if entry[0] <= level and entry[2] > start), len(pages))
                outline.append(SourceSection(id=stable_id('section', digest, index, start),
                    title=title, start_page=start, end_page=max(start, end), level=max(1, level)))
        finally:
            try:
                pdf.close()
            finally:
                resources.close()

        if extract_tables:
            if jobs:
                from .parallel_tables import finish_tables
                tables_by_page = finish_tables(jobs, self.table_extractor, data, table_pages)
            else:
                tables_by_page = self.table_extractor.extract(data, page_numbers=table_pages)
            for page in pages:
                page.tables = tables_by_page.get(page.page_number, [])
                page.raw_tables = [t.model_copy(deep=True) for t in self.table_extractor.raw_tables_by_page.get(page.page_number,[])]
                page.source_table_inventory=self.table_extractor.source_inventory_by_page.get(page.page_number,{})
                if table_pages is None or page.page_number in table_pages:
                    page.table_extraction_status='processed' if page.page_number in tables_by_page else 'failed'
                    if page.table_extraction_status == 'failed':
                        page.warnings.append(f'Table extraction failed on page {page.page_number}; later pages were still processed.')
        warnings = [warning for page in pages for warning in page.warnings]
        return ParsedDocument(
            document_id=document_id,
            sha256=digest,
            safe_filename=safe_name,
            page_count=len(pages),
            pages=pages,
            warnings=warnings,
            outline=outline,
        )

    def _parse_page(self, page: object, page_number: int) -> DocumentPage:
        text = page.get_text("text", sort=True) or ""  # type: ignore[attr-defined]
        raw_blocks = page.get_text("blocks", sort=True) or []  # type: ignore[attr-defined]
        blocks = [
            {"bbox": tuple(float(v) for v in block[:4]), "text": str(block[4]), "block_number": int(block[5])}
            for block in raw_blocks
            if len(block) >= 6
        ]
        # Block boxes can combine a wrapped right-hand amount with the next
        # left-hand label. Retain exact line boxes for evidence-only unit binding.
        import pymupdf
        geometry = page.get_text('dict', flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
        lines_by_block = {block['number']: [dict(bbox=tuple(line['bbox']),
            text=''.join(span['text'] for span in line['spans'])) for line in block.get('lines', [])]
            for block in geometry.get('blocks', []) if block.get('type') == 0}
        for block in blocks:
            block['lines'] = lines_by_block.get(block['block_number'], [])
        # A separate percentage unit can apply to just one of several measures.
        # Line boxes alone cannot distinguish a raised note from a negative cell.
        table_words = []
        if re.search(r"(?<!\S)\(?[%％]\)?(?!\S)", text):
            table_words = [word[:5] for word in page.get_text("words", sort=True)]
        images: list[PageImage] = []
        for index, image in enumerate(page.get_images(full=True)):  # type: ignore[attr-defined]
            width = int(image[2]) if len(image) > 2 else None
            height = int(image[3]) if len(image) > 3 else None
            images.append(
                PageImage(
                    image_id=stable_id("image", page_number, index, image[0]),
                    page=page_number,
                    width=width,
                    height=height,
                )
            )
        printable = sum(character.isalnum() for character in text)
        requires_ocr = printable < self.min_text_characters and bool(images)
        quality = min(1.0, printable / max(self.min_text_characters * 4, 1))
        if printable >= self.min_text_characters:
            quality = max(0.7, quality)
        warnings = [f"OCR is required for page {page_number} but no OCR engine is configured."] if requires_ocr else []
        return DocumentPage(
            page_number=page_number,
            text=text,
            images=images,
            extraction_quality=quality,
            requires_ocr=requires_ocr,
            text_blocks=blocks,
            table_word_boxes=table_words,
            warnings=warnings,
        )

    def _read_bytes(self, source: bytes | bytearray | str | Path | BinaryIO) -> tuple[bytes, str | None]:
        if isinstance(source, (bytes, bytearray)):
            return bytes(source), None
        if isinstance(source, (str, Path)):
            path = Path(source)
            if not path.exists() or not path.is_file():
                raise PDFValidationError("The PDF file does not exist.")
            return path.read_bytes(), path.name
        if not hasattr(source, "read"):
            raise PDFValidationError("Unsupported PDF input.")
        value = source.read()
        if not isinstance(value, bytes):
            raise PDFValidationError("The uploaded file must be binary.")
        return value, Path(getattr(source, "name", "uploaded.pdf")).name

    def _validate_bytes(self, data: bytes) -> None:
        if not data:
            raise PDFValidationError("The uploaded PDF is empty.")
        if len(data) > self.max_bytes:
            raise PDFValidationError(f"The uploaded PDF exceeds the {self.max_bytes // 1024 // 1024} MB limit.")
        if not data.startswith(b"%PDF-"):
            raise PDFValidationError("The uploaded file does not have a valid PDF signature.")
