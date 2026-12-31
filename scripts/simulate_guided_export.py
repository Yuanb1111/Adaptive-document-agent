"""Offline rehearsal of the packaged research outline and real PowerPoint export.

Run from the source checkout with the test extras installed. No user PDF, keys,
cloud client or paid ledger is used. Only the local renderer is invoked.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

from adaptive_document_agent.utils.pipeline_version import PIPELINE_VERSION

ROOT = Path(__file__).resolve().parents[1]
FILES = ("generated-local-test.pdf", "analysis_data.json", "analysis_presentation.pptx", "pptx_qa.json")
FIXTURES = ("test_guided_category_pages", "test_guided_exhibits", "test_guided_printed_figures",
            "test_guided_report", "guided_rehearsal", "test_guided_gateway")


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_digest():
    """Invalidate the rehearsal after a code, prompt, template or fixture change."""
    paths = [p for p in (ROOT / "adaptive_document_agent").rglob("*") if p.is_file()
             and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo")]
    paths += [ROOT / "scripts" / name for name in ("run_live_checkpoint.py", "simulate_guided_export.py")]
    paths += [ROOT / "tests" / f"{name}.py" for name in FIXTURES]
    rows = [(p.relative_to(ROOT).as_posix(), _sha(p)) for p in sorted(paths)]
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def _require(ok, message):
    if not ok:
        raise ValueError("Guided simulation failed: " + message)


def _inspect(root: Path):
    """Inspect actual persisted evidence, not a progress message or a boolean flag."""
    from pptx import Presentation
    from adaptive_document_agent.agent.guided import load_outline
    from adaptive_document_agent.models import PipelineResult
    from adaptive_document_agent.services.guided_render import verify_guided_export
    from adaptive_document_agent.services.pipeline_completion import is_complete
    from adaptive_document_agent.services.qa_reporter import run_comprehensive_qa

    pdf, data, file, qa = (root / name for name in FILES)
    result = PipelineResult.model_validate_json(data.read_bytes())
    report = result.guided_report
    _require(result.pipeline_version == PIPELINE_VERSION and not result.llm_usage and is_complete(result)
             and result.document.sha256 == _sha(pdf), "wrong source, billable usage or incomplete analysis")
    _require(report.outline == load_outline("investment-review"), "different research outline")
    _require(not run_comprehensive_qa(result, auto_repair=False).critical_errors, "critical analysis errors")
    _require(len(report.history) == 1 and report.history[0]["repair_keys"] == ["company"]
             and report.pages[0].points[1].references == ["P4.1"], "rejection or targeted repair missing")
    votes = {v.role: len(v.verdicts) for v in report.reviews}
    size = len(report.outline.sections)
    _require(len(votes) == 3 and all(n == size for n in votes.values()), "incomplete independent reviews")
    checks = json.loads(qa.read_bytes())
    _require(checks["status"] == "passed" and checks["facts_preserved"] and not checks["issues"]
             and checks["output_sha256"] == _sha(file) and checks["slide_count"] == size
             and checks["pipeline_version"] == PIPELINE_VERSION, "render or evidence check failed")
    deck = Presentation(file)
    verify_guided_export(deck, result)
    styles = Counter(c.chart_type for c in result.charts)
    tables = sum(s.has_table for slide in deck.slides for s in slide.shapes)
    counts = {sec.key: sum(s.has_chart for s in slide.shapes)
              for sec, slide in zip(report.outline.sections, deck.slides, strict=True)}
    _require(all(counts[k] == 2 for k in ("market", "position", "proceeds"))
             and sum(counts.values()) == len(result.charts), "missing or unplanned companion chart")
    _require({"horizontal_bar", "doughnut", "line", "bar"} <= styles.keys() and tables
             and len(deck.slides) == size, "missing chart variety, table or slide")
    return dict(status="passed", pipeline_version=PIPELINE_VERSION, source_digest=source_digest(),
                artifacts={name: _sha(root / name) for name in FILES}, api_calls=0,
                slides=size, styles=dict(styles), charts_per_page=counts, tables=tables,
                repaired=["company"], final_votes=votes)


def require_receipt(path: Path):
    """Fail before consulting credentials when a requested rehearsal is absent or stale."""
    record = json.loads(path.read_bytes())
    _require(record.get("status") == "passed" and record.get("source_digest") == source_digest()
             and record.get("pipeline_version") == PIPELINE_VERSION, "missing, stale or failed receipt")
    _require(record == _inspect(path.parent), "receipt does not match the inspected files")
    return record


def _offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.sendmsg"}:
        raise RuntimeError("No network permitted in a local guided simulation")


def simulate(args):
    from adaptive_document_agent.agent.guided import load_outline
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    from adaptive_document_agent.services.llm.sponsored import route, LUNA, TERRA, SOL
    from adaptive_document_agent.services.pipeline_completion import is_complete
    from tests.guided_rehearsal import RehearsalGateway, rehearsal_paper
    from scripts.run_live_checkpoint import export_verified

    args.output.mkdir(parents=True, exist_ok=False)
    before = source_digest()
    source = rehearsal_paper(extra=2)
    # The first source review rejects a page and asks to see an additional passage.
    gateway = RehearsalGateway(reject=True)
    result = DocumentOrchestrator(gateway).analyse_pdf(source, report_outline=load_outline("investment-review"))
    _require(is_complete(result), str(result.failure_details))
    rounds = Counter(route(stage, op) for stage, op in gateway.calls if op.endswith("Review"))
    _require(rounds == {LUNA: 2, TERRA: 2, SOL: 2}, "independent review routes were not replayed")
    _require(gateway.writes.count("company") == 2, "missing correction")
    (args.output / FILES[0]).write_bytes(source)
    (args.output / FILES[1]).write_text(result.model_dump_json(), encoding="utf-8")
    export_verified(result, source, args)
    receipt = _inspect(args.output)
    _require(before == receipt["source_digest"], "code changed during simulation")
    (args.output / "simulation.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return receipt


if __name__ == "__main__":
    sys.addaudithook(_offline)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--render-node", type=Path)
    parser.add_argument("--render-module", type=Path)
    print(json.dumps(simulate(parser.parse_args()), indent=2))
