"""Bind each material omission to additional visible evidence before re-review."""
from copy import deepcopy

from pydantic import Field

from adaptive_document_agent.models.decision import (
    Disclosure, QualitativeDisclosure, ReaderCopy,
)
from adaptive_document_agent.services.decision_references import TOKEN


class FindingEvidence(ReaderCopy):
    finding: int = Field(ge=1,description='One-based material omission in the complete findings list.')
    topic: int = Field(ge=1,description='One-based index in the original preflight topics.')
    evidence: Disclosure | QualitativeDisclosure


def repair_sources(record,review,pages):
    """A rejection may suggest new pages. Verify them before using them in a new draft."""
    known = set(record['pages'])
    requested = set()
    for finding in review.findings:
        if finding.severity not in ('major','minor'):
            continue
        sources = set(finding.physical_sources)
        if (not sources or len(sources)!=len(finding.physical_sources)
                or not sources<=pages.keys() or any(n<1 or not pages[n].strip() for n in sources)
                or (sources-known and (finding.severity!='major' or finding.category!='material_omission'))):
            raise ValueError('Unverified physical source in a finding.')
        requested.update(sources-known)
    return requested


def _balance_companions(exhibit, rows, sources, original):
    """A dated comparison can straddle pages. Only admit a row from a table
    already represented in this exact exhibit, adjacent to a cited balance.
    """
    if exhibit.layout not in ('balances', 'annual_and_balances'):
        return set()
    from adaptive_document_agent.services.decision_balances import split_rows
    _, balances = split_rows(exhibit, rows)
    cited = {p for m in balances for p in rows[m.series].pages if p in sources}
    tables = {rows[m['series']].observations[-1].table_id for m in original.get('measures', [])}
    return {m.series for m in balances
            if rows[m.series].observations[-1].table_id in tables
            and any(abs(p-q)==1 for p in rows[m.series].pages for q in cited)}


def extend_agenda(record,review,patch,rows,book,pages):
    """Use the original authored positions, before undoing or recomputing continuations."""
    omissions = {i:f for i,f in enumerate(review.findings,1)
                 if f.severity=='major' and f.category=='material_omission'}
    if {item.finding for item in patch.additions}!=set(omissions):
        raise ValueError('Each major material omission must have an evidence addition.')
    requested = repair_sources(record,review,pages)
    pending = {i:requested.intersection(f.physical_sources) for i,f in omissions.items()}
    scope = deepcopy(record['focus'])
    legacy_ids = {cell.get('reference') or cell.get('observation')
                  for binding in record['numeric_bindings'].values() for cell in binding['cells']}
    legacy_series = {m['series'] for p in record['draft']['pages'] for m in p.get('measures',())}
    for item in patch.additions:
        finding = omissions[item.finding]
        sources = set(finding.physical_sources)
        if not 1<=item.topic<=len(scope.get('topics',())):
            raise ValueError('Unverified source or unknown agenda topic in a finding.')
        owner = scope['topics'][item.topic-1]
        edits = [e.replacement for e in patch.points if e.page in finding.authored_pages]
        exhibits = [e.replacement for e in patch.exhibits if e.page in finding.authored_pages]
        addition = item.evidence
        new_id = len(scope['disclosures'])+1
        if isinstance(addition,Disclosure):
            series = {m.series for e in exhibits for m in e.measures}
            refs = {key for p in edits for key in TOKEN.findall(p.text)}
            companions = set()
            for edit in patch.exhibits:
                if edit.page in finding.authored_pages and all(m.series in rows for m in edit.replacement.measures):
                    companions.update(_balance_companions(
                        edit.replacement, rows, sources, record['draft']['pages'][edit.page-1]))
            if (not set(addition.series)<=series or not set(addition.references)<=refs
                    or any(k not in rows or (not sources.intersection(rows[k].pages) and k not in companions)
                           for k in addition.series)
                    or any(k not in book or book[k]['page'] not in sources for k in addition.references)):
                raise ValueError('An omission must be corrected at its cited page with the stated evidence.')
            if not (set(addition.series)-legacy_series or set(addition.references)-legacy_ids):
                raise ValueError('The correction must add new visible evidence.')
            verified = {n for k in set(addition.series)-legacy_series for n in rows[k].pages}
            verified.update(book[k]['page'] for k in set(addition.references)-legacy_ids)
            if not verified.intersection(sources):
                raise ValueError('A companion row alone cannot resolve a finding.')
        else:
            if (not set(addition.source_pages)<=sources or
                    not any(link.disclosure==new_id for p in edits for link in p.passages)):
                raise ValueError('A qualitative omission needs a new paragraph at the cited location.')
            owner['source_pages']=sorted(set(owner['source_pages']) | set(addition.source_pages))
            verified = set(addition.source_pages)
        newly_bound = requested & sources & verified
        pending[item.finding].difference_update(newly_bound)
        if newly_bound:
            owner['source_pages']=sorted(set(owner['source_pages']) | newly_bound)
        owner['disclosures'].append(new_id)
        scope['disclosures'].append(addition.model_dump())
    if any(pending.values()):
        raise ValueError('Each newly requested page needs additional visible evidence at the affected location.')
    return scope
