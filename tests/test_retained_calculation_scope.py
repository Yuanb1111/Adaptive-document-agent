"""A task result becomes a page calculation only through the ordinary evidence checks."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.presentation_insight_recovery import _numeric_support
from adaptive_document_agent.agent.retained_calculation_scope import with_calculation_scope
from adaptive_document_agent.services.presentation_evidence import calculation_catalog
from tests.test_single_metric_enrichment import series


def test_rate_series_keeps_its_point_changes_even_when_analysis_computed_relative_growth():
    rows = series((16, 20, 25), metric="Attendance share", unit="percent")
    packet = dict(findings=[dict(selectable=True, observation_ids=[o.id for o in rows])],
                  calculations=[dict(title="Attendance share CAGR", result=25)])
    snapshot = deepcopy(packet)
    scoped = with_calculation_scope(packet, SimpleNamespace(observations=rows))
    assert packet == snapshot and scoped["calculations"] == snapshot["calculations"]
    entries = scoped["findings"][0]["primary_calculations"]
    assert entries == list(calculation_catalog(rows).values())
    assert {(entry["kind"], entry["value"], entry["unit"]) for entry in entries} == {
        ("absolute_change", 9, "percentage_points"), ("yoy_absolute_change", 4, "percentage_points"),
        ("yoy_absolute_change", 5, "percentage_points")}
    assert _numeric_support("Attendance share rose by 9 percentage points from FY2022 to FY2024.", rows)
    assert not _numeric_support("The calculated CAGR was 25% from FY2022 to FY2024.", rows, [25])


def test_each_finding_uses_only_its_primary_ids_even_with_an_eligible_companion():
    rows = series(metric="Visitors", unit="count")
    packet = dict(findings=[
        dict(selectable=True, observation_ids=["v0", "v1"], allowed_companion_rows=["row-3"]),
        dict(selectable=True, observation_ids=["v2", "v1", "v0"]),
        dict(selectable=True, observation_ids=["v2"]),
        dict(selectable=False, observation_ids=["v0", "v1", "v2"])],
        source_rows=[dict(id="row-3", period="FY2024")])
    short, full, single, unavailable = with_calculation_scope(
        packet, SimpleNamespace(observations=rows))["findings"]
    assert short["allowed_companion_rows"] == ["row-3"]
    assert short["primary_calculations"] == list(calculation_catalog(rows[:2]).values())
    assert all("v2" not in entry["observation_ids"] for entry in short["primary_calculations"])
    cagr, = [c for c in full["primary_calculations"] if c["kind"] == "cagr"]
    assert cagr["observation_ids"] == ["v0", "v1", "v2"]
    assert cagr["periods"] == ["FY2022", "FY2023", "FY2024"]
    assert cagr["value"] == pytest.approx(20)
    assert single["primary_calculations"] == []
    assert "primary_calculations" not in unavailable


@pytest.mark.parametrize("defect", ["missing", "duplicate_id", "ambiguous_row", "anomaly"])
def test_incomplete_or_ambiguous_inputs_never_grant_a_subset_calculation(defect):
    rows = series()
    ids = [o.id for o in rows]
    if defect == "missing":
        rows.pop(1)
    elif defect == "duplicate_id":
        ids.append(ids[1])
    elif defect == "ambiguous_row":
        rows.append(rows[1].model_copy(update=dict(value=500, raw_value="500")))
    else:
        rows[1].anomaly_notes = ["Conflicting levels"]
    packet = dict(findings=[dict(selectable=True, observation_ids=ids)])
    finding, = with_calculation_scope(packet, SimpleNamespace(observations=rows))["findings"]
    assert finding["primary_calculations"] == []
