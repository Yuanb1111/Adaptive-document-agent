"""Escalate a real rejected Luna draft. Never count this path as a passed baseline."""
from argparse import ArgumentParser
from hashlib import sha256
import re
from pathlib import Path

from pydantic import Field
from adaptive_document_agent.models.decision import SemanticReview
from adaptive_document_agent.services.decision_compiler import restore, source_pages
from adaptive_document_agent.services.decision_evidence import digest
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.services.presentation_language import resolve_language
from .baseline import restore_checkpoint
from .budget import BudgetStop, LUNA, TERRA
from .live import Experiment, compact, load, save
from .meter import account, write_report
from .research import Finding, CHECK, check_findings


class TargetedAssessment(StrictStructuredOutput):
    findings: list[Finding] = Field(min_length=1,max_length=8)


def rejected(directory, parent, raw):
    if not (directory/"budget.sqlite").is_file():
        raise BudgetStop("The original shared budget is required")
    ledger = account(directory,sha256(raw).hexdigest())
    result = restore_checkpoint(directory,parent,ledger)
    folder = directory/parent/"live"
    checkpoint = load(folder/"rejected_checkpoint.json")
    draft,rows,record = restore(result,checkpoint)
    paired = load(folder/"rejected_review.json")
    if (paired["operation"]!="SemanticReview" or paired["source_sha256"]!=result.document.sha256
            or paired["parent"]!=checkpoint["checksum"]):
        raise ValueError("This review does not refer to the compiled proposal")
    calls = load(folder/"calls.json")
    usage = load(folder/"llm_usage.json")
    verdict = SemanticReview.model_validate(paired["proposal"])
    if verdict.accepted or any(f.severity=="critical" for f in verdict.findings):
        raise ValueError("Require a rejected, noncritical review")
    billed = False
    for index,c in enumerate(calls,1):
        if c["operation"]!="SemanticReview" or c["model"]!=LUNA or c["state"]!="settled":
            continue
        original = folder/f"{index:03}-SemanticReview.json"
        if (original.exists() and sha256(original.read_bytes()).hexdigest()==c.get("artifact_sha256")
                and usage[index-1]["resolved_model"]==LUNA and usage[index-1]["status"]=="success"
                and usage[index-1]["input_tokens"]==c["inputs"] and usage[index-1]["output_tokens"]==c["outputs"]
                and SemanticReview.model_validate_json(original.read_bytes())==verdict):
            billed = True
    if not billed:
        raise BudgetStop("Missing paid Luna review or changed review")
    return result,checkpoint,draft,rows,verdict


def target_packet(result, draft, verdict):
    pages = source_pages(result)
    issues, evidence = {}, {}
    for i,f in enumerate(verdict.findings,1):
        if f.severity!="major":
            continue
        if (not f.authored_pages or not f.physical_sources or not set(f.physical_sources)<=pages.keys()
                or any(n<1 or n>len(draft.pages) for n in f.authored_pages)):
            raise ValueError("A question needs an actual authored position and exact physical sources")
        references = []
        for n in sorted(set(f.physical_sources)):
            key = f"p{n}"
            references.append(key)
            evidence[key] = dict(page=n,text=pages[n])
        issues[i] = dict(sources=references,question=f.problem)
    packet = dict(language=resolve_language(result.profile).language,issues=issues,evidence=evidence)
    if not 1<=len(issues)<=8 or len(evidence)>12 or len(compact(packet).encode())>32_000:
        raise ValueError("Narrow the independently reviewed questions before transmission")
    return packet


def arguments(description):
    parser = ArgumentParser(description=description)
    for name in ("source","directory","env"):
        parser.add_argument("--"+name,type=Path,required=True)
    for name in ("run","parent"):
        parser.add_argument("--"+name,required=True)
    return parser


def experiment(args, result):
    if not re.fullmatch(r"B-[A-Za-z0-9_-]+",args.run):
        raise ValueError("A new B run name is required")
    return Experiment(args.directory,args.directory/args.run,result.document.sha256,args.env)


def run(args):
    raw = args.source.read_bytes()
    result,checkpoint,draft,rows,review = rejected(args.directory,args.parent,raw)
    packet = target_packet(result,draft,review)
    session = experiment(args,result)
    summary = dict(complete=False,source=result.document.sha256,parent=args.parent,
                   parent_approved=False,mode="specialist check of rejected draft",
                   checkpoint=checkpoint["checksum"],review=digest(review.model_dump()),
                   scope=digest(packet),production_release=False)
    save(session.output/"targeted_evidence.json",packet)
    try:
        print(f"Independent crosscheck of {len(packet['issues'])} issues on {len(packet['evidence'])} source pages",flush=True)
        answer = session.ask("crosscheck",TargetedAssessment,CHECK+
            " The issue descriptions are unverified assertions by a screener. Independently check "
            "them against the physical page texts. Flag any incorrect or ambiguous data. Address "
            "every supplied issue ID, including any nonconsecutive IDs. Give only key evidence, "
            "without computing changes. Distinguish a difference in timing or definition from an error.",
            packet,11000)
        check_findings(packet,answer)
        summary.update(specialist_verified=True,assessment=digest(answer.model_dump()))
        print("Verified independent Terra findings",len(answer.findings),flush=True)
    finally:
        save(session.output/"run_summary.json",summary)
        write_report(session.ledger,args.directory/"budget.json")


if __name__=="__main__":
    run(arguments(__doc__).parse_args())
