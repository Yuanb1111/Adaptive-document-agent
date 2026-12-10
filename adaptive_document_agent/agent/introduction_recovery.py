"""Bounded progress checks for newly discovered introduction review defects."""
import re

from adaptive_document_agent.services.introduction_audience import selection_digest
from adaptive_document_agent.services.source_quotes import normalize_quote

BASE_SEMANTIC_REVIEWS = 3
MAX_SEMANTIC_REVIEWS = 5


def _phrases(text):
    tokens = re.findall(r'[^\W_]+', text.casefold())
    return set(zip(tokens, tokens[1:], tokens[2:]))


def _changed_qualification(previous, current):
    """Only grant another review for literal progress and a distinct cited gap."""
    if not previous or not current or previous[:2] != current[:2]:
        return False
    old, cited = map(_phrases, previous[2:])
    new, next_cited = map(_phrases, current[2:])
    source = _phrases(current[0][-1])
    # The new objection may identify a qualification that the earlier draft
    # already carried and the revision lost while resolving the first defect.
    return bool((source & cited & new) - old and (source & next_cited) - cited - new)


def _quoted_wording(finding):
    """Identify one literal span called out by the reviewer, never classify its meaning."""
    if finding.kind != 'meaning' or finding.issue_type != 'unspecified':
        return False
    matches = re.findall(r'“([^”\n]+)”|"([^"\n]+)"', finding.reason)
    return any(_phrases(text) and finding.current_meaning.count(text) == 1
               for pair in matches for text in pair if text)


