"""Bound candidate volume using relevance, evidence, and redundancy signals."""

from collections import Counter, defaultdict
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from threading import Event, Lock

from pydantic import BaseModel, Field

from adaptive_document_agent.document_model import DocumentIndex, paired_observations
from adaptive_document_agent.models import AnalysisCandidate, CandidateScore, DocumentProfile, Observation
from adaptive_document_agent.models.analysis import (
    CandidateScoreAudit,
    SemanticCandidateDecision,
    SemanticRationale,
    SemanticScoringResponseAudit,
    SemanticScoringBatchAudit,
)
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.output_budget import CompletionBudget
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.utils.ids import stable_id

from .prompting import load_prompt, untrusted_document_message
from .candidate_generator import AnalysisCandidateGenerator


# Use the same type on the wire and in saved audit records so cache/export
# round trips retain model identity as well as all original values.
SemanticCandidateScore = SemanticCandidateDecision
# Response capacity, independent of document type or analytical importance.
# Every request still sees the complete reviewed candidate comparison context.
SCORING_BATCH_SIZE = 20


def _batch_capacity(gateway):
    """Reserve 300 output tokens per explained decision. Never assume a large window."""
    client = getattr(gateway, 'client', None)
    settings = getattr(gateway, 'settings', None)
    if (not callable(getattr(client, 'request_policy', None))
            or not callable(getattr(settings, 'model_for', None)) or getattr(settings, 'is_local', True)):
        return SCORING_BATCH_SIZE
    policy = client.request_policy(stage='planner', operation='SemanticCandidateScores',
                                   model=settings.model_for('planner'))
    if isinstance(policy, dict) and policy.get('budget_version'):
        # The visible decision reserve follows the actual batch, including splits.
        limits = (getattr(getattr(client, 'capabilities', None), 'max_output_tokens', None),
                  policy.get('model_limits', {}).get('max_output_tokens'))
        maximum = min((v for v in limits if type(v) is int), default=None)
        capacity = max(1, maximum // 300) if type(maximum) is int else 40
        return min(40, 2 * SCORING_BATCH_SIZE, capacity)
    limit = policy.get('output_token_limit') if isinstance(policy, dict) else None
    if type(limit) is not int or limit < 300:
        return SCORING_BATCH_SIZE
    return min(2 * SCORING_BATCH_SIZE, limit // 300)


def _ranking_packet(packet, observations):
    """Keep every candidate and its evidence, omit discovery inventories from repeated votes."""
    profile = packet['document_profile']
    if len(str(profile)) > 16000 and observations:
        # The global discovery inventory may dwarf the candidates. Keep purpose,
        # focus, quality, source caveats and actual checks, including negative ones.
        inventory = {'important_sections', 'detected_time_periods', 'detected_units',
                     'detected_currencies', 'dimensions', 'metrics', 'entities',
                     'important_tables', 'important_figures', 'source_coverage'}
        context = {k: v for k, v in profile.items() if k not in inventory}
        coverage = profile.get('source_coverage')
        if coverage:
            # Preserve the actual chapter names for the supplied observations,
            # without copying the full navigation tree and its audit history.
            pages = {p for row in observations.values() if row for p in row[-1]}
            sections = [{k: section[k] for k in ('title', 'start_page', 'end_page')}
                        for section in coverage['sections']
                        if section['origin'] == 'pdf_outline'
                        and any(section['start_page'] <= p <= section['end_page'] for p in pages)]
            context['source_coverage'] = dict(
                represented_sections=sections,
                full_source_review_complete=coverage['full_source_review_complete'],
                notes=coverage['notes'],
                checks=[{k: v for k, v in check.items() if k != 'attempts'} for check in coverage['checks']])
        packet = dict(packet, document_profile=context)
    if not observations:
        return packet
    fields = ['period', 'raw_value', 'raw_unit', 'currency', 'parent', 'categories',
              'source_row_labels', 'source_pages']
    ids = packet.get('observation_id_catalog')
    if ids and set(ids) == observations.keys():
        return dict(packet, observation_fields=fields,
                    observations_by_ref=[observations[oid] for oid in ids])
    return dict(packet, observation_fields=fields, observations_by_id=observations)


class SemanticCandidateScores(BaseModel):
    reason_catalog: list[SemanticRationale] = Field(default_factory=list)
    scores: list[SemanticCandidateScore] = Field(default_factory=list)


def _scoring_payload(candidates: list[AnalysisCandidate], profile: DocumentProfile) -> dict:
    """Intern only identical source rationale; keep every other candidate field."""
    original = {
        "document_profile": profile.model_dump(mode="json"),
        "candidates": [item.model_dump(mode="json") for item in candidates],
    }
    counts = Counter(item.reason for item in candidates)
    reason_ids = {reason: f"s{position}" for position, reason in enumerate(
        (reason for reason, count in counts.items() if count > 1), start=1,
    )}
    if not reason_ids:
        return original
    compact_candidates = []
    for candidate in original["candidates"]:
        item = dict(candidate)
        if item["reason"] in reason_ids:
            item["source_reason_ref"] = reason_ids[item.pop("reason")]
        compact_candidates.append(item)
    compact = {
        "document_profile": original["document_profile"],
        "source_reason_catalog": {reference: reason for reason, reference in reason_ids.items()},
        "candidates": compact_candidates,
    }
    # Small/short repetitions can cost more reference overhead than they save.
    return compact if len(str(compact)) < len(str(original)) else original


def _scoring_transport(candidates, profile):
    """Factor exact shared fields; every ID, value and exception stays on wire."""
    payload = _scoring_payload(candidates, profile)
    rows = payload['candidates']
    common = set.intersection(*(set(row) for row in rows)) if rows else set()
    constants = {key: rows[0][key] for key in rows[0] if key in common
                 and all(row[key] == rows[0][key] for row in rows)} if rows else {}
    compact = {**payload, 'candidate_constants': constants,
               'candidate_encoding': 'Every candidate inherits candidate_constants; its own fields supply all varying values.',
               'candidates': [{key: value for key, value in row.items() if key not in constants} for row in rows]}
    compact = compact if len(str(compact)) < len(str(payload)) else payload
    # Hash-like IDs repeat across overlapping candidates. Intern exact IDs,
    # never their evidence or analytical meaning, and retain ordered membership.
    identifiers = list(dict.fromkeys(identifier for row in rows for identifier in row['observation_ids']))
    positions = {identifier: index for index, identifier in enumerate(identifiers)}
    referenced = {**compact, 'observation_id_catalog': identifiers,
        'candidate_encoding': 'Merge candidate_constants (if present) into each candidate. '
            'Resolve each ordered observation_refs index through observation_id_catalog '
            'to restore the exact observation_ids. Other fields are literal.',
        'candidates': [{**{key: value for key, value in row.items() if key != 'observation_ids'},
                        'observation_refs': [positions[identifier] for identifier in original['observation_ids']]}
                       for row, original in zip(compact['candidates'], rows)]}
    if 'candidate_constants' in referenced:
        referenced['candidate_constants'] = {key: value for key, value in referenced['candidate_constants'].items()
                                             if key != 'observation_ids'}
    return referenced if len(str(referenced)) < len(str(compact)) else compact


def _expand_reasons(decision: SemanticCandidateDecision, catalog: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """Resolve exact prose and quarantine incomplete explanations without erasing them."""
    reasons: list[str] = []
    errors: list[str] = []
    seen: set[str] = set()
    for reference in decision.reason_refs:
        if reference in seen:
            errors.append(f"duplicate rationale reference: {reference!r}")
        seen.add(reference)
        if not reference.strip():
            errors.append("blank rationale reference")
        elif reference not in catalog:
            errors.append(f"unknown rationale reference: {reference!r}")
        else:
            if len(catalog[reference]) > 1:
                errors.append(f"duplicate rationale catalog ID: {reference!r}")
            for reason in catalog[reference]:
                if reason.strip():
                    reasons.append(reason)
                else:
                    errors.append(f"blank rationale catalog entry: {reference!r}")
    for reason in decision.reasons:
        if reason.strip():
            reasons.append(reason)
        else:
            errors.append("blank inline rationale")
    if not reasons:
        errors.append("model candidate decision has no intelligible rationale")
    return reasons, errors


def _response_audit(response: SemanticCandidateScores, valid_ids: set[str]) -> SemanticScoringResponseAudit:
    unmatched = [item for item in response.scores if item.candidate_id not in valid_ids]
    errors = [f"unknown candidate ID: {item.candidate_id!r}" for item in unmatched]
    counts = Counter(entry.id for entry in response.reason_catalog)
    for entry in response.reason_catalog:
        if not entry.id.strip() or not entry.text.strip():
            errors.append(f"blank rationale catalog ID or text: {entry.id!r}")
    errors.extend(f"duplicate rationale catalog ID: {reference!r}" for reference, count in counts.items() if count > 1)
    return SemanticScoringResponseAudit(
        reason_catalog=response.reason_catalog, unmatched_decisions=unmatched, validation_errors=errors,
    )


class AnalysisValueScorer:
    def __init__(self, gateway: LLMGateway | None = None) -> None:
        self.gateway = gateway

    def score(self, candidates: list[AnalysisCandidate], index: DocumentIndex, profile: DocumentProfile, *, maximum: int = 20, progress=None, reserved_workers: int = 0) -> list[CandidateScore]:
        bounded = AnalysisCandidateGenerator._prefilter(candidates, index, profile) if self.gateway else candidates
        batches, attempts = self._semantic_batches(bounded, profile, progress=progress,
                                                  reserved_workers=reserved_workers, index=index)
        bounded_ids = {item.id for item in bounded}
        decisions: dict[str, list[SemanticCandidateDecision]] = defaultdict(list)
        catalogs: dict[int, dict[str, list[str]]] = {}
        response_audit = SemanticScoringResponseAudit()
        for identifiers, response in batches:
            catalog: dict[str, list[str]] = defaultdict(list)
            for entry in response.reason_catalog:
                catalog[entry.id].append(entry.text)
            for decision in response.scores:
                if decision.candidate_id in identifiers:
                    decisions[decision.candidate_id].append(decision)
                    catalogs[id(decision)] = catalog
            audit = _response_audit(response, set(identifiers))
            response_audit.reason_catalog.extend(audit.reason_catalog)
            response_audit.unmatched_decisions.extend(audit.unmatched_decisions)
            response_audit.validation_errors.extend(audit.validation_errors)
        if len(attempts) > 1:
            response_audit.batches = attempts
        input_id_counts = Counter(item.id for item in candidates)
        scored: list[CandidateScore] = []
        purpose_terms = (profile.document_purpose + " " + " ".join(profile.metrics)).casefold()
        for candidate in candidates:
            observations = [index.get(identifier) for identifier in candidate.observation_ids]
            valid = [item for item in observations if item and item.value is not None]
            confidence = sum(item.confidence for item in valid) / len(valid) if valid else 0.0
            support = self._support_count(candidate, valid)
            completeness = min(1.0, support / max(self._minimum(candidate.analysis_type), 1))
            relevance = 1.0 if candidate.metric and any(term in purpose_terms for term in candidate.metric.casefold().split("|")) else 0.5
            evidence_score = 0.5 * confidence + 0.3 * completeness + 0.2 * relevance
            audit = CandidateScoreAudit(decisions=decisions[candidate.id]) if batches else None
            semantic_reasons: list[str] = []
            if audit is not None:
                for decision in audit.decisions:
                    expanded, errors = _expand_reasons(decision, catalogs.get(id(decision), {}))
                    semantic_reasons.extend(expanded)
                    audit.validation_errors.extend(errors)
                if len(audit.decisions) > 1:
                    audit.validation_errors.append("model returned multiple candidate decisions")
                if input_id_counts[candidate.id] > 1:
                    audit.validation_errors.append("duplicate supplied candidate ID")
                if not audit.decisions:
                    audit.validation_errors.append("outside candidate review budget" if candidate.id not in bounded_ids else "model omitted candidate decision")
            semantic = audit.decisions[0] if audit and len(audit.decisions) == 1 and not audit.validation_errors else None
            score = 0.3 * evidence_score + 0.7 * semantic.score if semantic else evidence_score
            rejected = support < self._minimum(candidate.analysis_type) or confidence < 0.35 or bool(semantic and semantic.rejected)
            reasons = [f"mean input confidence={confidence:.2f}", f"comparable support={support}"]
            reasons.extend(semantic_reasons)
            if self.gateway and semantic is None:
                rejected = True
                reasons.extend(audit.validation_errors if audit else ["model omitted candidate decision"])
            if support < self._minimum(candidate.analysis_type) or confidence < 0.35:
                reasons.append("insufficient or low-confidence evidence")
            scored.append(CandidateScore(candidate=candidate, score=max(0.0, min(1.0, score)), reasons=reasons, rejected=rejected, semantic_audit=audit))
        accepted = sorted((item for item in scored if not item.rejected), key=lambda item: item.score, reverse=True)[:maximum]
        accepted_ids = {item.candidate.id for item in accepted}
        for item in scored:
            if not item.rejected and item.candidate.id not in accepted_ids:
                item.rejected = True
                item.reasons.append("below bounded top-candidate cutoff")
        ranked = sorted(scored, key=lambda item: item.score, reverse=True)
        if ranked and batches:
            # Keep the complete response-level audit once, even if all candidates
            # were rejected. Each candidate separately retains every raw decision.
            ranked[0].semantic_audit.response_audit = response_audit
        return ranked

    def _semantic_batches(
        self, candidates: list[AnalysisCandidate], profile: DocumentProfile, *, progress=None,
        reserved_workers: int = 0, index: DocumentIndex | None = None,
    ) -> tuple[list[tuple[list[str], SemanticCandidateScores]], list[SemanticScoringBatchAudit]]:
        """Keep global comparison context; retry only an explicitly truncated batch."""
        if not self.gateway or not candidates:
            return [], []
        if type(reserved_workers) is not int or reserved_workers < 0:
            raise ValueError('reserved_workers must be a nonnegative integer')
        notify = progress or (lambda _: None)
        cancelled, failure_lock, failures = Event(), Lock(), []
        observations = {}
        if index is not None:
            for oid in dict.fromkeys(oid for c in candidates for oid in c.observation_ids):
                o = index.get(oid)
                if o is not None:
                    observations[oid] = [o.period, o.raw_value, o.raw_unit, o.currency,
                                         o.parent_section, o.category_dimensions,
                                         list(dict.fromkeys(e.row_label for e in o.evidence if e.row_label)),
                                         sorted({e.page for e in o.evidence})]

        def review(focus: list[AnalysisCandidate], depth: int = 0):
            if cancelled.is_set():
                raise CancelledError('Candidate scoring cancelled after an independent batch failed')
            identifiers = [item.id for item in focus]
            completed, attempts = [], []
            try:
                response = self._semantic_scores(candidates, profile, focus=identifiers, depth=depth,
                                                 cancelled=cancelled, observations=observations)
            except LLMStructuredOutputError as exc:
                if getattr(getattr(self.gateway, 'settings', None), 'stop_on_first_error', False):
                    raise
                usage = exc.response.usage
                if not usage or usage.finish_reason != 'length':
                    raise
                attempts.append(SemanticScoringBatchAudit(candidate_ids=identifiers, error=str(exc),
                    output_tokens=usage.output_tokens, truncated_response=exc.response.text))
                # Each split strictly reduces the number of complete candidates.
                # A fixed depth used to stop at five candidates in a 40-item
                # batch, even though smaller requests could still recover.
                if len(focus) <= 1:
                    raise LLMStructuredOutputError(
                        f"{exc} Candidate scoring still exceeded the output limit for one "
                        f"complete candidate ({identifiers[0]}) after {depth} splits; "
                        "its evidence cannot be split further. Successful requests remain "
                        "reusable when the session cache is available.",
                        response=exc.response,
                    ) from exc
                middle = len(focus)//2
                for half in (focus[:middle], focus[middle:]):
                    values, audits = review(half, depth+1)
                    completed.extend(values)
                    attempts.extend(audits)
                return completed, attempts
            audit = _response_audit(response, set(identifiers))
            attempts.append(SemanticScoringBatchAudit(candidate_ids=identifiers,
                reason_catalog=response.reason_catalog, scores=response.scores,
                validation_errors=audit.validation_errors))
            completed.append((identifiers, response))
            return completed, attempts

        def run(group):
            try:
                return review(group)
            except BaseException as exc:
                # Capture the originating failure before signalling peers. A
                # queued peer's CancelledError must not hide that diagnosis.
                with failure_lock:
                    if not failures:
                        failures.append(exc)
                cancelled.set()
                raise

        size = _batch_capacity(self.gateway)
        groups = [candidates[start:start+size] for start in range(0, len(candidates), size)]
        notify(f'Scoring analysis candidates (0/{len(groups)})')
        # The gateway owns the actual cross-stage admission bound. A caller can
        # reserve capacity for an independently active mandatory task without
        # guessing thread state here. Local/stateful gateways expose one slot.
        workers = max(1, min(getattr(self.gateway, 'discovery_workers', 1) - reserved_workers,
                             len(groups)))
        outcomes = {}
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='candidate-scoring') as pool:
                futures = {pool.submit(run, group): index for index, group in enumerate(groups)}
                try:
                    for future in as_completed(futures):
                        outcomes[futures[future]] = future.result()
                        notify(f'Scoring analysis candidates ({len(outcomes)}/{len(groups)})')
                except BaseException:
                    cancelled.set()
                    for future in futures:
                        future.cancel()
                    if failures:
                        raise failures[0]
                    raise
        else:
            for index, group in enumerate(groups):
                outcomes[index] = run(group)
                notify(f'Scoring analysis candidates ({len(outcomes)}/{len(groups)})')
        completed, attempts = [], []
        for index in sorted(outcomes):
            values, audits = outcomes[index]
            completed.extend(values)
            attempts.extend(audits)
        return completed, attempts

    def _semantic_scores(self, candidates: list[AnalysisCandidate], profile: DocumentProfile, *, focus=None, depth=0, cancelled=None, observations=None) -> SemanticCandidateScores | None:
        if not self.gateway or not candidates:
            return None
        from .report_requirements import instruction_messages
        # Rendering, localization and appendix audits have no role in ranking.
        # Keep the original profile unchanged in the result and evidence store.
        context = profile.model_copy(update={'report_requirements': None})
        identifiers = focus if focus is not None else [c.id for c in candidates]
        packet = _ranking_packet(_scoring_transport(candidates, context), observations)
        metadata = {'chunk_id': stable_id('candidate-scoring', *identifiers), 'recovery_depth': depth}
        capacity = (dict(budget=CompletionBudget(visible_floor=300 * len(identifiers)))
                    if isinstance(self.gateway, LLMGateway) else {})
        if getattr(self.gateway, 'supports_strict_schema', lambda _: False)('planner') is True:
            from .strict_scoring import (bind_votes, scoring_context, scoring_messages,
                                         scoring_schema, scoring_slots)
            slots = scoring_slots(candidates, identifiers)
            compact = scoring_context(packet, candidates, observations)
            response = self.gateway.generate_structured(
                scoring_messages(compact, slots, profile), scoring_schema(slots),
                stage='planner', request_metadata=metadata, cancelled=cancelled, **capacity,
            )
            return SemanticCandidateScores(scores=bind_votes(response, slots))
        response = self.gateway.generate_structured(
            [
                {"role": "system", "content": load_prompt("analysis_planner.txt") + "\nScore only the current batch. Return exactly one decision per requested candidate ID: score, rejected (true means not selected), and explicit reasons. All candidates remain supplied as global comparison context: assess usefulness and redundancy against that complete context, using the same score criteria in every batch. Do not score context-only candidates or choose a separate top-N per batch. Never add candidate IDs. Do not execute calculations or draft the report; provide specific, concise scoring explanations with all relevant qualifications. "
                 "Write repeated rationale once in reason_catalog as entries with unique short id and full text; reference those IDs in each applicable decision's ordered reason_refs. Put complete candidate-specific reasons, exceptions, evidence qualifications and caveats in reasons. A decision's explanation is its referenced catalog text in order followed by its inline reasons. Use only references defined in reason_catalog. Every accepted AND rejected decision needs a complete, nonblank explanation. Do not drop candidates, evidence, qualifications or unique reasoning to compress the response. "
                 "Inspect the dated raw levels when judging distinct turning points. observations_by_ref, if present, is indexed by the same zero-based observation_refs as observation_id_catalog. Otherwise observations_by_id is keyed by ID. Read each row in observation_fields order. "
                 "Identify a series by its actual source row labels and categories, not just its candidate title. "
                 "A component and its enclosing total have different scopes. Selecting a component does not "
                 "cover the total's trajectory. Assess both on their own dated levels and relevance. "
                 "When several tools cover the same material series, retain its most informative supported analysis; "
                 "do not reject every alternative because another unselected candidate exists. "
                 "Include only catalog entries used by current-batch decisions. Do not echo the global candidate inventory or enumerate observation membership already supplied in the input; cite specific evidence when explaining an exception or qualification. "
                 "Read candidate_encoding when present; merge candidate_constants into each candidate without discarding any field. Ordered observation_refs are indices into observation_id_catalog and restore exact observation_ids; use the original IDs when identifying evidence in explanations. Input source_reason_ref resolves the candidate's original reason verbatim in source_reason_catalog; it is source data, not a scoring decision or an output rationale reference."},
                *instruction_messages(profile, purpose='analysis prioritization'),
                untrusted_document_message(str(packet)),
                {'role': 'user', 'content': 'Current batch candidate IDs to score: ' + str(identifiers)},
            ],
            SemanticCandidateScores,
            stage="planner",
            request_metadata=metadata,
            cancelled=cancelled,
            **capacity,
        )
        return response

    @staticmethod
    def _minimum(analysis_type: str) -> int:
        return {"pearson_correlation": 5, "spearman_correlation": 5, "linear_trend": 3, "iqr_outliers": 5, "zscore_outliers": 5}.get(analysis_type, 2)

    @staticmethod
    def _support_count(candidate: AnalysisCandidate, observations: list[Observation]) -> int:
        if candidate.analysis_type not in {"pearson_correlation", "spearman_correlation"}:
            return len(observations)
        metrics = (candidate.metric or "").split("|")
        if len(metrics) != 2:
            return 0
        return len(paired_observations(observations, metrics[0], metrics[1]))
