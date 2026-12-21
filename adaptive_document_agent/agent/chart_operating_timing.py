"""Prove qualitative operating timing inside a single cited causal statement."""

import re

from adaptive_document_agent.services.calendar_claims import (
    bound_period_dates, literal_calendar_dates, normalized_chinese_dates,
)


OPERATING_WINDOW = re.compile(
    r'\b(?:(?:first|second)[ -]half|(?:first|second|third|fourth)[ -]quarter)\b'
    r'|[上下]半年|第[一二三四1-4]季度', re.I)
_COORDINATE = re.compile(
    r'(?<![a-z0-9])(?:(?:fy|[1-9]\d?m|q[1-4]|h[12])\s*)?(?:19|20)\d{2}(?:-\d\d-\d\d)?(?![a-z0-9])')
_CAUSE = re.compile(
    r'\b(?:due to|because of|attributable to|driven by|resulting from|resulted from|'
    r'caused by|explained by|reflect(?:ed|s|ing)?|owing to|'
    r'(?:attribut(?:e[sd]?|ing)|link(?:ed|s|ing)?)\b[^.;!?]{1,180}?\bto)\b'
    r'|主要由[于於]|由[于於]|歸因於|归因于|原因是|源[于於]')
_BOUNDARY = re.compile(r'(?<!\d)\.(?!\d)|\.(?=\s|$)|[!?;。！？；]')
_COMPARISON = re.compile(
    r'\b(?:versus|vs|compar(?:ed|ing|ison)|than|between|preceding|previous|prior|corresponding|'
    r'last|next|earlier|following|ended|ending|[hq]\d|[12]h|fiscal|year[- ]ago|through|'
    r'until|to date|year to date|ytd|since|as (?:at|of)|per annum)\b|'
    r'同比|[环環]比|去年|上年|同期|相比|对比|對比|截至|相[较較]')
_FUNCTION = set('a an the in of on to by for from with and our its their this that was were has have had '
                'as at during throughout company group reported report source balance level amount '
                'attributed attributes attribute linked links decrease decreased increase increased '
                'higher lower rise rose fell fall decline declined change changed management issuer '
                'due because driven caused owing attributable reflects reflected primarily explained '
                'mainly states explains'.split())
_DIRECTION = re.compile(r'\b(?:increas\w*|decreas\w*|declin\w*|r[io]se|fell|fall\w*|lower|higher|'
                        r'not|no|never)\b|下降|增加|減少|减少|上升|下跌|增長|增长|並非|并非')


def _terms(text):
    return {term[:-1] if len(term) > 4 and term.endswith('s') else term
            for term in re.findall('[a-z]+', text) if term not in _FUNCTION}


def reported_coordinates(prefix):
    """Original reporting labels in order. Do not derive dates from business timing."""
    dates = []
    for match in _COORDINATE.finditer(prefix):
        label = match[0].replace(' ', '')
        if label.isdigit() and not re.search(r'\b(?:in|during|for|from|to|year) $', prefix[:match.start()]):
            continue
        dates.append(label)
    return dates


def _same_scope(scope, prefix):
    # Without a separately validated row binding both endpoints need literal proof.
    labels = [s.replace(' ', '').casefold() for s in scope.split(' to ')]
    return reported_coordinates(prefix)[-len(labels):] == labels


def _cause_parts(sentence, window):
    """Separate the reported subject from the clause that owns the window."""
    hits = list(OPERATING_WINDOW.finditer(sentence))
    if len(hits) != 1 or hits[0][0] != window:
        return None
    hit = hits[0]
    causes = list(_CAUSE.finditer(sentence, 0, hit.start()))
    if not causes:
        return None
    cause = causes[-1]
    if len(causes) != 1 or re.search(r'\b(?:while|but|whereas|although|however)\b|而|但|然而',
                                     sentence[:cause.start()]):
        return None
    tail = sentence[cause.end():]
    if _COMPARISON.search(tail) or _COORDINATE.search(tail):
        return None
    left = sentence[cause.end():hit.start()].strip()
    right = sentence[hit.end():].strip()
    if re.search('[a-z]', window):
        # "attributed X to lower orders in the first half" qualifies the
        # activity. "first-half X" or "for the first half" can label a result.
        end = re.search(r'\b(?:in|during|throughout)(?: the)?$', left)
        if not end or re.search(r'[,;:]|\b(?:but|whereas|while)\b', left):
            return None
        if not re.match(r'^(?:of the year)?(?:$|,|(?:\s+|^)(?:aligning|reflecting|consistent)\b)', right):
            return None
        activity = left[:end.start()].strip()
        subject = sentence[:cause.end()]
        return subject, activity, right
    # Chinese timing normally precedes the source activity.
    activity = re.split('[，,。；]', right, maxsplit=1)[0]
    return sentence[:cause.start()], activity, left


def _same_activity(window, authored, source):
    subject, activity, qualifier = authored
    original, disclosed, suffix = source
    if not set(_DIRECTION.findall(subject)) <= set(_DIRECTION.findall(original)):
        return False
    if not re.search('[a-z]', window):
        # A shared direction is not a shared subject. Require an actual noun
        # fragment after removing reporting verbs, dates and change words.
        label = _DIRECTION.sub(' ', re.sub(r'公司|本集團|本集团|管理層|管理层|餘額|余额', ' ', subject))
        overlap = any(pair in original for pair in re.findall(r'(?=([\u3400-\u9fff]{2}))', label))
        return overlap and len(activity) >= 2 and activity == disclosed and qualifier == suffix
    nouns = _terms(subject)
    if not nouns or not nouns <= _terms(original) or not _terms(activity):
        return False
    # Keep order, prepositions, signs and negation. One permitted noun
    # compression is "orders from retailers" -> "retailer orders".
    def words(value):
        return [w[:-1] if len(w) > 4 and w.endswith('s') and not w.endswith('ss') else w
                for w in re.findall(r"[\w'-]+", value) if w not in {'a', 'an', 'the', 'our', 'its'}]
    claimed, tokens = words(activity), words(disclosed)
    if claimed != tokens:
        if len(tokens) < 3 or tokens[-2] != 'from' or _DIRECTION.fullmatch(tokens[-1]):
            return False
        if claimed != tokens[:-3] + [tokens[-1], tokens[-3]]:
            return False
    return not qualifier.startswith('of ') or suffix.startswith('of the year')


def bound_operating_window(scope, description, quotes, pages):
    """No source expansion, joining of quotes or new reporting coordinates."""
    text = ' '.join(description.casefold().split())
    windows = list(OPERATING_WINDOW.finditer(text))
    if len(windows) != 1 or _COMPARISON.search(text):
        return False
    window = windows[0][0]
    claim = next(s for s in _BOUNDARY.split(text) if window in s)
    authored = _cause_parts(claim, window)
    if not authored:
        return False
    for quote in quotes:
        if not quote.text or quote.text not in pages.get(quote.page, ''):
            continue
        literal = normalized_chinese_dates(' '.join(quote.text.split()))
        literal = bound_period_dates(literal, literal_calendar_dates(literal)).casefold()
        for sentence in _BOUNDARY.split(literal):
            source = _cause_parts(sentence, window)
            if source and _same_scope(scope, source[0]) and _same_activity(window, authored, source):
                return True
    return False
