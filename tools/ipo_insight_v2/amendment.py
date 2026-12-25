"""Reassemble a new manuscript from verified, role-specific decisions. No approval is inherited."""
import re

from adaptive_document_agent.agent.decision_disclosures import (
    ExhibitChange, PointChange, ScopedPatch, _restore_templates,
)
from adaptive_document_agent.agent.decision_findings import FindingEvidence, extend_agenda
from adaptive_document_agent.models.decision import (
    DecisionDraft, DecisionPage, Disclosure, Exhibit, Measure, PassageLink, QualitativeDisclosure, read_focus,
)
from adaptive_document_agent.services.decision_compiler import compile_record, source_pages
from adaptive_document_agent.services.decision_evidence import digest, quoted_figures
from adaptive_document_agent.services.decision_references import TOKEN, expand, points, reference_book
from adaptive_document_agent.services.decision_passages import passage_directory
from .budget import LUNA, BudgetStop
from .live import compact, load
from .reader_copy import copy_packet, copy_problem, load_case
from .thesis import receipt


def inputs(args):
    case = load_case(args)
    result,checkpoint = case[:2]
    schema,scope = copy_packet(*case)
    summary,edits = receipt(args.directory,args.editor,result.document.sha256,"editor",
                            LUNA,schema,pin=args.editor_checksum)
    if (summary["parent"]!=args.parent or summary["terra"]!=args.terra or summary["sol"]!=args.sol
            or summary["scope"]!=digest(scope) or summary["checkpoint"]!=checkpoint["checksum"]
            or compact(load(args.directory/args.editor/"reader_evidence.json"))!=compact(scope)):
        raise BudgetStop("The writing request no longer matches the verified evidence")
    return case,scope,edits


def _tables(draft, sol, review):
    changes = []
    selected = {n for f in review.findings if f.severity=="major" for n in f.authored_pages}
    for n in sorted(selected):
        original = draft.pages[n-1]
        if not isinstance(original,Exhibit) or original.layout!="table":
            continue
        new = getattr(sol,f"table{n}")
        labels = [Measure(series=m.series,label=m.label,mark="bar") for m in new.measures]
        page = Exhibit(layout="paired_table" if len(labels)>6 else "table",measures=labels,
                       title=new.title,takeaway=new.takeaway,implication=new.implication,
                       context_pages=original.context_pages)
        changes.append(ExhibitChange(page=n,replacement=page))
        draft.pages[n-1] = page
    for i,headline in [(0,sol.opening),(-1,sol.closing)]:
        page = draft.pages[i]
        if not isinstance(page,DecisionPage):
            raise ValueError("The thesis requires a narrative opening and conclusion")
        page.title,page.takeaway = headline.title,headline.takeaway
    return changes


def _body(draft, scope, edits, book, paragraphs, focus):
    changes = {}
    for key,pt in points(draft):
        tag = "point"+key.replace(".","_")
        if tag not in scope["required_changes"]:
            continue
        e = getattr(edits,tag)
        entry = scope["required_changes"][tag]
        if not set(entry["mandatory"])<=set(TOKEN.findall(e.text)):
            raise ValueError(f"A required literal is missing at {tag}")
        pt.heading,pt.text = e.heading,e.text
        _,_,proofs = expand(e.text,set(entry["sources"]),book,strict=True)
        extra = [c["page"] for c in proofs]
        for ident in e.additional_paragraphs:
            if ident not in entry["paragraph_choices"] or ident not in paragraphs:
                raise ValueError(f"Unknown cited paragraph {ident} on {tag}")
            if any(a.passage==ident for a in pt.passages):
                continue
            page = paragraphs[ident]["page"]
            owners = {a.disclosure for a in pt.passages
                      if page in focus.disclosures[a.disclosure-1].source_pages}
            if len(owners)!=1:
                raise ValueError(f"Ambiguous additional paragraph at {tag}")
            pt.passages.append(PassageLink(disclosure=next(iter(owners)),passage=ident))
            extra.append(page)
        pt.context_pages = list(dict.fromkeys([*pt.context_pages,*extra]))
        i,j = map(int,key.split("."))
        changes[tag] = PointChange(page=i,point=j,replacement=pt)
    return changes


def _evidence(record, review, edits, changes, tables, rows, book, paragraphs):
    prior = {c.get("reference") or c.get("observation")
             for b in record["numeric_bindings"].values() for c in b["cells"]}
    original = {m["series"] for x in record["draft"]["pages"] for m in x.get("measures",())}
    additions = []
    for i,f in enumerate(review.findings,1):
        if f.severity!="major" or f.category!="material_omission":
            continue
        name = f"finding{i}"
        owner = getattr(edits,name)
        selected = {m.series for change in tables if change.page in f.authored_pages
                    for m in change.replacement.measures
                    if set(rows[m.series].pages).intersection(f.physical_sources)}
        tokens = {token for c in changes.values() if c.page in f.authored_pages
                  for token in TOKEN.findall(c.replacement.text) if book[token]["page"] in f.physical_sources}
        ids,refs = sorted(selected-original),sorted(tokens-prior)
        if ids or refs:
            added = Disclosure(topic=owner.topic,series=ids,references=refs)
        else:
            if (owner.point not in changes or owner.paragraph not in paragraphs
                    or changes[owner.point].page not in f.authored_pages
                    or paragraphs[owner.paragraph]["page"] not in f.physical_sources):
                raise ValueError(f"No new quantitative evidence or verified paragraph for {name}")
            position = len(record["focus"]["disclosures"])+len(additions)+1
            point = changes[owner.point].replacement
            point.passages.append(PassageLink(disclosure=position,passage=owner.paragraph))
            page = paragraphs[owner.paragraph]["page"]
            if page not in point.context_pages:
                point.context_pages.append(page)
            added = QualitativeDisclosure(kind="qualitative",topic=owner.topic,source_pages=[page])
        additions.append(FindingEvidence(finding=i,topic=owner.owner,evidence=added))
    return additions


def compile_candidate(case, scope, edits, fit=None):
    result,parent,original,rows,review,terra,sol = case
    record = parent["record"]
    draft = original.model_copy(deep=True)
    _restore_templates(draft,record)
    pages = source_pages(result)
    focus = read_focus(record["focus"])
    paragraphs = passage_directory(result,focus)
    eligible = set(scope["physical_pages"])
    book = reference_book(quoted_figures(result,eligible),{n:pages[n] for n in eligible},calendar_refs=True)
    tables = _tables(draft,sol,review)
    changes = _body(draft,scope,edits,book,paragraphs,focus)
    additions = _evidence(record,review,edits,changes,tables,rows,book,paragraphs)
    patch = ScopedPatch(parent=parent["checksum"],verdict=digest(review.model_dump()),points=list(changes.values()),
                        exhibits=tables,additions=additions)
    amended = read_focus(extend_agenda(record,review,patch,rows,book,pages))
    proposed = DecisionDraft.model_validate(draft.model_dump())
    new = compile_record(result,proposed,rows,set(record['pages'])|eligible,focus=amended,fit=fit,
                         reused=True,revision=(record,review,patch))
    for page in new["record"]["draft"]["pages"]:
        for pt in page.get("points",[]):
            if issue:=copy_problem(pt["text"]):
                raise ValueError(f"Reader copy issue for {pt['heading']}: {issue}")
    return new
