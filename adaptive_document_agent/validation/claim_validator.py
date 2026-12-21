"""Claim and directionality validator and repairer for presentation slides.

Validates that directional claims (increased, decreased, widened, narrowed, improved, deteriorated)
and quantitative assertions in presentation slides match underlying facts.

Rules:
1. Direction is determined by deterministic numeric logic, never LLM judgment.
2. Explicit trend states:
   - INCREASED, DECREASED, FLAT
   - LOSS_NARROWED (e.g. -562m -> -243m)
   - LOSS_WIDENED (e.g. -95m -> -569m)
   - LOSS_TO_PROFIT (e.g. -39m -> +12m)
   - PROFIT_TO_LOSS (e.g. +12m -> -39m)
   - AMBIGUOUS
3. For LOSS_TO_PROFIT:
   - Use wording: "turned profitable", "reversed from loss to profit"
   - Only if metric semantics confirm positive means profit.
   - If metric itself is "loss" and sign semantics are ambiguous, block export instead of guessing.
4. Structured repair:
   - ClaimValidator returns structured DirectionalClaimIssue objects with exact slide_id,
     metric_name, start_value, end_value, expected_direction, offending_direction,
     and target_component.
   - Repairs are performed directly on structured issues rather than re-inferring text relevance.
5. Verification loop:
   Presentation Plan -> Claim Validator -> Structured Repair -> Claim Validator (Revalidate)
   Export only if the second validation passes cleanly.
"""

from __future__ import annotations

from collections import defaultdict
from enum import Enum
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from adaptive_document_agent.services.claim_facts import BoundNarrative

from adaptive_document_agent.document_model import (
    are_periods_comparable,
    canonical_series_partition_key,
    group_comparable_series,
    period_sort_key,
)
from adaptive_document_agent.document_model.period_semantic_validator import extract_period_basis
from adaptive_document_agent.models import ChartPlan, Observation, PresentationPlan, PresentationSlide, ValidationIssue
from .bound_directions import direction_owners, narrative_clauses, predicate_conflicts
from .decision_purpose import mask_purpose_nouns
from .direction_scope import (
    COORDINATED_DATE_QUALIFIER,
    bind_endpoint_to_explicit_context,
    context_sign_transition_supported,
    direction_context,
    has_temporal_sequence,
    inherited_period_range,
    nonhistorical_direction,
    predicate_conjunctions,
    resolve_direction_scope,
)
from .presentation_metric_binding import (
    bind_compound_ratio_spans,
    coordinated_alias_owners,
    possessive_ratio_subject,
    ratio_label_forms,
    source_label_forms,
    mask_metric_labels,
    qualified_source_aliases,
)


class MetricSemanticFamily(str, Enum):
    PROFIT_LOSS = "PROFIT_LOSS"
    CASH_FLOW = "CASH_FLOW"
    EXPENSE = "EXPENSE"
    BALANCE_SHEET = "BALANCE_SHEET"
    RATIO = "RATIO"
    DAYS = "DAYS"
    MULTIPLE = "MULTIPLE"
    GENERIC = "GENERIC"


class BalanceSheetSubtype(str, Enum):
    STANDARD = "STANDARD"
    DEFICIT_OR_NET_LIABILITY = "DEFICIT_OR_NET_LIABILITY"


class TrendState(str, Enum):
    INCREASED = "INCREASED"
    DECREASED = "DECREASED"
    FLAT = "FLAT"
    LOSS_NARROWED = "LOSS_NARROWED"
    LOSS_WIDENED = "LOSS_WIDENED"
    LOSS_TO_PROFIT = "LOSS_TO_PROFIT"
    PROFIT_TO_LOSS = "PROFIT_TO_LOSS"
    GAIN_TO_LOSS = "GAIN_TO_LOSS"
    LOSS_TO_GAIN = "LOSS_TO_GAIN"
    TURNED_POSITIVE = "TURNED_POSITIVE"
    TURNED_NEGATIVE = "TURNED_NEGATIVE"
    DEFICIT_WIDENED = "DEFICIT_WIDENED"
    DEFICIT_NARROWED = "DEFICIT_NARROWED"
    # Cash-flow-specific semantic states for negative-outflow transitions:
    # -75 -> -523: outflow increased (absolute outflow grew)
    # -523 -> -75: outflow narrowed (absolute outflow shrank)
    OUTFLOW_INCREASED = "OUTFLOW_INCREASED"
    OUTFLOW_NARROWED = "OUTFLOW_NARROWED"
    AMBIGUOUS = "AMBIGUOUS"


class DirectionalClaimIssue(ValidationIssue):
    """Structured validation issue capturing exact directional contradiction details."""

    slide_id: str = ""
    metric_name: str = ""
    semantic_family: str = ""  # MetricSemanticFamily string
    balance_sheet_subtype: str = ""  # BalanceSheetSubtype string
    start_value: float = 0.0
    end_value: float = 0.0
    expected_direction: str = ""  # TrendState string
    offending_direction: str = ""  # Contradictory word/phrase in text
    target_component: str = ""  # "title", "message", "bullet"
    bullet_index: int | None = None
    start_period: str = ""
    end_period: str = ""
    period_basis: str = ""
    is_mixed_period_repair: bool = False
    supported_period_text: str = ""
    has_rebound: bool = False
    has_intermediate_decline: bool = False
    claim_start: int | None = None
    claim_end: int | None = None
    span_required: bool = False
    # A contradiction can be certain while a shared token has no safe rewrite.
    repair_blocked_reason: str = ""


def observation_series_partition_key(obs: Observation) -> tuple:
    """Generate partition key for grouping compatible metric observations using canonical definition."""
    return canonical_series_partition_key(obs)


def partition_compatible_series(
    obs_list: list[Observation],
    metric_name: str,
) -> list[dict[str, Any]]:
    """Partition observations for a metric into compatible period series.
    
    Ensures first and last are strictly computed within each compatible series
    and never across incompatible period bases (e.g. FY vs 6M).
    """
    partition_groups: dict[tuple, list[Observation]] = defaultdict(list)
    for obs in obs_list:
        if obs.value is None or not obs.period:
            continue
        key = observation_series_partition_key(obs)
        partition_groups[key].append(obs)

    series_list: list[dict[str, Any]] = []
    for key, items in partition_groups.items():
        by_period: dict[str, list[Observation]] = defaultdict(list)
        for o in items:
            by_period[o.period or ""].append(o)
        deduped = [max(g, key=lambda it: (it.confidence, len(it.evidence))) for g in by_period.values()]
        sorted_obs = sorted(deduped, key=lambda o: period_sort_key(o.period))
        if len(sorted_obs) < 2:
            continue
        first = sorted_obs[0]
        last = sorted_obs[-1]
        val_start = float(first.value)
        val_end = float(last.value)
        is_comp, comp_reason = are_observations_compatible(first, last)
        family = classify_metric_semantic_family(metric_name, canonical_name=first.metric_canonical)
        bs_subtype = (
            classify_balance_sheet_subtype(metric_name, canonical_name=first.metric_canonical)
            if family == MetricSemanticFamily.BALANCE_SHEET
            else BalanceSheetSubtype.STANDARD
        )
        trend_state = determine_trend_state(
            metric_name,
            val_start,
            val_end,
            canonical_name=first.metric_canonical,
        ) if is_comp else None
        p_basis = extract_period_basis(first.period)

        series_list.append({
            "first": first,
            "last": last,
            "sorted_obs": sorted_obs,
            "val_start": val_start,
            "val_end": val_end,
            "is_comp": is_comp,
            "comp_reason": comp_reason,
            "family": family,
            "bs_subtype": bs_subtype,
            "trend_state": trend_state,
            "period_basis": p_basis,
            "start_period": str(first.period),
            "end_period": str(last.period),
            "non_monotonic": detect_non_monotonic_transitions(sorted_obs),
        })

    # If no partition has >= 2 observations, but overall obs_list has >= 2:
    if not series_list and len(obs_list) >= 2:
        sorted_obs = sorted(obs_list, key=lambda o: period_sort_key(o.period))
        first = sorted_obs[0]
        last = sorted_obs[-1]
        val_start = float(first.value or 0.0)
        val_end = float(last.value or 0.0)
        is_comp, comp_reason = are_observations_compatible(first, last)
        family = classify_metric_semantic_family(metric_name, canonical_name=first.metric_canonical)
        bs_subtype = (
            classify_balance_sheet_subtype(metric_name, canonical_name=first.metric_canonical)
            if family == MetricSemanticFamily.BALANCE_SHEET
            else BalanceSheetSubtype.STANDARD
        )
        series_list.append({
            "first": first,
            "last": last,
            "sorted_obs": sorted_obs,
            "val_start": val_start,
            "val_end": val_end,
            "is_comp": is_comp,
            "comp_reason": comp_reason,
            "family": family,
            "bs_subtype": bs_subtype,
            "trend_state": None,
            "period_basis": extract_period_basis(first.period),
            "start_period": str(first.period),
            "end_period": str(last.period),
            "non_monotonic": {},
        })

    return series_list


def are_observations_compatible(obs1: Observation, obs2: Observation, *, varying_dimension: str | None = None,
                                allow_sample_dimensions: bool = False) -> tuple[bool, str]:
    """Verify that two observations can be safely compared for directional changes."""
    from adaptive_document_agent.document_model.series import source_context_key
    if source_context_key(obs1) != source_context_key(obs2):
        return False, "Source context mismatch; same labels do not establish the same measure"
    metadata = {"table_context", "section", "period_basis", "column_role", "reporting_basis", "basis", "restatement", "restated", "ifrs_status"}
    if varying_dimension:
        metadata.add(varying_dimension)
    dims1 = {k: v for k, v in {**obs1.dimensions, **obs1.category_dimensions}.items() if k not in metadata}
    dims2 = {k: v for k, v in {**obs2.dimensions, **obs2.category_dimensions}.items() if k not in metadata}
    if dims1 != dims2 and not allow_sample_dimensions:
        return False, "Category dimensions mismatch"
    # 1. Canonical metric
    m1 = (obs1.metric_canonical or obs1.metric_original).strip().casefold()
    m2 = (obs2.metric_canonical or obs2.metric_original).strip().casefold()
    if obs1.metric_canonical and obs2.metric_canonical:
        if obs1.metric_canonical.strip().casefold() != obs2.metric_canonical.strip().casefold():
            return False, f"Canonical metric mismatch: '{obs1.metric_canonical}' vs '{obs2.metric_canonical}'"
    elif m1 != m2:
        return False, f"Metric name mismatch: '{m1}' vs '{m2}'"

    # 2. Units & Unit family
    u1_fam = (obs1.unit_family or "").strip().casefold()
    u2_fam = (obs2.unit_family or "").strip().casefold()
    if u1_fam and u2_fam and u1_fam != "generic" and u2_fam != "generic" and u1_fam != u2_fam:
        return False, f"Incompatible unit families: '{u1_fam}' vs '{u2_fam}'"

    unit1 = (obs1.unit or obs1.raw_unit or "").strip().casefold()
    unit2 = (obs2.unit or obs2.raw_unit or "").strip().casefold()
    is_pct1 = "%" in unit1 or u1_fam == "percentage"
    is_pct2 = "%" in unit2 or u2_fam == "percentage"
    if is_pct1 != is_pct2:
        return False, f"Incompatible unit types: '{unit1}' vs '{unit2}' (percentage vs non-percentage)"

    # 3. Currency
    curr1 = (obs1.currency or "").strip().upper()
    curr2 = (obs2.currency or "").strip().upper()
    if curr1 and curr2 and curr1 != curr2:
        return False, f"Currency mismatch: '{curr1}' vs '{curr2}'"
    if (curr1 and not curr2 and u2_fam == "currency") or (curr2 and not curr1 and u1_fam == "currency"):
        return False, f"Currency specification mismatch: '{curr1 or 'unspecified'}' vs '{curr2 or 'unspecified'}'"

    # 4. Period types & basis compatibility
    p1 = (obs1.period_type or "generic").strip().casefold()
    p2 = (obs2.period_type or "generic").strip().casefold()
    if p1 != "generic" and p2 != "generic":
        if (p1 == "balance_sheet_date" and p2 in ("fiscal_year", "interim_flow")) or (
            p2 == "balance_sheet_date" and p1 in ("fiscal_year", "interim_flow")
        ):
            return False, f"Incompatible period types: balance sheet point-in-time '{p1}' vs flow period '{p2}'"
        if (p1 == "fiscal_year" and p2 == "interim_flow") or (p2 == "fiscal_year" and p1 == "interim_flow"):
            return False, f"Incompatible period types: full fiscal year '{p1}' vs interim flow '{p2}'"

    is_comp, reason = are_periods_comparable(obs1.period, obs2.period)
    if not is_comp:
        return False, f"Incompatible period basis: {reason}"

    # 5. Reporting basis
    b1 = (obs1.dimensions.get("reporting_basis") or obs1.dimensions.get("basis") or "").strip().casefold()
    b2 = (obs2.dimensions.get("reporting_basis") or obs2.dimensions.get("basis") or "").strip().casefold()
    if b1 and b2 and b1 != b2:
        return False, f"Incompatible reporting basis: '{b1}' vs '{b2}'"

    r1 = (obs1.dimensions.get("restatement") or obs1.dimensions.get("restated") or "").strip().casefold()
    r2 = (obs2.dimensions.get("restatement") or obs2.dimensions.get("restated") or "").strip().casefold()
    if r1 and r2 and r1 != r2:
        return False, f"Incompatible restatement basis: '{r1}' vs '{r2}'"

    return True, ""


