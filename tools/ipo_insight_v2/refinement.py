"""Resolve residual reader findings on a paid, semantically reviewed experimental draft."""
from hashlib import sha256
import re

from pydantic import Field, create_model

from adaptive_document_agent.agent.decision_disclosures import PointChange, ScopedPatch, _restore_templates
from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.models.decision import read_focus
from adaptive_document_agent.services.decision_compiler import approved_record, compile_record, restore, source_pages
from adaptive_document_agent.services.decision_evidence import checked_edition, digest
from adaptive_document_agent.services.decision_layout import content_top, line_count, point_heights
from adaptive_document_agent.services.decision_units import FIGURE, _SCALE
from adaptive_document_agent.services.decision_references import points, reference_book, TOKEN
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed
from adaptive_document_agent.services.presentation_language import resolve_language
from .amendment import inputs
from .budget import BudgetStop
from .escalation import experiment
from .finish import _prior_usage, export_candidate, fit_copy, parser
from .live import load, save
from .meter import write_report
from .qualifications import qualification_pin, verify_verdict
from .reader_copy import copy_problem, identify
from .research import RULES


def export_pin(folder):
    files = ("model_lineage.json","analysis_data.json","independent_review.json","llm_usage.json")
    return digest([qualification_pin(folder),*[sha256((folder/name).read_bytes()).hexdigest() for name in files]])


def reviewed_parent(session,args,case,scope):
    """Authenticate both the earlier semantic decision and its original three-model source."""
    run = args.baseline_export
    if not re.fullmatch(r"B-[A-Za-z0-9_-]+",run):
        raise BudgetStop("Invalid review directory")
    folder = args.directory/run
    if export_pin(folder)!=args.export_pin:
        raise BudgetStop("The semantic review package changed")
    checkpoint = load(folder/"compiled.json")
    review = verify_verdict(session,checkpoint,run,qualification_pin(folder))
    prior = load(folder/"run_summary.json")
    result = case[0]
    summary = identify(args,result,case[1],scope)
    if (any(prior.get(k)!=v for k,v in summary.items()) or prior["editor"]!=args.editor
            or not prior["independent_semantic_review"] or not review.accepted
            or not review.findings or any(f.severity!="minor" for f in review.findings)
            or review.model_dump()!=load(folder/"independent_review.json")):
        raise BudgetStop("Need a paid review with only non-blocking editorial findings")
    usage = load(folder/"llm_usage.json")
    calls = load(folder/"calls.json")
    if any(u["status"]!="success" or u["resolved_model"]!=c["model"] or u["operation"]!=c["operation"]
           or u["input_tokens"]!=c["inputs"] or u["output_tokens"]!=c["outputs"]
           for u,c in zip(usage,calls,strict=True)):
        raise BudgetStop("Inconsistent prior API receipts")
    previous = PipelineResult.model_validate_json((folder/"analysis_data.json").read_bytes())
    lineage = load(folder/"model_lineage.json")
    if (lineage!=_prior_usage(args)+usage or lineage!=previous.llm_usage
            or previous.document.sha256!=result.document.sha256
            or previous.decision_edition!=approved_record(result,checkpoint,review)):
        raise BudgetStop("The signed draft or its three-model history changed")
    checked_edition(previous)
    return checkpoint, review, lineage


