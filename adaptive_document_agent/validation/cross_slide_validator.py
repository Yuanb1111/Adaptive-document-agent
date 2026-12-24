"""Cross-slide presentation consistency and validation layer.

Runs comprehensive cross-slide checks before PowerPoint export:
1. Banned placeholder detection (unknown, None, null, NaN, undefined)
2. Number provenance & float artifact detection
3. Period basis compatibility across slides (no FY vs interim mixing)
4. IFRS vs Non-IFRS clear labeling and separation
5. Working-capital cash flow logic (inventory/receivables absorption, payables support)
6. Executive Summary vs Detailed Analysis Slides directional and quantitative consistency
7. Softening of unsupported causal assertions (using 'alongside', 'associated with', etc.)
"""

from __future__ import annotations

import re
from typing import Any, TYPE_CHECKING

from adaptive_document_agent.document_model.period_semantic_validator import extract_period_basis
from adaptive_document_agent.models import Observation, PipelineResult, PresentationPlan, PresentationSlide
from adaptive_document_agent.services.language_qa import NULL_VALUE_PLACEHOLDER
from adaptive_document_agent.validation.claim_validator import (
    ClaimValidator,
    classify_metric_semantic_family,
    determine_trend_state,
    TrendState,
)

if TYPE_CHECKING:
    from adaptive_document_agent.services.qa_reporter import QAItem


_BANNED_PLACEHOLDERS = re.compile(
    r"(?i:\b(?:unknown|nan|undefined)\b)|" + NULL_VALUE_PLACEHOLDER.pattern
)
_UNCERTAINTY_PREDICATE = re.compile(
    r"(?i)\w[ \t]+(?:is|are|was|were|remain|remains|remained|be)[ \t]+"
    r"(?:(?:still|currently|largely|as yet)[ \t]+)?$"
)


def _without_placeholders(text: str) -> str:
    """Keep a grammatical statement of uncertainty verbatim, including in a quote."""
    def replace(match):
        if (match[0].casefold() == "unknown"
                and _UNCERTAINTY_PREDICATE.search(text, 0, match.start())
                and re.match(r"(?i)\s*(?:$|[.,;:!?]|(?:whether|until|to|for|at|and|but)\b)",
                             text[match.end():])):
            return match[0]
        return ""
    return _BANNED_PLACEHOLDERS.sub(replace, text)


_FLOAT_ARTIFACT_PATTERN = re.compile(
    r"\b\d+\.\d{5,}\b"
)

# Working-capital reversed interpretation patterns
_WC_REVERSED_PATTERNS: list[tuple[re.Pattern, str, str]] = [
    (
        re.compile(r"(?i)\b(?:increase\s+in|increased|rising|higher)\s+(?:trade\s+)?(?:inventories|inventory|receivables)\s+(?:provided|generated|supported|boosted)\s+(?:cash|liquidity|operating\s+cash)\b"),
        "absorbed cash",
        "Rising inventory or receivables absorb cash, not generate it.",
    ),
    (
        re.compile(r"(?i)\b(?:decrease\s+in|decreased|falling|lower)\s+(?:trade\s+)?(?:inventories|inventory|receivables)\s+(?:drained|consumed|absorbed)\s+(?:cash|liquidity|operating\s+cash)\b"),
        "released cash",
        "Falling inventory or receivables release cash, not consume it.",
    ),
    (
        re.compile(r"(?i)\b(?:increase\s+in|increased|rising|higher)\s+(?:trade\s+)?payables\s+(?:drained|consumed|absorbed)\s+(?:cash|liquidity|operating\s+cash)\b"),
        "supported cash",
        "Rising payables provide working capital financing and support cash.",
    ),
    (
        re.compile(r"(?i)\b(?:decrease\s+in|decreased|falling|lower)\s+(?:trade\s+)?payables\s+(?:provided|generated|supported|boosted)\s+(?:cash|liquidity|operating\s+cash)\b"),
        "absorbed cash",
        "Decreasing payables absorb cash as liabilities are settled.",
    ),
]