def classify_metric_semantic_family(
    metric_name: str,
    canonical_name: str | None = None,
) -> MetricSemanticFamily:
    """Classify the semantic family of a financial metric.

    Families:
    - CASH_FLOW: cash flows, operating/investing/financing cash, cash generated
    - EXPENSE: costs, expenses, R&D, SG&A, depreciation, employee benefits
    - RATIO: margins, ratios, percentages, growth rates
    - PROFIT_LOSS: net profit, operating profit, net income, ebit, losses
    - BALANCE_SHEET: assets, liabilities, equity, receivables, payables, borrowings
    - GENERIC: revenue, volume, headcount, etc.
    """
    name_str = f"{canonical_name or ''} {metric_name}".strip().casefold()
    name_normalized = re.sub(r"[_\-]+", " ", name_str)

    # 1. CASH_FLOW (must precede PROFIT_LOSS so 'operating cash flow' != 'operating profit')
    cash_flow_indicators = (
        "cash flow",
        "operating cash",
        "investing cash",
        "financing cash",
        "free cash flow",
        "cash generated",
        "cash from operations",
        "cash used",
        "cash outflow",
        "cash inflow",
        "现金流",
        "经营活动现金",
        "经营现金",
        "投资活动现金",
        "筹资活动现金",
    )
    # A signed source row can spell out both cash directions in its label.
    # Retain cash-flow semantics for “cash from/(used in)” and its reverse.
    signed_cash_label = re.search(
        r"\bcash\s+(?:from\s*/\s*\(\s*used\s+in\s*\)|\(\s*used\s+in\s*\)\s*/\s*from)",
        name_normalized,
    )
    if signed_cash_label or any(p in name_normalized for p in cash_flow_indicators):
        return MetricSemanticFamily.CASH_FLOW

    # 1b. EXPENSE_RATIO: cost / expense ratios expressed as "X as % of revenue" or "X / revenue"
    # Must precede generic RATIO so these get EXPENSE semantics (declining ratio = DECREASED not INCREASED)
    expense_ratio_indicators = (
        "cost of sales",
        "cost of revenue",
        "cost of goods",
        "cost of service",
        "selling expenses",
        "administrative expenses",
        "operating expenses",
        "r&d expenses",
        "research and development expenses",
        "staff costs",
        "employee benefit expenses",
    )
    has_expense_ratio_head = any(p in name_normalized for p in expense_ratio_indicators)
    has_ratio_qualifier = any(p in name_normalized for p in ("% of", "/ revenue", "as a percentage", "as percentage", "share of revenue", "ratio"))
    if has_expense_ratio_head and has_ratio_qualifier:
        return MetricSemanticFamily.EXPENSE

    # 1c. DAYS (Turnover days, DSO, DIO, DPO)
    days_indicators = (
        "turnover days",
        "days sales outstanding",
        "dso",
        "days inventory outstanding",
        "dio",
        "days payable outstanding",
        "dpo",
        "周转天数",
        "应收账款周转天数",
        "存货周转天数",
        "应付账款周转天数",
    )
    if any(p in name_normalized for p in days_indicators) or re.search(r"\b(?:turnover\s+)?days\b", name_normalized):
        return MetricSemanticFamily.DAYS

    # 1d. MULTIPLE (Current ratio, Quick ratio, multiples)
    multiple_indicators = (
        "current ratio",
        "quick ratio",
        "cash ratio",
        "gearing ratio (multiple)",
        "net debt to ebitda",
        "debt to equity ratio (multiple)",
        "asset turnover",
        "inventory turnover ratio",
        "receivables turnover ratio",
        "multiple",
        "times",
        "流动比率",
        "速动比率",
        "现金比率",
    )
    if any(p in name_normalized for p in multiple_indicators) and not any(k in name_normalized for k in ("%", "share", "margin", "cost of")):
        return MetricSemanticFamily.MULTIPLE

    # 2. RATIO (margins, percentages)
    ratio_indicators = (
        "margin",
        "% of",
        "percentage",
        "cagr",
        "bps",
        "毛利率",
        "净利率",
        "营业利润率",
        "负债率",
    )
    if any(p in name_normalized for p in ratio_indicators) or re.search(r"\bratios?\b", name_normalized):
        return MetricSemanticFamily.RATIO

    # 3. EXPENSE (costs, expenses, R&D, D&A, finance costs)
    expense_indicators = (
        "expense",
        "expenses",
        "cost of sales",
        "cost of revenue",
        "cost of goods",
        "cost of service",
        "cost of",
        "operating cost",
        "operating expense",
        "operating expenses",
        "r&d",
        "research and development",
        "selling and marketing",
        "selling & marketing",
        "selling",
        "marketing",
        "distribution",
        "administrative",
        "general and administrative",
        "g&a",
        "sg&a",
        "depreciation",
        "amortization",
        "impairment",
        "credit loss",
        "staff cost",
        "staff costs",
        "employee benefit",
        "finance cost",
        "finance costs",
        "finance expense",
        "finance expenses",
        "tax expense",
        "taxation",
        "费用",
        "营业成本",
        "销售成本",
        "研发费用",
        "管理费用",
        "销售费用",
        "销售及营销费用",
        "销售及分销费用",
        "财务费用",
    )
    if any(p in name_normalized for p in expense_indicators) or re.search(r"\bcosts?\b", name_normalized) or re.search(r"\bexpenses?\b", name_normalized):
        return MetricSemanticFamily.EXPENSE

    # 4. PROFIT_LOSS (net profit, loss, ebit, ebitda, net income)
    pl_indicators = (
        "profit",
        "net income",
        "operating income",
        "ebit",
        "ebitda",
        "net result",
        "净利润",
        "净亏损",
        "营业利润",
        "营业亏损",
        "利润总额",
        "亏损",
    )
    if any(p in name_normalized for p in pl_indicators) or re.search(r"\bloss(?:es)?\b", name_normalized):
        if "impairment" in name_normalized or "credit loss" in name_normalized:
            return MetricSemanticFamily.EXPENSE
        return MetricSemanticFamily.PROFIT_LOSS

    # 5. BALANCE_SHEET (assets, liabilities, equity, cash balance)
    bs_indicators = (
        "assets",
        "asset",
        "liabilities",
        "liability",
        "equity",
        "receivable",
        "receivables",
        "payable",
        "payables",
        "inventory",
        "inventories",
        "borrowing",
        "borrowings",
        "debt",
        "cash and cash equivalents",
        "deficit",
        "working capital",
        "资产",
        "负债",
        "所有者权益",
        "股东权益",
        "应收",
        "应付",
        "存货",
        "借款",
    )
    if any(p in name_normalized for p in bs_indicators):
        return MetricSemanticFamily.BALANCE_SHEET

    return MetricSemanticFamily.GENERIC


def is_expense_metric(
    metric_name: str,
    canonical_name: str | None = None,
) -> bool:
    """Classify whether a metric belongs to the EXPENSE semantic family."""
    return classify_metric_semantic_family(metric_name, canonical_name=canonical_name) == MetricSemanticFamily.EXPENSE


def is_deficit_or_net_liability_metric(
    metric_name: str,
    canonical_name: str | None = None,
) -> bool:
    """Determine if a balance sheet metric represents a deficit or net liability position."""
    name_str = f"{canonical_name or ''} {metric_name}".strip().casefold()
    name_norm = re.sub(r"[_\-]+", " ", name_str)

    deficit_indicators = (
        "net current liabilities",
        "net current liability",
        "net liabilities",
        "net liability",
        "shareholders deficit",
        "shareholder deficit",
        "shareholders' deficit",
        "total deficit",
        "negative working capital",
        "working capital deficit",
        "net asset deficit",
        "net assets deficit",
    )
    if any(p in name_norm for p in deficit_indicators):
        return True
    if re.search(r"\bdeficits?\b", name_norm):
        return True
    return False


def classify_balance_sheet_subtype(
    metric_name: str,
    canonical_name: str | None = None,
) -> BalanceSheetSubtype:
    """Classify the balance-sheet sign semantic subtype."""
    if is_deficit_or_net_liability_metric(metric_name, canonical_name):
        return BalanceSheetSubtype.DEFICIT_OR_NET_LIABILITY
    return BalanceSheetSubtype.STANDARD


def is_signed_gain_loss_metric(
    metric_name: str,
    canonical_name: str | None = None,
) -> bool:
    """Determine if a metric represents a signed gain/(loss) accounting line item.

    Examples:
    - Net foreign exchange gain/(loss)
    - fair-value gain/(loss)
    - FX gain/(loss)
    """
    cn = canonical_name or ""
    canonical_norm = re.sub(r"[^a-z0-9]+", "_", cn.casefold()).strip("_")
    if re.search(r"(?:^|_)(?:gain_(?:or_)?loss|loss_(?:or_)?gain)(?:_|$)", canonical_norm):
        return True
    name_str = f"{cn} {metric_name}".strip().casefold()
    name_norm = re.sub(r"[_\-]+", " ", name_str)
    # Parentheses express the alternate sign label, not grouping that changes
    # meaning.  Removing them first handles all common statement variants:
    # gain/(loss), (gain)/loss, loss/(gain), and (loss)/gain.
    name_norm = name_norm.translate(str.maketrans({"（": "", "）": "", "／": "/", "⁄": "/"}))
    name_norm = re.sub(r"[()]", "", name_norm)
    signed_pair = r"(?:gains?\s*(?:/|\\|\bor\b)\s*loss(?:es)?|loss(?:es)?\s*(?:/|\\|\bor\b)\s*gains?)"
    if re.search(rf"\b{signed_pair}\b", name_norm):
        return True
    if any(
        p in name_norm
        for p in (
            "gain or loss",
            "loss or gain",
            "fx gain",
            "fx loss",
            "foreign exchange gain",
            "foreign exchange loss",
            "fair value gain",
            "fair value loss",
            "exchange gain",
            "exchange loss",
        )
    ):
        return True
    return False


# Patterns that indicate an intermediate reversal is being described in text
_NON_MONOTONIC_BEFORE_PATTERN = re.compile(
    r"(?i)\b(declined?|decreas(?:ed|ing)|fell|drop(?:ped)?|contract(?:ed)?|narrowed?)\b"
    r".{0,60}"
    r"\b(before|prior\s+to)\s+"
    r"\b(rebounding?|recovering?|ris(?:ing|e|es)|increas(?:ing|ed)|expand(?:ing|ed)|improv(?:ing|ed)|bouncing?\s+back)\b"
)
_NON_MONOTONIC_REBOUND_PATTERN = re.compile(
    r"(?i)\b(rebounding?|recovering?|bouncing?\s+back)\b"
)
_NON_MONOTONIC_DECLINE_THEN_RECOVER = re.compile(
    r"(?i)\b(fell|drop(?:ped)?|declined?|decreas(?:ed)?|contract(?:ed)?|slump(?:ed)?)\b"
    r".{0,80}"
    r"\b(rebounded?|recovered?|rose|surged?|bounced?\s+back|picked?\s+up)\b"
)


def detect_non_monotonic_transitions(
    sorted_obs: list[object],
) -> dict[str, bool]:
    """Detect whether a sorted observation series has intermediate reversals.

    Returns a dict with keys:
    - 'had_intermediate_decline': True if any adjacent step went down after a prior up-step
    - 'had_rebound': True if any adjacent step went up after a prior down-step
    - 'is_non_monotonic': True if the series changed direction at least once
    """
    if len(sorted_obs) < 3:
        return {"had_intermediate_decline": False, "had_rebound": False, "is_non_monotonic": False}

    values: list[float] = [float(getattr(o, "value", 0) or 0) for o in sorted_obs]
    steps = [values[i + 1] - values[i] for i in range(len(values) - 1)]
    up_steps = [s > 0 for s in steps]
    down_steps = [s < 0 for s in steps]

    had_intermediate_decline = any(down_steps[1:]) and any(up_steps[:len(up_steps) - 1])
    had_rebound = any(up_steps[1:]) and any(down_steps[:len(down_steps) - 1])
    is_non_monotonic = (any(up_steps) and any(down_steps))

    return {
        "had_intermediate_decline": had_intermediate_decline,
        "had_rebound": had_rebound,
        "is_non_monotonic": is_non_monotonic,
    }


def determine_trend_state(
    metric_name: str,
    val_start: float,
    val_end: float,
    canonical_name: str | None = None,
) -> TrendState:
    """Deterministically determine the trend state by classifying semantic family first."""
    family = classify_metric_semantic_family(metric_name, canonical_name)
    metric_normalized = re.sub(r"[_\-]+", " ", f"{canonical_name or ''} {metric_name}".strip().casefold())

    if val_start == val_end:
        return TrendState.FLAT

    # 0. Signed gain/(loss) accounting line items (never ambiguous on zero-crossing)
    if is_signed_gain_loss_metric(metric_name, canonical_name):
        if val_start > 0 and val_end < 0:
            return TrendState.GAIN_TO_LOSS
        if val_start < 0 and val_end > 0:
            return TrendState.LOSS_TO_GAIN
        if val_start < 0 and val_end < 0:
            abs_start = abs(val_start)
            abs_end = abs(val_end)
            if abs_end < abs_start:
                return TrendState.LOSS_NARROWED
            elif abs_end > abs_start:
                return TrendState.LOSS_WIDENED
            else:
                return TrendState.FLAT
        if val_start >= 0 and val_end >= 0:
            diff = val_end - val_start
            if diff > 0:
                return TrendState.INCREASED
            elif diff < 0:
                return TrendState.DECREASED
            else:
                return TrendState.FLAT

    # 1. EXPENSE Family
    if family == MetricSemanticFamily.EXPENSE:
        # Expenses: increased expense means magnitude grew; decreased means magnitude shrank
        if val_start <= 0 and val_end <= 0:
            abs_start = abs(val_start)
            abs_end = abs(val_end)
            if abs_end > abs_start:
                return TrendState.INCREASED
            elif abs_end < abs_start:
                return TrendState.DECREASED
            else:
                return TrendState.FLAT
        elif val_start >= 0 and val_end >= 0:
            if val_end > val_start:
                return TrendState.INCREASED
            elif val_end < val_start:
                return TrendState.DECREASED
            else:
                return TrendState.FLAT
        else:
            return TrendState.TURNED_POSITIVE if val_end > 0 else TrendState.TURNED_NEGATIVE

    # 2. CASH_FLOW Family
    if family == MetricSemanticFamily.CASH_FLOW:
        # Transition across zero
        if val_start < 0 and val_end > 0:
            return TrendState.TURNED_POSITIVE
        if val_start > 0 and val_end < 0:
            return TrendState.TURNED_NEGATIVE
        # Both negative: cash outflow – use semantic OUTFLOW states, not generic INCREASED/DECREASED
        # -75 -> -523: absolute outflow grew  = OUTFLOW_INCREASED
        # -523 -> -75: absolute outflow shrank = OUTFLOW_NARROWED
        if val_start < 0 and val_end < 0:
            abs_start = abs(val_start)
            abs_end = abs(val_end)
            if abs_end > abs_start:
                return TrendState.OUTFLOW_INCREASED
            elif abs_end < abs_start:
                return TrendState.OUTFLOW_NARROWED
            else:
                return TrendState.FLAT
        # Both positive: normal INCREASED/DECREASED
        diff = val_end - val_start
        if diff > 0:
            return TrendState.INCREASED
        elif diff < 0:
            return TrendState.DECREASED
        else:
            return TrendState.FLAT

    # 3. PROFIT_LOSS Family
    if family == MetricSemanticFamily.PROFIT_LOSS:
        is_profit_confirmed = (
            canonical_name in (
                "net_income", "operating_profit", "gross_profit", "profit_for_the_year",
                "profit_before_tax", "ebitda", "operating_income", "net_profit"
            )
            or any(p in metric_normalized for p in ("profit", "income", "earnings", "ebit", "result"))
        )

        is_named_loss_only = (
            "loss" in metric_normalized
            and not any(p in metric_normalized for p in ("profit", "income", "earnings", "ebit", "result"))
        )

        # Transition from negative to positive
        if val_start < 0 and val_end > 0:
            if is_profit_confirmed:
                return TrendState.LOSS_TO_PROFIT
            elif is_named_loss_only:
                # Metric itself is "loss" and sign semantics are ambiguous: block export instead of guessing
                return TrendState.AMBIGUOUS
            else:
                return TrendState.LOSS_TO_PROFIT

        # Transition from positive to negative
        if val_start > 0 and val_end < 0:
            if is_profit_confirmed:
                return TrendState.PROFIT_TO_LOSS
            elif is_named_loss_only:
                return TrendState.AMBIGUOUS
            else:
                return TrendState.PROFIT_TO_LOSS

        # Both values negative
        if val_start < 0 and val_end < 0:
            abs_start = abs(val_start)
            abs_end = abs(val_end)
            if abs_end < abs_start:
                return TrendState.LOSS_NARROWED
            elif abs_end > abs_start:
                return TrendState.LOSS_WIDENED
            else:
                return TrendState.FLAT

        # Both values positive under a metric explicitly named "loss"
        if is_named_loss_only and val_start > 0 and val_end > 0:
            if val_end < val_start:
                return TrendState.LOSS_NARROWED
            elif val_end > val_start:
                return TrendState.LOSS_WIDENED
            else:
                return TrendState.FLAT

        # Standard profit metrics (e.g. 100 -> 150)
        diff = val_end - val_start
        if diff > 0:
            return TrendState.INCREASED
        elif diff < 0:
            return TrendState.DECREASED
        else:
            return TrendState.FLAT

    # 4. BALANCE_SHEET Family
    if family == MetricSemanticFamily.BALANCE_SHEET:
        if is_deficit_or_net_liability_metric(metric_name, canonical_name):
            # Magnitude semantics for deficit / net liability position metrics:
            # - more negative = widened / deteriorated (e.g. -4.47bn -> -6.62bn)
            # - closer to zero = narrowed / improved (e.g. -6.62bn -> -4.47bn)
            if val_start <= 0 and val_end <= 0:
                abs_start = abs(val_start)
                abs_end = abs(val_end)
                if abs_end > abs_start:
                    return TrendState.DEFICIT_WIDENED
                elif abs_end < abs_start:
                    return TrendState.DEFICIT_NARROWED
                else:
                    return TrendState.FLAT
            elif val_start >= 0 and val_end >= 0:
                if val_end > val_start:
                    return TrendState.DEFICIT_WIDENED
                elif val_end < val_start:
                    return TrendState.DEFICIT_NARROWED
                else:
                    return TrendState.FLAT
            else:
                return TrendState.TURNED_POSITIVE if val_end > 0 else TrendState.TURNED_NEGATIVE
        else:
            # Standard balance sheet metrics (assets, cash, normal liabilities, equity)
            if val_start < 0 and val_end > 0:
                return TrendState.TURNED_POSITIVE
            if val_start > 0 and val_end < 0:
                return TrendState.TURNED_NEGATIVE
            diff = val_end - val_start
            if diff > 0:
                return TrendState.INCREASED
            elif diff < 0:
                return TrendState.DECREASED
            else:
                return TrendState.FLAT

    # 5. RATIO, GENERIC Families
    if val_start < 0 and val_end > 0:
        return TrendState.TURNED_POSITIVE
    if val_start > 0 and val_end < 0:
        return TrendState.TURNED_NEGATIVE

    diff = val_end - val_start
    if diff > 0:
        return TrendState.INCREASED
    elif diff < 0:
        return TrendState.DECREASED
    else:
        return TrendState.FLAT


