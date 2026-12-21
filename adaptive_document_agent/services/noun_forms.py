"""Regular English noun forms for literal name matching, without synonym expansion."""


def regular_singular(word: str) -> str | None:
    lower = word.casefold()
    if len(word) > 3:
        if lower.endswith("ies"):
            return word[:-3] + "y"
        if lower.endswith("s") and not lower.endswith(("ss", "us", "is")):
            return word[:-1]
    return None
