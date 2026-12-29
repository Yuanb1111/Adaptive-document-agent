"""Local geometric evidence for borderless tables; no value-based column guesses."""

from dataclasses import dataclass, field
import re
from statistics import median


@dataclass
class SourceLine:
    text: str
    spans: list[tuple[int, int, float, float]] = field(default_factory=list)
    top: float | None = None
    bottom: float | None = None

    def bounds(self, start: int, end: int) -> tuple[float, float] | None:
        words = [s for s in self.spans if s[0] < end and s[1] > start]
        if words:
            return min(s[2] for s in words), max(s[3] for s in words)
        # Preserved fixed-layout text can also supply column coordinates. A
        # collapsed prose line cannot: its character offsets are not geometry.
        if not self.spans and re.search(r"\S {2,}\S", self.text):
            return float(start), float(end)
        return None


def reading_words(page):
    """Convert sorted PDF words to the same coordinate system as table discovery."""
    if getattr(page, 'reading_rotation', 0):
        return None  # Never combine rotated reading text with source-frame boxes.
    words = []
    for x, top, right, bottom, token in getattr(page, 'table_word_boxes', ()):
        # Join a raised marker to its directly adjacent label only in the
        # reading view. Ordinary '(2)' in a data column remains a negative.
        if words and re.fullmatch(r'\(\d+\)', token):
            previous = words[-1]
            if (previous['text'][-1:].isalpha() and 0 <= x - previous['x1'] <= 2
                    and top < previous['top'] < bottom < previous['bottom']
                    and bottom - top < .85 * (previous['bottom'] - previous['top'])):
                previous['text'] += token
                previous['x1'] = right
                continue
        words.append(dict(text=token, x0=x, x1=right, top=top, bottom=bottom))
    return words or None


def source_lines(page: object, text: str, clean, *, words=None) -> list[SourceLine]:
    if words is not None or hasattr(page, "extract_words"):
        if words is None:
            try:
                words = page.extract_words(x_tolerance=2, y_tolerance=3)
            except (AttributeError, TypeError, ValueError):
                words = []
        if words:
            groups: list[list[dict]] = []
            for word in sorted(words, key=lambda w: (w["top"], w["x0"])):
                # Small subscript/superscript letters can sit on a separate
                # baseline (e.g. a chemical formula). Attach only an adjacent,
                # vertically overlapping glyph, preserving its literal text.
                adjacent = [g for g in groups if re.fullmatch(r'[A-Za-z]', word['text'])
                    and any(0 <= word['x0'] - w['x1'] <= 2
                            and min(word['bottom'], w['bottom']) > max(word['top'], w['top'])
                            and word['bottom'] - word['top'] < (w['bottom'] - w['top']) * .85
                            for w in g)]
                if len(adjacent) == 1:
                    adjacent[0].append(word)
                    continue
                if not groups or abs(word["top"] - groups[-1][0]["top"]) > 3:
                    groups.append([])
                groups[-1].append(word)
            result = []
            for group in groups:
                pieces, spans, offset = [], [], 0
                previous = None
                for word in sorted(group, key=lambda w: w["x0"]):
                    token = clean(word["text"])
                    if not token:
                        continue
                    join = (previous is not None and re.fullmatch(r'[A-Za-z]', token)
                            and 0 <= word['x0'] - previous['x1'] <= 2
                            and word['bottom'] - word['top'] < (previous['bottom'] - previous['top']) * .85)
                    if join:
                        offset -= 1
                        pieces[-1] += token
                    else:
                        pieces.append(token)
                    spans.append((offset, offset+len(token), float(word["x0"]), float(word["x1"])))
                    offset += len(token)+1
                    previous = word
                result.append(SourceLine(" ".join(pieces), spans, min(w["top"] for w in group), max(w["bottom"] for w in group)))
            return result
    return [SourceLine(line) for line in text.splitlines()]


def column_anchors(full_rows: list[list[tuple[float, float]]], width: int):
    """Require stable right edges in at least two complete rows."""
    rows = [r for r in full_rows if len(r) == width]
    if len(rows) < 2:
        return None
    edges = [median(r[c][1] for r in rows) for c in range(width)]
    gap = min((b-a for a, b in zip(edges, edges[1:])), default=0)
    if gap <= 0 or any(median(abs(r[c][1]-edges[c]) for r in rows) > gap*.18 for c in range(width)):
        return None
    centers = [median((r[c][0]+r[c][1])/2 for r in rows) for c in range(width)]
    return edges, centers, gap


def header_supported_anchors(full_rows, year_line, width):
    """One complete row needs independent matching year-column geometry."""
    rows = [r for r in full_rows if len(r) == width]
    years = list(re.finditer(r'\b(?:19|20)\d{2}\b', year_line.text))
    boxes = [year_line.bounds(m.start(), m.end()) for m in years]
    if len(rows) != 1 or len(boxes) != width or not all(boxes) or not year_line.spans:
        return None
    centers = [(b[0]+b[1])/2 for b in boxes]
    gap = min((b-a for a,b in zip(centers,centers[1:])), default=0)
    if gap <= 0 or any(abs((b[0]+b[1])/2-c) > gap*.25 for b,c in zip(rows[0],centers)):
        return None
    return [b[1] for b in rows[0]], centers, gap