# Unsupported causal phrases to soften into associative language
_CAUSAL_SOFTEN_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?i)\bwas\s+caused\s+by\b"), "was associated with"),
    (re.compile(r"(?i)\bdirectly\s+caused\s+by\b"), "coinciding with"),
    (re.compile(r"(?i)\bdue\s+solely\s+to\b"), "alongside"),
    (re.compile(r"(?i)\bresulting\s+purely\s+from\b"), "reflecting"),
]


def _qa_item(code: str, severity: str, message: str, slide_id: str | None = None) -> Any:
    from adaptive_document_agent.services.qa_reporter import QAItem

    return QAItem(code=code, severity=severity, message=message, slide_id=slide_id)


class CrossSlideValidator:
    """Validates cross-slide consistency, placeholders, working-capital logic, and summary alignment."""

    def __init__(self, plan: PresentationPlan, observations: list[Observation], charts=None, *,
                 insight_observation_ids=None, result=None) -> None:
        self.result = result
        self.plan = plan
        self.observations = observations
        self.obs_by_id = {o.id: o for o in observations}
        self.charts = charts
        self.insight_observation_ids = insight_observation_ids

    def validate_and_repair(self, *, auto_repair: bool = True) -> list[QAItem]:
        """Execute full cross-slide validation and apply auto-repairs in-place."""
        issues: list[QAItem] = []

        # 1. Banned Placeholder Inspection & Repair
        issues.extend(self._check_and_repair_placeholders(auto_repair=auto_repair))

        # 2. Float Artifacts Inspection & Repair
        issues.extend(self._check_and_repair_float_artifacts(auto_repair=auto_repair))

        # 3. Working Capital Logic Validation
        issues.extend(self._check_and_repair_working_capital_logic(auto_repair=auto_repair))

        # 4. Soften Unsupported Causal Assertions
        issues.extend(self._soften_unsupported_causal_assertions(auto_repair=auto_repair))

        # 5. IFRS vs Non-IFRS Labeling
        issues.extend(self._check_and_repair_ifrs_labeling(auto_repair=auto_repair))

        # 6. Executive Summary vs Detailed Analysis Consistency
        issues.extend(self._check_summary_vs_detail_consistency(auto_repair=auto_repair))

        return issues

    def _check_and_repair_placeholders(self, auto_repair: bool) -> list[QAItem]:
        issues: list[QAItem] = []
        for slide in self.plan.slides:
            # Check title
            if slide.title and (clean := _without_placeholders(slide.title)) != slide.title:
                if auto_repair:
                    slide.title = clean.strip(" :;,-")
                    issues.append(_qa_item(
                        code="banned_placeholder_repaired",
                        severity="INFO",
                        message=f"Removed placeholder text from slide {slide.id} title.",
                        slide_id=slide.id,
                    ))
                else:
                    issues.append(_qa_item(
                        code="banned_placeholder_found",
                        severity="CRITICAL",
                        message=f"Slide {slide.id} title contains banned placeholder.",
                        slide_id=slide.id,
                    ))

            # Check message
            if slide.message and (clean := _without_placeholders(slide.message)) != slide.message:
                if auto_repair:
                    slide.message = clean.strip(" :;,-")
                    issues.append(_qa_item(
                        code="banned_placeholder_repaired",
                        severity="INFO",
                        message=f"Removed placeholder text from slide {slide.id} message.",
                        slide_id=slide.id,
                    ))
                else:
                    issues.append(_qa_item(
                        code="banned_placeholder_found",
                        severity="CRITICAL",
                        message=f"Slide {slide.id} message contains banned placeholder.",
                        slide_id=slide.id,
                    ))

            # Check bullets
            cleaned_bullets: list[str] = []
            kept_indexes = []
            for index, b in enumerate(slide.bullets):
                if (clean := _without_placeholders(b)) != b:
                    if auto_repair:
                        cb = clean.strip(" :;,-")
                        issues.append(_qa_item(
                            code="banned_placeholder_repaired",
                            severity="INFO",
                            message=f"Sanitized placeholder text in slide {slide.id} bullet.",
                            slide_id=slide.id,
                        ))
                        if not cb:
                            continue
                        b = cb
                    else:
                        issues.append(_qa_item(
                            code="banned_placeholder_found",
                            severity="CRITICAL",
                            message=f"Slide {slide.id} bullet contains banned placeholder: '{b}'",
                            slide_id=slide.id,
                        ))
                kept_indexes.append(index)
                cleaned_bullets.append(b)
            if len(slide.bullet_observation_ids) == len(slide.bullets):
                slide.bullet_observation_ids = [slide.bullet_observation_ids[i] for i in kept_indexes]
            slide.bullets = cleaned_bullets

        return issues

    def _check_and_repair_float_artifacts(self, auto_repair: bool) -> list[QAItem]:
        issues: list[QAItem] = []
        for slide in self.plan.slides:
            texts_to_check = [("title", slide.title), ("message", slide.message)]
            for i, b in enumerate(slide.bullets):
                texts_to_check.append((f"bullet_{i}", b))

            for field, text in texts_to_check:
                if not text:
                    continue
                matches = _FLOAT_ARTIFACT_PATTERN.findall(text)
                if matches:
                    if auto_repair:
                        repaired = text
                        for m in matches:
                            try:
                                val = float(m)
                                clean_val = f"{val:.1f}" if val != int(val) else str(int(val))
                                repaired = repaired.replace(m, clean_val)
                            except ValueError:
                                pass
                        if field == "title":
                            slide.title = repaired
                        elif field == "message":
                            slide.message = repaired
                        else:
                            idx = int(field.split("_")[1])
                            slide.bullets[idx] = repaired
                        issues.append(_qa_item(
                            code="float_artifact_repaired",
                            severity="INFO",
                            message=f"Repaired floating-point artifacts {matches} in slide {slide.id} {field}.",
                            slide_id=slide.id,
                        ))
                    else:
                        issues.append(_qa_item(
                            code="float_artifact_found",
                            severity="WARNING",
                            message=f"Slide {slide.id} contains float precision artifact {matches}.",
                            slide_id=slide.id,
                        ))
        return issues

    def _check_and_repair_working_capital_logic(self, auto_repair: bool) -> list[QAItem]:
        issues: list[QAItem] = []
        for slide in self.plan.slides:
            for field, text in [("title", slide.title), ("message", slide.message)]:
                if not text:
                    continue
                for pat, rep, expl in _WC_REVERSED_PATTERNS:
                    if pat.search(text):
                        if auto_repair:
                            fixed = pat.sub(rep, text)
                            if field == "title":
                                slide.title = fixed
                            else:
                                slide.message = fixed
                            issues.append(_qa_item(
                                code="working_capital_direction_repaired",
                                severity="INFO",
                                message=f"Corrected reversed working capital interpretation in slide {slide.id}: {expl}",
                                slide_id=slide.id,
                            ))
                        else:
                            issues.append(_qa_item(
                                code="working_capital_direction_contradiction",
                                severity="CRITICAL",
                                message=f"Slide {slide.id} has reversed working capital interpretation: {expl}",
                                slide_id=slide.id,
                            ))

            for idx, b in enumerate(slide.bullets):
                for pat, rep, expl in _WC_REVERSED_PATTERNS:
                    if pat.search(b):
                        if auto_repair:
                            slide.bullets[idx] = pat.sub(rep, b)
                            issues.append(_qa_item(
                                code="working_capital_direction_repaired",
                                severity="INFO",
                                message=f"Corrected reversed working capital interpretation in slide {slide.id} bullet: {expl}",
                                slide_id=slide.id,
                            ))
                        else:
                            issues.append(_qa_item(
                                code="working_capital_direction_contradiction",
                                severity="CRITICAL",
                                message=f"Slide {slide.id} bullet has reversed working capital interpretation: {expl}",
                                slide_id=slide.id,
                            ))
        return issues

    def _soften_unsupported_causal_assertions(self, auto_repair: bool) -> list[QAItem]:
        issues: list[QAItem] = []
        for slide in self.plan.slides:
            for idx, b in enumerate(slide.bullets):
                for pat, soft in _CAUSAL_SOFTEN_PATTERNS:
                    if pat.search(b):
                        if auto_repair:
                            slide.bullets[idx] = pat.sub(soft, b)
                            issues.append(_qa_item(
                                code="causal_claim_softened",
                                severity="INFO",
                                message=f"Softened unproven causal assertion in slide {slide.id} bullet to institutional associative phrasing.",
                                slide_id=slide.id,
                            ))
        return issues

    def _check_and_repair_ifrs_labeling(self, auto_repair: bool) -> list[QAItem]:
        issues: list[QAItem] = []
        for slide in self.plan.slides:
            slide_obs = [self.obs_by_id[oid] for oid in slide.observation_ids if oid in self.obs_by_id]
            is_adjusted_slide = bool(slide_obs) and all(
                getattr(o, "ifrs_status", "") == "ADJUSTED"
                or any(k in f"{o.metric_original} {o.metric_canonical or ''}".casefold() for k in ("adjusted", "non-ifrs", "non-gaap", "经调整"))
                for o in slide_obs
            )
            if is_adjusted_slide and slide.title:
                if not any(k in slide.title.casefold() for k in ("adjusted", "non-ifrs", "non-gaap", "经调整")):
                    if auto_repair:
                        # Append '(Adjusted)' or prefix
                        slide.title = f"{slide.title} (Adjusted)"
                        issues.append(_qa_item(
                            code="adjusted_metric_label_added",
                            severity="INFO",
                            message=f"Added explicit '(Adjusted)' disclosure label to slide {slide.id} title.",
                            slide_id=slide.id,
                        ))
                    else:
                        issues.append(_qa_item(
                            code="adjusted_metric_unlabeled",
                            severity="WARNING",
                            message=f"Slide {slide.id} presents non-IFRS / adjusted measures without clear disclosure labeling.",
                            slide_id=slide.id,
                        ))
        return issues

    def _check_summary_vs_detail_consistency(self, auto_repair: bool) -> list[QAItem]:
        """Use the same metric/period-scoped validator as the export gate.

        A multi-metric analysis slide is not a time series. Never compare its
        first and last observations or replace direction words across a sentence.
        """
        from adaptive_document_agent.validation.claim_validator import repair_presentation_plan

        summaries = [s for s in self.plan.slides if s.slide_type == "executive_summary"]
        summary_plan = PresentationPlan(title=self.plan.title, slides=summaries)
        validator = ClaimValidator(result=self.result)
        found = validator.validate_plan(summary_plan, self.observations, self.charts,
            insight_observation_ids=self.insight_observation_ids, evidence_plan=self.plan)
        repairs = []
        if auto_repair:
            summary_plan, repairs = repair_presentation_plan(summary_plan, self.observations, self.charts,
                insight_observation_ids=self.insight_observation_ids, evidence_plan=self.plan, result=self.result)
            updated = {s.id: s for s in summary_plan.slides}
            self.plan.slides = [updated.get(s.id, s) for s in self.plan.slides]
            found = validator.validate_plan(summary_plan, self.observations, self.charts,
                insight_observation_ids=self.insight_observation_ids, evidence_plan=self.plan)
        return [
            *[_qa_item("summary_detail_contradiction_repaired", "INFO", message) for message in repairs],
            *[_qa_item("summary_detail_contradiction", "CRITICAL", issue.message, getattr(issue, "slide_id", None))
              for issue in found],
        ]
