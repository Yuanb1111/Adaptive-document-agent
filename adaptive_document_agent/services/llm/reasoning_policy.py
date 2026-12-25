"""Bounded reasoning reductions, selected by operation rather than broad stage.

Unknown operations, model capabilities and custom endpoints retain provider defaults.
No prompts, credentials or content are used to decide this policy.
"""

import sys
from typing import Any
from urllib.parse import urlparse

from .config import LLMSettings, ProviderName
from .costs import direct_deepseek
from .credentials import DEFAULT_ENDPOINTS, provider_endpoint
from .output_budget import BUDGET_VERSION

REASONING_POLICY_VERSION = "operation-reasoning-v12"
# Documented model IDs, independent of pricing data. New aliases/models do not
# inherit transport capabilities by prefix. See docs/LLM_REASONING_POLICY.md.
_DEEPSEEK_THINKING_MODELS = frozenset({"deepseek-flash", "deepseek-v4-flash", "deepseek-v4-pro"})
# Official model documentation verified 2026-10-15: this exact model supports
# low effort and defaults to medium. It need not wait for LiteLLM's catalog to
# catch up. This declaration applies only after the official endpoint guard.
# https://developers.openai.com/api/docs/models/gpt-6-luna
_DOCUMENTED_OPENAI_LOW_EFFORT_MODELS = frozenset({"gpt-6-luna"})
_SIMPLE_OPERATIONS = frozenset({("presentation", "IntroductionPages"), ("report", "BriefSourcePages"),
                              ("presentation", "TopicCoverageReview"),
                              ("presentation", "TopicCoverageDelta"),
                              ("presentation", "TakeawayCorrection"),
                              # Editorial operations consume already validated analysis.
                              # Preserve deep reasoning in scoring, insights and topic selection.
                              ("report", "ReportPlan"),
                              ("presentation", "VisualSelection"),
                              ("presentation", "ReportRequirements"),
                              ("presentation", "SectionBindings"),
                              ("presentation", "CopyTranslations"),
                              ("presentation", "TranslationReview"),
                              ("presentation", "SummaryEditorialDraft"),
                              ("presentation", "SummaryReadBatch"),
                              ("presentation", "CompactSummaryDraft"),
                              ("presentation", "CompactSummaryReview"),
                              ("presentation", "SummaryStringRepairs"),
                              ("presentation", "SummarySynthesisRevision"),
                              ("presentation", "SummaryBodyAllocation"),
                              # These bounded editorial operations consume owned
                              # passages and an explicit meaning/quantity inventory.
                              # Their independent source and numerical gates remain
                              # mandatory; a long reasoning trace is not acceptance.
                              ("presentation", "SummarySynthesisDraft"),
                              ("presentation", "IntroductionAudienceSelection"),
                              # Source-bound editorial review/layout still passes
                              # independent semantic, quantity and geometry gates.
                              ("presentation", "IntroductionAudienceReview"),
                              ("presentation", "SummaryLayoutPages"),
                              ("presentation", "SummaryParagraphFit"),
                              ("presentation", "PhysicalBudgetSelection"),
                              ("presentation", "RetainedPhysicalBudgetSelection"),
                              ("presentation", "RetainedAnalysisSelection"),
                              # Rank the already validated finding catalog once.
                              # Owned source interpretation and independent omission
                              # and page reviews retain provider-default reasoning.
                              ("presentation", "SourcePrioritySelection"),
                              # Reviewed priorities, owned copy spans and frozen inputs;
                              # fresh full-source publication review still uses defaults.
                              ("presentation", "PriorityPagePatch"),
                              # Scoped edits still face independent full-source review.
                              ("presentation", "ChartDecisionContextEdits"),
                              ("presentation", "SelectedExhibitCopy"),
                              ("presentation", "ChartDriverWording"),
                              ("presentation", "ChartDriverBindingAlternatives"),
                              ("presentation", "ExhibitDriverDescriptions"),
                              ("presentation", "ShorterDriverFields"),
                              ("presentation", "ExhibitDecisionFields"),
                              ("presentation", "ExhibitPageCorrections"),
                              ("report", "DecisionTextAmendment"),
                              ("report", "CompactDecisionEdits"),
                              ("report", "DecisionRevisions"),
                              ("report", "CondensedDecisionFinding"),
                              ("report", "CondensedDecisionHeading"),
                              ("presentation", "RetainedPageRevisions"),
                              ("presentation", "RetainedDescriptionRevision"),
                              ("presentation", "RetainedDescriptionLengthRepair"),
                              ("presentation", "RetainedDescriptionSpanRepair"),
                              ("presentation", "RetainedDescriptionSentenceRepair"),
                              ("presentation", "IntroductionMeaningRevision"),
                              ("presentation", "IntroductionMeaningResolution"),
                              ("presentation", "SummaryCoverageReview"),
                              ("presentation", "PhysicalBudgetReview"),
                              ("report", "BriefClaimDirectionReview"),
                              # Local source patches have fixed owners, frozen siblings
                              # and literal-reference constraints. Full independent
                              # SourceIntegrationReview still judges every section.
                              ("report", "ReopenedSourceAdditions"),
                              ("report", "ReopenedSourceAdditionFormat"),
                              # SourceAdditionCopy chooses which secondary facts
                              # can be omitted while preserving qualifications.
                              # Keep provider-default reasoning for that semantic task.
                              # AuditScopeDraft/AuditScopeReview/BriefMeaningReview reconcile original
                              # source ownership, not already validated copy. They
                              # retain provider-default reasoning (v212).
                              # Only a failed, split mapping assignment uses the
                              # configured reduced-reasoning recovery policy.
                              ("semantic", "SemanticResolutionRecovery"),
                              ("planner", "SemanticCandidateScores")})


