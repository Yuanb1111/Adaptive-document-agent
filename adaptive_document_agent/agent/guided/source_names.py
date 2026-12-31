"""Models identify proper names. Each displayed spelling needs its own literal source."""
import re
import unicodedata


_CJK_GAP = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")
_WORD = re.compile(r"[A-Za-z0-9_]")


def _normal(text):
    return _CJK_GAP.sub("", " ".join(unicodedata.normalize("NFKC", text).split()))


def _appears(name, text):
    """Keep case and word boundaries. Never turn a suffix of another name into proof."""
    value = _normal(name)
    if not any(c.isalpha() for c in value):
        return False
    left = r"(?<![A-Za-z0-9_])" if _WORD.fullmatch(value[0]) else ""
    right = r"(?![A-Za-z0-9_])" if _WORD.fullmatch(value[-1]) else ""
    return re.search(left + re.escape(value) + right, _normal(text)) is not None


def _visible(name, point):
    return any(_appears(name, point.get(field, "")) for field in ("label", "text", "speaker_detail"))


def retained_names(names, label, text):
    """Carry a model's verified declarations forward only where still printed verbatim."""
    point = dict(label=label, text=text)
    return [name for name in names if _visible(name, point)]


class MissingNames(ValueError):
    def __init__(self, names):
        self.names = names
        super().__init__(
            f"Names absent from this comment's cited originals: {names}. "
            "Copy the exact spelling from those passages in both the visible copy and the name list. "
            "Keep the original language. Never invent a phonetic translation, abbreviation or alias.")


def name_locations(reading, allowed, names, *, references=None):
    """Suggest literal matches only within the author's packet. Never attach a citation."""
    candidates = {name: [] for name in names}
    for page in sorted(allowed):
        for key, text in reading.by_page[page].items():
            if (references is not None and key not in references) or len(text.strip()) < 8:
                continue
            for name, keys in candidates.items():
                if len(keys) < 4 and _appears(name, text):
                    keys.append(key)
    return candidates


def name_correction(locations):
    """Distinguish missing citations from spellings absent throughout the supplied packet."""
    missing = [name for name, refs in locations.items() if not refs]
    available = {name: refs for name, refs in locations.items() if refs}
    notes = []
    if missing:
        notes.append(f"No supplied passage contains these complete spellings: {missing}. "
                     "Remove them from the reader-facing wording AND the name list. "
                     "Do not join words separated by text from other rows or columns. "
                     "Use a literally supported entity and describe the documented activity or "
                     "stage without the broken name. Keep that entity's exact source. "
                     "If the attribution cannot be verified, state the limitation.")
    if available:
        notes.append(f"Possible locations for exact spellings: {available}. "
                     "Verify identity, role and date there before citing. Otherwise use the "
                     "spelling in the existing evidence or omit the unsupported name.")
    return " ".join(notes)


class RetainedName(ValueError):
    """Preserve the checked page for the opt-in validation journal."""

    def __init__(self, page, retained):
        self.page = page
        super().__init__(name_correction(retained))


def check_removed_names(page, unavailable):
    """A retry on the same evidence cannot fix the wording by dropping only the declaration."""
    if not unavailable:
        return
    visible = [page.headline, *(r.label for r in page.rows),
               *(text for p in page.points for text in (p.label, p.text))]
    if getattr(page, "figure", None):
        visible.extend([page.figure.title, *page.figure.labels])
    retained = {n: [] for n in sorted(unavailable) if any(_appears(n, text) for text in visible)}
    if retained:
        raise RetainedName(page, retained)


def _require_named_sources(names, texts):
    missing = [name for name in names if not any(_appears(name, text) for text in texts)]
    if missing:
        raise MissingNames(missing)


def check_point_names(point, passages):
    """Do not pool sources across comments, even on the same slide."""
    if not point.source_names:
        return
    visible = dict(label=point.label, text=point.text)
    unseen = [n for n in point.source_names if not _visible(n, visible)]
    if unseen:
        raise ValueError(f"source_names must be verbatim names in this comment or label: {unseen}")
    _require_named_sources(point.source_names, [p.text for p in passages])


def check_review_names(document, verdict, original):
    """Reconcile the source reader's independent inventory with the actual reviewed proposal."""
    if not verdict.accepted or "proposal" not in document:
        return
    checked = set(verdict.checked_names)
    points = document["proposal"]["points"]
    missing = {n for p in points for n in p.get("source_names", [])} - checked
    if missing:
        raise ValueError(f"{verdict.key}: Check each declared name in the original. "
                         f"Include {sorted(missing)} in checked_names if supported, otherwise reject.")
    seen = set()
    for i, (copy, point) in enumerate(zip(document["visible"]["points"], points, strict=True), 1):
        names = sorted(n for n in checked if _visible(n, copy))
        if not names:
            continue
        try:
            _require_named_sources(names, [original(k) for k in point["references"]])
        except ValueError as exc:
            raise ValueError(f"{verdict.key} point {i}: {exc} Reject an unsupported name with a "
                             "specific correction. Do not drop the name from your inventory.") from exc
        seen.update(names)
    if figure := document.get("printed_figure"):
        selection = document["proposal"]["figure"]
        labels = selection["labels"] + selection.get("detail_labels", [])
        rows = figure["rows"] + (figure["detail_rows"] if selection.get("detail_labels") else [])
        for label, row in zip(labels, rows, strict=True):
            names = [n for n in checked if _appears(n, label)]
            _require_named_sources(names, [original(k) for k in row["refs"]])
            seen.update(names)
    if checked - seen:
        raise ValueError(f"{verdict.key}: checked_names must quote actual visible comment names. "
                         f"Check the spelling of {sorted(checked - seen)}.")
