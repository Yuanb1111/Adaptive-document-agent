"""Read the editable data behind a generated native chart without evaluating a formula."""
from decimal import Decimal, InvalidOperation
from io import BytesIO
from zipfile import BadZipFile, ZipFile

from lxml import etree
from pptx.opc.constants import RELATIONSHIP_TYPE as RT


def _sheet(payload):
    """Only the small, single-sheet workbook generated for this exhibit is valid."""
    with ZipFile(BytesIO(payload)) as book:
        names = book.namelist()
        sheets = [p for p in names if p.startswith("xl/worksheets/")]
        if (sheets != ["xl/worksheets/sheet1.xml"] or len(names) != len(set(names))
                or sum(entry.file_size for entry in book.infolist()) > 2_000_000):
            raise ValueError("Unexpected embedded worksheet structure")
        parser = etree.XMLParser(resolve_entities=False, no_network=True)
        strings = etree.fromstring(book.read("xl/sharedStrings.xml"), parser)
        names = [entry.findtext("{*}t") for entry in strings.findall("{*}si")]
        sheet = etree.fromstring(book.read(sheets[0]), parser)
        if sheet.find(".//{*}f") is not None or sheet.find(".//{*}hyperlinks") is not None:
            raise ValueError("An exhibit workbook must contain only literal cells")
        cells = {}
        for cell in sheet.iterfind(".//{*}c"):
            key, value, kind = cell.get("r"), cell.findtext("{*}v"), cell.get("t", "n")
            if not key or not value or key in cells or kind not in {"s", "n"}:
                raise ValueError("Unexpected workbook cell")
            if kind == "s":
                if not value.isdecimal() or int(value) >= len(names):
                    raise ValueError("Invalid workbook label")
                cells[key] = names[int(value)]
            else:
                cells[key] = Decimal(value)
        return cells


def verify_workbook(native, grid):
    """Check every signed number, series and period separately from PowerPoint's display cache."""
    expected = {f"A{i}": period for i, period in enumerate(grid["periods"], 2)}
    for col, series in enumerate(grid["series"], ord("B")):
        expected[chr(col) + "1"] = series["label"]
        for row, value in enumerate(series["values"], 2):
            expected[chr(col) + str(row)] = Decimal(str(value))
    try:
        workbook = native.part.part_related_by(RT.PACKAGE)
        cells = _sheet(workbook.blob)
    except (KeyError, BadZipFile, InvalidOperation, etree.XMLSyntaxError) as exc:
        raise ValueError("The editable chart workbook is missing or corrupt") from exc
    if cells != expected:
        raise ValueError("The editable chart workbook differs from the approved source cells")
