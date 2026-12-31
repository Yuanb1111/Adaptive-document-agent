"""Translate known fixed-outline events only. Never display a document key or raw exception."""
import re
from typing import NamedTuple

from adaptive_document_agent.utils import guided_events as events


class Milestone(NamedTuple):
    phase: str
    percent: int
    title: str


_FIXED = {
    events.READ: Milestone("pdf_reading", 1, "正在读取 PDF 和原表"),
    events.EXTRACT: Milestone("extraction", 12, "正在提取并核对原文数据"),
    events.PLAN: Milestone("research_plan", 38, "正在为研究问题选取证据"),
    events.CHECK: Milestone("research_check", 56, "正在交叉检查研究页初稿"),
    events.RECHECK: Milestone("research_recheck", 62, "正在对照原文复查修改"),
    events.VERIFY: Milestone("research_verify", 88, "正在核验最终稿与原文的对应关系"),
}
_BATCHES = {
    events.SCANNED: ("discovery", 18, 36, "正在核对原文分组"),
    events.WRITE: ("research_writing", 40, 55, "正在撰写研究页"),
    events.EDIT: ("research_edit", 57, 61, "正在修订研究页"),
    events.RESTORE: ("research_restore", 63, 65, "正在补充原文依据和适用条件"),
    events.DECIDE: ("executive_briefing", 66, 68, "正在撰写研究摘要与结论"),
}
_SCAN = re.compile(re.escape(events.DISCOVER) + r" (\d{1,7}) physical page groups")
_REVIEW = re.compile(re.escape(events.REVIEW) + r" \(pass ([1-9]\d?)\)")
_COUNT = re.compile(r"(.+) \((?:(\d{1,7})/)?([1-9]\d{0,6})\)")

PHASE_NAMES = {
    "pdf_reading": "读取 PDF", "extraction": "提取原文数据", "discovery": "定位原文证据",
    "research_plan": "选取研究证据", "research_check": "检查初稿", "research_edit": "修订研究页",
    "research_writing": "撰写研究页", "research_recheck": "复查修改", "research_restore": "补充依据和条件",
    "executive_briefing": "撰写摘要与结论", "research_review": "三方复核", "research_revise": "汇总复核意见",
    "research_verify": "核验最终稿",
}


def milestone(message):
    if message in _FIXED:
        return _FIXED[message]
    if scan := _SCAN.fullmatch(message):
        return Milestone("discovery", 18, f"正在定位原文证据（共 {scan[1]} 组）")
    if batch := _COUNT.fullmatch(message):
        if batch[1] not in _BATCHES:
            return None
        phase, start, end, title = _BATCHES[batch[1]]
        n, total = int(batch[2] or 0), int(batch[3])
        if n > total:
            return None
        return Milestone(phase, start + (end - start) * n // total, f"{title}（{n}/{total}）")
    if review := _REVIEW.fullmatch(message):
        number = int(review[1])
        return Milestone("research_review", min(86, 70 + 2 * (number - 1)), f"正在进行第 {number} 轮三方复核")
    if message.startswith(events.REVISE + ": "):
        return Milestone("research_revise", 71, "正在汇总复核意见")
    return None