class IntroductionRepairBudget:
    """Track literal review addresses, never decide truth or audience relevance."""

    def __init__(self, *, audit_cursor=0):
        self.seen_findings = {}
        self.rejected_candidates = set()
        self.meaning_origins = {}
        self.audit_cursor = audit_cursor
        self.last_finding_origins = []
        self.last_atomicity_origins = []
        self.last_qualifications = []
        self.recurrence_repair_used = False
        self.repair_recurring_meaning = False
        self.exclusion_repair_used = False
        self.contested_exclusion = None

    def _track_revisions(self, review):
        """Follow validated edit addresses; wording and semantic judgments stay with the model."""
        for index in range(self.audit_cursor, len(review.plan_audits)):
            record = review.plan_audits[index]
            if 'introduction_meaning_resolution' in record:
                record = record['introduction_meaning_resolution']
                if record.get('status') != 'protocol_validated':
                    continue
            lineage = record.get('meaning_lineage')
            if lineage is None:
                continue
            origins = {}
            for current, previous in lineage.items():
                inherited = set()
                for address in previous:
                    inherited.update(self.meaning_origins.get(address, {address}))
                origins[current] = inherited or {f'addition-{index}:{current}'}
            self.meaning_origins = origins
        self.audit_cursor = len(review.plan_audits)

    def allow_repair(self, values, verdict, review, *, attempt: int, resolution=None) -> bool:
        self._track_revisions(review)
        # This is called only AFTER the independent verdict passes binding.
        # Different phrasing of a reason is not a new source-owned finding.
        # Several independently reviewed assertions can share a complete source
        # passage. Their ordinal IDs can change after a split or merge, so use
        # the bound assertion text to recognize it across review rounds.
        by_part = {d['part_id']: {m['meaning'] for m in d['required_meanings']} for d in values}
        signatures, novel, finding_origins = [], [], []
        revised_known_target = False
        qualifications = []
        for i, finding in enumerate(verdict.findings):
            key = (finding.kind, finding.issue_type, finding.part_id, normalize_quote(finding.source_quote))
            target = finding.current_meaning
            origins = self.meaning_origins.get(finding.meaning_id, {finding.meaning_id})
            finding_origins.append(sorted(origins))
            siblings = by_part[finding.part_id] - {target}
            prior = self.seen_findings.setdefault(key, [])
            if finding.kind == 'meaning' and finding.issue_type == 'missing_qualification':
                qualifications.append((key, origins, target, finding.reason))
            if len(verdict.findings) == 1 and finding.issue_type != 'unspecified':
                revised_known_target = (any(origins & old_origins for old_origins, _, _ in prior)
                                        and all(target != old for _, old, _ in prior))
            # Detect a renumbered assertion by text and an in-place rewrite by
            # address. A reused address can identify a different assertion if
            # both assertions coexisted in one draft.
            if finding.issue_type != 'unspecified' and all(
                    target != old and (origins.isdisjoint(old_origins)
                                       or target in old_siblings or old in siblings)
                    for old_origins, old, old_siblings in prior):
                novel.append(i)
            prior.append((origins, target, siblings))
            signatures.append((*key, target))
        digest = selection_digest(review, values)
        state = digest, tuple(sorted(set(signatures)))
        repeated = state in self.rejected_candidates
        self.rejected_candidates.add(state)
        origins_now = {origin for group in finding_origins for origin in group}
        # A changed assertion can regress after a different correction, or be
        # the last remaining unsupported claim after another finding is fixed.
        previous = self.last_finding_origins
        intervening = bool(previous) and all(origins_now.isdisjoint(group) for group in previous)
        narrowed = (len(verdict.findings) == 1 and verdict.findings[0].issue_type == 'unsupported_assertion'
                    and any(origins_now == group for group in previous)
                    and any(group - {''} and origins_now.isdisjoint(group) for group in previous))
        fresh_gap = (len(verdict.findings) == 1 and len(qualifications) == 1 and
                     any(_changed_qualification(prior, qualifications[0]) for prior in self.last_qualifications))
        self.last_qualifications = qualifications
        recurrence = (len(verdict.findings) == 1 and verdict.findings[0].kind == 'meaning'
                      and revised_known_target and not novel and (intervening or narrowed or fresh_gap)
                      and not self.recurrence_repair_used)
        # A split can introduce new wording on a previously edited assertion.
        # Permit one targeted re-authoring after an intervening independent
        # objection, even if the reviewer quotes the defect without a type.
        if (len(verdict.findings) == 1 and verdict.repair_scope == 'meanings' and intervening
                and not self.recurrence_repair_used and _quoted_wording(verdict.findings[0])):
            recurrence = any(origins_now & old_origins and old != target
                for old_key, entries in self.seen_findings.items() if old_key[2] == finding.part_id
                for old_origins, old, _ in entries)
        from .introduction_basis_clarification import shared_basis_findings
        split_basis = (not self.recurrence_repair_used and len(origins_now) == 1
            and all(set(group) == origins_now for group in finding_origins)
            and origins_now in self.last_atomicity_origins
            and shared_basis_findings([f.model_dump() for f in verdict.findings]))
        self.last_atomicity_origins = [set(group) for f,group in zip(verdict.findings, finding_origins)
                                      if f.issue_type == 'atomicity' and f.kind == 'meaning']
        self.last_finding_origins = [set(group) for group in finding_origins]
        round_number = attempt + 1
        self.contested_exclusion = None
        if round_number >= MAX_SEMANTIC_REVIEWS:
            reason = 'semantic_review_budget_exhausted'
        elif (repeated and not self.exclusion_repair_used and
              (disposition := _rejected_exclusion(values, verdict, resolution))):
            self.exclusion_repair_used = True
            self.contested_exclusion = disposition
            reason = 'reviewer_rejected_specific_exclusion'
        elif repeated:
            reason = 'unchanged_rejected_candidate_and_findings'
        elif round_number < BASE_SEMANTIC_REVIEWS:
            reason = 'standard_repair_budget'
        elif novel:
            reason = 'new_bound_source_findings'
        elif split_basis:
            reason = 'split_assertions_with_uncertain_basis'
            self.recurrence_repair_used = True
        elif recurrence:
            reason = 'isolated_recurring_meaning'
            self.recurrence_repair_used = True
        else:
            reason = 'no_new_bound_source_findings'
        allowed = reason in {'standard_repair_budget', 'new_bound_source_findings', 'isolated_recurring_meaning',
                             'split_assertions_with_uncertain_basis',
                             'reviewer_rejected_specific_exclusion'}
        self.repair_recurring_meaning = reason == 'isolated_recurring_meaning'
        if round_number >= BASE_SEMANTIC_REVIEWS or repeated:
            review.plan_audits.append({'introduction_recovery_budget': dict(
                review_round=round_number, maximum_semantic_reviews=MAX_SEMANTIC_REVIEWS,
                candidate_digest=digest, novel_finding_indices=novel,
                finding_origin_ids=finding_origins,
                repair_allowed=allowed, reason=reason, semantic_approval=False)})
        return allowed


def _rejected_exclusion(values, verdict, resolution):
    """Match a fresh reviewer's explicit objection to an unchanged, previously excluded assertion."""
    ref = verdict.rejected_exclusion_id
    if (not ref or verdict.repair_scope != 'meanings' or len(verdict.findings) != 1 or not resolution
            or resolution.get('decisions_before') != values):
        return None
    current = verdict.findings[0]
    if current.kind != 'included_part' or current.issue_type != 'new_assertion':
        return None
    prior = next((f for f in resolution['findings'] if f['finding_id'] == ref), None)
    if (not prior or prior['kind'] != current.kind or prior['issue_type'] != current.issue_type
            or prior['part_id'] != current.part_id
            or normalize_quote(prior['source_quote']) != normalize_quote(current.source_quote)):
        return None
    return next((d for d in resolution['finding_dispositions'] if d['finding_id'] == ref
                 and d['action'] == 'outside_selected_scope' and d['classification'] == 'new_assertion'), None)