def replace_word_preserving_case(text: str, target: str, replacement: str) -> tuple[str, bool]:
    """Replace a word or phrase preserving uppercase or capitalized casing."""
    pattern = re.compile(r"\b" + re.escape(target) + r"\b", re.IGNORECASE)
    replaced = False

    def _repl(match: re.Match) -> str:
        nonlocal replaced
        replaced = True
        matched = match.group(0)
        if matched.isupper() and len(replacement.split()) == 1:
            return replacement.upper()
        matched_words = [w for w in matched.split() if w]
        if len(matched_words) >= 2 and all(w[0].isupper() for w in matched_words):
            repl_words = replacement.split(" ")
            for i in range(min(len(matched_words), len(repl_words))):
                if repl_words[i]:
                    repl_words[i] = repl_words[i][0].upper() + repl_words[i][1:]
            return " ".join(repl_words)
        if matched[0].isupper():
            return replacement[0].upper() + replacement[1:]
        return replacement[0].lower() + replacement[1:]

    new_text = pattern.sub(_repl, text)
    return new_text, replaced


# Mappings for standard metrics (non-loss)
# Forbidden loss words/phrases for non-profit/loss metrics
_FORBIDDEN_NON_PROFIT_LOSS_PHRASES: list[str] = [
    "turned profitable",
    "reversed from loss to profit",
    "swung into loss",
    "reversed from profit to loss",
    "reversal to loss",
    "loss narrowed",
    "loss narrowing",
    "loss widened",
    "loss widening",
]

# Mappings for standard metrics (non-loss)
_STANDARD_INCREASE_REPLACEMENTS: dict[str, str] = {
    "declined": "increased",
    "declining": "increasing",
    "declines": "increases",
    "decline": "increase",
    "decreased": "increased",
    "decreasing": "increasing",
    "decreases": "increases",
    "decrease": "increase",
    "fell": "rose",
    "falling": "rising",
    "falls": "rises",
    "fall": "rise",
    "dropped": "rose",
    "dropping": "rising",
    "drops": "rises",
    "drop": "rise",
    "contracted": "expanded",
    "contracting": "expanding",
    "contraction": "expansion",
    "slumped": "surged",
    "narrowed": "expanded",
    "eased": "rose",
    "easing": "rising",
}

_STANDARD_DECREASE_REPLACEMENTS: dict[str, str] = {
    "increased": "decreased",
    "increasing": "decreasing",
    "increases": "decreases",
    "increase": "decrease",
    "grew": "declined",
    "growth": "decline",
    "growing": "declining",
    "grow": "decline",
    "rose": "fell",
    "rising": "falling",
    "rises": "falls",
    "rise": "fall",
    "expanded": "contracted",
    "expanding": "contracting",
    "expansion": "contraction",
    "surged": "slumped",
    "widened": "contracted",
}

_CASH_FLOW_INCREASE_REPLACEMENTS: dict[str, str] = {
    k: v for k, v in _STANDARD_INCREASE_REPLACEMENTS.items() if k != "narrowed"
}
_CASH_FLOW_INCREASE_REPLACEMENTS.update({
    "cash outflow widened": "cash outflow narrowed",
    "outflow widened": "cash outflow narrowed",
    "loss narrowed": "cash outflow narrowed",
    "loss widened": "cash outflow narrowed",
    "widened": "cash outflow narrowed",
})

_EXPENSE_INCREASE_REPLACEMENTS: dict[str, str] = {
    **_STANDARD_INCREASE_REPLACEMENTS,
    "loss widened": "increased",
    "loss narrowed": "increased",
    "widened": "increased",
    "narrowed": "increased",
}

_EXPENSE_DECREASE_REPLACEMENTS: dict[str, str] = {
    **_STANDARD_DECREASE_REPLACEMENTS,
    "loss narrowed": "decreased",
    "loss widened": "decreased",
    "widened": "decreased",
    "narrowed": "decreased",
}

_TURNED_POSITIVE_REPLACEMENTS: dict[str, str] = {
    "turned profitable": "turned positive",
    "reversed from loss to profit": "turned positive",
    "swung into loss": "turned positive",
    "loss narrowed": "turned positive",
    "loss widened": "turned positive",
    "declined": "turned positive",
    "decreased": "turned positive",
    "fell": "turned positive",
    "dropped": "turned positive",
    "deteriorated": "turned positive",
    "widened": "turned positive",
    "narrowed": "turned positive",
}

_TURNED_NEGATIVE_REPLACEMENTS: dict[str, str] = {
    "swung into loss": "turned negative",
    "reversed from profit to loss": "turned negative",
    "reversal to loss": "turned negative",
    "turned profitable": "turned negative",
    "improved": "turned negative",
    "increased": "turned negative",
    "grew": "turned negative",
    "rose": "turned negative",
    "expanded": "turned negative",
    "expansion": "contraction",
    "growth": "decline",
}

# Mappings for loss metrics
_LOSS_NARROWED_REPLACEMENTS: dict[str, str] = {
    "widened": "narrowed",
    "widening": "narrowing",
    "widens": "narrows",
    "widen": "narrow",
    "loss widened": "loss narrowed",
    "loss widening": "loss narrowing",
    "losses widened": "losses narrowed",
    "net loss widened": "net loss narrowed",
    "net loss widening": "net loss narrowing",
    "deteriorated": "improved",
    "deteriorating": "improving",
    "deteriorates": "improves",
    "deterioration": "improvement",
    "increased": "narrowed",
    "increasing": "narrowing",
    "increases": "narrows",
    "grew": "narrowed",
    "expanded": "narrowed",
}

_LOSS_WIDENED_REPLACEMENTS: dict[str, str] = {
    "narrowed": "widened",
    "narrowing": "widening",
    "narrows": "widens",
    "narrow": "widen",
    "loss narrowed": "loss widened",
    "loss narrowing": "loss widening",
    "losses narrowed": "losses widened",
    "net loss narrowed": "net loss widened",
    "net loss narrowing": "net loss widening",
    "deteriorated": "improved",
    "deteriorating": "improving",
    "deteriorates": "improves",
    "deterioration": "improvement",
    "decreased": "widened",
    "decreasing": "widening",
    "decreases": "widens",
    "declined": "widened",
    "declining": "widening",
    "declines": "widens",
    "contracted": "widened",
    "fell": "widened",
    "dropped": "widened",
}

# Mappings for loss to profit
_LOSS_TO_PROFIT_REPLACEMENTS: dict[str, str] = {
    "loss widened": "turned profitable",
    "loss narrowed": "turned profitable",
    "widened": "turned profitable",
    "narrowed": "turned profitable",
    "deteriorated": "turned profitable",
    "declined": "turned profitable",
    "decreased": "reversed from loss to profit",
}

# Mappings for profit to loss
_PROFIT_TO_LOSS_REPLACEMENTS: dict[str, str] = {
    "improved": "swung into loss",
    "increased": "reversed from profit to loss",
    "grew": "swung into loss",
    "growth": "reversal to loss",
}

# Mappings for balance sheet deficit / net liability position metrics
_DEFICIT_WIDENED_REPLACEMENTS: dict[str, str] = {
    "decreased": "widened",
    "decreasing": "widening",
    "decreases": "widens",
    "decrease": "widen",
    "contracted": "widened",
    "contracting": "widening",
    "contraction": "widening",
    "narrowed": "widened",
    "narrowing": "widening",
    "narrows": "widens",
    "narrow": "widen",
    "fell": "widened",
    "dropped": "widened",
    "improved": "deteriorated",
    "improving": "deteriorating",
    "improves": "deteriorates",
    "improvement": "deterioration",
}

_DEFICIT_NARROWED_REPLACEMENTS: dict[str, str] = {
    "increased": "narrowed",
    "increasing": "narrowing",
    "increases": "narrows",
    "increase": "narrow",
    "expanded": "narrowed",
    "expanding": "narrowing",
    "expansion": "narrowing",
    "widened": "narrowed",
    "widening": "narrowing",
    "widens": "narrows",
    "widen": "narrow",
    "rose": "narrowed",
    "grew": "narrowed",
    "deteriorated": "improved",
    "deteriorating": "improving",
    "deteriorates": "improves",
    "deterioration": "improvement",
}

_GAIN_TO_LOSS_REPLACEMENTS: dict[str, str] = {
    "improved": "swung from gain to loss",
    "improving": "swinging from gain to loss",
    "increased": "swung from gain to loss",
    "increasing": "swinging from gain to loss",
    "increases": "swings from gain to loss",
    "increase": "swing from gain to loss",
    "grew": "swung from gain to loss",
    "growing": "swinging from gain to loss",
    "growth": "reversal to loss",
    "rose": "swung from gain to loss",
    "rising": "swinging from gain to loss",
    "turned profitable": "swung from gain to loss",
    "turned positive": "swung from gain to loss",
    "narrowed": "swung from gain to loss",
    "expanded": "swung from gain to loss",
    "expansion": "reversal to loss",
}

_LOSS_TO_GAIN_REPLACEMENTS: dict[str, str] = {
    "deteriorated": "swung from loss to gain",
    "deteriorating": "swinging from loss to gain",
    "decreased": "swung from loss to gain",
    "decreasing": "swinging from loss to gain",
    "decreases": "swings from loss to gain",
    "decrease": "swing from loss to gain",
    "declined": "swung from loss to gain",
    "declining": "swinging from loss to gain",
    "declines": "swings from loss to gain",
    "decline": "swing from loss to gain",
    "fell": "swung from loss to gain",
    "falling": "swinging from loss to gain",
    "dropped": "swung from loss to gain",
    "dropping": "swinging from loss to gain",
    "swung into loss": "swung from loss to gain",
    "turned negative": "swung from loss to gain",
    "widened": "swung from loss to gain",
    "widening": "swinging from loss to gain",
}

# Cash-flow outflow replacement maps (used when both start and end are negative)
# OUTFLOW_INCREASED: absolute outflow grew  (-75 -> -523)
_OUTFLOW_INCREASED_REPLACEMENTS: dict[str, str] = {
    "narrowed": "increased",
    "narrowing": "increasing",
    "narrows": "increases",
    "narrow": "increase",
    "outflow narrowed": "outflow increased",
    "cash outflow narrowed": "cash outflow increased",
    "decreased": "increased",
    "decreasing": "increasing",
    "declined": "increased",
    "declining": "increasing",
    "fell": "increased",
    "dropped": "increased",
    "improved": "increased",
}

# OUTFLOW_NARROWED: absolute outflow shrank  (-523 -> -75)
_OUTFLOW_NARROWED_REPLACEMENTS: dict[str, str] = {
    "increased": "narrowed",
    "increasing": "narrowing",
    "increases": "narrows",
    "increase": "narrow",
    "outflow increased": "outflow narrowed",
    "cash outflow increased": "cash outflow narrowed",
    "widened": "narrowed",
    "widening": "narrowing",
    "grew": "narrowed",
    "expanded": "narrowed",
    "deteriorated": "improved",
}


def _detect_offending_in_text(
    text: str,
    trend_state: TrendState,
    family: MetricSemanticFamily = MetricSemanticFamily.GENERIC,
) -> str | None:
    """Find any contradictory directional words or phrases in text based on trend state and family."""
    text_lower = text.casefold()

    # Rule: For non-profit/loss metrics, never generate or allow loss terminology
    if family != MetricSemanticFamily.PROFIT_LOSS:
        for bad_phrase in _FORBIDDEN_NON_PROFIT_LOSS_PHRASES:
            if re.search(r"\b" + re.escape(bad_phrase) + r"\b", text_lower):
                return bad_phrase

    if trend_state == TrendState.LOSS_NARROWED:
        for bad_word in _LOSS_NARROWED_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.LOSS_WIDENED:
        for bad_word in _LOSS_WIDENED_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.LOSS_TO_PROFIT:
        for bad_phrase in _LOSS_TO_PROFIT_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_phrase) + r"\b", text_lower):
                return bad_phrase
    elif trend_state == TrendState.PROFIT_TO_LOSS:
        for bad_phrase in _PROFIT_TO_LOSS_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_phrase) + r"\b", text_lower):
                return bad_phrase
    elif trend_state == TrendState.GAIN_TO_LOSS:
        for bad_word in _GAIN_TO_LOSS_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.LOSS_TO_GAIN:
        for bad_word in _LOSS_TO_GAIN_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.DEFICIT_WIDENED:
        for bad_word in _DEFICIT_WIDENED_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.DEFICIT_NARROWED:
        for bad_word in _DEFICIT_NARROWED_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.TURNED_POSITIVE:
        for bad_word in _TURNED_POSITIVE_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.TURNED_NEGATIVE:
        for bad_word in _TURNED_NEGATIVE_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.OUTFLOW_INCREASED:
        for bad_word in _OUTFLOW_INCREASED_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.OUTFLOW_NARROWED:
        for bad_word in _OUTFLOW_NARROWED_REPLACEMENTS:
            if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                return bad_word
    elif trend_state == TrendState.INCREASED:
        if family == MetricSemanticFamily.CASH_FLOW:
            for bad_word in _CASH_FLOW_INCREASE_REPLACEMENTS:
                if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                    return bad_word
        elif family == MetricSemanticFamily.EXPENSE:
            for bad_word in _EXPENSE_INCREASE_REPLACEMENTS:
                if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                    return bad_word
        else:
            for bad_word in _STANDARD_INCREASE_REPLACEMENTS:
                if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                    return bad_word
    elif trend_state == TrendState.DECREASED:
        if family == MetricSemanticFamily.EXPENSE:
            for bad_word in _EXPENSE_DECREASE_REPLACEMENTS:
                if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                    return bad_word
        else:
            for bad_word in _STANDARD_DECREASE_REPLACEMENTS:
                if re.search(r"\b" + re.escape(bad_word) + r"\b", text_lower):
                    return bad_word

    return None