def reasoning_parameters(options: dict[str, Any]) -> dict[str, Any]:
    """Copy only the bounded, non-secret reasoning controls for audit records."""
    result = {}
    if options.get("reasoning_effort") is not None:
        result["reasoning_effort"] = options["reasoning_effort"]
    thinking = options.get("extra_body", {}).get("thinking")
    if isinstance(thinking, dict) and thinking.get("type") in {"enabled", "disabled"}:
        result["thinking"] = {"type": thinking["type"]}
    return result


def loaded_limits(settings: LLMSettings, model: str) -> dict[str, int]:
    """Only exact, already-loaded provider entries can narrow capacity.

    max_input_tokens is not necessarily the combined context size. Neither an
    ambiguous max_tokens field nor a similar model name establishes a bound.
    """
    provider = settings.provider
    if (provider not in {ProviderName.OPENAI, ProviderName.GEMINI, ProviderName.DEEPSEEK, ProviderName.OPENROUTER}
            or provider_endpoint(provider, settings.base_url) != DEFAULT_ENDPOINTS[provider]):
        return {}
    sdk = sys.modules.get("litellm")
    catalog = vars(sdk).get("model_cost") if sdk is not None and hasattr(sdk, "__dict__") else None
    if not isinstance(catalog, dict):
        return {}
    name = model.removeprefix(provider.value + "/")
    entry = catalog.get(f"{provider.value}/{name}")
    if entry is None and provider == ProviderName.OPENAI:
        entry = catalog.get(name)
    if not isinstance(entry, dict) or entry.get("litellm_provider") != provider.value:
        return {}
    return {key: value for key in ("max_output_tokens", "max_context_tokens")
            if type(value := entry.get(key)) is int and 0 < value <= 1_000_000_000}