def is_wrapped_label(prefix: SourceLine, row: SourceLine, value_boxes) -> bool:
    """Use a close hanging indent in the label column, never metric keywords.

    Section headings/bulleted children are not wrapped labels. Without source
    coordinates keep the existing conservative text-only interpretation.
    """
    if not prefix.spans or not row.spans or not value_boxes:
        return False
    if any(v is None for v in (prefix.top, prefix.bottom, row.top)):
        return False
    if (prefix.text.rstrip().endswith((":", "：")) or prefix.text.isupper()
            or re.match(r"^[–—•-]\s+", row.text)):
        return False
    height = prefix.bottom - prefix.top
    gap = row.top - prefix.bottom
    prefix_left = min(s[2] for s in prefix.spans)
    row_left = min(s[2] for s in row.spans)
    prefix_right = max(s[3] for s in prefix.spans)
    data_left = min(box[0] for box in value_boxes)
    return (height > 0 and 0 <= gap <= height * .5
            and height * .25 < row_left - prefix_left < height * 2
            and prefix_right < data_left)


def align_sparse_values(values: list[str], boxes, anchors, width: int):
    if not anchors or len(boxes) != len(values):
        return None
    edges, _, gap = anchors
    result: list[str | None] = [None] * width
    for value, (_, right) in zip(values, boxes):
        candidates = [i for i, edge in enumerate(edges) if abs(edge-right) <= gap*.3]
        if len(candidates) != 1 or result[candidates[0]] is not None:
            return None
        result[candidates[0]] = value
    return result


def geometric_headers(lines: list[SourceLine], anchors, fallback: list[str], *,
                      percent_headers: dict[int, str] | None = None) -> list[str]:
    """Assign actual header words to evidenced column centers, not word order."""
    if not anchors or not any(line.spans for line in lines):
        return fallback
    _, centers, gap = anchors
    columns: list[list[str]] = [[] for _ in centers]
    units: list[str | None] = [None] * len(centers)
    for line in lines:
        if re.search(r"(?i)except|thousands?|millions?|unaudited|audited", line.text):
            continue
        # Keep a multi-word heading together (e.g. '% of Total'). Its '%' may
        # start near the preceding amount column even though the phrase is
        # centered over the percentage column. Assigning words individually
        # would move that symbol onto the wrong measure.
        phrases: list[tuple[int, int, float, float]] = []
        for start, end, left, right in line.spans:
            if phrases and 0 <= left-phrases[-1][3] <= min(gap*.18, 8):
                first, _, phrase_left, _ = phrases[-1]
                phrases[-1] = first, end, phrase_left, right
            else:
                phrases.append((start, end, left, right))
        for start, end, left, right in phrases:
            word = line.text[start:end]
            center = (left+right)/2
            index = min(range(len(centers)), key=lambda i: abs(centers[i]-center))
            if abs(centers[index]-center) > gap*.55:
                continue
            plain = word.strip("()")
            if re.fullmatch(r"(?i)RMB|CNY|USD|HKD|EUR|GBP|\$|£|€|¥", plain):
                units[index] = "amount"
            elif plain in {"%", "％"}:
                units[index] = "percentage"
                if percent_headers is not None and abs(centers[index]-center) < gap*.45:
                    percent_headers[index + 1] = line.text
            elif re.fullmatch(r"[()%A-Za-z][()%A-Za-z/ -]*", word):
                columns[index].append(word)
    output = []
    for i, words in enumerate(columns):
        label = " ".join(words)
        if units[i] == "amount" and re.search(r"%|\bmargin\b|percent", label, re.I):
            # Conflicting header geometry: use only the independently evidenced
            # unit, not a semantically contaminated measure name.
            label = "Amount"
        elif units[i] == "percentage" and not re.search(r"%|\bmargin\b|percent|share|ratio", label, re.I):
            label = f"% {label}" if label.casefold().startswith("of ") else f"% of {label}" if label else "%"
        output.append(label or ("Amount" if units[i] == "amount" else "%" if units[i] == "percentage" else fallback[i]))
    return output


def geometric_audit_statuses(lines: list[SourceLine], year_line: SourceLine, width: int, *,
                             crossed_anchors=None) -> list[str]:
    """Bind explicit assurance labels to year-column geometry, never to dates.

    Unmarked columns remain unknown: an adjacent unaudited label does not
    establish either assurance status for them. Amount/percentage subcolumns
    inherit only the status of their geometrically identified year group.
    """
    years = list(re.finditer(r"\b(?:19|20)\d{2}\b", year_line.text))
    boxes = [year_line.bounds(m.start(), m.end()) for m in years]
    result = ["unknown"] * width
    if crossed_anchors is not None:
        # A proven pair of intersecting date/year bands may have more
        # columns than printed years. Use only the resolved leaf geometry.
        centers = crossed_anchors[1]
        if len(centers) != width:
            return result
    else:
        if not years or width % len(years) or not all(boxes):
            return result
        centers = [(b[0] + b[1]) / 2 for b in boxes]
    if len(centers) < 2:
        return result
    gap = min(b - a for a, b in zip(centers, centers[1:]))
    if gap <= 0:
        return result
    repeat = width // len(centers)
    statuses = [set() for _ in centers]
    for line in lines:
        for match in re.finditer(r"\b(?:unaudited|audited)\b", line.text, re.I):
            bounds = line.bounds(match.start(), match.end())
            if not bounds or (crossed_anchors is not None and bounds[1] - bounds[0] >= gap):
                continue
            center = sum(bounds) / 2
            near = [i for i, x in enumerate(centers) if abs(x - center) < gap * .4]
            if len(near) == 1:
                statuses[near[0]].add(match.group().lower())
    for index, labels in enumerate(statuses):
        if len(labels) == 1:
            start = index * repeat
            result[start:start + repeat] = [next(iter(labels))] * repeat
    return result
