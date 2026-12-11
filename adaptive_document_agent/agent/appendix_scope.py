"""Identify a literal list continuation at the start of a partially selected section."""
import re


def list_continuations(checks, passages):
    boundaries = {}
    for check in checks:
        pages = check.get('pages') or []
        extent = check.get('section_extent') or []
        if not pages or len(extent) != 2 or min(pages) <= extent[0]:
            continue
        for key, passage in passages.items():
            if passage.get('start') != 0 or passage['page'] != min(pages):
                continue
            lines = [line.strip() for line in passage['text'].splitlines() if line.strip()]
            for line in lines[:3]:
                marker = re.match(r'^\(([0-9]{1,3}|[ivxlcdm]{1,7}|[a-z])\)\s+', line, re.I)
                if marker:
                    if marker[1].casefold() not in {'0', '1', 'a', 'i'}:
                        boundaries[check['section_id']] = (key, dict(opening_marker=marker[0].strip(),
                            section_extent=extent, reviewed_pages=pages))
                    break
                if len(line) > 100 or re.search(r'[.!?。！？]$', line):
                    break
    return boundaries
