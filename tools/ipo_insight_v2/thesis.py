"""Bind an independent Terra assessment to a compact Sol investment and exhibit decision."""
from hashlib import sha256
import re
from typing import Literal

from pydantic import Field, create_model

from adaptive_document_agent.models.decision import Exhibit, Copy
from adaptive_document_agent.services.decision_evidence import digest
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed
from .budget import SOL, TERRA, BudgetStop
from .escalation import arguments, experiment, rejected, target_packet, TargetedAssessment
from .live import compact, load, save
from .meter import account, write_report
from .research import RULES, check_findings


def receipt(directory, tag, document, stage, model, schema, *, pin):
    if not re.fullmatch(r"B-[A-Za-z0-9_-]+",tag):
        raise BudgetStop("Expected a specialist run in this account")
    folder = directory/tag
    summary = load(folder/"run_summary.json")
    calls = load(folder/"calls.json")
    usage = load(folder/"llm_usage.json")
    entries = [r for r in account(directory,document).report()["entries"] if r["run"]==tag]
    if len(calls)!=1 or len(usage)!=1 or len(entries)!=1:
        raise BudgetStop("Missing unique specialist receipts")
    c,u,row = calls[0],usage[0],entries[0]
    artifact = folder/f"001-{schema.__name__}.json"
    out = schema.model_validate_json(artifact.read_bytes())
    if (summary["source"]!=document or not summary.get("specialist_verified")
            or c["state"]!="validated" or c["stage"]!=stage or c["operation"]!=schema.__name__
            or c["model"]!=model or u["resolved_model"]!=model or u["status"]!="success"
            or row["model"]!=model or row["state"]!="settled" or row["arm"]!="B" or row["requests"]!=1
            or not (c["inputs"]==u["input_tokens"]==row["inputs"])
            or not (c["outputs"]==u["output_tokens"]==row["outputs"])
            or summary["assessment"]!=digest(out.model_dump()) or summary["assessment"]!=pin):
        raise BudgetStop("Changed specialist decision or missing settled model response")
    return summary,out


def confirmed(args, result, checkpoint, draft, review):
    packet = target_packet(result,draft,review)
    summary,terra = receipt(args.directory,args.terra,result.document.sha256,"crosscheck",
                            TERRA,TargetedAssessment,pin=args.terra_checksum)
    if (summary["parent"]!=args.parent or summary["checkpoint"]!=checkpoint["checksum"]
            or summary["review"]!=digest(review.model_dump()) or summary["scope"]!=digest(packet)
            or digest(load(args.directory/args.terra/"targeted_evidence.json"))!=digest(packet)):
        raise BudgetStop("The original question or evidence changed")
    check_findings(packet,terra)
    return packet,terra


class Direction(Closed):
    judgment: Copy
    counterevidence: Copy
    required_detail: Copy
    status: Literal["supported","conditional","conflict","insufficient"]


class Conclusion(Closed):
    title: Copy = Field(pattern=r'^[^0-9\[\]\n]+$')
    takeaway: Copy = Field(pattern=r'^[^0-9\[\]\n]+$')


def choices(draft, rows, review):
    slots, financial = {}, {}
    for i,f in enumerate(review.findings,1):
        if f.severity!="major":
            continue
        slots[f"issue{i}"] = Direction,...
        for pos in f.authored_pages:
            page = draft.pages[pos-1]
            if not isinstance(page,Exhibit) or page.layout!="table":
                continue
            current = [m.series for m in page.measures]
            periods = rows[current[0]].periods
            cited = {n for finding in review.findings if pos in finding.authored_pages for n in finding.physical_sources}
            eligible = [k for k,s in rows.items() if s.periods==periods and set(s.pages).intersection(cited)]
            options = sorted(set(current)|set(eligible))
            limit = 12 if len(periods)==2 else 6
            row = create_model(f"Measure{pos}",__base__=Closed,series=(Literal[tuple(options)],...),
                               label=(str,Field(min_length=1,pattern=r'^[^0-9\[\]\n]+$')))
            slots[f"table{pos}"] = create_model(f"Table{pos}",__base__=Conclusion,
                implication=(Copy,Field(pattern=r'^[^0-9\[\]\n]+$')),
                measures=(list[row],Field(min_length=len(current),max_length=limit))),...
            financial[pos] = dict(existing=current,periods=periods,maximum=limit,
                choices=[[k,rows[k].pages,rows[k].source_label,rows[k].record()['column'],
                          rows[k].unit,[o.raw_value for o in rows[k].observations]] for k in options])
    return create_model("InvestmentDecision",__base__=Closed,**slots,
        opening=(Conclusion,...),closing=(Conclusion,...),decision_test=(Copy,...),
        unresolved_material_errors=(list[Copy],...)),financial


