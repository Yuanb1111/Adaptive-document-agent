"""Literal proof for a standalone source pointer. Never follow its destination."""
import re

# Match the whole passage. A quoted destination is opaque: no surrounding
# assertion, data, second sentence, or trailing condition can be discarded.
_TITLE = r'[^“”"「」『』《》.?!。！？;；%％$€£¥￥\d]{1,220}'
_QUOTED = rf'(?:“{_TITLE}”|"{_TITLE}"|「{_TITLE}」|『{_TITLE}』|《{_TITLE}》)'
_LOCATOR = r'(?:(?:pages?|pp?\.|sections?|notes?|chapters?)\s+\d+(?:\.\d+)*(?:\s*[-–]\s*\d+)?|appendix\s+(?:[A-Z]|[IVX]+|\d+))'
_DETAILS = r'for (?:further |more |additional )?(?:details|information)'
_EN = re.compile(
    rf'(?:{_DETAILS},? )?(?:please )?(?:see(?: also)?|refer to) '
    rf'(?:(?:the )?(?:section|chapter)(?: (?:entitled|headed|titled))? )?'
    rf'(?:{_QUOTED}|{_LOCATOR})(?: (?:in|of) this (?:document|report|prospectus))?'
    rf'(?: {_DETAILS})?[.。]?', re.I)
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
    if not text or len(text) > 360:
        return False
    match = _EN.fullmatch(text) or _ZH.fullmatch(text.replace(' ', ''))
    if not match:
        return False
    # A pair of empty quotation marks or leaders is not a destination.
    quoted = re.search(_QUOTED, text)
    return not quoted or any(c.isalpha() for c in quoted[0])
