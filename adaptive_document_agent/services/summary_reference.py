"""Literal proof for a standalone source pointer. Never follow its destination."""
import re

# Match the whole passage. A quoted destination is opaque: no surrounding
# assertion, data, second sentence, or trailing condition can be discarded.
_MAX_POINTER = 360
_TITLE = r'[^“”"「」『』《》.?!。！？;；%％$€£¥￥\d]{1,220}'
_QUOTED = rf'(?:“{_TITLE}”|"{_TITLE}"|「{_TITLE}」|『{_TITLE}』|《{_TITLE}》)'
_LOCATOR = r'(?:(?:pages?|pp?\.|sections?|notes?|chapters?)\s+\d+(?:\.\d+)*(?:\s*[-–]\s*\d+)?|appendix\s+(?:[A-Z]|[IVX]+|\d+))'
_DETAILS = r'for (?:further |more |additional )?(?:details|information)'
_DISCUSSION = (r'for (?:a )?(?:more |further |additional )?(?:detailed )?'
               r'(?:discussions?|explanations?)(?: in this regard)?')
_EN = re.compile(
    rf'(?:{_DETAILS},? )?(?:please )?(?:see(?: also)?|refer to) '
    rf'(?:(?:the )?(?:section|chapter)(?: (?:entitled|headed|titled))? )?'
    rf'(?:{_QUOTED}|{_LOCATOR})(?: (?:in|of) this (?:document|report|prospectus))?'
    rf'(?: (?:{_DETAILS}|{_DISCUSSION}))?[.。]?', re.I)
_ZH = re.compile(
    rf'(?:(?:有關|有关)?(?:详情|詳情|更多資料|更多资料)[，,]?)?(?:請|请)?'
    rf'(?:参阅|參閱|詳見|详见|参见|參見|见|見)(?:本(?:文件|報告|报告|招股章程|招股书|招股書))?'
    rf'(?:{_QUOTED}(?:一節|一节|部分)?|第\d+(?:[-–至]\d+)?[页頁章节節])[。.]?')


def reader_identified_reference(part) -> bool:
    """An ambiguous content assignment stays available to the editor.

    Older reading responses had no reference role. Require an explicit
    navigation label or explanation as well as independent literal proof.
    """
    if part.role == 'reference':
        return True
    return part.role == 'content' and bool(re.search(
        r'\bcross[- ]?references?\b|\b(?:directs?|refers?|points?) (?:the )?readers? to\b'
        r'|\b(?:navigation|reference)[- ]only\b|交叉引[用述]|交叉參照|交叉参照|仅供参阅|僅供參閱',
        f'{part.title}\n{part.reading_note}', re.I))


def standalone_reference(source: str) -> bool:
    text = ' '.join(source.split())
    if not text or len(text) > _MAX_POINTER:
        return False
    match = _EN.fullmatch(text) or _ZH.fullmatch(text.replace(' ', ''))
    if not match:
        return False
    # A pair of empty quotation marks or leaders is not a destination.
    quoted = re.search(_QUOTED, text)
    return not quoted or any(c.isalpha() for c in quoted[0])


def reference_windows(lines):
    """Offer only complete literal navigation ranges, never a prefix of an explanation."""
    for first, line in enumerate(lines):
        if not line.strip():
            continue
        text = ''
        for last in range(first, len(lines)):
            item = ' '.join(lines[last].split())
            if not item:
                break
            text = (text + ' ' + item).strip()
            if len(text) > _MAX_POINTER:
                break
            if not standalone_reference(text):
                continue
            if last + 1 < len(lines) and not text.endswith(('.', '。')):
                rest = lines[last+1].lstrip()
                if rest and (rest[0].islower() or rest[0] in ',，;；'):
                    continue
            yield first + 1, last + 1
            break


# A longer direction can carry an editorially relevant subject. Its words
# must stay in scope even when several destinations share a physical line.
_TOPIC = re.compile(
    rf'{_DETAILS} (?:of|on|about|regarding) [a-z][a-z ’\'-]{{1,130}}, '
    r'(?P<direction>(?:please )?(?:see(?: also)?|refer to) .+)', re.I)
_NAMED_LOCATION = re.compile(
    r'(?:please )?(?:see(?: also)?|refer to) (?:the )?'
    r'(?-i:[A-Z][a-zA-Z’\'-]*(?: [A-Z][a-zA-Z’\'-]*){0,7}) '
    rf'(?:as (?:set out|described)|included|contained) in {_LOCATOR}'
    r'(?: (?:to|of|in) this (?:document|report|prospectus))?\.?', re.I)
_NEXT_DIRECTION = re.compile(r'(?:(?<=\.)|(?<=\.”)|(?<=\.")) (?=for |please |see |refer to )', re.I)
_TOPIC_TAIL = re.compile(
    rf'(?P<pointer>.+ {_DETAILS}) (?:of|about|regarding|relating to|on|concerning) \S.*', re.I)
_EMBEDDED_LOCATION = re.compile(
    r'\b(?:in|under|within|from|to) (?:the )?(?:chapter|section|part|appendix) '
    rf'(?:(?:entitled|headed|titled|named) )?(?P<title>{_QUOTED})', re.I)


def editorial_reference(source: str) -> bool:
    """Recognize directions embedded in material needing full editorial review.

    Never use this proof to exempt a passage, extend a line range or follow a
    link. A sentence citing a named location may contain a warning, condition
    or assertion. Keep the entire passage. For a list of directions, require
    a destination in each and normalize final punctuation only for matching.
    """
    text = ' '.join(source.split())
    if not text or len(text) > 1200:
        return False
    if any(m.start() and any(c.isalpha() for c in m['title'])
           for m in _EMBEDDED_LOCATION.finditer(text)):
        return True
    parts = _NEXT_DIRECTION.split(text)
    descriptive = False
    for sentence in parts:
        if topic := _TOPIC.fullmatch(sentence):
            sentence = topic['direction']
            descriptive = True
        direction = re.sub(r'\.([”"])$', r'\1.', sentence)
        if suffix := _TOPIC_TAIL.fullmatch(direction):
            if not standalone_reference(suffix['pointer']):
                return False
            descriptive = True
        elif _NAMED_LOCATION.fullmatch(direction):
            descriptive = True
        elif not standalone_reference(direction):
            return False
        descriptive |= direction != sentence
    return descriptive or len(parts) > 1
