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


def paid_agenda(directory, parent, prior, checksum):
    """Rebind a pinned, completed Luna preflight before paying for another draft."""
    from adaptive_document_agent.models.decision import DecisionAgenda
    from adaptive_document_agent.services.decision_agenda import agenda_checkpoint
    from adaptive_document_agent.services.decision_evidence import budget_for, catalogue

    # restore_checkpoint has already verified the parent document and settlement.
    if not parent or prior is None or not is_complete(prior) or prior.decision_edition:
        raise BudgetStop("Agenda reuse requires a funded, complete research checkpoint")
    folder = directory / parent / "live"
    wire = load(folder / "calls.json")
    usage = load(folder / "llm_usage.json")
    indexes = [i for i, c in enumerate(wire) if c["operation"] in ("DecisionAgenda", "DecisionPanelPlan")]
    if len(indexes) != 1 or indexes[0] >= len(usage):
        raise BudgetStop("Expected one paid preflight")
    index = indexes[0]
    call, receipt = wire[index], usage[index]
    if (call["state"] != "settled" or call["request"] != index + 1
            or call["model"] != LUNA or receipt["resolved_model"] != LUNA
            or receipt["operation"] != call["operation"] or receipt["status"] != "success"
            or receipt["input_tokens"] != call["inputs"] or receipt["output_tokens"] != call["outputs"]
            or not any(c["operation"] == "DecisionDraft" for c in wire[index+1:])):
        raise BudgetStop("Unverified preflight or incomplete writer inputs")
    data = (folder / f"{index+1:03}-{call['operation']}.json").read_bytes()
    rows = catalogue(prior)
    panels = None
    if call["operation"] == "DecisionPanelPlan":
        from adaptive_document_agent.agent.decision_panel_plan import panel_schema, project_plan
        original = panel_schema(rows, budget_for(prior)).model_validate_json(data)
        focus, panels = project_plan(original, rows)
    else:
        focus = DecisionAgenda.model_validate_json(data)
    record = agenda_checkpoint(prior, rows, focus, sha256(data).hexdigest())
    if record["checksum"] != checksum:
        raise BudgetStop("Changed preflight, catalogue, evidence, source or page budget")
    return record, panels


def required_edition(gateway, result, progress, capture, *, agenda=None, panels=None, story=None):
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
                                                 save_checkpoint=compiled, agenda=agenda, native_draft=True,
                                                 plan_panels=True, panels=panels, rejected_story=story)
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
        openai_fast_mode=False, discovery_workers=1, timeout_seconds=600, stop_on_first_error=False))
    prior = restore_checkpoint(args.directory, args.parent, ledger) if args.parent else None
    pin = getattr(args, "agenda_checksum", None)
    story_pin = getattr(args,"story_checksum",None)
    story = None
    if story_pin:
        from .story_checkpoint import checked_story
        if not pin or prior is None:
            raise BudgetStop("A story correction needs the parent, agenda pin and story pin")
        failed = args.directory / args.parent / "live"
        planning_parent = load(failed / "run_summary.json")["parent"]
        planning = restore_checkpoint(args.directory, planning_parent, ledger)
        if (planning.model_dump_json()!=prior.model_dump_json()
                or load(failed / "run_summary.json")["checkpoint_sha256"] !=
                   load(args.directory / planning_parent / "live" / "run_summary.json")["checkpoint_sha256"]):
            raise BudgetStop("Changed underlying research before the story correction")
        agenda, panels = paid_agenda(args.directory,planning_parent,prior,pin)
        story = checked_story(failed,story_pin,agenda,panels)
    else:
        agenda, panels = paid_agenda(args.directory, args.parent, prior, pin) if pin else (None, None)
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
    if agenda:
        summary["agenda_checksum"] = agenda["checksum"]
        if story is not None:
            summary["story_checksum"] = story_pin
        save(folder / "preflight.json", agenda)
        if panels:
            save(folder / "planned_panels.json", panels)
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
        required_edition(gateway, result, progress, capture, agenda=agenda, panels=panels, story=story)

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
    parser.add_argument("--agenda-checksum", help="Pin the billed parent's source-verified preflight for fresh writing")
    parser.add_argument("--story-checksum",help="Pin the billed, rejected storyboard for a new targeted correction")
    parser.add_argument("--env", type=Path, required=True)
    parser.add_argument("--initialize",action="store_true")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
