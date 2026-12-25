"""Add a missing visible qualification to an already cited source, followed by a new full review."""
from hashlib import sha256
import re
from typing import Literal

from pydantic import Field,create_model

from adaptive_document_agent.agent.decision_disclosures import (
    PointChange, ScopedPatch, revise_disclosures,
)
from adaptive_document_agent.agent.decision_findings import FindingEvidence
from adaptive_document_agent.models.decision import (
    PassageLink, QualitativeDisclosure, SemanticReview,
)
from adaptive_document_agent.services.decision_compiler import restore
from adaptive_document_agent.services.decision_evidence import digest
from adaptive_document_agent.services.decision_literals import TOKEN
from adaptive_document_agent.services.decision_references import points
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed
from adaptive_document_agent.services.presentation_language import resolve_language
from .budget import LUNA, BudgetStop
from .live import load
from .reader_copy import copy_problem
from .research import RULES


def qualification_pin(folder):
    return digest({name:sha256((folder/name).read_bytes()).hexdigest() for name in
                   ("run_summary.json","compiled.json","review_verdict.json","calls.json")})


def verify_verdict(session, parent, run, pin, *, models=(LUNA,)):
    if not re.fullmatch(r"B-[A-Za-z0-9_-]+",run):
        raise BudgetStop("Invalid revision run")
    folder = session.directory/run
    if not pin or qualification_pin(folder)!=pin or load(folder/"compiled.json")!=parent:
        raise BudgetStop("Changed proposal or review verdict")
    summary = load(folder/"run_summary.json")
    verdict = load(folder/"review_verdict.json")
    calls = load(folder/"calls.json")
    entries = [e for e in session.ledger.report()["entries"] if e["run"]==run]
    if (summary["complete"] or summary["source"]!=session.ledger.document or not calls or not entries
            or any(e["state"]!="settled" or e["arm"]!="B" for e in entries)
            or {e["model"] for e in entries}!=set(models) or {c["model"] for c in calls}!=set(models)
            or any(sum(e[k] for e in entries if e["model"]==model)!=
                   sum(1 if k=="requests" else c[k] for c in calls if c["model"]==model)
                   for k in ("requests","inputs","outputs") for model in models)
            or calls[-1]["operation"]!="SemanticReview" or calls[-1]["model"]!=LUNA
            or calls[-1]["http_status"]!=200 or calls[-1]["state"] not in ("received","validated")
            or verdict["operation"]!="SemanticReview" or verdict["source_sha256"]!=summary["source"]
            or verdict["parent"]!=parent["checksum"]):
        raise BudgetStop("Missing original paid review")
    return SemanticReview.model_validate(verdict["proposal"])


def verify_rejection(session, parent, run, pin):
    review = verify_verdict(session,parent,run,pin)
    if review.accepted or any(f.severity=="critical" for f in review.findings):
        raise ValueError("Only rejected, noncritical issues can use a targeted correction")
    return review


def eligible_points(draft, record, finding):
    """Only an existing direct citation on the same affected page can gain a qualification."""
    allowed = {}
    for key,pt in points(draft):
        if int(key.split('.')[0]) not in finding.authored_pages:
            continue
        for link in record.get("qualitative_bindings",{}).get(key,[]):
            if link["page"] not in finding.physical_sources:
                continue
            for owner,topic in enumerate(record["focus"]["topics"],1):
                if link["disclosure"] in topic["disclosures"]:
                    name = f"point{key.replace('.','_')}_{link['passage']}_t{owner}"
                    allowed[name] = dict(key=key,paragraph=link["passage"],topic=owner,
                        source=link["page"],quote=link["quote"],heading=pt.heading,
                        template=record["templates"].get(key,pt.text))
    return allowed


def add_qualification(session,result,parent,run,pin,fit):
    review = verify_rejection(session,parent,run,pin)
    draft,_,record = restore(result,parent)
    unresolved = {i:f for i,f in enumerate(review.findings,1) if f.severity in ("major","minor")}
    if len(unresolved)!=1:
        raise ValueError("An isolated source qualification needs one localized finding")
    index,finding = next(iter(unresolved.items()))
    allowed = eligible_points(draft,record,finding)
    if not allowed or finding.category!="material_omission" or finding.severity!="major":
        raise ValueError("No existing source paragraph to support this specific amendment")
    schema = create_model("VisibleQualification",__base__=Closed,
        support=(Literal[tuple(allowed)],...),topic=(str,Field(min_length=3)),
        heading=(str,Field(min_length=1,pattern=r"^[^0-9\[\]\n]+$")),
        text=(str,Field(pattern=r"^(?:[^0-9\[\]();；؛:\n]|\[\[[a-zA-Z0-9_-]+\]\])+[.!?。！？]$")))
    data = dict(language=resolve_language(result.profile).language,
        issue=finding.model_dump(),options=allowed,neighbours=[
            record['draft']['pages'][n-1] for n in finding.authored_pages])
    answer = session.ask("editor",schema,RULES+
        "Choose one support key with the exact substantive paragraph that establishes the missing "
        "qualification. Correct only that point. Preserve each [[ID]] in its template in the same order. "
        "Use a short descriptive heading. Write a compact visible statement of the comparison AND "
        "the specific missing qualification, including scope, exceptions and what cannot be disaggregated. "
        "Captions already show the amounts. Use the correct terms from the note. No new figures or dates. "
        "Keep it under 235 English characters if practical. Give the new disclosure a distinct topic.",
        data,5200)
    choice = allowed[answer.support]
    if TOKEN.findall(answer.text)!=TOKEN.findall(choice["template"]) or copy_problem(answer.text):
        raise ValueError("The qualification changed a bound number or introduced editorial text")
    point = dict(points(draft))[choice["key"]].model_copy(deep=True)
    point.heading,point.text = answer.heading,answer.text
    number = len(record["focus"]["disclosures"])+1
    point.passages.append(PassageLink(disclosure=number,passage=choice["paragraph"]))
    n,j = map(int,choice["key"].split("."))
    patch = ScopedPatch(parent=parent["checksum"],verdict=digest(review.model_dump()),
        points=[PointChange(page=n,point=j,replacement=point)],exhibits=[],
        additions=[FindingEvidence(finding=index,topic=choice['topic'],evidence=QualitativeDisclosure(
            kind="qualitative",topic=answer.topic,source_pages=[choice['source']]))])
    return revise_disclosures(result,parent,review,patch,fit=fit)
