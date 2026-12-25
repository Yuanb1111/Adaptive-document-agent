"""Require a specialist decision and a fresh full review after a new material omission."""
from pydantic import Field

from adaptive_document_agent.agent.decision_disclosures import PointChange,ScopedPatch,_restore_templates
from adaptive_document_agent.models.decision import (
    Copy,DecisionPoint,Disclosure,PassageLink,QualitativeDisclosure,read_focus,
)
from adaptive_document_agent.services.decision_compiler import compile_record,source_pages
from adaptive_document_agent.services.decision_evidence import checked_edition,digest
from adaptive_document_agent.services.decision_references import TOKEN,points,reference_book
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed
from adaptive_document_agent.services.presentation_language import resolve_language
from .budget import TERRA,BudgetStop
from .escalation import experiment
from .finish import export_candidate,fit_copy
from .live import load,save
from .meter import write_report
from .reader_copy import copy_problem
from .reconsider import ParagraphAssessment,arguments,issue_context,validate_support
from .refinement import remove_unit_echoes
from .research import RULES
from .thesis import receipt


class AdditionalCondition(Closed):
    page: int = Field(ge=1)
    owner: int = Field(ge=1)
    disclosure: Copy
    heading: str = Field(min_length=2,pattern=r"^[^0-9\[\]\n;；:]+$")
    text: str = Field(min_length=5,pattern=r"^(?:[^0-9\[\];；؛:\n]|\[\[[a-zA-Z0-9_-]+\]\])+[.!?。！？]$")
    passages: list[str] = Field(min_length=1,max_length=5)


def issue_packet(result,draft,record,data,assessment):
    paragraphs = validate_support(data,assessment)
    pages = source_pages(result)
    spans = {}
    for key,item in paragraphs.items():
        n,quote = item["page"],item["quote"]
        if pages[n].count(quote)!=1:
            raise ValueError("A paragraph needs a unique physical location")
        start = pages[n].index(quote)
        for k,v in reference_book({},{n:pages[n]},calendar_refs=True).items():
            if start<=v["start"] and v["end"]<=start+len(quote):
                spans[k] = dict(display=v["display"],paragraph=key,
                                context=pages[n][max(start,v["start"]-42):v["end"]+42])
    allowed = {n:draft.pages[n-1].model_dump() for n in data["issue"]["authored_pages"]
               if 0<n<=len(draft.pages) and 0<len(getattr(draft.pages[n-1],"points",[]))<4}
    if not allowed:
        raise ValueError("Consider a revised financial section before adding another condition")
    return dict(language=resolve_language(result.profile).language,question=data["question"],
                correction=data["issue"]["correction"],assessment=assessment.model_dump(),
                allowed_pages=allowed,topics={i:t["topic"] for i,t in enumerate(record["focus"]["topics"],1)},
                paragraphs=paragraphs,values=spans)