def split_into_clauses(text: str) -> list[str]:
    r"""Split slide text into local clauses / claim spans.

    Splits on:
    - Newlines, semicolons, em/en dashes
    - Periods not within numbers ((?<!\d)\.(?!\d)\s+)
    - Contrastive / coordinating conjunctions (while, whilst, whereas, although, though, but, however, yet)
    - Comma followed by conjunction or word boundary (not within numbers like '1,121')
    """
    delims = [
        r"\r?\n+",
        r";\s*",
        r"\s+[—–]\s+",
        r"\.(?!\d)\s+",
        r",\s+(?:while|whilst|whereas|although|though|but|however|yet|and)\b",
        r"\b(?:while|whilst|whereas|although|though|but|however|yet)\b",
        r",\s+(?=[a-zA-Z])",
    ]
    pattern = "|".join(delims)
    raw_clauses = re.split(pattern, text, flags=re.IGNORECASE)
    return [c.strip() for c in raw_clauses if c and c.strip()]


def extract_metric_aliases(
    metric_name: str,
    canonical_name: str | None = None,
    pres_label: str | None = None,
) -> list[str]:
    """Extract canonical and presentation aliases for a metric, rejecting single generic tokens."""
    aliases: set[str] = set()

    clean_metric = metric_name.strip()
    if clean_metric:
        aliases.add(clean_metric)
        no_punct = re.sub(r"[_\-]+", " ", clean_metric).strip()
        if no_punct:
            aliases.add(no_punct)
            for match in re.finditer(r"\b(\w+)\s*/\s*\(([^()]+)\)", no_punct):
                aliases.update(no_punct[:match.start()] + option.strip() + no_punct[match.end():]
                               for option in match.groups())
            # Source labels often abbreviate alternatives: 'year/period'.
            for match in re.finditer(r"\b(\w+)/(\w+)\b", no_punct):
                for option in match.groups():
                    aliases.add(no_punct[:match.start()] + option + no_punct[match.end():])
        # Keep both useful interpretations of parentheses.  Removing only the
        # delimiters preserves signed labels such as ``(loss)/gain``; removing
        # the complete group still supports optional qualifiers such as
        # ``revenue (reported)``.
        without_paren_delimiters = re.sub(r"[()]", "", no_punct).strip()
        if without_paren_delimiters:
            aliases.add(without_paren_delimiters)
        without_parenthetical_groups = re.sub(r"\s*\(.*?\)", "", no_punct).strip()
        if without_parenthetical_groups:
            aliases.add(without_parenthetical_groups)

    if canonical_name:
        clean_can = canonical_name.strip()
        aliases.add(clean_can)
        can_words = clean_can.replace("_", " ").strip()
        if can_words:
            aliases.add(can_words)

    if pres_label:
        clean_pres = pres_label.strip()
        if clean_pres:
            aliases.add(clean_pres)
            aliases.add(re.sub(r"[_\-]+", " ", clean_pres).strip())

    for alias in list(aliases):
        aliases.update(source_label_forms(alias))
        aliases.update(ratio_label_forms(alias))

    combined = f"{canonical_name or ''} {metric_name} {pres_label or ''}".casefold()

    if re.search(r"\basp\b|\baverage selling price\b", combined):
        aliases.update(["ASP", "average selling price", "average selling prices"])

    # Inflection must not hide a contradictory claim (inventories vs inventory).
    # Keep the complete metric phrase: turnover days is not revenue/turnover.
    for alias in list(aliases):
        aliases.add(re.sub(r"\binventories\b", "inventory", alias, flags=re.I))
        aliases.add(re.sub(r"\binventory\b", "inventories", alias, flags=re.I))

    if (any(k in combined for k in ("gross profit margin", "gross margin", "gross profit as % of revenue", "gp margin", "gross_margin", "gross_profit_margin"))
            or re.search(r"gross[ _]+profit\s*:?\s*(?:%\s*of|share of|as % of)\s*revenue", combined)):
        aliases.update(["gross profit margin", "gross margin", "gp margin", "gross margins", "毛利率"])
    elif any(k in combined for k in ("revenue", "turnover", "top line", "topline")) and not any(k in combined for k in ("gross profit as %", "margin", "/ revenue", "% of revenue", "share of revenue", "days", "inventory", "inventories", "receivable", "payable", "turnover ratio")):
        aliases.update(["revenue", "total revenue", "turnover", "top line", "topline", "营业收入", "收入"])

    if "redemption" in combined and "liabilit" in combined:
        aliases.update(["redemption liabilities", "redemption liability", "liabilities for redemption"])

    if "operating cash" in combined or "cash from operations" in combined or "cash flow from operating" in combined or ("cash" in combined and "operating activities" in combined):
        aliases.update(["operating cash flow", "cash from operations", "operating cash flows", "operating cash", "经营活动现金流", "经营现金流"])
    elif "cash" in combined and not any(k in combined for k in ("cash flow", "operating", "investing", "financing")):
        aliases.update(["cash and cash equivalents", "cash balance", "cash reserves", "cash", "现金及现金等价物", "现金余额", "现金"])

    # Source cash-flow rows often say "cash generated from/(used in) X
    # activities" while the presentation says "X cash flow". Bind this
    # paraphrase to the activity named by the source, not to a cash balance.
    if "cash" in combined:
        for activity in ("operating", "investing", "financing"):
            if re.search(rf"\b{activity}\s+activities\b", combined):
                aliases.update((f"{activity} cash flow", f"{activity} cash flows",
                                f"cash flow from {activity} activities"))

    if ("net loss" in combined or "net_loss" in combined
            or re.search(r"\bloss\s+for\s+the\s+(?:year|period)(?:/period)?\b", combined)):
        if re.search(r"\badjusted\b|non[ -](?:ifrs|gaap)", combined):
            aliases.update(["adjusted net loss", "adjusted net losses"])
        else:
            aliases.update(["net loss", "net losses", "loss for the year", "loss for the period", "净亏损"])
    elif "operating loss" in combined or "operating_loss" in combined:
        aliases.update(["operating loss", "operating losses", "营业亏损"])

    if is_signed_gain_loss_metric(metric_name, canonical_name):
        signed_context = re.sub(r"[_\-]+", " ", combined)
        if "foreign exchange" in signed_context or re.search(r"\bfx\b", signed_context):
            aliases.update([
                "net foreign exchange gain/(loss)",
                "net foreign exchange gain/loss",
                "foreign exchange gain/(loss)",
                "foreign exchange gain/loss",
                "fx gain/(loss)",
                "fx gain/loss",
                "foreign exchange gain",
                "foreign exchange loss",
                "fx gain",
                "fx loss",
            ])
        if "fair value" in signed_context:
            aliases.update([
                "fair value gain/(loss)",
                "fair value gain/loss",
                "fair value gain",
                "fair value loss",
            ])

    if any(k in combined for k in ("net current liabilities", "net current liability")):
        aliases.update(["net current liabilities", "net current liability", "流动负债净额"])

    if any(k in combined for k in ("depreciation", "amortization")):
        aliases.update(["depreciation and amortization", "depreciation & amortization", "d&a", "depreciation", "amortization"])

    if any(k in combined for k in ("employee benefit", "staff cost")):
        aliases.update(["employee benefit expenses", "employee benefits", "employee benefit expense", "staff costs", "staff cost"])

    filtered: set[str] = set()
    is_multi_word = len(clean_metric.split()) > 1 or (canonical_name and "_" in canonical_name)
    generic_isolated_tokens = {"revenue", "profit", "loss", "cash", "expense", "expenses", "cost", "costs", "margin", "ratio"}

    for a in aliases:
        a_clean = a.strip()
        if not a_clean or len(a_clean) < 2:
            continue
        if is_multi_word and a_clean.casefold() in generic_isolated_tokens:
            if a_clean.casefold() == "cash" and "cash and cash equivalents" in combined:
                filtered.add(a_clean)
            elif a_clean.casefold() == "revenue" and "total revenue" in combined:
                filtered.add(a_clean)
            else:
                continue
        else:
            filtered.add(a_clean)

    return sorted(filtered, key=lambda s: -len(s))


_ALL_DIRECTIONAL_WORDS: list[str] = [
    "turned profitable", "reversed from loss to profit",
    "swung into loss", "reversed from profit to loss", "reversal to loss",
    "turned positive", "turned negative",
    "swung from gain to loss", "swung from loss to gain",
    "cash outflow narrowed", "cash outflow widened",
    "loss narrowed", "loss widening", "loss widened", "loss narrowing",
    "increased", "increasing", "increases", "increase",
    "declined", "declining", "declines", "decline",
    "decreased", "decreasing", "decreases", "decrease",
    "fell", "falling", "falls", "fall",
    "dropped", "dropping", "drops", "drop",
    "eased", "easing",
    "contracted", "contracting", "contraction",
    "expanded", "expanding", "expansion",
    "narrowed", "narrowing", "narrows", "narrow",
    "widened", "widening", "widens", "widen",
    "grew", "growing", "grow", "growth",
    "rose", "rising", "rises", "rise",
    "surged", "surging",
    "improved", "improving", "improvement",
    "deteriorated", "deteriorating", "deterioration",
    "slumped",
]
_ALL_DIRECTIONAL_WORDS.sort(key=lambda w: -len(w))


def _metric_alias_pattern(alias: str) -> str:
    # A trailing percent sign is part of the original measure name. A word
    # boundary after it misses the label before whitespace and punctuation,
    # leaving the shorter amount label to claim the percentage's predicate.
    suffix = r'(?![\w%])' if alias.endswith('%') else r'\b'
    return r'\b' + re.escape(alias) + suffix


def associate_clause_directions(
    clause: str,
    metric_aliases_map: dict[str, list[str]],
    metric_values_map: dict[str, list[str]] | None = None,
    is_only_metric: bool = False,
    only_metric_name: str | None = None,
) -> list[tuple[str, str]]:
    return [(metric, word) for metric, word, _, _ in _associate_clause_direction_spans(
        clause, metric_aliases_map, metric_values_map, is_only_metric, only_metric_name)]


def _metric_occurrences(text, aliases):
    for metric, labels in aliases.items():
        for alias in labels:
            for match in re.finditer(_metric_alias_pattern(alias), text, re.I):
                yield match.start(), match.end(), metric


def _direction_spans(clause, predicate_clause):
    """Detect occurrences without making a series assignment. Preserve Unicode coordinates."""
    dir_spans = []
    occupied_dir = [False] * len(clause)
    for dw in _ALL_DIRECTIONAL_WORDS:
        pattern = r"\b" + re.escape(dw.casefold()) + r"\b"
        for m in re.finditer(pattern, predicate_clause, re.I):
            s, e = m.span()
            # "Growth rate" names a measure. Keep subsequent predicates visible.
            if dw.casefold() == 'growth' and re.match(r'\s+rates?\b', clause[e:], re.I):
                continue
            if not any(occupied_dir[s:e]):
                dir_spans.append((s, e, dw))
                occupied_dir[s:e] = [True] * (e - s)
    return sorted(dir_spans)


