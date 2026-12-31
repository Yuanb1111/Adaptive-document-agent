"""Opted-in live trials must stop before any key, source or gateway is accessed."""
from types import SimpleNamespace
import json

import pytest

from scripts import run_live_checkpoint, simulate_guided_export


@pytest.mark.parametrize("change", ["missing", "failed", "outdated", "altered", "outline"])
def test_rehearsal_guard_precedes_all_live_inputs(monkeypatch, tmp_path, change):
    path = tmp_path / "simulation.json"
    record = dict(status="passed", source_digest="current",
                  pipeline_version=simulate_guided_export.PIPELINE_VERSION)
    monkeypatch.setattr(simulate_guided_export, "source_digest", lambda: "current")
    monkeypatch.setattr(simulate_guided_export, "_inspect", lambda root: dict(record))
    monkeypatch.setattr(run_live_checkpoint, "settings_for", lambda *a: pytest.fail("Live settings loaded"))
    args = SimpleNamespace(simulation_receipt=path, report_outline="investment-review")
    if change == "outline":
        args.report_outline = None
    if change != "missing":
        alter = {"failed": {"status": "failed"}, "outdated": {"source_digest": "old"},
                 "altered": {"api_calls": 1}, "outline": {}}
        path.write_text(json.dumps({**record, **alter[change]}), encoding="utf-8")
    with pytest.raises((ValueError, FileNotFoundError), match="simulation|simulation.json"):
        run_live_checkpoint.run(args)


def test_rehearsal_preserves_checks_after_data_is_saved(tmp_path, monkeypatch):
    path = tmp_path / "simulation.json"
    record = dict(status="passed", source_digest="demo",
                  pipeline_version=simulate_guided_export.PIPELINE_VERSION)
    path.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(simulate_guided_export, "source_digest", lambda: "demo")
    monkeypatch.setattr(simulate_guided_export, "_inspect", lambda root: dict(record))
    assert simulate_guided_export.require_receipt(path) == record
    monkeypatch.setattr(simulate_guided_export, "source_digest", lambda: "changed")
    with pytest.raises(ValueError, match="stale"):
        simulate_guided_export.require_receipt(path)
