"""Bind an inline assurance marker to an ordered list of dated amounts in cited prose."""
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates, normalized_chinese_dates


_MONTHS = dict(zip("one two three four five six seven eight nine ten eleven twelve".split(),
                   "一 二 三 四 五 六 七 八 九 十 十一 十二".split(), strict=True))
_YEAR = r"(?:19|20)\d{2}"
_GROUP = re.compile(
    rf"(?:the )?(?:years?|(?P<months>[a-z]+) months?) ended "
    rf"(?P<dates>(?:[a-z]+\.? \d{{1,2}},?|\d{{1,2}} [a-z]+\.?) {_YEAR}"
    rf"(?:(?:, (?:and )?| and ){_YEAR})*)(?!\w)", re.I)
_CN_DATE = rf"{_YEAR}年\d{{1,2}}月\d{{1,2}}日"
_CN_GROUP = re.compile(
    rf"截至(?P<dates>{_CN_DATE}(?:[、和与及]{_CN_DATE})+)止"
    r"(?P<duration>年度|[一二三四五六七八九十]+个月)[，,]?"
    r"(?P<subject>[^0-9，,。；;]{1,90}?)(?:依次为|分别为)(?P<amounts>.+)")
_VALUE = r"(?:[A-Z]{3}|[A-Z]{1,2}\$)(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_ITEM = re.compile(rf"(?P<raw>{_VALUE})(?: \((?P<status>unaudited|audited)\))?", re.I)
_LINK = re.compile(r", (?:and )?| and ", re.I)


def _groups(prefix):
    """Read each named duration with only the years printed for that endpoint."""
    start = re.match(r"(?:During|For|In) ", prefix, re.I)
    if not start:
        return
    position = start.end()
    groups = []
    while match := _GROUP.match(prefix, position):
        years = re.findall(_YEAR, match["dates"])
        dates = {date[:4]: date for date in literal_calendar_dates(match["dates"])}
        if len(years) != len(dates) or set(years) != dates.keys():
            return
        duration = "年度"
        if months := match["months"]:
            if months.lower() not in _MONTHS:
                return
            duration = _MONTHS[months.lower()] + "个月"
        groups.append((duration, [dates[y] for y in years]))
        link = _LINK.match(prefix, match.end())
        if not link:
            return
        position = link.end()
    subject = prefix[position:]
    if groups and re.fullmatch(r"[^\d:;()]{2,380} ", subject) and not re.search(
            r"\b(?:ended|respectively|audited|unaudited)\b", subject, re.I):
        return groups


def _source(text):
    """Require an uninterrupted respectively-list in the same sentence as the periods."""
    text = " ".join(text.split())
    start = re.search(rf"(?<!\S){_VALUE}", text)
    if not start or not (groups := _groups(text[:start.start()])):
        return
    position = start.start()
    amounts = []
    while value := _ITEM.match(text, position):
        amounts.append((value["raw"], (value["status"] or "").lower()))
        position = value.end()
        if re.match(r",? respectively\b", text[position:], re.I):
            break
        link = _LINK.match(text, position)
        if not link:
            return
        position = link.end()
    else:
        return
    if (sum(len(days) for _, days in groups) != len(amounts)
            or len({raw for raw, _ in amounts}) != len(amounts)
            or sum(bool(flag) for _, flag in amounts) != 1):
        return
    offset = 0
    for duration, days in groups:
        yield duration, days, amounts[offset:offset + len(days)]
        offset += len(days)


def inline_matches(clause, label, status, refs, reading):
    """Match one entire period group, exact currency strings, order and qualifier position."""
    match = _CN_GROUP.fullmatch(clause.strip())
    if (not match or re.search(r"审核|審核", label)
            or re.search(r"均|皆|全部|两期|各期|都|审计|審計", match["subject"])):
        return False
    days = re.split(r"[、和与及]", normalized_chinese_dates(match["dates"]))
    amounts = []
    for word in re.split(r"[、和与及]", match["amounts"]):
        raw = re.match(_VALUE, word)
        if not raw or word[raw.end():] not in ("", f"（{label}）", f"({label})"):
            return False
        amounts.append((raw[0], status if label in word[raw.end():] else ""))
    if len(days) != len(amounts) or sum(bool(flag) for _, flag in amounts) != 1:
        return False
    expected = match["duration"], days, amounts
    occurrences = {raw: 0 for raw, _ in amounts}
    hits = 0
    for ref in refs:
        passage = reading.passages.get(ref)
        if not passage or passage.page in reading.unaligned:
            return False
        for raw in occurrences:
            occurrences[raw] += len(re.findall(r"(?<!\w)" + re.escape(raw) + r"(?!\d|[,.]\d)", passage.text))
        for sentence in re.split(r"(?<=[.!?])\s+|\n\s*\n", passage.text.strip()):
            hits += sum(record == expected for record in _source(sentence))
    return hits == 1 and all(n == 1 for n in occurrences.values())
