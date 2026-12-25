"""Run only after a verified live Luna publication. No production registration."""
from __future__ import annotations

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from .budget import BudgetStop, LUNA, TERRA, SOL, TARGETS, USD
from .assessment import assessment
from .evaluation import compare, trace, outcome, verify_pair
from .live import Experiment, save, load
from .meter import account, write_report
from .publication import export_checked, research_report
from .research import research
from .scope import baseline, describe
from .source_audit import inspect_rows, require_source_matches


def ledger_check(ledger, folder):
    """Both arms must use this PDF's existing account, including the successful A call log."""
    records = ledger.report()["entries"]
    rows = [r for r in records if r["arm"] == "A" and r["run"] == folder.name]
    proof = load(folder / "verification.json")["live"]
    if (len(rows) != 1 or rows[0]["state"] not in ("historical", "settled")
            or rows[0]["model"] != LUNA or rows[0]["requests"] != proof["transmissions"]
            or rows[0]["inputs"] != proof["totals"]["input_tokens"]
            or rows[0]["outputs"] != proof["totals"]["output_tokens"]
            or rows[0]["cached_input"] != proof["totals"]["cached_input_tokens"]):
        raise BudgetStop("The live baseline is missing from the shared account")


def breakdown(report, baseline_run, b_run, *, ancestors=()):
    entries = report["entries"]

    def cost(rows):
        return dict(estimate=sum(r["estimate_nusd"] or 0 for r in rows)/USD,
                    committed=sum(r["committed_nusd"] for r in rows)/USD,
                    requests=sum(r["requests"] for r in rows))

    dependencies = {baseline_run, *ancestors}
    baseline_rows = [r for r in entries if r["run"] in dependencies and r["arm"] == "A"]
    b = [r for r in entries if r["run"] == b_run and r["arm"] == "B"]
    if {r["model"] for r in b if r["state"] == "settled"} != {LUNA,TERRA,SOL}:
        raise BudgetStop("A true three-model comparison needs three confirmed model receipts")
    return dict(baseline=cost(baseline_rows), incremental_B=cost(b), combined_successful_pair=cost(baseline_rows+b),
                all_attempts=cost(entries), available=report["available_usd"],
                by_model={m:dict(cost([r for r in entries if r["model"] == m]), target=t/USD)
                          for m,t in TARGETS.items()})


def run(args):
    raw = args.source.read_bytes()
    if not (args.directory / "budget.sqlite").is_file():
        raise BudgetStop("The successful baseline's account is required")
    ledger = account(args.directory, sha256(raw).hexdigest())
    original = baseline(args.baseline, raw)
    ledger_check(ledger, args.baseline)
    print("Reopening the exported Luna presentation and financial evidence", flush=True)
    a = trace(original, args.baseline / "live")
    original_rows = inspect_rows(raw, original)
    save(args.directory / (args.baseline.name + "-financial-rows.json"), original_rows)
    require_source_matches(original_rows, a)
    output = args.directory / args.run
    session = Experiment(args.directory, output, original.document.sha256, args.env)
    summary = dict(complete=False, baseline=args.baseline.name, source=original.document.sha256,
                   mode="common evidence, fresh targeted research, independent review",
                   production_release=False)
    save(output / "A_evidence.json", a)
    (output / "A_research_report.md").write_text(research_report(original), encoding="utf8")
    try:
        revised = research(session, original)
        revised.report_markdown = research_report(revised)
        (output / "analysis_report.md").write_text(revised.report_markdown, encoding="utf8")
        (output / "analysis_data.json").write_text(revised.model_dump_json(indent=2), encoding="utf8")
        summary.update(export_checked(revised, raw, output))
        (output / "analysis_data.json").write_text(revised.model_dump_json(indent=2), encoding="utf8")
        b = trace(revised, output)
        save(output / "B_evidence.json", b)
        verify_pair(a, b)
        revised_rows = inspect_rows(raw, revised)
        require_source_matches(revised_rows, b)
        if revised_rows != original_rows:
            raise ValueError("The two financial source audits disagree")
        ratings = compare(session, original, revised)
        gates = {arm:outcome(proof, ratings, arm) for arm,proof in (("A",a),("B",b))}
        summary.update(gates=gates, consistent_non_regression=all(
            r[k] != "A" for r in ratings for k in ("research", "narrative")))
        budget = ledger.report()
        summary["cost_usd"] = breakdown(budget, args.baseline.name, args.run,
            ancestors=load(args.baseline / "live" / "run_summary.json").get("ancestors", ()))
        summary["complete"] = all(all(g.values()) for g in gates.values())
        report = assessment(summary, ratings, a, b, original_rows, describe(original), describe(revised), budget)
        (output / "acceptance.md").write_text(report, encoding="utf8")
        if not summary["complete"]:
            raise ValueError("An independent research, evidence or presentation gate did not pass")
        print("Verified comparison", summary, flush=True)
    except Exception as exc:
        summary.update(error_type=type(exc).__name__)
        raise
    finally:
        save(output / "run_summary.json", summary)
        write_report(ledger, args.directory / "budget.json")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--env", type=Path, required=True)
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    if not args.run.startswith("B-") or Path(args.run).name != args.run:
        parser.error("Use a new B- prefixed run name")
    run(args)


if __name__ == "__main__":
    main()