def editorial_packet(result,draft,record,review):
    """Permit only existing interior points and source-local dates for a specific review issue."""
    if record["continuation_offsets"]:
        raise ValueError("Resolve continuations before refining a section")
    source = source_pages(result)
    targets = {}
    for key,p in points(draft):
        page = int(key.split(".")[0])
        if page in (1,len(draft.pages)):
            continue
        issues = [f for f in review.findings if page in f.authored_pages
                  and set(f.physical_sources).intersection(p.context_pages)]
        template = record["templates"].get(key,p.text)
        tokens = TOKEN.findall(template)
        if not issues and len(p.text)<240 and len(tokens)!=2:
            continue
        cited = {n:source[n] for f in issues for n in set(f.physical_sources).intersection(p.context_pages)}
        dates = {k:c["display"] for k,c in reference_book({},cited,calendar_refs=True).items()
                 if c.get("calendar") or re.fullmatch(r"(?:19|20)\d{2}",c["display"])}
        targets[key] = dict(heading=p.heading,template=template,visible=p.text,
            displays={c["reference"]:c["display"] for c in
                      record["numeric_bindings"].get(key,{}).get("cells",[]) if c.get("reference")},
            target_characters=len(p.text)+44 if issues else min(len(p.text),230),
            evidence=[x["quote"] for x in record.get("qualitative_bindings",{}).get(key,[])],
            issues=[f.model_dump() for f in issues],source=cited,optional_date_ids=dates)
    if not targets or not any(t["issues"] for t in targets.values()):
        raise ValueError("No directly supported point for the editorial finding")
    # Free vertical space in a prose-heavy section by tightening a long
    # headline. Never touch specialist opening/closing decisions or any
    # headline containing a printed quantity.
    headers = {}
    for page in sorted({int(key.split(".")[0]) for key in targets}):
        section = draft.pages[page-1]
        if (sum(point_heights(section)) > 6.25-content_top(section)
                and line_count(section.title,8.91,32)>1
                and not re.search(r"\d",section.title+section.takeaway)):
            headers[str(page)] = dict(title=section.title,takeaway=section.takeaway)
    return dict(language=resolve_language(result.profile).language,targets=targets,headlines=headers)


def remove_unit_echoes(template,displays):
    """Delete only an exact duplicate of a currency and scale already inside a token."""
    for ref,display in displays.items():
        amount = FIGURE.match(display)
        if not amount or not amount["currency"]:
            continue
        scale = _SCALE.fullmatch(display[amount.end():])
        if scale:
            marker = re.escape("[["+ref+"]]")
            unit = re.escape(amount["currency"].strip())+r"\s+"+re.escape(scale[1])
            template = re.sub(f"({marker})"+r"\s+"+unit+r"(?=$|[.,!?。，！？])",r"\1",template)
    return template


def preserve_references(original,revised,allowed):
    """Original tokens must be a subsequence. Only separately issued dates may be inserted."""
    required = TOKEN.findall(original)
    i = 0
    for key in TOKEN.findall(revised):
        if i<len(required) and key==required[i]:
            i += 1
        elif key not in allowed:
            raise ValueError("Unexpected, reordered or repeated financial evidence")
    if i!=len(required) or copy_problem(revised):
        raise ValueError("The refined point lost an original reference or used editorial text")


def protected_pattern(item):
    """Validate the issued sequence locally without a provider-specific regex graph."""
    ordinary = r"[^0-9\[\];；؛:\n]"
    sequence = TOKEN.findall(item["template"])
    extra = sorted(set(item["optional_date_ids"])-set(sequence))
    if extra:
        ordinary = rf"(?:{ordinary}|\[\[(?:{'|'.join(extra)})\]\])"
    return "^" + "".join(ordinary+r"*\[\["+k+r"\]\]" for k in sequence) + ordinary+r"*[.!?。！？]$"