def _associate_clause_direction_spans(
    clause: str, metric_aliases_map: dict[str, list[str]],
    metric_values_map: dict[str, list[str]] | None = None,
    is_only_metric: bool = False, only_metric_name: str | None = None,
    *, bound_metric: tuple[int, int, str] | None = None,
) -> list[tuple[str, str, int, int]]:
    """Find directional claims in a local clause and associate each only with its specific metric."""
    ambiguous_metric = "__ambiguous_source_metric__"

    def local_claims(text, offset):
        anchor = None
        if bound_metric:
            left, right, name = bound_metric
            if offset <= left < right <= offset + len(text):
                anchor = (left - offset, right - offset, name)
        return _associate_clause_direction_spans(text, metric_aliases_map, metric_values_map,
                                                 bound_metric=anchor)

    # Independently predicated conjuncts have independent subjects, even when
    # one subject has no known alias. Do not lend that predicate to the other
    # metric. Preserve joint subjects such as 'volume and price increased'.
    direction_pattern = r"\b(?:" + "|".join(map(re.escape, _ALL_DIRECTIONAL_WORDS)) + r")\b"
    predicate_clause = mask_metric_labels(clause, metric_aliases_map)
    # An offset relates independent subjects. A named metric on one side must
    # never lend its values to an unrecognized subject on the other side.
    # Otherwise "A offset B declines" can be silently rewritten to "increases"
    # merely because A increased. Unknown source aliases remain unbound.
    offset = re.search(r'\boffset(?:ting|s)?\b(?:\s+by\b)?', predicate_clause, re.I)
    if offset:
        associations = []
        for start, text in ((0, clause[:offset.start()]), (offset.end(), clause[offset.end():])):
            local = local_claims(text, start)
            if not local:
                local = [(ambiguous_metric, m[0], m.start(), m.end())
                         for m in re.finditer(direction_pattern, mask_metric_labels(text, metric_aliases_map), re.I)]
            associations.extend((metric, word, s + start, e + start) for metric, word, s, e in local)
        return associations
    for boundary in predicate_conjunctions(clause):
        left, right = clause[:boundary.start()], clause[boundary.end():]
        if re.match(r"\s+(?:then|subsequently)\b", right, re.I):
            # Temporal continuation inherits its subject; an independent
            # predicate below still must establish its own metric.
            continue
        if (re.search(direction_pattern, predicate_clause[:boundary.start()], re.I)
                and re.search(direction_pattern, predicate_clause[boundary.end():], re.I)):
            a = local_claims(left, 0)
            b = local_claims(right, boundary.end())
            owners = {metric for metric, _, _, _ in a}
            predicate = re.match(r'\s*' + direction_pattern, right, re.I)
            if (not b and len(owners) == 1 and ambiguous_metric not in owners and predicate
                    and COORDINATED_DATE_QUALIFIER.match(right, predicate.end())):
                # A coordinated dated predicate can explicitly omit the same
                # subject: "A rose from X to Y and rose from Y to Z". Only
                # this grammar inherits it; an unknown newly named subject or
                # an undated driver cannot borrow the preceding metric.
                b = _associate_clause_direction_spans(right, metric_aliases_map, metric_values_map,
                    is_only_metric=True, only_metric_name=next(iter(owners)))
            return a + [(metric, word, s + boundary.end(), e + boundary.end()) for metric, word, s, e in b]
    all_alias_pairs: list[tuple[int, str, str]] = []
    for m_name, aliases in metric_aliases_map.items():
        for alias in aliases:
            all_alias_pairs.append((len(alias), alias, m_name))
    all_alias_pairs.sort(key=lambda x: -x[0])

    # Generic aliases such as "gross margin" can name several source rows.
    # Resolve them with words that distinguish the source metrics in this
    # clause. A tie remains unbound so no other series can silently repair it.
    alias_owners: dict[str, set[str]] = defaultdict(set)
    for _, alias, metric in all_alias_pairs:
        alias_owners[alias.casefold()].add(metric)

    def owner_for(alias: str) -> str | None:
        owners = alias_owners[alias.casefold()]
        if len(owners) == 1:
            return next(iter(owners))
        if re.search(r"\b(?:ratio|share|percentage)\b", alias, re.I):
            # A shared shortened ratio subject needs a fuller source label.
            # Words in its denominator cannot disambiguate the numerator.
            return None
        alias_words = set(re.findall(r"[a-z0-9]+", alias.casefold()))
        clause_words = set(re.findall(r"[a-z0-9]+", clause.casefold()))
        words_by_owner = {metric: set(re.findall(r"[a-z0-9]+", metric.casefold())) - alias_words
                          for metric in owners}
        scores = {metric: len((words - set().union(*(other for name, other in words_by_owner.items()
                                                   if name != metric))) & clause_words)
                  for metric, words in words_by_owner.items()}
        best = max(scores.values(), default=0)
        matches = [metric for metric, score in scores.items() if score == best]
        return matches[0] if best > 0 and len(matches) == 1 else None

    clause_lower = clause.casefold()
    occupied = [False] * len(clause)
    metric_spans: list[tuple[int, int, str]] = []
    for _, alias, m_name in all_alias_pairs:
        pattern = _metric_alias_pattern(alias)
        for m in re.finditer(pattern, clause, re.I):
            s, e = m.start(), m.end()
            if not any(occupied[s:e]):
                joint = coordinated_alias_owners(clause[:s], alias_owners[alias.casefold()])
                resolved = (joint or [ambiguous_metric]) if joint is not None else [owner_for(alias) or ambiguous_metric]
                metric_spans.extend((s, e, owner) for owner in resolved)
                for i in range(s, e):
                    occupied[i] = True

    if bound_metric:
        same = [item for item in metric_spans if item[:2] == bound_metric[:2]]
        if len(same) <= 1:
            if same:
                metric_spans.remove(same[0])
            metric_spans.append(bound_metric)
    metric_spans.sort(key=lambda x: x[0])
    dir_spans = _direction_spans(clause, predicate_clause)

    if not dir_spans:
        return []

    metric_spans = bind_compound_ratio_spans(clause, metric_spans, dir_spans, ambiguous_metric)

    # If no metric name matched in clause, check if specific values match
    if not metric_spans and metric_values_map:
        for m_name, vals in metric_values_map.items():
            for v_str in vals:
                if v_str and len(v_str) >= 2 and re.search(r"\b" + re.escape(v_str) + r"\b", clause_lower):
                    metric_spans.append((0, len(clause), m_name))
                    break

    if not metric_spans:
        if is_only_metric and only_metric_name:
            return [(only_metric_name, dw, ds, de) for ds, de, dw in dir_spans]
        return []

    if len(metric_spans) == 1:
        m_name = metric_spans[0][2]
        return [(m_name, dw, ds, de) for ds, de, dw in dir_spans]

    # Multiple metrics in clause: associate each directional word with closest metric span
    assocs: list[tuple[str, str, int, int]] = []
    for ds, de, dw in dir_spans:
        closest_m = None
        closest_span = None
        min_dist = 999999
        for ms, me, m_name in metric_spans:
            if de <= ms:
                dist = ms - de
            elif me <= ds:
                dist = ds - me
            else:
                dist = 0
            if dist < min_dist:
                min_dist = dist
                closest_m = m_name
                closest_span = (ms, me)
        if closest_m:
            # Source-qualified coordinated subjects share one predicate.
            owners = {name for ms, me, name in metric_spans if (ms, me) == closest_span}
            # Distinct complete subjects may also share a trailing predicate:
            # "capacity and demand fell" must validate both source series.
            # Ratio/component qualifiers have already been bound above and
            # cannot enter this chain without an explicit conjunction.
            if closest_span[1] <= ds:
                left = closest_span[0]
                for ms, me, name in reversed(metric_spans):
                    if me <= left and re.fullmatch(r"\s*(?:,?\s*and|&)\s*", clause[me:left], re.I):
                        owners.add(name)
                        left = ms
            assocs.extend((owner, dw, ds, de) for owner in sorted(owners))
    return assocs


def _possessive_ratio_metric(
    clause: str,
    previous_clause: str,
    metric_series_map: dict[str, list[dict[str, Any]]],
) -> str | None:
    """Bind a possessive ratio or share to a unique ratio of the prior subject."""
    return possessive_ratio_subject(clause, previous_clause, {
        metric: series[0]["first"].metric_original for metric, series in metric_series_map.items()
    })


def is_text_relevant_to_metric(
    text: str,
    metric_name: str,
    val_start: float,
    val_end: float,
    is_only_metric: bool,
) -> bool:
    """Check whether a specific slide component relates to a metric."""
    if is_only_metric:
        return True
    aliases = extract_metric_aliases(metric_name)
    text_lower = text.casefold()
    if any(re.search(r"\b" + re.escape(a.casefold()) + r"\b", text_lower) for a in aliases):
        return True
    s_start = str(round(val_start, 2)).rstrip("0").rstrip(".")
    s_end = str(round(val_end, 2)).rstrip("0").rstrip(".")
    if (s_start in text_lower and s_start not in ("", "0")) or (s_end in text_lower and s_end not in ("", "0")):
        return True
    return False


def _series_category_in_text(series: dict[str, Any], text: str) -> bool:
    """Match a source category phrase, allowing only a simple plural inflection."""
    values = list(series["first"].category_dimensions.values())
    if not values:
        return False

    def words(value: str) -> list[str]:
        tokens = re.findall(r"[a-z0-9]+", value.casefold())
        return [word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss")
                else word for word in tokens]

    haystack = words(text)
    return all(any(haystack[i:i + len(needle)] == needle
                   for i in range(len(haystack) - len(needle) + 1))
               for value in values if (needle := words(str(value))))


def _caption_issue(slide, changed):
    return DirectionalClaimIssue(
        code="display_caption_mismatch", severity="error", stage="presentation",
        message=f"Slide {slide.id} has a changed or missing generated comparison or disclosure.",
        slide_id=slide.id, target_component="message", related_ids=slide.observation_ids,
        claim_start=changed.start, claim_end=changed.end,
        repair_blocked_reason="Rebuild the generated caption from its bound source rows.")


