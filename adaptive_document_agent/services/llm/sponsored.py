"""Fixed routes and per-document accounting for operator-funded uploads."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import os
import re

from .config import LLMSettings, PrivacyMode, ProviderName
from .credentials import DEFAULT_ENDPOINTS
from .document_budget import LUNA, SOL, TERRA, USD, Ledger
from .exceptions import LLMConfigurationError


# Bounded evidence subsets feed the decision writers and review models.
# An upload, optional instructions and PDF text cannot set a stage or operation.
_REVIEW = {
    ("semantic", "SemanticResolution"): TERRA,
    ("semantic", "SemanticResolutionRecovery"): TERRA,
    ("presentation", "TargetedMeaningResolution"): TERRA,
    ("report", "BriefClaimDirectionReview"): TERRA,
    ("report", "SourceIntegrationReview"): TERRA,
    ("report", "OutlineSynthesis"): SOL,
    ("report", "OutlineConclusion"): SOL,
    ("report", "OutlineSourceReview"): TERRA,
    ("report", "OutlineDecisionReview"): SOL,
    ("report", "DecisionComparisonRevision"): TERRA,
    ("report", "DecisionComparisonCopy"): TERRA,
    ("report", "ReportPlan"): SOL,
    ("report", "DisputedAppendixFindings"): SOL,
    ("report", "DecisionStoryboard"): SOL,
    ("report", "DecisionReview"): SOL,
    ("presentation", "DecisionReview"): SOL,
    ("presentation", "DisputedExhibitWording"): SOL,
    ("presentation", "ReviewedExhibitWording"): SOL,
}


def route(stage: str, operation: str) -> str:
    return _REVIEW.get((stage, operation), LUNA)


def sponsored_settings(key: str) -> LLMSettings:
    if not isinstance(key, str) or not key.strip() or len(key.split()) != 1:
        raise LLMConfigurationError("The site operator needs to configure the shared connection.")
    return LLMSettings(provider=ProviderName.OPENAI, model=LUNA, api_key=key.strip(),
                       base_url=DEFAULT_ENDPOINTS[ProviderName.OPENAI], sponsored=True,
                       privacy_mode=PrivacyMode.CLOUD, timeout_seconds=300)


def bind_upload(settings: LLMSettings, raw_pdf: bytes) -> LLMSettings:
    if not settings.sponsored:
        return settings
    if not raw_pdf:
        raise LLMConfigurationError("Upload a nonempty PDF before starting analysis.")
    return settings.model_copy(update={"billing_document": sha256(raw_pdf).hexdigest()})


def ledger_for(settings: LLMSettings) -> Ledger:
    """Sessions share counters only. No keys, prompts, results or filenames."""
    digest = settings.billing_document
    if (not settings.sponsored or settings.provider != ProviderName.OPENAI
            or settings.base_url != DEFAULT_ENDPOINTS[ProviderName.OPENAI]
            or settings.privacy_mode != PrivacyMode.CLOUD or settings.openai_fast_mode
            or settings.stage_models or settings.model != LUNA or not settings.api_key
            or not digest or not re.fullmatch("[0-9a-f]{64}", digest)):
        raise LLMConfigurationError("An eligible PDF and a fixed Standard connection are required.")
    root = Path(os.getenv("IPO_INSIGHT_BUDGET_DIR") or Path.home() / ".ipo-insight" / "budgets")
    return Ledger(root / (digest + ".sqlite"), digest)


def retain_for_review(stage: str) -> int:
    # Do not spend the last review funds on early extraction, even in parallel.
    if stage in {"discovery", "semantic", "planner", "extraction"}:
        return USD
    if stage in {"insights", "insight"}:
        return 8 * USD // 10
    return 0
