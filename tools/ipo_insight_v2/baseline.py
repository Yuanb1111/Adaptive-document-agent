"""Reproducible, metered Luna arm, retaining live, source-bound checkpoints."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import re
from time import monotonic
from unittest.mock import patch

from adaptive_document_agent.agent import decision_edition
from adaptive_document_agent.agent.decision_disclosures import repair_major_findings
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.services.analysis_deadline import AnalysisDeadline
from adaptive_document_agent.services.decision_evidence import checked_edition
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.utils.pipeline_version import PIPELINE_VERSION
from scripts.run_live_checkpoint import settings_for

from .baseline_gateway import LunaGateway
from .budget import BudgetStop, LUNA
from .evaluation import trace
from .live import load, save
from .meter import account
from .publication import export_checked


def restore_checkpoint(directory, parent, ledger):
    """Verify an earlier, billed A checkpoint. Never accept a reviewed or altered draft."""
    if not re.fullmatch(r"A-[A-Za-z0-9_-]+", parent):
        raise ValueError("Invalid parent run")
    path = directory / parent / "live"
    summary = load(path / "run_summary.json")
    data = (path / "checkpoint.json").read_bytes()
    seen = [row for row in ledger.report()["entries"] if row["arm"] == "A" and row["run"] == parent]
    if (summary["original_sha256"] != ledger.document or summary["complete"] or not seen
            or any(row["model"] != LUNA or row["state"] != "settled" for row in seen)
            or summary["checkpoint_sha256"] != sha256(data).hexdigest()):
        raise BudgetStop("Incompatible parent checkpoint or missing cost receipts")
    result = PipelineResult.model_validate_json(data)
    if (result.document.sha256 != ledger.document or result.decision_edition
            or result.pipeline_version != PIPELINE_VERSION):
        raise ValueError("The checkpoint is stale or includes an existing approval")
    return result


def required_edition(gateway, result, progress, capture):
    """Retain the full gate. Allow one bounded, explicitly rejected, noncritical amendment."""
    if not is_complete(result) or result.decision_edition:
        raise ValueError("A complete evidence checkpoint without approval is required")
    capture(result)
    folder = gateway.folder
    proposal = None

    def compiled(record):
        nonlocal proposal
        proposal = record
        save(folder / "compiled.json", proposal)

    try:
        decision_edition.prepare_decision_edition(gateway, result, required=True, progress=progress,
                                                 save_checkpoint=compiled)
    except ValueError:
        review = gateway.responses.get("SemanticReview")
        if (proposal is None or review is None or review.accepted or result.decision_edition
                or any(x.severity == "critical" for x in review.findings)
                or not any(x.severity == "major" for x in review.findings)):
            raise
        progress("Revising only the cited material issues and checking the full proposal again")
        paired = dict(operation="SemanticReview", source_sha256=result.document.sha256,
                      parent=proposal["checksum"], proposal=review.model_dump(mode="json"))
        save(folder / "rejected_review.json", paired)
        save(folder / "rejected_checkpoint.json", proposal)
        replacement = repair_major_findings(gateway, result, proposal, paired)
        compiled(replacement)
        decision_edition.prepare_decision_edition(gateway, result, required=True, progress=progress,
                                                 resume=replacement)
    checked_edition(result)


def run(args):
    if not re.fullmatch(r"A-[A-Za-z0-9_-]+",args.run):
        raise ValueError("Choose a new A- prefixed run name")
    raw = args.source.read_bytes()
    source = sha256(raw).hexdigest()
    if not (args.directory / "budget.sqlite").exists() and not args.initialize:
        raise BudgetStop("Missing shared account. Initialize only on a new document")
    ledger = account(args.directory, source)
    if args.initialize and ledger.report()["entries"]:
        raise BudgetStop("Existing account. Omit initialization to preserve the earlier charges")
    cfg = settings_for(args.env, "openai", LUNA).model_copy(update=dict(
        openai_fast_mode=False, discovery_workers=1, timeout_seconds=300, stop_on_first_error=False))
    prior = restore_checkpoint(args.directory, args.parent, ledger) if args.parent else None
    output = args.directory / args.run
    folder = output / "live"
    output.mkdir(exist_ok=False)
    folder.mkdir()
    gateway = LunaGateway(cfg, ledger, folder)
    gateway.run_deadline = AnalysisDeadline(limit_seconds=7200)
    summary = dict(status="running", complete=False, original_sha256=source, model=LUNA,
                   pipeline_version=PIPELINE_VERSION, parent=args.parent, provider="openai",
                   started_from_pdf=prior is None, request_cache_enabled=False)
    if prior is not None:
        parent = load(args.directory / args.parent / "live" / "run_summary.json")
        summary["ancestors"] = [*parent.get("ancestors", ()), args.parent]
    started = monotonic()

    def progress(stage):
        summary.update(stage=stage, elapsed_seconds=round(monotonic()-started,2), llm_calls=len(gateway.calls))
        print(stage, flush=True)
        save(folder / "run_summary.json", summary)

    def capture(result):
        data = result.model_dump_json().encode()
        (folder / "checkpoint.json").write_bytes(data)
        summary.update(checkpoint_sha256=sha256(data).hexdigest(), checkpoint_stage=result.pipeline_state)
        save(folder / "run_summary.json", summary)

    def require(gateway, result, *, progress):
        required_edition(gateway, result, progress, capture)

    progress("Starting a funded Luna analysis")
    try:
        with gateway.metered(), patch.object(decision_edition, "prepare_available_edition", require):
            if prior is not None and is_complete(prior):
                result = prior
                require(gateway, result, progress=progress)
            else:
                result = DocumentOrchestrator(gateway).analyse_pdf(raw, resume=prior, progress=progress)
        if not is_complete(result) or not result.decision_edition:
            capture(result)
            summary.update(failed_stage=result.failed_stage, failure_details=result.failure_details)
            raise ValueError("Luna stopped before independent decision approval")
        checked_edition(result)
        proof = gateway.proof()
        result.llm_usage = list(gateway.usage)
        progress("Checking financial claims, rendering the native presentation and reading it back")
        (folder / "analysis_data.json").write_text(result.model_dump_json(), encoding="utf8")
        (folder / "analysis_report.md").write_text(result.report_markdown, encoding="utf8")
        summary.update(export_checked(result, raw, folder))
        (folder / "analysis_data.json").write_text(result.model_dump_json(), encoding="utf8")
        audit = trace(result, folder)
        save(output / "evidence.json", audit)
        proof.update(complete=True, exported=True, first_error_record=False, sha256=summary["output_sha256"],
                     visual_status=summary["visual_status"], parent=args.parent, slides=summary["slide_count"])
        save(output / "verification.json", dict(live=proof))
        summary.update(complete=True, status="complete")
        progress("Luna report and presentation verified")
    except Exception as exc:
        summary.update(status="failed",complete=False,error_type=type(exc).__name__)
        save(folder / "first_error.json",dict(stage=summary["stage"], error_type=type(exc).__name__,
                                             requests=len(gateway.calls)))
        raise
    finally:
        summary.update(elapsed_seconds=round(monotonic()-started,2), llm_calls=len(gateway.calls))
        save(folder / "run_summary.json",summary)
        gateway.persist()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--parent")
    parser.add_argument("--env", type=Path, required=True)
    parser.add_argument("--initialize",action="store_true")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