class ClaimValidator:
    """Validates directional and numeric claims across presentation slides."""

    def __init__(self, relative_tolerance: float = 0.10, *, result=None) -> None:
        self.relative_tolerance = relative_tolerance
        self.result = result

    def validate_plan(
        self,
        plan: PresentationPlan,
        observations: list[Observation],
        charts: list[ChartPlan] | None = None,
        *, insight_observation_ids: dict[str, list[str]] | None = None,
        evidence_plan: PresentationPlan | None = None,
    ) -> list[ValidationIssue]:
        """Validate entire presentation plan and return structured ValidationIssues."""
        issues: list[ValidationIssue] = []
        obs_by_id = {obs.id: obs for obs in observations}
        chart_by_id = {chart.id: chart for chart in charts or []}
        checked_context = None
        caption_mismatches = {}
        if self.result is not None and getattr(self.result, 'validation_warnings', None):
            from adaptive_document_agent.agent.retained_page_sources import bound_authored_context
            checked_context = bound_authored_context(self.result, evidence_plan or plan,
                                                     caption_mismatches=caption_mismatches)

        for slide in plan.slides:
            # 1. Slide-type scoping: skip non-analytical slide types
            if slide.slide_type in (
                "cover",
                "contents",
                "data_quality",
                "appendix",
                "section_divider",
                "divider",
            ):
                continue

            slide_obs = [obs_by_id[oid] for oid in slide.observation_ids if oid in obs_by_id]
            linked_insights = set(slide.insight_ids) | {iid for b in slide.visual_blocks for iid in b.insight_ids}
            for iid in linked_insights:
                for oid in (insight_observation_ids or {}).get(iid, []):
                    if oid in obs_by_id and obs_by_id[oid] not in slide_obs:
                        slide_obs.append(obs_by_id[oid])
            for block in getattr(slide, "visual_blocks", []):
                for oid in getattr(block, "observation_ids", []):
                    if oid in obs_by_id and obs_by_id[oid] not in slide_obs:
                        slide_obs.append(obs_by_id[oid])
            chart_ids = set(slide.chart_ids) | {cid for block in slide.visual_blocks for cid in block.chart_ids}
            for chart in (chart_by_id[cid] for cid in chart_ids if cid in chart_by_id):
                for oid in getattr(chart, "observation_ids", []):
                    if oid in obs_by_id and obs_by_id[oid] not in slide_obs:
                        slide_obs.append(obs_by_id[oid])

            # For executive summary, synthesize whole document observations
            if slide.slide_type in ("executive_summary", "summary") and not slide_obs and insight_observation_ids is None:
                slide_obs = list(observations)

            # 2. If a slide has no linked observations, skip numeric directional validation
            if not slide_obs:
                continue

            # 3. For company_overview, validate only if linked observations exist AND narrative claims are present
            if slide.slide_type == "company_overview":
                full_text = " ".join([slide.title, slide.message, *slide.bullets])
                has_claim = any(
                    re.search(r"\b" + re.escape(w) + r"\b", full_text, flags=re.IGNORECASE)
                    for w in _ALL_DIRECTIONAL_WORDS
                )
                if not has_claim:
                    continue

            from .presentation_direction_evidence import validate_displayed_claims
            changed = caption_mismatches.get(slide.id)
            if changed and changed.message == slide.message:
                issues.append(_caption_issue(slide, changed))
            slide_issues = validate_displayed_claims(self, slide, slide_obs, evidence_plan or plan, chart_by_id,
                result=self.result, checked_context=checked_context, changed_caption=changed)
            issues.extend(slide_issues)

        return issues

    def validate_slide(
        self,
        slide: PresentationSlide,
        observations: list[Observation],
        *,
        judgment: str | BoundNarrative | None = None,
    ) -> list[ValidationIssue]:
        """Validate a single slide against observations, returning structured DirectionalClaimIssue objects."""
        if slide.bullet_observation_ids and len(slide.bullet_observation_ids) == len(slide.bullets):
            # Different summary bullets can discuss the same metric over annual
            # and interim periods. Never pool their evidence when checking text.
            base = slide.model_copy(update={"bullets": [], "bullet_observation_ids": []})
            scoped_issues = self.validate_slide(base, observations, judgment=judgment)
            for index, (bullet, ids) in enumerate(zip(slide.bullets, slide.bullet_observation_ids)):
                part = slide.model_copy(update={"title": "", "message": "", "bullets": [bullet],
                                                "bullet_observation_ids": []})
                same_claim = bullet == slide.message and set(ids) == set(slide.observation_ids)
                for issue in self.validate_slide(part, [o for o in observations if o.id in ids],
                                                 judgment=judgment if same_claim else None):
                    if getattr(issue, "target_component", None) == "bullet":
                        issue.bullet_index = index
                    scoped_issues.append(issue)
            return scoped_issues
        issues: list[ValidationIssue] = []

        # A standalone, complete slide can carry the same retained judgment
        # as a plan. Field-only views were already checked by validate_plan.
        if (judgment and slide.title and slide.message and slide.slide_type == "analysis"
                and len(slide.insight_ids) == 1 and getattr(self.result, "validation_warnings", None)):
            from adaptive_document_agent.agent.retained_page_sources import bound_authored_slides
            changed = {}
            bound_authored_slides(self.result, [slide], caption_mismatches=changed)
            if slide.id in changed:
                issues.append(_caption_issue(slide, changed[slide.id]))

        by_metric: dict[str, list[Observation]] = {}
        for obs in observations:
            if obs.value is None or not obs.period:
                continue
            key = (obs.metric_canonical or obs.metric_original).strip().casefold()
            by_metric.setdefault(key, []).append(obs)

        if not by_metric:
            return issues

        metric_series_map: dict[str, list[dict[str, Any]]] = {}
        metric_aliases_map: dict[str, list[str]] = {}
        metric_values_map: dict[str, list[str]] = {}

        for metric_name, obs_list in by_metric.items():
            if len(obs_list) < 2:
                continue
            series_list = partition_compatible_series(obs_list, metric_name)
            if not series_list:
                continue
            metric_series_map[metric_name] = series_list

            first_obs = series_list[0]["first"]
            aliases = extract_metric_aliases(
                first_obs.metric_original,
                canonical_name=first_obs.metric_canonical,
                pres_label=getattr(first_obs, "presentation_label", None),
            )
            aliases = list(set(aliases) | qualified_source_aliases(obs_list))
            metric_aliases_map[metric_name] = aliases

            vals: list[str] = []
            for s in series_list:
                s_s = str(round(s["val_start"], 2)).rstrip("0").rstrip(".")
                s_e = str(round(s["val_end"], 2)).rstrip("0").rstrip(".")
                if s_s and s_s != "0" and s_s not in vals:
                    vals.append(s_s)
                if s_e and s_e != "0" and s_e not in vals:
                    vals.append(s_e)
            metric_values_map[metric_name] = vals

        if not metric_series_map:
            return issues

        # An isolated counterpoint cell has no trend series. Its exact source
        # label can nevertheless contain a direction word. Only the standalone
        # caption label is lexical; keep checking every subsequent predicate.
        cell_labels = {o.metric_original.strip().casefold() for key, rows in by_metric.items()
                       if key not in metric_series_map for o in rows}
        is_only_metric = len(metric_series_map) == 1
        only_metric_name = next(iter(metric_series_map)) if is_only_metric else None

        components = [
            ("title", slide.title, None),
            ("message", slide.message, None),
            *[(f"bullet", bullet, idx) for idx, bullet in enumerate(slide.bullets)],
        ]

        seen_issues: set[tuple] = set()
        shared_predicates: dict[tuple, set[str]] = defaultdict(set)
        located_claims = defaultdict(list)

        for comp_type, comp_text, bullet_idx in components:
            if not comp_text.strip():
                continue

            # Check if component mentions an ambiguous-sign metric
            for m_name, s_list in metric_series_map.items():
                for s in s_list:
                    if s.get("trend_state") == TrendState.AMBIGUOUS:
                        aliases = metric_aliases_map.get(m_name, [])
                        mentioned = any(re.search(r"\b" + re.escape(a.casefold()) + r"\b", comp_text.casefold()) for a in aliases) or is_only_metric
                        if mentioned:
                            issue_key = (slide.id, m_name.casefold(), comp_type, bullet_idx, "ambiguous", s["start_period"])
                            if issue_key not in seen_issues:
                                seen_issues.add(issue_key)
                                issues.append(
                                    DirectionalClaimIssue(
                                        code="directional_contradiction",
                                        message=(
                                            f"Slide {slide.id} has ambiguous sign semantics for metric '{m_name}' "
                                            f"transitioning from {s['val_start']} to {s['val_end']}. Export blocked."
                                        ),
                                        severity="error",
                                        stage="presentation",
                                        slide_id=slide.id,
                                        metric_name=m_name,
                                        semantic_family=s["family"].value,
                                        balance_sheet_subtype=s["bs_subtype"].value,
                                        related_ids=[s["first"].id, s["last"].id],
                                        start_value=s["val_start"],
                                        end_value=s["val_end"],
                                        expected_direction=TrendState.AMBIGUOUS.value,
                                        offending_direction="ambiguous_semantics",
                                        target_component=comp_type,
                                        bullet_index=bullet_idx,
                                        start_period=s["start_period"],
                                        end_period=s["end_period"],
                                        period_basis=s["period_basis"],
                                    )
                                )

            # Identify resource uses while their governing modal is visible.
            # Split and report on the original copy, preserving all offsets.
            copy_scope = judgment if (comp_type == "message" or comp_type == "bullet"
                                       and (not slide.message or slide.message == comp_text)) else None
            predicates = mask_purpose_nouns(comp_text, judgment=copy_scope)
            for conflict in predicate_conflicts(comp_text, copy_scope, metric_aliases_map, _metric_occurrences):
                issues.append(DirectionalClaimIssue(
                    code="direction_scope_ambiguous", severity="error", stage="presentation",
                    message=(f"Slide {slide.id} {comp_type}: predicate '{conflict.text}' for "
                             f"'{conflict.subject}' conflicts with a displayed measure."),
                    slide_id=slide.id, target_component=comp_type, bullet_index=bullet_idx,
                    offending_direction=conflict.text, expected_direction="UNRESOLVED_SCOPE",
                    claim_start=conflict.start, claim_end=conflict.end,
                    repair_blocked_reason="Recheck the predicate's declared subject against the original statement."))
            clauses = narrative_clauses(comp_text, copy_scope, split_into_clauses)
            for clause_index, part in enumerate(clauses):
                clause, clause_offset = part.text, part.offset
                clause_cursor = clause_offset + len(clause)
                if (clause.casefold() in cell_labels
                        and comp_text.startswith(" — ", clause_cursor)):
                    continue
                predicate_clause = predicates[clause_offset:clause_cursor]
                metric_spans = [(a, b) for a, b, _ in _metric_occurrences(clause, metric_aliases_map)]
                anchor = None
                if part.statement:
                    candidates = _direction_spans(clause, mask_metric_labels(predicate_clause, metric_aliases_map))
                    anchor, sourced = direction_owners(
                        part, candidates, metric_aliases_map, metric_spans,
                        lambda alias, text: re.search(_metric_alias_pattern(alias), text, re.I))
                    if anchor and anchor[:2] not in metric_spans:
                        metric_spans.append(anchor[:2])
                        metric_spans.sort()
                    for claim in sourced:
                        a, b = claim.start, claim.end
                        if claim.problem:
                            issues.append(DirectionalClaimIssue(
                                code="direction_scope_ambiguous", severity="error", stage="presentation",
                                message=(f"Slide {slide.id} {comp_type}: '{clause[a:b]}' for "
                                         f"'{claim.owner.subject}' {claim.problem}."),
                                slide_id=slide.id, target_component=comp_type, bullet_index=bullet_idx,
                                offending_direction=clause[a:b], expected_direction="UNRESOLVED_SCOPE",
                                claim_start=clause_offset + a, claim_end=clause_offset + b,
                                repair_blocked_reason="A source claim requires review against its own citation."))
                        # Only the numeric association view excludes this occurrence.
                        # Neither a nearby series nor the sole-series fallback owns it.
                        predicate_clause = predicate_clause[:a] + " " * (b - a) + predicate_clause[b:]
                assocs = _associate_clause_direction_spans(
                    predicate_clause,
                    metric_aliases_map,
                    metric_values_map,
                    is_only_metric=is_only_metric,
                    only_metric_name=only_metric_name,
                    bound_metric=anchor,
                )
                possessive_ratio = re.match(r"\s*(its\s+(?:ratio|share))\b", clause, re.I)
                if possessive_ratio:
                    ratio_metric = _possessive_ratio_metric(clause, part.previous, metric_series_map)
                    ratio_assocs = (_associate_clause_direction_spans(
                        predicate_clause, {ratio_metric: [possessive_ratio[1]]}
                    ) if ratio_metric else [])
                    if len(ratio_assocs) != 1:
                        issues.append(DirectionalClaimIssue(
                            code="direction_ratio_subject_ambiguous", severity="error", stage="presentation",
                            message=(f"Slide {slide.id} {comp_type}: the subject of "
                                     f"'{possessive_ratio[1]}' is not uniquely supported."),
                            slide_id=slide.id, target_component=comp_type, bullet_index=bullet_idx,
                        ))
                        continue
                    assocs = ratio_assocs
                for metric, word, start, end in assocs:
                    located_claims[comp_type, bullet_idx].append((metric, clause_offset + start, clause_offset + end))
                    shared_predicates[(comp_type, bullet_idx, clause_offset + start,
                                       clause_offset + end)].add(metric)

                for m_name, dir_word, direction_start, direction_end in assocs:
                    if nonhistorical_direction(clause, direction_start, direction_end, purposes_checked=True):
                        continue
                    if m_name == "__ambiguous_source_metric__":
                        from .source_qualitative_shape import source_shape_noun
                        if (not anchor and comp_type != 'title' and slide.source_pages and source_shape_noun(
                                clause, direction_start, direction_end, metric_spans=metric_spans,
                                periods=[o.period for o in observations if o.period])):
                            # A quoted-source nominal pattern is qualitative
                            # context, not an extra row-bound calculation. Its
                            # facts still need independent source/meaning review.
                            continue
                        issue_key = (slide.id, comp_type, bullet_idx, clause_index, direction_start, "ambiguous_metric")
                        if issue_key not in seen_issues:
                            seen_issues.add(issue_key)
                            issues.append(DirectionalClaimIssue(
                                code="direction_scope_ambiguous", severity="error", stage="presentation",
                                message=(f"Slide {slide.id} {comp_type}: '{dir_word}' has no unique source metric. "
                                         f"Offending clause: {clause!r}"),
                                slide_id=slide.id, target_component=comp_type, bullet_index=bullet_idx,
                                offending_direction=dir_word, expected_direction="UNRESOLVED_SCOPE",
                                claim_start=clause_offset + direction_start,
                                claim_end=clause_offset + direction_end,
                            ))
                        continue
                    if m_name not in metric_series_map:
                        continue
                    series_list = metric_series_map[m_name]
                    scope_text = direction_context(
                        clause, assocs, (m_name, dir_word, direction_start, direction_end), metric_spans
                    )
                    inherited_range, inherited_error = ("", "")
                    if not has_temporal_sequence(clause, assocs, m_name, metric_spans):
                        inherited_range, inherited_error = inherited_period_range(
                            part.section, clause_offset - part.section_start + direction_start, scope_text,
                        )
                    if inherited_error:
                        issues.append(DirectionalClaimIssue(
                            code="direction_scope_ambiguous", severity="error", stage="presentation",
                            message=f"Slide {slide.id} {comp_type}: '{m_name}' — {inherited_error}. Offending clause: {clause!r}",
                            slide_id=slide.id, metric_name=m_name, target_component=comp_type,
                            bullet_index=bullet_idx, offending_direction=dir_word,
                            expected_direction="UNRESOLVED_SCOPE",
                            related_ids=[o.id for s in series_list for o in s["sorted_obs"]],
                            claim_start=clause_offset + direction_start, claim_end=clause_offset + direction_end,
                        ))
                        continue
                    if inherited_range:
                        scope_text += " " + inherited_range
                    category_series = [s for s in series_list if s["first"].category_dimensions]
                    if len(category_series) == len(series_list) and len(series_list) > 1:
                        qualified = [s for s in series_list if _series_category_in_text(s, scope_text)]
                        # Fiscal and interim series can share the exact same
                        # category. Resolve the category here, then let the
                        # existing unit and period checks resolve the series.
                        categories = {tuple(sorted(s["first"].category_dimensions.items())) for s in qualified}
                        if len(categories) != 1:
                            issues.append(DirectionalClaimIssue(
                                code="direction_scope_ambiguous", severity="error", stage="presentation",
                                message=f"Slide {slide.id} {comp_type}: '{m_name}' needs one explicit source category. Offending clause: {clause!r}",
                                slide_id=slide.id, metric_name=m_name, target_component=comp_type,
                                bullet_index=bullet_idx, offending_direction=dir_word,
                                expected_direction="UNRESOLVED_SCOPE",
                                related_ids=[o.id for s in series_list for o in s["sorted_obs"]],
                            ))
                            continue
                        series_list = qualified

                    # 1. Incompatible series check (e.g. only currency mismatch or incompatible periods without comparable series)
                    incomp_series = [s for s in series_list if not s["is_comp"]]
                    if incomp_series:
                        s = incomp_series[0]
                        issue_key = (slide.id, m_name.casefold(), comp_type, bullet_idx, "incompatible")
                        if issue_key not in seen_issues:
                            seen_issues.add(issue_key)
                            issues.append(
                                DirectionalClaimIssue(
                                    code="directional_contradiction",
                                    message=(
                                        f"Slide {slide.id} asserts directional movement '{dir_word}' for '{m_name}', "
                                        f"but observations are incompatible: {s['comp_reason']}. Export blocked."
                                    ),
                                    severity="error",
                                    stage="presentation",
                                    slide_id=slide.id,
                                    metric_name=m_name,
                                    semantic_family=s["family"].value,
                                    balance_sheet_subtype=s["bs_subtype"].value,
                                    related_ids=[s["first"].id, s["last"].id],
                                    start_value=s["val_start"],
                                    end_value=s["val_end"],
                                    expected_direction="INCOMPATIBLE",
                                    offending_direction=dir_word,
                                    target_component=comp_type,
                                    bullet_index=bullet_idx,
                                    start_period=s["start_period"],
                                    end_period=s["end_period"],
                                    period_basis=s["period_basis"],
                                )
                            )
                        continue

                    # 2. Check for explicit invalid cross-period comparison in clause (e.g. "FY2019 to 6M2021")
                    has_cross_series = False
                    if len(series_list) > 1:
                        for i, s1 in enumerate(series_list):
                            for s2 in series_list[i+1:]:
                                p1_first, p1_last = str(s1["first"].period).strip(), str(s1["last"].period).strip()
                                p2_first, p2_last = str(s2["first"].period).strip(), str(s2["last"].period).strip()
                                p1_pat = rf"\b(?:{re.escape(p1_first)}|{re.escape(p1_last)})\b"
                                p2_pat = rf"\b(?:{re.escape(p2_first)}|{re.escape(p2_last)})\b"
                                cross_pat = re.compile(
                                    rf"(?:{p1_pat})\s*(?:to|through|until|–|-|vs\.?)\s*(?:{p2_pat})|"
                                    rf"(?:{p2_pat})\s*(?:to|through|until|–|-|vs\.?)\s*(?:{p1_pat})",
                                    re.IGNORECASE,
                                )
                                if cross_pat.search(scope_text):
                                    has_cross_series = True
                                    _, cross_reason = are_observations_compatible(s1["first"], s2["last"])
                                    issue_key = (slide.id, m_name.casefold(), comp_type, bullet_idx, "incompatible")
                                    if issue_key not in seen_issues:
                                        seen_issues.add(issue_key)
                                        issues.append(
                                            DirectionalClaimIssue(
                                                code="directional_contradiction",
                                                message=(
                                                    f"Slide {slide.id} asserts directional movement '{dir_word}' for '{m_name}' "
                                                    f"across incompatible periods: {cross_reason}. Export blocked."
                                                ),
                                                severity="error",
                                                stage="presentation",
                                                slide_id=slide.id,
                                                metric_name=m_name,
                                                semantic_family=s1["family"].value,
                                                balance_sheet_subtype=s1["bs_subtype"].value,
                                                related_ids=[s1["first"].id, s2["last"].id],
                                                start_value=s1["val_start"],
                                                end_value=s2["val_end"],
                                                expected_direction="INCOMPATIBLE",
                                                offending_direction=dir_word,
                                                target_component=comp_type,
                                                bullet_index=bullet_idx,
                                                start_period=s1["start_period"],
                                                end_period=s2["end_period"],
                                                period_basis=s1["period_basis"],
                                            )
                                        )
                                    break
                            if has_cross_series:
                                break
                    if has_cross_series:
                        continue

                    # 3. Identify matching series for the clause
                    matching_series = []
                    for s in series_list:
                        periods = "|".join(re.escape(str(o.period).strip()) for o in s["sorted_obs"])
                        pat = rf"\b(?:{periods})\b"
                        if re.search(pat, scope_text, re.IGNORECASE):
                            matching_series.append(s)
                        elif s["period_basis"] == "6M" and re.search(r"(?i)\b(?:6M|1H|2H|interim|half[- ]year)\b", scope_text):
                            matching_series.append(s)
                        elif s["period_basis"] == "3M" and re.search(r"(?i)\b(?:3M|Q[1-4]|quarter)\b", scope_text):
                            matching_series.append(s)
                        elif s["period_basis"] == "FY" and re.search(r"(?i)\b(?:FY|full\s*year|fiscal\s*year)\b", scope_text):
                            matching_series.append(s)

                    # 4. If no specific period bounds matched
                    if not matching_series:
                        if len(series_list) == 1:
                            matching_series = series_list
                        else:
                            if has_temporal_sequence(clause, assocs, m_name, metric_spans):
                                issues.append(DirectionalClaimIssue(
                                    code="direction_scope_ambiguous", severity="error", stage="presentation",
                                    message=f"Slide {slide.id} {comp_type}: '{m_name}' temporal sequence has multiple possible period series; explicit periods are required. Offending clause: {clause!r}",
                                    slide_id=slide.id, metric_name=m_name, target_component=comp_type,
                                    bullet_index=bullet_idx, offending_direction=dir_word,
                                    expected_direction="UNRESOLVED_SCOPE",
                                    related_ids=[o.id for s in series_list for o in s["sorted_obs"]],
                                ))
                                continue
                            # Unqualified claim across multiple incompatible series (e.g. "Revenue increased")
                            trends = {s["trend_state"] for s in series_list}
                            if len(trends) == 1 and None not in trends:
                                common_trend = next(iter(trends))
                                periods_text = " and ".join(dict.fromkeys(f"from {s['first'].period} to {s['last'].period}" for s in series_list))
                                issue_key = (slide.id, m_name.casefold(), comp_type, bullet_idx, "unqualified_mixed")
                                if issue_key not in seen_issues:
                                    seen_issues.add(issue_key)
                                    s0 = series_list[0]
                                    issues.append(
                                        DirectionalClaimIssue(
                                            code="directional_contradiction",
                                            message=(
                                                f"Slide {slide.id} asserts unqualified directional movement '{dir_word}' for '{m_name}' "
                                                f"across multiple period series ({periods_text}). Explicit period bounds required."
                                            ),
                                            severity="error",
                                            stage="presentation",
                                            slide_id=slide.id,
                                            metric_name=m_name,
                                            semantic_family=s0["family"].value,
                                            balance_sheet_subtype=s0["bs_subtype"].value,
                                            related_ids=[s0["first"].id, s0["last"].id],
                                            start_value=s0["val_start"],
                                            end_value=s0["val_end"],
                                            expected_direction=common_trend.value,
                                            offending_direction=dir_word,
                                            target_component=comp_type,
                                            bullet_index=bullet_idx,
                                            is_mixed_period_repair=True,
                                            supported_period_text=periods_text,
                                            start_period=s0["start_period"],
                                            end_period=s0["end_period"],
                                            period_basis=s0["period_basis"],
                                        )
                                    )
                            else:
                                supported_s = [
                                    s for s in series_list
                                    if not _detect_offending_in_text(dir_word, s["trend_state"], s["family"])
                                ]
                                if supported_s:
                                    s = supported_s[0]
                                    periods_text = f"from {s['first'].period} to {s['last'].period}"
                                    issue_key = (slide.id, m_name.casefold(), comp_type, bullet_idx, "unqualified_mixed")
                                    if issue_key not in seen_issues:
                                        seen_issues.add(issue_key)
                                        issues.append(
                                            DirectionalClaimIssue(
                                                code="directional_contradiction",
                                                message=(
                                                    f"Slide {slide.id} asserts directional movement '{dir_word}' for '{m_name}', "
                                                    f"without specifying a comparison period. The evidence supports "
                                                    f"this direction {periods_text} but other periods differ."
                                                ),
                                                severity="error",
                                                stage="presentation",
                                                slide_id=slide.id,
                                                metric_name=m_name,
                                                semantic_family=s["family"].value,
                                                balance_sheet_subtype=s["bs_subtype"].value,
                                                related_ids=[s["first"].id, s["last"].id],
                                                start_value=s["val_start"],
                                                end_value=s["val_end"],
                                                expected_direction=s["trend_state"].value,
                                                offending_direction=dir_word,
                                                target_component=comp_type,
                                                bullet_index=bullet_idx,
                                                is_mixed_period_repair=True,
                                                supported_period_text=periods_text,
                                                start_period=s["start_period"],
                                                end_period=s["end_period"],
                                                period_basis=s["period_basis"],
                                            )
                                        )
                                else:
                                    primary_s = next((s for s in series_list if s["period_basis"] == "FY"), series_list[0])
                                    periods_text = f"from {primary_s['first'].period} to {primary_s['last'].period}"
                                    issue_key = (slide.id, m_name.casefold(), comp_type, bullet_idx, "unqualified_mixed")
                                    if issue_key not in seen_issues:
                                        seen_issues.add(issue_key)
                                        issues.append(
                                            DirectionalClaimIssue(
                                                code="directional_contradiction",
                                                message=(
                                                    f"Slide {slide.id} asserts '{dir_word}' for '{m_name}', "
                                                    f"contradicting underlying values ({primary_s['trend_state'].value})."
                                                ),
                                                severity="error",
                                                stage="presentation",
                                                slide_id=slide.id,
                                                metric_name=m_name,
                                                semantic_family=primary_s["family"].value,
                                                balance_sheet_subtype=primary_s["bs_subtype"].value,
                                                related_ids=[primary_s["first"].id, primary_s["last"].id],
                                                start_value=primary_s["val_start"],
                                                end_value=primary_s["val_end"],
                                                expected_direction=primary_s["trend_state"].value,
                                                offending_direction=dir_word,
                                                target_component=comp_type,
                                                bullet_index=bullet_idx,
                                                is_mixed_period_repair=True,
                                                supported_period_text=periods_text,
                                                start_period=primary_s["start_period"],
                                                end_period=primary_s["end_period"],
                                                period_basis=primary_s["period_basis"],
                                            )
                                        )
                            continue

                    # 5. Validate matching series
                    scoped_matches = [(info, scope) for info in matching_series
                        for scope in resolve_direction_scope(
                            clause, assocs, (m_name, dir_word, direction_start, direction_end),
                            info["sorted_obs"],
                            lambda a, b: determine_trend_state(
                                m_name, float(a.value), float(b.value), canonical_name=a.metric_canonical
                            ),
                            allow_other_period_bases=len(matching_series) > 1,
                            metric_spans=metric_spans,
                            inherited_range=inherited_range,
                        ).individual_scopes()]
                    for info, scope in scoped_matches:
                        if scope.error:
                            issues.append(DirectionalClaimIssue(
                                code="direction_scope_ambiguous", severity="error", stage="presentation",
                                message=f"Slide {slide.id} {comp_type}: '{m_name}' — {scope.error}; explicit period evidence is required. Offending clause: {clause!r}",
                                slide_id=slide.id, metric_name=m_name, target_component=comp_type,
                                bullet_index=bullet_idx, offending_direction=dir_word,
                                expected_direction="UNRESOLVED_SCOPE",
                                related_ids=[o.id for o in info["sorted_obs"]],
                                claim_start=clause_offset + direction_start, claim_end=clause_offset + direction_end,
                            ))
                            continue
                        if scope.observations is not None:
                            scoped_series = partition_compatible_series(scope.observations, m_name)
                            if len(scoped_series) != 1 or not scoped_series[0]["is_comp"]:
                                issues.append(ValidationIssue(
                                    code="direction_scope_ambiguous", severity="error", stage="presentation",
                                    message=f"Slide {slide.id}: '{m_name}' temporal segment has incompatible observations.",
                                    related_ids=[o.id for o in scope.observations],
                                ))
                                continue
                            info = scoped_series[0]
                        first = info["first"]
                        last = info["last"]
                        val_start = info["val_start"]
                        val_end = info["val_end"]
                        family = info["family"]
                        bs_subtype = info["bs_subtype"]
                        trend_state = info["trend_state"]

                        label_spans = [m.span() for aliases in metric_aliases_map.values() for alias in aliases
                                       for m in re.finditer(_metric_alias_pattern(alias), clause, re.IGNORECASE)]
                        local_start = max((end for start, end in label_spans if end <= direction_start), default=0)
                        local_end = min((start for start, end in label_spans if start >= direction_end), default=len(clause))
                        local_copy = clause[local_start:local_end]
                        from .explicit_magnitude import magnitude_comparison
                        magnitude=magnitude_comparison(clause,direction_start,direction_end,
                            [o.value for o in info['sorted_obs']])
                        comparison_family=family
                        non_monotonic=info.get('non_monotonic',{})
                        if magnitude is not None:
                            trend_state=TrendState(magnitude['state'])
                            comparison_family=MetricSemanticFamily.GENERIC
                            non_monotonic=magnitude['non_monotonic']
                        continuous = re.search(r"(?i)\b(?:steadily|continuously|consistently|monotonically|at each (?:subsequent )?(?:reported )?(?:date|period)|every (?:reported )?(?:year|period))\b", local_copy)
                        through_end = re.search(r"(?i)\b(?:declined|decreased|fell|rose|increased|grew)\s+through\s+(?:the\s+)?(?:latest|last|final)\b", local_copy)
                        qualified = re.search(r"(?i)\b(?:overall|net|rebound|recovery|recovered|except|however|but)\b", local_copy)
                        if (non_monotonic.get("is_non_monotonic")
                                and (continuous or (through_end and not qualified))):
                            issues.append(ValidationIssue(code="non_monotonic_claim", severity="error", stage="presentation",
                                related_ids=[o.id for o in info["sorted_obs"]],
                                message=f"Slide {slide.id} {comp_type}: '{m_name}' changes direction within the selected series; a continuous movement claim requires scoped evidence or a model revision."))

                        issue_key = (slide.id, m_name.casefold(), comp_type, bullet_idx, info["period_basis"], info["start_period"], info["end_period"], clause_offset + direction_start)
                        if issue_key in seen_issues:
                            continue

                        if trend_state == TrendState.AMBIGUOUS:
                            seen_issues.add(issue_key)
                            issues.append(
                                DirectionalClaimIssue(
                                    code="directional_contradiction",
                                    message=(
                                        f"Slide {slide.id} has ambiguous sign semantics for metric '{m_name}' "
                                        f"transitioning from {val_start} to {val_end}. Export blocked."
                                    ),
                                    severity="error",
                                    stage="presentation",
                                    slide_id=slide.id,
                                    metric_name=m_name,
                                    semantic_family=family.value,
                                    balance_sheet_subtype=bs_subtype.value,
                                    related_ids=[first.id, last.id],
                                    start_value=val_start,
                                    end_value=val_end,
                                    expected_direction=TrendState.AMBIGUOUS.value,
                                    offending_direction=dir_word,
                                    target_component=comp_type,
                                    bullet_index=bullet_idx,
                                    start_period=info["start_period"],
                                    end_period=info["end_period"],
                                    period_basis=info["period_basis"],
                                )
                            )
                            continue

                        offending = _detect_offending_in_text(dir_word, trend_state, comparison_family)
                        if (dir_word == "turned negative" and val_end >= 0
                                or dir_word == "turned positive" and val_end <= 0):
                            offending = dir_word
                        if offending:
                            if scope.observations is None and non_monotonic.get("is_non_monotonic"):
                                clause_lower = clause.casefold()
                                is_exempt = (
                                    _NON_MONOTONIC_BEFORE_PATTERN.search(clause_lower) is not None
                                    or _NON_MONOTONIC_DECLINE_THEN_RECOVER.search(clause_lower) is not None
                                )
                                if is_exempt:
                                    continue

                            seen_issues.add(issue_key)
                            verb = (
                                "narrowed" if trend_state in (TrendState.LOSS_NARROWED, TrendState.DEFICIT_NARROWED)
                                else "widened" if trend_state in (TrendState.LOSS_WIDENED, TrendState.DEFICIT_WIDENED)
                                else "turned profitable" if trend_state == TrendState.LOSS_TO_PROFIT
                                else "swung into loss" if trend_state == TrendState.PROFIT_TO_LOSS
                                else "swung from gain to loss" if trend_state == TrendState.GAIN_TO_LOSS
                                else "swung from loss to gain" if trend_state == TrendState.LOSS_TO_GAIN
                                else "turned positive" if trend_state == TrendState.TURNED_POSITIVE
                                else "turned negative" if trend_state == TrendState.TURNED_NEGATIVE
                                else "cash outflow increased" if trend_state == TrendState.OUTFLOW_INCREASED
                                else "cash outflow narrowed" if trend_state == TrendState.OUTFLOW_NARROWED
                                else "increased" if trend_state == TrendState.INCREASED
                                else "decreased" if trend_state == TrendState.DECREASED
                                else "held flat"
                            )
                            issues.append(
                                DirectionalClaimIssue(
                                    code="directional_contradiction",
                                    message=(
                                        f"Slide {slide.id} {comp_type} asserts '{offending}' for '{m_name}', "
                                        f"but underlying {'absolute magnitudes' if magnitude else 'values'} {verb} "
                                        f"from {magnitude['start'] if magnitude else val_start} to "
                                        f"{magnitude['end'] if magnitude else val_end} ({trend_state.value})."
                                    ),
                                    severity="error",
                                    stage="presentation",
                                    slide_id=slide.id,
                                    metric_name=m_name,
                                    semantic_family=family.value,
                                    balance_sheet_subtype=bs_subtype.value,
                                    related_ids=[first.id, last.id],
                                    start_value=val_start,
                                    end_value=val_end,
                                    expected_direction=trend_state.value,
                                    offending_direction=offending,
                                    target_component=comp_type,
                                    bullet_index=bullet_idx,
                                    start_period=info["start_period"],
                                    end_period=info["end_period"],
                                    period_basis=info["period_basis"],
                                    has_rebound=bool(non_monotonic.get("had_rebound") and
                                        (magnitude['increasing_end'] if magnitude else
                                         info["sorted_obs"][-1].value > info["sorted_obs"][-2].value)),
                                    has_intermediate_decline=bool(non_monotonic.get("had_intermediate_decline")),
                                    claim_start=clause_offset + direction_start + dir_word.index(offending),
                                    claim_end=clause_offset + direction_start + dir_word.index(offending) + len(offending),
                                    span_required=True,
                                    repair_blocked_reason=(
                                        "One direction word qualifies multiple explicit period ranges; revise the complete claim."
                                        if scope.shared_predicate else ""),
                                )
                            )

        # Bind every repair to the exact directional token that produced it.
        # Ambiguous/repeated bindings remain errors, never global replacements.
        for issue in issues:
            if not isinstance(issue, DirectionalClaimIssue):
                continue
            issue.span_required = True
            if issue.claim_start is not None and issue.claim_end is not None:
                continue
            text = (slide.bullets[issue.bullet_index] if issue.target_component == "bullet"
                    and issue.bullet_index is not None else getattr(slide, issue.target_component, ""))
            matches = []
            for metric, start, end in located_claims[issue.target_component, issue.bullet_index]:
                token = re.search(r"\b" + re.escape(issue.offending_direction) + r"\b",
                                  text[start:end], flags=re.IGNORECASE)
                if metric == issue.metric_name and token:
                    matches.append((start + token.start(), start + token.end()))
            if len(matches) == 1:
                issue.claim_start, issue.claim_end = matches[0]
        for (component, index, start, end), owners in shared_predicates.items():
            if len(owners) < 2:
                continue
            bound = [issue for issue in issues if isinstance(issue, DirectionalClaimIssue)
                     and issue.target_component == component and issue.bullet_index == index
                     and issue.claim_start is not None and issue.claim_end is not None
                     and start <= issue.claim_start < issue.claim_end <= end]
            if {issue.metric_name for issue in bound} != owners:
                # Changing a shared word for one subject would corrupt another
                # subject whose existing direction is supported. Keep the
                # truthful contradiction and its evidence; block only repair.
                for issue in bound:
                    issue.repair_blocked_reason = (
                        f"The shared predicate '{issue.offending_direction}' cannot be independently "
                        "repaired for coordinated source metrics.")
                    issue.message += " " + issue.repair_blocked_reason
        return issues

    def validate_slide_claims(
        self,
        slide_id: str,
        claim_text: str,
        observations: list[Observation],
    ) -> list[ValidationIssue]:
        """Backward-compatible validation helper for plain text."""
        slide = PresentationSlide(
            id=slide_id,
            slide_type="analysis",
            title=claim_text,
        )
        return self.validate_slide(slide, observations)


