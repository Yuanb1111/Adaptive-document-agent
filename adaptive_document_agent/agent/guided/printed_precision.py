"""Restore only unambiguous printed decimal zeros before any checks or reviews."""
from collections import defaultdict
import re

_PERCENT = re.compile(r"(?<![\d.,])([0-9]+(?:\.[0-9]+)?)([%％])")


def _key(match):
    value = match[1]
    before = match.string[:match.start()].rstrip()[-1:]
    sign = before if before in {"+", "-", "−", "＋", "－"} else ""
    if before in {"(", "（"} and match.string[match.end():].lstrip().startswith((")", "）")):
        sign = "()"
    return sign, value.rstrip("0").rstrip(".") if "." in value else value


def _printed_forms(texts):
    forms = defaultdict(set)
    for text in texts:
        for match in _PERCENT.finditer(text):
            forms[_key(match)].add(match[1])
    return forms


def _restore(text, forms):
    def replace(match):
        value = match[1]
        options = forms.get(_key(match), ())
        if len(options) == 1:
            printed, = options
            if len(printed) > len(value) and printed.startswith(value):
                return printed + match[2]
        return match[0]

    return _PERCENT.sub(replace, text)


def restore_printed_percentages(page, reading, allowed):
    """No rounding, arithmetic, inferred percent sign, new citation or change to source data."""
    draft = page.model_dump()
    body = []
    for point in draft["points"]:
        if any(_PERCENT.search(point[f]) for f in ("label", "text")):
            passages = reading.resolve(point["references"], allowed)
            forms = _printed_forms(p.text for p in passages)
            for field in ("label", "text"):
                point[field] = _restore(point[field], forms)
        body.extend((point["label"], point["text"]))
    draft["headline"] = _restore(draft["headline"], _printed_forms(body))
    return type(page).model_validate(draft)