def refine(session,result,checkpoint,review):
    draft,rows,record = restore(result,checkpoint)
    packet = editorial_packet(result,draft,record,review)
    save(session.output/"editorial_evidence.json",packet)
    # Keep the provider grammar small and stable. Position-specific constraints
    # are checked against the original record before any text enters a draft.
    fields = {f"p{k.replace('.','_')}":(str,Field(min_length=3,
        pattern=r"^(?:[^0-9\[\];；؛:\n]|\[\[[a-zA-Z0-9_-]+\]\])+[.!?。！？]$"))
              for k in packet["targets"]}
    for key in packet["headlines"]:
        for field in ("title","takeaway"):
            fields[field+key] = (str,Field(min_length=3,pattern=r"^[^0-9\[\];；؛:\n]+$"))
    schema = create_model("ReaderClarity",__base__=Closed,**fields)
    answer = session.ask("editor",schema,RULES+
        "Edit only the body text of each listed point in a concise, natural investment committee style. "
        "Resolve every reviewer issue. Use the template, preserving EVERY original [[ID]] verbatim "
        "in the identical order. Where the reviewer requests explicit periods, add exact [[dateID]] "
        "from optional_date_ids for that clause, preferably the dates nearest that disclosure. State "
        "denominators and annual vs interim periods. Keep all disclosed comparisons, exceptions, "
        "noncash classifications and limits on attribution or disaggregation. Avoid duplicate words, "
        "generic 'measures', ambiguous slash lists, fragments and redundant currency or scale outside IDs. "
        "The displays field gives the full value of each token. State each measure once. Remove "
        "a redundant synonym after an amount when the same measure already introduces that amount. "
        "Do not repeat a unit already contained in a token, even in parentheses. When ASP currency "
        "is inside each token write just ASP. Use 'from' and 'to' in place of slash lists. "
        "For the listed headlines write a precise short claim of at most 30 English characters as "
        "the title and one sentence under 72 characters as the takeaway. Retain the same decision. "
        "Fit the target_characters after expansion. Use short parallel phrases, 'to' for changes, "
        "and compact period wording. In long points prioritize explicit qualifications over repetition. "
        "For points without an issue omit no detail and never make the visible text longer. Use complete "
        "sentences. Return each replacement template without headings, citations, advice to the writer "
        "or literal numbers. Do not alter any conclusion.",packet,14000)
    _restore_templates(draft,record)
    changes,declined = [],[]
    for key in packet["headlines"]:
        section = draft.pages[int(key)-1]
        section.title = getattr(answer,"title"+key)
        section.takeaway = getattr(answer,"takeaway"+key)
    for key,item in packet["targets"].items():
        text = remove_unit_echoes(getattr(answer,"p"+key.replace(".","_")),item["displays"])
        if not re.fullmatch(protected_pattern(item),text):
            if item["issues"]:
                raise ValueError("An essential correction changed its source references")
            # Leave the previously reviewed text intact for an optional edit.
            declined.append(key)
            continue
        preserve_references(item["template"],text,item["optional_date_ids"])
        page,j = map(int,key.split("."))
        point = draft.pages[page-1].points[j-1]
        if text!=point.text:
            point.text = text
            changes.append(PointChange(page=page,point=j,replacement=point))
    save(session.output/"editorial_changes.json",dict(retained_original=declined,headlines=list(packet["headlines"]),
        revised=[f"{p.page}.{p.point}" for p in changes]))
    patch = ScopedPatch(parent=checkpoint["checksum"],verdict=digest(review.model_dump()),points=changes,exhibits=[])
    new = compile_record(result,draft,rows,set(record["pages"]),focus=read_focus(record["focus"]),
                         fit=lambda fields:fit_copy(session,fields),reused=True,revision=(record,review,patch))
    for section in new["record"]["draft"]["pages"]:
        for p in section.get("points",[]):
            if problem:=copy_problem(p["text"]):
                raise ValueError(f"Invalid expanded copy for {p['heading']}: {problem}")
    return new


def run(args):
    case,scope,_ = inputs(args)
    result,original = case[:2]
    session = experiment(args,result)
    summary = identify(args,result,original,scope)
    summary.update(editor=args.editor,refined_from=args.baseline_export,baseline_passed=False,verified_export=False)
    try:
        checkpoint,review,lineage = reviewed_parent(session,args,case,scope)
        print("Resolving reader comments with source-bound dates and amounts",flush=True)
        new = refine(session,result,checkpoint,review)
        save(session.output/"compiled.json",new)
        result.llm_usage = lineage+list(session.usage)
        session.review(result,new)
        checked_edition(result)
        save(session.output/"model_lineage.json",result.llm_usage)
        summary["independent_semantic_review"] = True
        export_candidate(result,args.source.read_bytes(),session.output,summary)
        print("Ready for independent reader evaluation",flush=True)
    except Exception as exc:
        summary["error_type"] = type(exc).__name__
        raise
    finally:
        save(session.output/"run_summary.json",summary)
        write_report(session.ledger,args.directory/"budget.json")


if __name__=="__main__":
    p = parser()
    p.add_argument("--baseline-export",required=True)
    p.add_argument("--export-pin",required=True)
    run(p.parse_args())