def apply_structured_issue_replacement(text: str, issue: DirectionalClaimIssue) -> tuple[str, bool]:
    """Replace the offending direction in text using the expected trend state and semantic family."""
    if issue.repair_blocked_reason:
        return text, False
    state = issue.expected_direction
    offending = issue.offending_direction
    family = issue.semantic_family
    if issue.span_required and (issue.claim_start is None or issue.claim_end is None):
        return text, False

    replacement = None

    if state == TrendState.GAIN_TO_LOSS.value:
        replacement = _GAIN_TO_LOSS_REPLACEMENTS.get(offending.casefold(), "swung from gain to loss")
    elif state == TrendState.LOSS_TO_GAIN.value:
        replacement = _LOSS_TO_GAIN_REPLACEMENTS.get(offending.casefold(), "swung from loss to gain")
    elif state == TrendState.TURNED_POSITIVE.value:
        replacement = _TURNED_POSITIVE_REPLACEMENTS.get(offending.casefold(), "turned positive")
    elif state == TrendState.TURNED_NEGATIVE.value:
        replacement = _TURNED_NEGATIVE_REPLACEMENTS.get(offending.casefold(), "turned negative")
    elif state == TrendState.LOSS_TO_PROFIT.value:
        replacement = _LOSS_TO_PROFIT_REPLACEMENTS.get(offending.casefold(), "turned profitable")
    elif state == TrendState.PROFIT_TO_LOSS.value:
        replacement = _PROFIT_TO_LOSS_REPLACEMENTS.get(offending.casefold(), "swung into loss")
    elif state == TrendState.LOSS_NARROWED.value:
        replacement = _LOSS_NARROWED_REPLACEMENTS.get(offending.casefold(), "narrowed")
    elif state == TrendState.LOSS_WIDENED.value:
        replacement = _LOSS_WIDENED_REPLACEMENTS.get(offending.casefold(), "widened")
    elif state == TrendState.DEFICIT_WIDENED.value:
        replacement = _DEFICIT_WIDENED_REPLACEMENTS.get(offending.casefold(), "widened")
    elif state == TrendState.DEFICIT_NARROWED.value:
        replacement = _DEFICIT_NARROWED_REPLACEMENTS.get(offending.casefold(), "narrowed")
    elif state == TrendState.OUTFLOW_INCREASED.value:
        replacement = _OUTFLOW_INCREASED_REPLACEMENTS.get(offending.casefold(), "cash outflow increased")
    elif state == TrendState.OUTFLOW_NARROWED.value:
        replacement = _OUTFLOW_NARROWED_REPLACEMENTS.get(offending.casefold(), "cash outflow narrowed")
    elif state == TrendState.INCREASED.value:
        if family == MetricSemanticFamily.CASH_FLOW.value:
            replacement = _CASH_FLOW_INCREASE_REPLACEMENTS.get(offending.casefold(), "increased")
        elif family == MetricSemanticFamily.EXPENSE.value:
            replacement = _EXPENSE_INCREASE_REPLACEMENTS.get(offending.casefold(), "increased")
        else:
            replacement = _STANDARD_INCREASE_REPLACEMENTS.get(offending.casefold(), "increased")
    elif state == TrendState.DECREASED.value:
        if getattr(issue, "has_rebound", False):
            period_label = "year" if issue.period_basis == "FY" else "period"
            replacement = f"declined overall, with a partial rebound in the final {period_label}"
        elif family == MetricSemanticFamily.EXPENSE.value:
            replacement = _EXPENSE_DECREASE_REPLACEMENTS.get(offending.casefold(), "decreased")
        else:
            replacement = _STANDARD_DECREASE_REPLACEMENTS.get(offending.casefold(), "decreased")
    else:
        return text, False


    if not replacement:
        return text, False

    # Safety guard: for non-profit/loss metrics, NEVER generate loss words
    if family != MetricSemanticFamily.PROFIT_LOSS.value:
        for bad_p in _FORBIDDEN_NON_PROFIT_LOSS_PHRASES:
            if bad_p in replacement.casefold():
                replacement = "increased" if state == TrendState.INCREASED.value else "decreased"

    if issue.is_mixed_period_repair and issue.supported_period_text:
        if issue.supported_period_text.casefold() not in replacement.casefold():
            replacement = f"{replacement} {issue.supported_period_text}"

    if issue.claim_start is not None and issue.claim_end is not None:
        start, end = issue.claim_start, issue.claim_end
        original = text[start:end]
        if original.casefold() != offending.casefold():
            return text, False
        changed, _ = replace_word_preserving_case(original, offending, replacement)
        return text[:start] + changed + text[end:], True

    # Clause-aware replacement: find the specific clause mentioning issue.metric_name
    delims = r"(\r?\n+|;\s*|\s+[—–]\s+|(?<!\d)\.(?!\d)\s+|,\s*(?:while|whilst|whereas|although|though|but|however|yet)\b|\b(?:while|whilst|whereas|although|though|but|however|yet)\b|(?<!\d),(?!\d)\s+(?=[a-zA-Z]))"
    parts = re.split(delims, text, flags=re.IGNORECASE)
    metric_aliases = extract_metric_aliases(issue.metric_name)

    replaced = False
    new_parts = []
    alias_patterns = [r"\b" + re.escape(a.casefold()) + r"\b" for a in metric_aliases]
    for p in parts:
        if not replaced and any(re.search(pat, p.casefold()) for pat in alias_patterns):
            pat_off = r"\b" + re.escape(offending) + r"\b"
            if re.search(pat_off, p, flags=re.IGNORECASE):
                if issue.is_mixed_period_repair and issue.supported_period_text:
                    p = re.sub(r"(?i)\s+(?:across|over|during|throughout)\s+(?:the\s+)?(?:track\s+record|review|reporting|full)?\s*period\b", "", p)
                    p = re.sub(r"(?i)\s+compared\s+to\s+the\s+prior\s+(?:fiscal\s+year|period)\b", "", p)
                p, replaced = replace_word_preserving_case(p, offending, replacement)
        new_parts.append(p)

    if replaced:
        return "".join(new_parts), True

    return text, False


