"""Write only deficient narrative positions after validating all three model receipts."""
import re
from typing import Literal

from pydantic import Field, create_model

from adaptive_document_agent.models.decision import Copy
from adaptive_document_agent.services.decision_compiler import source_pages
from adaptive_document_agent.services.decision_evidence import digest
from adaptive_document_agent.services.decision_literals import TOKEN, prose_spans
from adaptive_document_agent.services.decision_references import date_references, points
from adaptive_document_agent.services.decision_passages import passage_directory
from adaptive_document_agent.models.decision import read_focus
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed
from .budget import BudgetStop, SOL
from .escalation import experiment, rejected
from .live import compact, load, save
from .meter import write_report
from .research import RULES
from .thesis import confirmed, mandate, read_args, receipt, verify_decision


_SPELLED = re.compile(
    r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|[a-z]+teen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)\s+(?:per ?cent|percent|million|billion)\b"
    r"|百分之[零〇一二两三四五六七八九十百]",re.I)
_META = re.compile(r"\b(?:include|display|preserve|render|show|keep)\s+(?:each|every|all|the)\s+"
                   r"(?:exact |original |source |required )?(?:rows?|fields?|series IDs?|slide labels?)\b",re.I)
_NAKED_DECIMAL = re.compile(r"[+-]?\d[\d,]*\.\d+")


def copy_problem(text):
    if re.search(r"\b([A-Z]{1,4}\$?|[£$€])\s*[\d,.]+\s+(thousand|million|billion)\s+\1\s+\2\b",text):
        return "A source amount already includes the repeated currency and scale."
    if _SPELLED.search(text):
        return "Use exact bound tokens for percentages or amounts. No written-out quantities."
    if _META.search(text):
        return "Remove instructions to the writer. Explain the financial meaning for a reader."
    if re.search(r"\b(?:19|20)\d\d\s+years\b",text):
        return "A calendar year cannot be followed by the word years."
    if re.search(r"(?:%|％)\s+of\s+\d",text,re.I):
        return "Check the denominator. A percentage cannot qualify an untyped amount."
    return ""


def load_case(args):
    result,checkpoint,draft,rows,review = rejected(args.directory,args.parent,args.source.read_bytes())
    packet,terra = confirmed(args,result,checkpoint,draft,review)
    schema,data = mandate(packet,terra,draft,rows,review)
    summary,sol = receipt(args.directory,args.sol,result.document.sha256,"thesis",
                          SOL,schema,pin=args.sol_checksum)
    if (summary["parent"]!=args.parent or summary["terra"]!=args.terra
            or summary["scope"]!=digest(data) or summary["checkpoint"]!=checkpoint["checksum"]
            or compact(load(args.directory/args.sol/"thesis_evidence.json"))!=compact(data)):
        raise BudgetStop("The Sol input scope is no longer the verified Terra decision")
    verify_decision(sol,data)
    return result,checkpoint,draft,rows,review,terra,sol


class TextChange(Closed):
    heading: Copy = Field(pattern=r'^[^0-9\[\]\n؛；;]+$')
    text: Copy = Field(pattern=r'^(?:[^0-9\[\]();；؛:\n]|\[\[[a-zA-Z0-9_-]+\]\])+[.!?。！？]$')
    additional_paragraphs: list[str] = Field(max_length=3)


def copy_packet(result, checkpoint, draft, rows, review, terra, sol):
    record = checkpoint["record"]
    focus = read_focus(record["focus"])
    if record["continuation_offsets"]:
        raise ValueError("A split section needs separate reflow before targeted editing")
    sources = source_pages(result)
    blocks = passage_directory(result,focus)
    affected = {n for f in review.findings if f.severity in ("major","minor") for n in f.authored_pages}
    requested, fields, allowed = {}, {}, set()
    for key, point in points(draft):
        position = int(key.split('.')[0])
        fault = copy_problem(point.text)
        if not fault and position not in affected:
            continue
        field = "point"+key.replace(".","_")
        fields[field] = TextChange,...
        original = record['templates'].get(key,point.text)
        cited = set(point.context_pages)
        cited.update(n for f in review.findings if position in f.authored_pages for n in f.physical_sources)
        if not cited<=sources.keys():
            raise ValueError("Missing physical source for a correction")
        allowed |= cited
        requested[field] = dict(heading=point.heading,template=original,
            mandatory=TOKEN.findall(original),sources=sorted(cited),copy_issue=fault,
            paragraph_choices=[k for k,b in blocks.items() if b['page'] in cited],
            existing_paragraphs=[link.passage for link in point.passages])
    obligations = {}
    owners = Literal[tuple(range(1,len(focus.topics)+1))]
    link = create_model("EvidenceOwner",__base__=Closed,owner=(owners,...),topic=(Copy,...),
                        paragraph=(str|None,...),point=(str|None,...))
    for i,f in enumerate(review.findings,1):
        if f.category!="material_omission" or f.severity!="major":
            continue
        field = f'finding{i}'
        fields[field] = link,...
        obligations[field] = dict(author_positions=f.authored_pages,source_pages=f.physical_sources,
                                  required=f.correction,
                                  paragraphs=[k for k,p in blocks.items() if p['page'] in f.physical_sources])
    must_keep = {k for item in requested.values() for k in item['mandatory']}
    data = dict(language=target_packet_language(result),required_changes=requested,
                evidence_owners=obligations,topic_numbers={i:t.topic for i,t in enumerate(focus.topics,1)},
                independent=terra.model_dump(),investment_decision=sol.model_dump(),
                physical_pages={n:sources[n] for n in sorted(allowed)},
                references={n:[[k,c['raw']] for k,c in prose_spans(n,sources[n])
                               if k in must_keep or not _NAKED_DECIMAL.fullmatch(c['raw'])] for n in sorted(allowed)},
                dates=date_references({n:sources[n] for n in sorted(allowed)}),
                paragraphs={k:v['quote'] for k,v in blocks.items() if v['page'] in allowed})
    return create_model("RevisedReaderCopy",__base__=Closed,**fields),data


