"""Evaluate an exported escalation against its unapproved source manuscript."""
from hashlib import sha256
import re

from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.services.decision_compiler import approved_record
from adaptive_document_agent.services.decision_evidence import checked_edition, digest
from .amendment import inputs
from .budget import BudgetStop, LUNA, TERRA, SOL, USD, LIMIT
from .escalation import experiment
from .evaluation import compare_stories, outcome, trace
from .finish import _prior_usage, parser
from .live import load, save
from .meter import write_report
from .qualifications import qualification_pin, verify_rejection, verify_verdict
from .reconsider import ParagraphAssessment, editing_history, validate_support
from .thesis import receipt
from .reader_copy import identify
from .refinement import export_pin
from .scope import _reader_view, describe
from .source_audit import inspect_rows, require_source_matches


def candidate_pin(folder):
    files = ("analysis_report.md","analysis_presentation.pptx","evidence.json","financial-rows.json",
             "preflight_qa.json","financial_qa.json","pptx_qa.json")
    return digest([export_pin(folder),*[sha256((folder/name).read_bytes()).hexdigest() for name in files]])


def by_model(budget):
    """Include historical baselines, failed trials and unknown receipts once each."""
    out = {}
    for model in (LUNA,TERRA,SOL):
        entries = [e for e in budget["entries"] if e["model"]==model]
        counts = {k:sum(e[k] or 0 for e in entries) for k in
                  ("requests","inputs","outputs","cached_input","estimate_nusd","committed_nusd")}
        counts["unsettled_requests"] = sum(e["requests"] for e in entries if e["state"]=="pending")
        out[model] = counts
    total = sum(v["committed_nusd"] for v in out.values())
    if (total>LIMIT or total!=round(budget["committed_usd"]*USD)
            or any(e["model"] not in out for e in budget["entries"])):
        raise BudgetStop("Comparison ledger failed the cost reconciliation")
    return out


def followup_usage(session,summary):
    run = summary["rejection"]
    if not re.fullmatch(r"B-[A-Za-z0-9_-]+",run):
        raise BudgetStop("Invalid reviewed parent")
    folder = session.directory/run
    rejected = load(folder/"compiled.json")
    verify_rejection(session,rejected,run,qualification_pin(folder))
    usage = editing_history(session,run)
    item = summary["followup"]
    prior,answer = receipt(session.directory,item,summary["source"],"crosscheck",
                           TERRA,ParagraphAssessment,pin=summary["followup_pin"])
    data = load(session.directory/item/"issue_evidence.json")
    validate_support(data,answer)
    if (digest(data)!=summary["issue"] or rejected["checksum"]!=summary["rejected_checksum"]
            or any(prior[k]!=summary[k] for k in ("parent","checkpoint","issue","rejection","rejected_checksum"))):
        raise BudgetStop("The supplementary evidence does not match the rejected question")
    return usage+load(session.directory/item/"llm_usage.json")


def lineage(session,args,summary):
    expected = _prior_usage(args)
    stages = [args.candidate]
    if previous:=summary.get("refined_from"):
        stages.insert(0,previous)
    for run in stages:
        if not re.fullmatch(r"B-[A-Za-z0-9_-]+",run):
            raise BudgetStop("Invalid chain of reviews")
        stage = session.directory/run
        prior = load(stage/"run_summary.json")
        if any(prior[k]!=summary[k] for k in ("parent","source","editor","terra","sol","checkpoint","scope")):
            raise BudgetStop("Unrelated prior evidence")
        models = (LUNA,)
        if prior.get("followup"):
            expected.extend(followup_usage(session,prior))
            models = (LUNA,SOL)
        review = verify_verdict(session,load(stage/"compiled.json"),run,qualification_pin(stage),models=models)
        calls = load(stage/"calls.json")
        usage = load(stage/"llm_usage.json")
        if (not review.accepted or review.model_dump()!=load(stage/"independent_review.json")
                or any(c["state"]!="validated" or u["resolved_model"]!=c["model"]
                       or u["input_tokens"]!=c["inputs"] or u["output_tokens"]!=c["outputs"]
                       or u["status"]!="success" or u["operation"]!=c["operation"]
                       for u,c in zip(usage,calls,strict=True))):
            raise BudgetStop("Missing paid editorial or review receipt")
        expected.extend(usage)
        if expected!=load(stage/"model_lineage.json"):
            raise BudgetStop("Broken model lineage")
    return expected,review