def repair_presentation_plan_from_issues(
    plan: PresentationPlan,
    issues: list[ValidationIssue],
) -> tuple[PresentationPlan, list[str]]:
    """Directly repair presentation plan using structured DirectionalClaimIssue records."""
    repairs: list[str] = []
    slide_by_id = {s.id: s for s in plan.slides}

    bindings: dict[tuple, set[str]] = defaultdict(set)
    for issue in issues:
        if isinstance(issue, DirectionalClaimIssue) and issue.claim_start is not None:
            key = (issue.slide_id, issue.target_component, issue.bullet_index, issue.claim_start, issue.claim_end)
            bindings[key].add(issue.expected_direction)

    # Right-to-left edits keep the validated offsets of earlier claims intact.
    for issue in sorted(issues, key=lambda i: getattr(i, "claim_start", None) or -1, reverse=True):
        if not isinstance(issue, DirectionalClaimIssue):
            continue
        key = (issue.slide_id, issue.target_component, issue.bullet_index, issue.claim_start, issue.claim_end)
        if len(bindings.get(key, set())) > 1:
            continue
        if issue.expected_direction in (TrendState.AMBIGUOUS.value, "INCOMPATIBLE", TrendState.FLAT.value):
            # Unsafe or ambiguous: do not repair, keep blocked
            continue

        slide = slide_by_id.get(issue.slide_id)
        if not slide:
            continue

        if issue.target_component == "title":
            repaired, changed = apply_structured_issue_replacement(slide.title, issue)
            if changed:
                slide.title = repaired
                repairs.append(
                    f"Slide {slide.id} title: replaced '{issue.offending_direction}' for '{issue.metric_name}' ({issue.expected_direction})"
                )
        elif issue.target_component == "message":
            repaired, changed = apply_structured_issue_replacement(slide.message, issue)
            if changed:
                slide.message = repaired
                repairs.append(
                    f"Slide {slide.id} message: replaced '{issue.offending_direction}' for '{issue.metric_name}' ({issue.expected_direction})"
                )
        elif issue.target_component == "bullet" and issue.bullet_index is not None:
            if 0 <= issue.bullet_index < len(slide.bullets):
                repaired, changed = apply_structured_issue_replacement(slide.bullets[issue.bullet_index], issue)
                if changed:
                    slide.bullets[issue.bullet_index] = repaired
                    repairs.append(
                        f"Slide {slide.id} bullet #{issue.bullet_index+1}: replaced '{issue.offending_direction}' for '{issue.metric_name}' ({issue.expected_direction})"
                    )

    return plan, repairs


def repair_slide_claims(
    slide: PresentationSlide,
    observations: list[Observation],
) -> tuple[PresentationSlide, list[str]]:
    """Backward-compatible slide repair using ClaimValidator structured issues."""
    validator = ClaimValidator()
    issues = validator.validate_slide(slide, observations)
    plan = PresentationPlan(title="Temp", slides=[slide])
    repaired_plan, repairs = repair_presentation_plan_from_issues(plan, issues)
    return repaired_plan.slides[0], repairs


def _bind_topic_endpoint_claims(
    plan: PresentationPlan,
    observations: list[Observation],
    charts: list[ChartPlan] | None,
    insight_observation_ids: dict[str, list[str]] | None,
    evidence_plan: PresentationPlan | None,
    *, result=None,
) -> list[str]:
    """Carry an explicit question range into its ambiguous takeaway copy.

    Only a strictly improving claim-validation result is retained. A question
    cannot supply a missing period unless the same linked observations support
    the resulting title and any verbatim executive-summary copy.
    """
    candidate_ids = [slide.id for slide in plan.slides if slide.slide_type == "analysis"]
    if not candidate_ids:
        return []
    validator = ClaimValidator(result=result)

    def validate(candidate: PresentationPlan) -> list[ValidationIssue]:
        return validator.validate_plan(
            candidate, observations, charts,
            insight_observation_ids=insight_observation_ids,
            evidence_plan=candidate if evidence_plan is None or evidence_plan is plan else evidence_plan,
        )

    def key(issue: ValidationIssue) -> tuple:
        return (getattr(issue, "slide_id", None), issue.code,
                getattr(issue, "metric_name", None), getattr(issue, "target_component", None),
                getattr(issue, "bullet_index", None), getattr(issue, "offending_direction", None))

    current = validate(plan)
    repairs: list[str] = []
    for slide_id in candidate_ids:
        slide = next(item for item in plan.slides if item.id == slide_id)
        title_issue = next((issue for issue in current if
            issue.code == "direction_scope_ambiguous"
            and getattr(issue, "slide_id", None) == slide.id
            and getattr(issue, "target_component", None) == "title"
        ), None)
        if slide.slide_type != "analysis" or title_issue is None:
            continue
        linked_ids = set(title_issue.related_ids)
        linked = sorted((item for item in observations if item.id in linked_ids),
                        key=lambda item: period_sort_key(item.period))
        if not context_sign_transition_supported(slide.message, linked, title_issue.offending_direction):
            continue
        revised_title = bind_endpoint_to_explicit_context(
            slide.title, slide.message,
            direction_end=title_issue.claim_end,
            direction_word=title_issue.offending_direction,
        )
        if revised_title == slide.title:
            continue
        candidate = plan.model_copy(deep=True)
        revised = next(item for item in candidate.slides if item.id == slide.id)
        revised.title = revised_title
        if sum(item.slide_type == "analysis" and item.title == slide.title for item in plan.slides) == 1:
            for summary in candidate.slides:
                if (summary.slide_type not in {"executive_summary", "summary"}
                        or len(summary.bullet_observation_ids) != len(summary.bullets)):
                    continue
                for index, bullet in enumerate(summary.bullets):
                    if (bullet == slide.title
                            and set(title_issue.related_ids) <= set(summary.bullet_observation_ids[index])
                            and any(issue.code == "direction_scope_ambiguous"
                                    and getattr(issue, "slide_id", None) == summary.id
                                    and getattr(issue, "target_component", None) == "bullet"
                                    and getattr(issue, "bullet_index", None) == index
                                    for issue in current)):
                        summary.bullets[index] = revised_title
        checked = validate(candidate)
        if len(checked) < len(current) and {key(issue) for issue in checked} <= {key(issue) for issue in current}:
            plan.slides = candidate.slides
            current = checked
            repairs.append(f"Slide {slide.id} title and matching summary: bound endpoint to question period range")
    return repairs


def repair_presentation_plan(
    plan: PresentationPlan,
    observations: list[Observation],
    charts: list[ChartPlan] | None = None,
    *, insight_observation_ids: dict[str, list[str]] | None = None,
    evidence_plan: PresentationPlan | None = None,
    result=None,
) -> tuple[PresentationPlan, list[str]]:
    """Execute claim repairs across all slides using structured validation issues."""
    from .presentation_evidence_alignment import align_redundant_slide_evidence

    alignment_repairs = align_redundant_slide_evidence(plan, observations, charts)
    # Remove only verbatim adjacent repeated bounds left by earlier repairs.
    duplicate_bounds = re.compile(r"(\bfrom\s+[\w/-]*\d[\w/-]*\s+to\s+[\w/-]*\d[\w/-]*)(?:\s+and\s+\1)+", re.IGNORECASE)
    for slide in plan.slides:
        for field in ("title", "message"):
            old = getattr(slide, field)
            if old:
                new = duplicate_bounds.sub(r"\1", old)
                if new != old:
                    setattr(slide, field, new)
                    alignment_repairs.append(f"Slide {slide.id}: removed duplicate period bounds in {field}")
    scope_repairs = _bind_topic_endpoint_claims(
        plan, observations, charts, insight_observation_ids, evidence_plan, result=result,
    )
    validator = ClaimValidator(result=result)
    before = plan.model_copy(deep=True)
    issues = validator.validate_plan(plan, observations, charts, insight_observation_ids=insight_observation_ids,
                                     evidence_plan=evidence_plan)
    repaired_plan, claim_repairs = repair_presentation_plan_from_issues(plan, issues)
    # A directional claim such as "net declined" has lost the measure being
    # discussed. It can emerge after editing a multi-metric sentence. Retain
    # the complete earlier clauses, but never supply a guessed missing metric.
    incomplete_net = re.compile(
        r"(?i)\s*,?\s+(?:and|while|but)\s+net\s+"
        r"(?:declined|decreased|increased|rose|fell|grew|widened|narrowed)\b.*$"
    )
    for slide in repaired_plan.slides:
        for field in ("title", "message"):
            original = getattr(slide, field)
            if not incomplete_net.search(original):
                continue
            shortened = incomplete_net.sub("", original).rstrip(" ,;.")
            if shortened != original and len(shortened.split()) >= 3:
                setattr(slide, field, shortened + ".")
                claim_repairs.append(f"Slide {slide.id} {field}: removed incomplete net movement clause")
        for index, original in enumerate(slide.bullets):
            if not incomplete_net.search(original):
                continue
            shortened = incomplete_net.sub("", original).rstrip(" ,;.")
            if shortened != original and len(shortened.split()) >= 3:
                slide.bullets[index] = shortened + "."
                claim_repairs.append(f"Slide {slide.id} bullet #{index+1}: removed incomplete net movement clause")
    # Repairs are transactional: never retain a change introducing a new error.
    def issue_key(issue):
        return (getattr(issue, "slide_id", None), getattr(issue, "metric_name", None),
                issue.code, getattr(issue, "target_component", None), getattr(issue, "bullet_index", None),
                getattr(issue, "expected_direction", None))
    original_keys = {issue_key(i) for i in issues}
    after = validator.validate_plan(repaired_plan, observations, charts, insight_observation_ids=insight_observation_ids,
                                    evidence_plan=evidence_plan)
    unsafe = {getattr(i, "slide_id", None) for i in after if issue_key(i) not in original_keys}
    if unsafe:
        original_slides = {s.id: s for s in before.slides}
        repaired_plan.slides = [original_slides[s.id] if s.id in unsafe else s for s in repaired_plan.slides]
        claim_repairs = [m for m in claim_repairs if not any(m.startswith(f"Slide {sid} ") for sid in unsafe)]
    return repaired_plan, [*alignment_repairs, *scope_repairs, *claim_repairs]