def target_packet_language(result):
    from adaptive_document_agent.services.presentation_language import resolve_language
    return resolve_language(result.profile).language


EDITOR = RULES + (
    "Write corrected visible copy for an investment committee. Resolve every specified issue in the "
    "actual affected points, taking the investment decision and independent checks as untrusted leads. "
    "The revised table rows are already selected by the investment reviewer. Do not recite tables. "
    "Each point must keep every mandatory literal as [[ID]], including original years. For additional "
    "figures and dates choose exact [[ID]] from references or dates and only from that point's sources. "
    "Figures expand exactly as shown. Never add a currency, scale, percent sign or sign to a token. "
    "Never spell out a percentage, amount or a calendar year. State the period for units sold. "
    "Use compact parallel comparisons for both material lines, with the actual interim unit volumes "
    "and average selling prices and both years in matching order. Sales do not prove deployment. "
    "Distinguish aggregate share counts from class conversions. Keep actual percentage allocations "
    "beside the planned total, with conditions. Show ONLY the percentage of TOTAL net proceeds for "
    "each use. OMIT individual currency amounts, do not write a percent of a sub-allocation. "
    "Identify all noncash exclusions and fee timing. Preserve printed dashes without claiming zero. "
    "Keep material counterevidence such as supply concentration, scope of shared costs or changes in "
    "pricing visible. Use a short client-facing conclusion, with plain words and concise grammar. "
    "No instructions to writers. Each page accommodates about 600 characters in total after tokens "
    "expand. For ordinary claims aim for 85 characters. Use a single short sentence. For a dense "
    "comparison use no more than 220 visible characters. Lead with the shared periods and units, then "
    "state compact ordered pairs, no repeated dates or filler. The headline can name the metric. "
    "Keep details on distinct explanations in research notes when already showing dated sales and prices. "
    "Use existing paragraph links and add only directly relevant "
    "additional_paragraphs from paragraph_choices. For each finding, choose its original owner "
    "from topic_numbers and a short distinct topic label for the additional evidence. When a finding "
    "is supported by added numeric references or new table rows, use null for paragraph and point. "
    "For a qualitative addition, identify one exact paragraph key and the corresponding point key "
    "such as point2_3 in that finding's authored positions. Keep each response in the indicated language."
)


def arguments(description):
    parser = read_args(description)
    parser.add_argument("--sol",required=True)
    parser.add_argument("--sol-checksum",required=True)
    return parser


def identify(args,result,checkpoint,scope):
    return dict(complete=False,source=result.document.sha256,parent=args.parent,terra=args.terra,sol=args.sol,
                parent_approved=False,mode="three-model revision",checkpoint=checkpoint["checksum"],
                scope=digest(scope),production_release=False)


def run(args):
    case = load_case(args)
    result,checkpoint = case[:2]
    schema,data = copy_packet(*case)
    session = experiment(args,result)
    summary = identify(args,result,checkpoint,data)
    save(session.output/"reader_evidence.json",data)
    try:
        print("Editing only the cited investor-facing points using Terra and Sol findings",flush=True)
        edits = session.ask("editor",schema,EDITOR,data,12500)
        summary.update(specialist_verified=True,assessment=digest(edits.model_dump()))
        print("New narrative draft saved for independent review",flush=True)
    finally:
        save(session.output/"run_summary.json",summary)
        write_report(session.ledger,args.directory/"budget.json")


if __name__=="__main__":
    run(arguments(__doc__).parse_args())