def verify_export(session,args,case,scope):
    if not re.fullmatch(r"B-[A-Za-z0-9_-]+",args.candidate):
        raise BudgetStop("Invalid candidate identifier")
    folder = args.directory/args.candidate
    if candidate_pin(folder)!=args.candidate_pin:
        raise BudgetStop("The evaluated candidate changed")
    original,checkpoint,draft,rows = case[:4]
    summary = load(folder/"run_summary.json")
    if (any(summary.get(k)!=v for k,v in identify(args,original,checkpoint,scope).items())
            or summary["editor"]!=args.editor or not summary["verified_export"]
            or not summary["independent_semantic_review"] or summary["baseline_passed"]):
        raise BudgetStop("The proposed file is not a verified direct revision")
    receipts,review = lineage(session,args,summary)
    result = PipelineResult.model_validate_json((folder/"analysis_data.json").read_bytes())
    report = (folder/"analysis_report.md").read_bytes()
    if (result.llm_usage!=receipts or result.document.sha256!=original.document.sha256
            or result.decision_edition!=approved_record(original,load(folder/"compiled.json"),review)
            or sha256(report).hexdigest()!=summary["report_sha256"]
            or result.report_markdown.splitlines()!=report.decode("utf8").splitlines()):
        raise BudgetStop("The financial record, reviewed manuscript or report changed")
    proof = trace(result,folder)
    if proof!=load(folder/"evidence.json") or proof["output_sha256"]!=summary["output_sha256"]:
        raise ValueError("The native proof changed")
    source = inspect_rows(args.source.read_bytes(),result)
    require_source_matches(source,proof)
    if digest(source)!=digest(load(folder/"financial-rows.json")):
        raise ValueError("The independent PDF audit changed")
    before = _reader_view(original,draft,rows,checkpoint["record"])
    after = describe(result)
    return before,after,proof,result


def warning_scope(result,financial):
    """Separate QA on the full working inventory from warnings touching published cells."""
    draft,rows = checked_edition(result)
    displayed = {o.id for x in draft.exhibits for m in x.measures for o in rows[m.series].observations}
    displayed.update(c["observation"] for b in result.decision_edition["numeric_bindings"].values()
                     for c in b["cells"] if c.get("observation"))
    displayed.update(o.table_id for o in result.observations if o.id in displayed and o.table_id)
    groups = {}
    for item in financial["warnings"]:
        count = groups.setdefault(item["code"],dict(total=0,display_id_matches=0))
        count["total"] += 1
        count["display_id_matches"] += int(bool(displayed.intersection(item["related_ids"])))
    return groups


def run(args):
    case,scope,_ = inputs(args)
    session = experiment(args,case[0])
    summary = dict(complete=False,source=case[0].document.sha256,baseline=args.parent,
                   baseline_passed=False,matched_publications=False,production_release=False,
                   candidate=args.candidate,candidate_pin=args.candidate_pin,
                   mode="reviewed revision vs rejected manuscript")
    try:
        print("Reopening the original PDF, approved report and native slides",flush=True)
        a,b,proof,result = verify_export(session,args,case,scope)
        summary.update(original_series=len(a.series),revised_series=len(b.series),
                       output_sha256=proof["output_sha256"],verified_export=True)
        warnings = warning_scope(result,load(args.directory/args.candidate/"financial_qa.json"))
        save(session.output/"warning_scope.json",warnings)
        print("Reading anonymized drafts in both orders",flush=True)
        ratings = compare_stories(session,a,b)
        gates = outcome(proof,ratings,"B")
        summary.update(gates=gates,consistent_non_regression=all(
            r[k]!="A" for r in ratings for k in ("research","narrative")))
        summary["api_by_model"] = by_model(session.ledger.report())
        summary["complete"] = len(ratings)==2 and all(gates.values()) and summary["consistent_non_regression"]
        if not summary["complete"]:
            raise ValueError("An independent gate or the two-order comparison failed")
        print("Passed research, evidence and presentation checks",flush=True)
    except Exception as exc:
        summary["error_type"] = type(exc).__name__
        raise
    finally:
        save(session.output/"run_summary.json",summary)
        write_report(session.ledger,args.directory/"budget.json")


if __name__=="__main__":
    p = parser()
    p.add_argument("--candidate",required=True)
    p.add_argument("--candidate-pin",required=True)
    run(p.parse_args())
