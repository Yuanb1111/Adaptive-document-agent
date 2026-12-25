"""Verify and publish an experimental three-model revision without promoting its failed parent."""
from hashlib import sha256
from typing import Literal

from pydantic import Field, create_model

from adaptive_document_agent.models.decision import Copy,FittedCopy
from adaptive_document_agent.services.decision_evidence import checked_edition,digest
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed
from .amendment import inputs,compile_candidate
from .budget import LUNA, SOL, TERRA, BudgetStop
from .escalation import experiment
from .evaluation import trace
from .live import load,save
from .meter import write_report
from .publication import export_checked,research_report
from .reader_copy import identify,arguments
from .research import RULES
from .source_audit import inspect_rows,require_source_matches


def fit_copy(session, pending):
    keys = list(pending)
    if not keys or len(keys)!=len(set(keys)):
        raise ValueError("Ambiguous text fitting request")
    fields = {f"item{i}":(Copy,...) for i in range(len(keys))}
    schema = create_model("FitReviewedFields",__base__=Closed,**fields)
    packet = {f"item{i}":item for i,item in enumerate(pending.values())}
    save(session.output/"fit_input.json",packet)
    response = session.ask("editor",schema,RULES+
        "Condense the supplied fields to fit native PowerPoint boxes. Keep the same language, "
        "reader-facing conclusion, scope and qualifications. If a template is given, return a "
        "shorter template with all [[IDs]] in exactly the original order. Never retype numbers. "
        "Do not add any numbers, dates, currency, scale, signs or parentheses. Labels and titles may "
        "be short phrases. A body sentence must be complete. Do not use semicolons. For a single "
        "title line aim for 30 characters. For a single takeaway line aim for 60. For a narrative "
        "body use at most 55 characters per line of visible text, allowing for the expanded figures. "
        "Where necessary compress into parallel pairs, retaining dates and units.",packet,8000)
    return FittedCopy(edits=[dict(field=k,text=getattr(response,f"item{i}")) for i,k in enumerate(keys)])


def _prior_usage(args):
    previous = []
    for tag,model in [(args.terra,TERRA),(args.sol,SOL),(args.editor,LUNA)]:
        usage, = load(args.directory/tag/"llm_usage.json")
        if usage["resolved_model"]!=model or usage["status"]!="success":
            raise BudgetStop("Incomplete three-model lineage")
        previous.append(usage)
    return previous


def authorize(session,args,case,scope,edits):
    result = case[0]
    print("Checking all disclosed measures and the revised narrative against original evidence",flush=True)
    checkpoint = compile_candidate(case,scope,edits,lambda fields:fit_copy(session,fields))
    if args.qualification:
        from .qualifications import add_qualification
        checkpoint = add_qualification(session,result,checkpoint,args.qualification,
                                       args.qualification_checksum,lambda fields:fit_copy(session,fields))
    save(session.output/"compiled.json",checkpoint)
    result.llm_usage = _prior_usage(args)+list(session.usage)
    session.review(result,checkpoint)
    checked_edition(result)
    if {x["resolved_model"] for x in result.llm_usage}!={LUNA,TERRA,SOL}:
        raise BudgetStop("Three verified model receipts are required")
    save(session.output/"model_lineage.json",result.llm_usage)
    return result


def export_candidate(result,raw,folder,summary):
    print("Rechecking financial evidence and exporting the full reviewed presentation",flush=True)
    result.report_markdown = research_report(result)
    (folder/"analysis_report.md").write_text(result.report_markdown,encoding="utf8")
    (folder/"analysis_data.json").write_text(result.model_dump_json(),encoding="utf8")
    summary.update(export_checked(result,raw,folder))
    (folder/"analysis_data.json").write_text(result.model_dump_json(),encoding="utf8")
    proof = trace(result,folder)
    save(folder/"evidence.json",proof)
    print("Locating every table row and bound narrative number or date in the original PDF",flush=True)
    audit = inspect_rows(raw,result)
    save(folder/"financial-rows.json",audit)
    require_source_matches(audit,proof)
    if proof["bound_units"]!=proof["required_units"] or not proof["verified_series_cells"]:
        raise ValueError("Incomplete independent citation or data coverage")
    summary.update(verified_export=True,report_sha256=sha256((folder/"analysis_report.md").read_bytes()).hexdigest(),
                   binding_count=proof["bound_units"],verified_financial_cells=proof["verified_series_cells"],
                   narrative_bindings=proof["narrative_numeric_bindings"])
    return proof


def run(args):
    case,scope,edits = inputs(args)
    raw = args.source.read_bytes()
    result,checkpoint = case[:2]
    session = experiment(args,result)
    summary = identify(args,result,checkpoint,scope)
    summary.update(editor=args.editor,qualification=args.qualification,baseline_passed=False,verified_export=False)
    try:
        candidate = authorize(session,args,case,scope,edits)
        summary["independent_semantic_review"] = True
        export_candidate(candidate,raw,session.output,summary)
        print("Verified export ready for reader evaluation",flush=True)
    except Exception as exc:
        summary["error_type"] = type(exc).__name__
        raise
    finally:
        save(session.output/"run_summary.json",summary)
        write_report(session.ledger,args.directory/"budget.json")


def parser():
    p = arguments(__doc__)
    p.add_argument("--editor",required=True)
    p.add_argument("--editor-checksum",required=True)
    p.add_argument("--qualification")
    p.add_argument("--qualification-checksum")
    return p


if __name__=="__main__":
    run(parser().parse_args())
