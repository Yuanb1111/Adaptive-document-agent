"""Rebuild and reopen the native edition. No edits to the baseline files."""
from __future__ import annotations

import html
import re
from types import SimpleNamespace
from unittest.mock import patch

from adaptive_document_agent.services import export, presentation_visual_qa, qa_reporter
from adaptive_document_agent.services.decision_evidence import checked_edition
from adaptive_document_agent.services.presentation_language import primary_display_language
from scripts.run_live_checkpoint import export_verified

from .live import save
from .scope import describe


def safe_text(text):
    value = html.escape(" ".join(text.split()), quote=False)
    return re.sub(r"([\\\x60*{}\[\]()#+!|_])", r"\\\1", value)


def research_report(result):
    """Only reviewed claims, with one location per point and a common research appendix."""
    draft, _ = checked_edition(result)
    scope = describe(result)
    chinese = primary_display_language(scope.language) == "chinese"
    lines = ["# " + safe_text(draft.subject), "", "## 投资判断" if chinese else "## Investment case", ""]

    def reference(nums):
        if not nums:
            raise ValueError("No physical source for a report claim")
        return "  (PDF " + ", ".join(map(str, nums)) + ")"

    for item in scope.story.values():
        base = reference(item["pdf"])
        lines.extend(["### " + safe_text(item["title"]) + base, "", safe_text(item["takeaway"]) + base, ""])
        if "points" in item:
            for pt in item["points"]:
                lines.append("- **" + safe_text(pt["heading"]) + "**  " + safe_text(pt["text"])
                             + reference(pt["sources"]))
        else:
            lines.append(safe_text(item["implication"]) + base)
        lines.append("")
    lines.extend(["---", "", "## 研究底稿" if chinese else "## Research detail", "", result.report_markdown])
    return "\n".join(lines)


def export_checked(result, raw, output):
    """Invoke the same financial, preflight and rendered checks as the Luna baseline."""
    qa = qa_reporter.run_comprehensive_qa
    verify = presentation_visual_qa.verify_presentation
    build = export.export_pptx_with_report

    def capture_financial(data, **_):
        report = qa(data, auto_repair=False)
        save(output / "financial_qa.json", report.model_dump(mode="json"))
        return report

    def capture_native(*args, **kwargs):
        if kwargs.get("force") or any(kwargs.get(k) is not None for k in ("build_cache", "visual_cache")):
            raise ValueError("An independent export must use fresh QA")
        verified = build(*args, **kwargs)
        save(output / "preflight_qa.json", verified.preflight_report.to_dict())
        if verified.build_cache_hit:
            raise ValueError("Unexpected baseline reuse at export")
        return verified

    def capture_visual(payload, **kwargs):
        return verify(payload, **dict(kwargs, max_repairs=0, cache=None))

    args = SimpleNamespace(output=output, render_node=None, render_module=None)
    with (patch.object(qa_reporter, "run_comprehensive_qa", capture_financial),
          patch.object(export, "export_pptx_with_report", capture_native),
          patch.object(presentation_visual_qa, "verify_presentation", capture_visual)):
        return export_verified(result, raw, args)
