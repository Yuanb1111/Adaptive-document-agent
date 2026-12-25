"""Retrieve new paragraph evidence for one material open question raised after editing."""
from collections import Counter
from math import log
import re
from types import SimpleNamespace

from pydantic import Field

from adaptive_document_agent.models.decision import Copy, QualitativeDisclosure
from adaptive_document_agent.services.decision_compiler import restore, source_pages
from adaptive_document_agent.services.decision_evidence import digest
from adaptive_document_agent.services.decision_passages import passage_directory
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed
from .amendment import inputs
from .budget import BudgetStop
from .escalation import experiment
from .finish import parser
from .live import load,save
from .meter import account,write_report
from .qualifications import verify_rejection
from .reader_copy import identify
from .refinement import reviewed_parent
from .research import RULES


def terms(text):
    words = re.findall(r"[a-z]{3,}|[\u3400-\u9fff]",text.lower())
    return Counter([*words,*zip(words,words[1:])])


def retrieve(pages,questions,problem):
    """Rank literal candidates by overlap only. Specialists decide relevance."""
    cue = terms(problem)
    matches = [(sum((terms(q)&cue).values()),q) for q in questions]
    score,question = max(matches,default=(0,""))
    if not score:
        raise ValueError("An unresolved issue needs an identifiable saved question")
    query = terms(question)
    index = {p:terms(text)&query for p,text in pages.items()}
    freq = Counter(k for match in index.values() for k in match)
    def rank(p):
        return sum(log((1+len(pages))/(1+freq[k]))*(2 if isinstance(k,tuple) else 1)*v
                   for k,v in index[p].items())
    best = sorted((p for p in index if index[p]),key=lambda p:(-rank(p),p))[:5]
    return question,best


def editing_history(session,run):
    folder = session.directory/run
    usage,calls = load(folder/"llm_usage.json"),load(folder/"calls.json")
    if (not usage or calls[-1]["operation"]!="SemanticReview" or calls[-1]["state"]!="received"
            or any(c["state"]!="validated" or c["stage"]!="editor" or u["status"]!="success"
                   or u["resolved_model"]!=c["model"] or u["operation"]!=c["operation"]
                   or u["input_tokens"]!=c["inputs"] or u["output_tokens"]!=c["outputs"]
                   for u,c in zip(usage,calls[:-1],strict=True))):
        raise BudgetStop("Unverified edits before a rejected review")
    return usage


def issue_context(args):
    case,scope,_ = inputs(args)
    result,original = case[:2]
    verifier = SimpleNamespace(directory=args.directory,ledger=account(args.directory,result.document.sha256))
    base,_,lineage = reviewed_parent(verifier,args,case,scope)
    if not re.fullmatch(r"B-[A-Za-z0-9_-]+",args.rejection):
        raise BudgetStop("Invalid rejection identifier")
    folder = args.directory/args.rejection
    prior = load(folder/"run_summary.json")
    checkpoint = load(folder/"compiled.json")
    summary = identify(args,result,original,scope)
    if (any(prior.get(k)!=v for k,v in summary.items()) or prior["editor"]!=args.editor
            or prior["refined_from"]!=args.baseline_export
            or checkpoint["record"]["review_scope"]["parent"]!=base["checksum"]):
        raise BudgetStop("Editorial rejection belongs to another draft")
    review = verify_rejection(verifier,checkpoint,args.rejection,args.rejection_pin)
    lineage.extend(editing_history(verifier,args.rejection))
    draft,rows,record = restore(result,checkpoint)
    major = [f for f in review.findings if f.severity=="major"]
    if len(major)!=1 or major[0].category!="material_omission" or record["continuation_offsets"]:
        raise ValueError("Require one localized omission and unsplit points")
    finding = major[0]
    pages = source_pages(result)
    question,chosen = retrieve(pages,record["focus"]["open_questions"],finding.problem+" "+finding.correction)
    source = sorted(set(chosen).union(finding.physical_sources))
    refs = [QualitativeDisclosure(kind="qualitative",topic=question,source_pages=[n]) for n in source]
    book = passage_directory(result,SimpleNamespace(disclosures=refs))
    evidence = {k:dict(page=v["page"],quote=v["quote"]) for k,v in book.items()}
    if not evidence or sum(len(v["quote"]) for v in evidence.values())>34000:
        raise ValueError("Narrow the paragraph candidates before sending evidence")
    data = dict(question=question,issue=finding.model_dump(),evidence=evidence)
    summary.update(editor=args.editor,refined_from=args.baseline_export,rejection=args.rejection,
                   rejected_checksum=checkpoint["checksum"],issue=digest(data),baseline_passed=False)
    return result,checkpoint,draft,rows,review,lineage,data,summary


class ParagraphAssessment(Closed):
    support: list[str] = Field(min_length=1,max_length=5)
    source_claim: Copy
    counterevidence: Copy
    unresolved: Copy
    directly_supported: bool


def validate_support(data,answer):
    if (not answer.directly_supported or len(set(answer.support))!=len(answer.support)
            or not set(answer.support)<=data["evidence"].keys()):
        raise ValueError("Missing literal paragraph support for this question")
    return {k:data["evidence"][k] for k in answer.support}


def run(args):
    result,_,_,_,_,_,data,summary = issue_context(args)
    session = experiment(args,result)
    try:
        save(session.output/"issue_evidence.json",data)
        print("Independent evidence check on",len({x['page'] for x in data['evidence'].values()}),"pages",flush=True)
        answer = session.ask("crosscheck",ParagraphAssessment,RULES+
            "Independently check the one material question using only the supplied literal paragraphs. "
            "The screener may point to related rather than decisive pages. Use the fewest directly "
            "supporting paragraph IDs, including any source comparison necessary to assess the "
            "assumptions. Do not conflate a management scenario with observed performance. "
            "State the key contrary evidence and what the investor still needs to verify. "
            "Do not copy long passages. Do not manufacture a new forecast.",data,6800)
        validate_support(data,answer)
        summary.update(specialist_verified=True,assessment=digest(answer.model_dump()))
        print("Verified follow-up finding",answer.support,flush=True)
    finally:
        save(session.output/"run_summary.json",summary)
        write_report(session.ledger,args.directory/"budget.json")


def arguments():
    p = parser()
    for key in ("baseline-export","export-pin","rejection","rejection-pin"):
        p.add_argument("--"+key,required=True)
    return p


if __name__=="__main__":
    run(arguments().parse_args())