def compile_condition(session,context,packet,answer):
    result,checkpoint,original,rows,review = context[:5]
    record = checkpoint["record"]
    draft = original.model_copy(deep=True)
    _restore_templates(draft,record)
    ids = list(dict.fromkeys(TOKEN.findall(answer.text)))
    if (answer.page not in packet["allowed_pages"] or answer.owner not in packet["topics"]
            or len(set(answer.passages))!=len(answer.passages)
            or not set(answer.passages)<=packet["paragraphs"].keys()
            or not set(ids)<=packet["values"].keys()
            or any(packet["values"][k]["paragraph"] not in answer.passages for k in ids)):
        raise ValueError("The condition must use a named location, original agenda and confirmed source blocks")
    sources = sorted({packet["paragraphs"][k]["page"] for k in answer.passages})
    focus = read_focus(record["focus"])
    topic = focus.topics[answer.owner-1]
    topic.source_pages = sorted(set(topic.source_pages)|set(sources))
    focus.disclosures.append(QualitativeDisclosure(kind="qualitative",topic=answer.disclosure,source_pages=sources))
    number = len(focus.disclosures)
    topic.disclosures.append(number)
    if ids:
        focus.disclosures.append(Disclosure(topic=answer.heading,series=[],references=ids))
        topic.disclosures.append(len(focus.disclosures))
    focus = read_focus(focus.model_dump())
    changes = []
    for key,point in points(draft):
        cells = record["numeric_bindings"].get(key,{}).get("cells",[])
        displays = {c["reference"]:c["display"] for c in cells if c.get("reference")}
        corrected = remove_unit_echoes(point.text,displays)
        if point.text!=corrected:
            page,j = map(int,key.split("."))
            if not any(f.severity=="minor" and page in f.authored_pages for f in review.findings):
                raise ValueError("Unexpected correction outside the reviewed scope")
            point.text = corrected
            changes.append(PointChange(page=page,point=j,replacement=point))
    point = DecisionPoint(heading=answer.heading,text=answer.text,context_pages=sources,
                          passages=[PassageLink(disclosure=number,passage=k) for k in answer.passages])
    page = draft.pages[answer.page-1]
    page.points.append(point)
    changes.append(PointChange(page=answer.page,point=len(page.points),replacement=point))
    patch = ScopedPatch(parent=checkpoint["checksum"],verdict=digest(review.model_dump()),points=changes,exhibits=[])
    revised = compile_record(result,draft,rows,set(record["pages"])|set(sources),focus=focus,
        reused=True,revision=(record,review,patch),fit=lambda fields:fit_copy(session,fields))
    for section in revised["record"]["draft"]["pages"]:
        for p in section.get("points",[]):
            if problem:=copy_problem(p["text"]):
                raise ValueError(problem)
    return revised


def run(args):
    context = issue_context(args)
    result,checkpoint,draft,_,_,lineage,data,summary = context
    prior,answer = receipt(args.directory,args.check,result.document.sha256,"crosscheck",
                           TERRA,ParagraphAssessment,pin=args.check_pin)
    if (any(prior.get(k)!=v for k,v in summary.items())
            or digest(load(args.directory/args.check/"issue_evidence.json"))!=digest(data)):
        raise BudgetStop("The independent follow-up no longer matches its evidence")
    packet = issue_packet(result,draft,checkpoint["record"],data,answer)
    lineage.extend(load(args.directory/args.check/"llm_usage.json"))
    session = experiment(args,result)
    summary.update(followup=args.check,followup_pin=args.check_pin,verified_export=False)
    try:
        save(session.output/"judgment_input.json",packet)
        print("Evaluating the open decision condition using the confirmed paragraphs",flush=True)
        decision = session.ask("thesis",AdditionalCondition,RULES+
            "Resolve this investment question in one additional visible decision point on an allowed page. "
            "Select its owner by topic number. Give a specific disclosure name and a shorter distinct heading. "
            "Use the strongest observed vs assumed evidence if available. Attribute management assumptions, "
            "all material limits and the reason for any temporary distortion. State what must be verified "
            "before commitment. Never equate a balance change with a flow. No new calculations. "
            "Use [[ID]] for every numeric amount or year from values, without extra currency or scale. "
            "Cite only the directly necessary paragraph IDs, including every used token's own paragraph. "
            "Keep the text natural, concrete and under 360 English characters. Use short sentences.",packet,7400)
        candidate = compile_condition(session,context,packet,decision)
        save(session.output/"compiled.json",candidate)
        result.llm_usage = lineage+list(session.usage)
        session.review(result,candidate)
        checked_edition(result)
        save(session.output/"model_lineage.json",result.llm_usage)
        summary["independent_semantic_review"] = True
        export_candidate(result,args.source.read_bytes(),session.output,summary)
        print("Supplemental decision verified and exported",flush=True)
    except Exception as exc:
        summary["error_type"] = type(exc).__name__
        raise
    finally:
        save(session.output/"run_summary.json",summary)
        write_report(session.ledger,args.directory/"budget.json")


if __name__=="__main__":
    p = arguments()
    p.add_argument("--check",required=True)
    p.add_argument("--check-pin",required=True)
    run(p.parse_args())