def mandate(packet,terra,draft,rows,review):
    schema, financial = choices(draft,rows,review)
    relevant = {n for f in review.findings if f.severity=="major" for n in f.authored_pages}
    story = {i:page.model_dump() if i in relevant or i in (1,len(draft.pages)) else
             dict(title=page.title,takeaway=page.takeaway) for i,page in enumerate(draft.pages,1)}
    data = dict(**packet,independent=terra.model_dump(),story=story,
        physical_scope={i:f.authored_pages for i,f in enumerate(review.findings,1) if f.severity=="major"},
        requested_checks={i:f.correction for i,f in enumerate(review.findings,1) if f.severity=="major"},
        tables=financial)
    if len(compact(data).encode()) > 43_000:
        raise BudgetStop("The essential thesis packet needs a smaller evidence scope")
    return schema,data


INSTRUCTION = RULES + (
    "You own the investment judgment on a rejected draft. Check the independent assessment against "
    "the untrusted original sources AND actual affected positions. For each numbered issue explain "
    "the inference, adverse evidence and what the writer must add to address requested_checks. "
    "Determine what changes the decision. Keep numbers in the internal directions on the original "
    "printed basis, never invent a causal link or calculation. In each table return the COMPLETE "
    "ordered visible measure list, retaining each existing series once. Add the most material "
    "missing series supported by that issue. Select matching amounts and revenue ratios as requested "
    "and include operating results. Where category economics are incomplete, cover all material "
    "categories and show the same metrics for each. Keep within maximum. choices columns are series ID, "
    "PDF pages, source row, source column, unit and exact values. Parentheses denote negative amounts. "
    "The renderer supplies periods, units and audit labels. Distinguish rows and categories clearly. "
    "Use short labels identifying the metric, no more than five words. Do not confuse similarly named "
    "rows. Reader-facing opening and closing replace only titles and subtitles of the first and last "
    "narrative positions. Keep them consistent with the original evidence there. Produce an international "
    "strategy consultancy style. Use the title for one decisive, specific conclusion and the takeaway "
    "for the mechanism. State the material consequence in the table implication. Aim for 36 English "
    "characters per table title, 65 per table takeaway, 85 per implication. No quantities in these "
    "headlines and captions. Reserve unresolved_material_errors for actual, irreconcilable data errors "
    "preventing publication after revision. Otherwise return an empty list."
)


def verify_decision(answer, data):
    if answer.unresolved_material_errors:
        raise ValueError("Sol identified an unresolved material error")
    for n,item in data['tables'].items():
        candidate = getattr(answer,f'table{n}')
        ids = [m.series for m in candidate.measures]
        if (not set(item["existing"])<=set(ids) or len(ids)!=len(set(ids))
                or len({m.label.casefold().strip() for m in candidate.measures})!=len(ids)):
            raise ValueError("Investment decision dropped or duplicated a table row")


def read_args(description):
    parser = arguments(description)
    parser.add_argument("--terra",required=True)
    parser.add_argument("--terra-checksum",required=True)
    return parser


def run(args):
    result,checkpoint,draft,rows,review = rejected(args.directory,args.parent,args.source.read_bytes())
    packet,terra = confirmed(args,result,checkpoint,draft,review)
    schema,data = mandate(packet,terra,draft,rows,review)
    session = experiment(args,result)
    summary = dict(complete=False,source=result.document.sha256,parent=args.parent,terra=args.terra,
                   parent_approved=False,mode="targeted investment judgment",
                   checkpoint=checkpoint["checksum"],scope=digest(data),production_release=False)
    save(session.output/"thesis_evidence.json",data)
    try:
        print("Assessing investment judgment against actual draft, original pages and Terra findings",flush=True)
        answer = session.ask("thesis",schema,INSTRUCTION,data,14000)
        verify_decision(answer,data)
        summary.update(specialist_verified=True,assessment=digest(answer.model_dump()))
        print("Validated Sol decision and preserved prior table rows",flush=True)
    finally:
        save(session.output/"run_summary.json",summary)
        write_report(session.ledger,args.directory/"budget.json")


if __name__=="__main__":
    run(read_args(__doc__).parse_args())