def _supports_low_effort(settings: LLMSettings, model: str) -> bool:
    """Use an exact documented route or an already-loaded positive SDK entry.

    Generic/local servers cannot borrow capabilities from a same-named cloud model.
    Other missing or incomplete capability entries conservatively opt out.
    """
    provider = settings.provider
    if provider not in {ProviderName.OPENAI, ProviderName.GEMINI, ProviderName.OPENROUTER}:
        return False
    endpoint = urlparse(provider_endpoint(provider, settings.base_url) or "")
    official = urlparse(DEFAULT_ENDPOINTS[provider])
    if (endpoint.scheme, endpoint.netloc, endpoint.path.rstrip("/")) != (
            official.scheme, official.netloc, official.path.rstrip("/")) or endpoint.query or endpoint.fragment:
        return False
    route = provider.value
    model_id = model.removeprefix(route + "/")
    if provider == ProviderName.OPENAI and model_id in _DOCUMENTED_OPENAI_LOW_EFFORT_MODELS:
        # The source-verified declaration takes precedence over an absent or
        # stale SDK map, including its old negative/unknown capability flags.
        # Exact IDs only: no family, future snapshot, proxy or provider inference.
        return True
    try:
        # Even SDK capability helpers (or SDK initialization) can fetch catalogs
        # or consult ambient credentials. Never invoke them from policy lookup.
        # If LiteLLM is not loaded yet, preserve defaults for this request.
        litellm = sys.modules.get("litellm")
        catalog = vars(litellm).get("model_cost") if litellm is not None else None
        if not isinstance(catalog, dict):
            return False
        entry = catalog.get(f"{route}/{model_id}")
        if entry is None and provider == ProviderName.OPENAI:
            entry = catalog.get(model_id)
        if not isinstance(entry, dict) or entry.get("supports_reasoning") is not True:
            return False
        if entry.get("litellm_provider") != route:
            return False
        levels = entry.get("reasoning_effort_levels")
        if levels is not None and "low" not in levels:
            return False
        if entry.get("supports_low_reasoning_effort") is False:
            return False
        # A generic reasoning flag does not establish supported effort levels.
        # In particular, some pro/batch models accept only high/max. Fail closed
        # on older maps rather than infer support from a model-name substring.
        if entry.get("supports_low_reasoning_effort") is not True and (levels is None or "low" not in levels):
            return False
        # Never increase work on a model whose declared default is already low
        # or disabled, or unknown. Require affirmative evidence this is a
        # reduction. Omitting the option retains its configured/API default.
        if entry.get("default_reasoning_effort") not in {"medium", "high", "xhigh", "max"}:
            return False
        supported = entry.get("supported_openai_params")
        return isinstance(supported, (list, tuple, set, frozenset)) and "reasoning_effort" in supported
    except Exception:
        # Missing or malformed static metadata must not break a working configuration.
        return False


def _supports_deepseek_thinking(settings: LLMSettings, model: str) -> bool:
    """Verify both the exact model and official DeepSeek endpoint variant."""
    endpoint = urlparse(provider_endpoint(settings.provider, settings.base_url) or "")
    return (settings.provider == ProviderName.DEEPSEEK
            and model.removeprefix("deepseek/") in _DEEPSEEK_THINKING_MODELS
            and endpoint.scheme == "https" and endpoint.netloc == "api.deepseek.com"
            and endpoint.path.rstrip("/") in {"", "/v1", "/beta"}
            and not endpoint.query and not endpoint.fragment)


def request_reasoning_policy(settings: LLMSettings, *, stage: str | None,
                             operation: str, model: str) -> dict[str, Any]:
    """Return a serializable identity plus options for this exact request route."""
    luna_description_rewrite = (stage == "presentation" and operation == "RetainedSourceDescriptionCapacity"
                                and settings.provider == ProviderName.OPENAI
                                and model.removeprefix("openai/") in _DOCUMENTED_OPENAI_LOW_EFFORT_MODELS
                                and _supports_low_effort(settings, model))
    simple = operation == "format_repair" or (stage, operation) in _SIMPLE_OPERATIONS or luna_description_rewrite
    # With no correction pass, the author must reconcile the source, scope
    # and semantic ownership of the entire selection on the first response.
    strict_exhibits = (stage, operation) == ("presentation", "SelectedExhibitCopy") and settings.stop_on_first_error
    if strict_exhibits:
        simple = False
    intent = "reduce" if simple and settings.simple_task_reasoning == "reduced" else "preserve"
    options: dict[str, Any] = {}
    status = "provider_default"
    if simple:
        if intent == "reduce":
            if _supports_deepseek_thinking(settings, model):
                options = {"extra_body": {"thinking": {"type": "disabled"}}}
            elif _supports_low_effort(settings, model):
                options = {"reasoning_effort": "low"}
            status = "requested" if options else "unsupported"
    elif stage == "discovery" and settings.discovery_thinking != "provider_default":
        # Preserve the existing explicitly configured discovery policy. It is
        # independent of the new selector/repair policy and never affects synthesis.
        intent = settings.discovery_thinking
        if direct_deepseek(settings, model):
            options = {"extra_body": {"thinking": {"type": intent}}}
        elif (operation == "ChunkDiscovery" and intent == "disabled"
              and settings.simple_task_reasoning == "reduced" and _supports_low_effort(settings, model)):
            # Only the per-chunk inventory is parallel, bounded extraction.
            # Keep routing, cross-chunk synthesis and final reviews at their own policy.
            options = {"reasoning_effort": "low"}
            intent = "reduce"
        status = "requested" if options else "unsupported"
    return {"version": REASONING_POLICY_VERSION, "operation": operation, "budget_version": BUDGET_VERSION,
            "model_limits": loaded_limits(settings, model),
            "intent": intent, "status": status, "requested": reasoning_parameters(options),
            "options": options}
