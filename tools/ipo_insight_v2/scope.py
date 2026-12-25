"""Keep the original denominators, source spans and chart bindings in a paired test."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.models.decision import DecisionDraft, Exhibit, read_focus
from adaptive_document_agent.services.decision_compiler import compile_record, source_pages
from adaptive_document_agent.services.decision_evidence import checked_edition
from adaptive_document_agent.services.decision_references import points
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.presentation_language import resolve_language
from .live import compact, load
from .budget import LUNA


def baseline(path: Path, raw: bytes):
    """Refuse a stale, synthetic or unexported baseline before making a B request."""
    live = path / "live"
    proof = load(path / "verification.json")["live"]
    run = load(live / "run_summary.json")
    doc_id = sha256(raw).hexdigest()
    policy = proof["policy"]
    if (not run["complete"] or not proof["complete"] or proof["first_error_record"]
            or not proof["exported"] or run["visual_status"] not in ("passed", "passed_with_warnings")
            or policy["provider"] != "openai" or policy["model"] != LUNA or policy["cache"]
            or policy["document_sha256"] != doc_id or run["original_sha256"] != doc_id
            or proof["requests"] != proof["successful_responses"] or not proof["requests"]
            or proof["transmissions"] != proof["requests"] or not policy["decision_required"]
            or run["output_sha256"] != sha256((live / "analysis_presentation.pptx").read_bytes()).hexdigest()):
        raise ValueError("Require a successful live, independently reviewed Luna baseline on the original input")
    result = PipelineResult.model_validate_json((live / "analysis_data.json").read_bytes())
    if (not is_complete(result) or result.document.sha256 != doc_id or not result.decision_edition
            or not result.decision_edition.get("review") or not result.decision_edition.get("audit")
            or result.report_markdown.splitlines() != (live / "analysis_report.md").read_text("utf8").splitlines()):
        raise ValueError("Incomplete or mismatched research record")
    checked_edition(result)
    return result


def windows(source, width=820, overlap=100):
    """Issue literal, page-local spans. Overlap protects clauses at a boundary."""
    if not 0 <= overlap < width:
        raise ValueError("Invalid passage bounds")
    for page in sorted(source):
        text = source[page]
        for start in range(0, len(text), width - overlap):
            yield f"p{page}_{start}", dict(page=page, start=start, text=text[start:start+width])
            if start + width >= len(text):
                break


def _links(audit):
    positions = {}
    for position, detail in audit["points"].items():
        sources = set(detail["pdf"])
        if detail["exhibit"] is not None:
            exhibit = audit["exhibits"][str(detail["exhibit"])]
            if not set(detail["series"]) <= set(exhibit["series"]):
                raise ValueError("Missing evidence series for linked point")
            sources.update(exhibit["pdf"])
        if not sources:
            raise ValueError("Required investment point lacks a physical source")
        positions[position] = sorted(sources)
    return positions


@dataclass(frozen=True)
class Scope:
    language: str
    story: dict
    spans: dict
    series: dict
    citations: dict

    def triage(self):
        return dict(language=self.language, story=self.story, source_windows=self.spans, series=self.series)


def describe(result):
    draft, rows = checked_edition(result)
    return _reader_view(result,draft,rows,result.decision_edition)


def _reader_view(result,draft,rows,record):
    """Project the visible story only. This cannot grant publication eligibility."""
    audit = record["audit"]
    citations = _links(audit)
    by_position = {row["authored"]: row for row in audit["exhibits"].values()}
    series = {f"s{k}": dict(rows[k].record(), source_label=rows[k].source_label)
              for item in by_position.values() for k in item["series"]}
    story = {}
    for i, page in enumerate(draft.pages, 1):
        entry = dict(title=page.title, takeaway=page.takeaway, layout=page.layout)
        if isinstance(page, Exhibit):
            display = by_position[i]
            entry.update(implication=page.implication, pdf=display["pdf"],
                         series=[f"s{k}" for k in display["series"]])
        else:
            links = [dict(heading=p.heading, text=p.text, sources=citations[f"{i}.{j}"],
                          series=[f"s{k}" for k in p.supporting_series])
                     for j, p in enumerate(page.points, 1)]
            entry.update(points=links, pdf=sorted({n for item in links for n in item["sources"]}),
                         series=sorted({k for item in links for k in item["series"]}))
        if not entry["pdf"]:
            raise ValueError("An authored page lacks citations")
        story[i] = entry
    pages = source_pages(result)
    used = {n for item in story.values() for n in item["pdf"]}
    spans = dict(windows({n: pages[n] for n in used}))
    return Scope(resolve_language(result.profile).language, story, spans, series, citations)


def compact_issues(scope, questions):
    """Only a selected, linked subset of source material may reach the specialist."""
    evidence = {}
    cases = {}
    for i, q in enumerate(questions, 1):
        story = scope.story.get(q.position)
        if not story or len(set(q.sources)) != len(q.sources):
            raise ValueError("Unknown decision page or repeated source")
        for key in q.sources:
            if key in scope.spans:
                source = scope.spans[key]
                if source["page"] not in story["pdf"]:
                    raise ValueError("Quoted source falls outside the authored page")
            elif key in story["series"]:
                source = scope.series[key]
            else:
                raise ValueError("Unissued evidence identifier")
            evidence[key] = source
        cases[i] = dict(question=q.question, position=q.position, sources=q.sources)
    packet = dict(language=scope.language, issues=cases, evidence=evidence)
    if not cases or len(compact(packet).encode()) > 28_000:
        raise ValueError("Narrow the issues to the decisive evidence")
    return packet


def rebuild(result, changes, authorized):
    """Recompile an edited decision, never carry over the old approval or fingerprint."""
    draft, rows = checked_edition(result)
    record = result.decision_edition
    changes_by_page = {edit.position:edit for edit in changes}
    if len(changes_by_page) != len(changes) or not set(changes_by_page) <= set(authorized):
        raise ValueError("A proposal may only amend a reviewed issue once")
    for key, point in points(draft):
        point.text = record["templates"].get(key, point.text)
    for i, edit in changes_by_page.items():
        if i < 1 or i > len(draft.pages):
            raise ValueError("Invalid page position")
        page = draft.pages[i-1]
        if any(re.search(r'\d|\[\[|[\r\n]', text) for text in (edit.title, edit.takeaway, edit.implication)):
            raise ValueError("Only unquantified reader copy is editable")
        if isinstance(page, Exhibit) != bool(edit.implication.strip()):
            raise ValueError("An implication belongs to an exhibit only")
        if isinstance(page, Exhibit):
            page.implication = edit.implication
        page.title, page.takeaway = edit.title, edit.takeaway
    # Rejoin continuation parts before the native compiler paginates. Only the
    # opening of a split section may set the common headline.
    original = draft.pages
    draft.pages = []
    for i, page in enumerate(original, 1):
        if str(i) in record["continuation_offsets"]:
            if i in changes_by_page or not draft.pages:
                raise ValueError("Edit a section at its opening")
            draft.pages[-1].points.extend(page.points)
            if i <= record["draft"]["introduction_after"]:
                draft.introduction_after -= 1
        else:
            draft.pages.append(page)
    proposal = DecisionDraft.model_validate(draft.model_dump())
    checkpoint = compile_record(result, proposal, rows, record["pages"],
                                focus=read_focus(record["focus"]), reused=True)
    updated = checkpoint["record"]
    for key in ("pages", "numeric_bindings", "qualitative_bindings", "templates", "focus",
                "coverage_locations", "disclosure_locations", "continuation_offsets", "page_budget"):
        if record.get(key) != updated.get(key):
            raise ValueError(f"Comparison changed the reviewed source scope ({key})")
    if record["draft"] == updated["draft"]:
        raise ValueError("No change to the analysis")
    return checkpoint
