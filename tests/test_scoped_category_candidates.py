"""Candidate evidence must be executable without relaxing calculation guards."""
import pytest

from adaptive_document_agent.agent.analysis_planner import AnalysisPlanner
from adaptive_document_agent.agent.candidate_generator import AnalysisCandidateGenerator
from adaptive_document_agent.agent.executor import AnalysisExecutor
from adaptive_document_agent.document_model import DocumentIndex
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.ruled_source_tables import _split_calendar_schedules, value_words
from adaptive_document_agent.models import CandidateScore
from tests.test_analysis_correctness_regressions import observation
from tests.test_ruled_chart_grids import _line
from tests.test_source_header_scope_v141 import analytical, literal


def _run(rows, candidates):
    index = DocumentIndex(rows)
    assert len({c.id for c in candidates}) == len(candidates)
    tasks = AnalysisPlanner().plan([CandidateScore(candidate=c, score=.9) for c in candidates], index)
    results = AnalysisExecutor().execute(tasks, index)
    assert len(results) == len(candidates)
    assert all(r.result is not None and not r.warnings for r in results)
    return results


@pytest.mark.parametrize("field", ["entity", "reporting_basis", "table_context", "currency", "region"])
def test_identical_categories_under_independent_scopes_stay_separate(field):
    rows = []
    for i in range(4):
        group = ["USD", "EUR"][i//2]
        category = ["Local", "Remote"][i%2]
        dims = {"category": category}
        if field not in {"entity", "currency"}:
            dims[field] = group
        rows.append(observation(str(i), period="30 Sep 2024", value=10+i, dimensions=dims,
                                entity=group if field == "entity" and i < 2 else None,
                                currency=group if field == "currency" else "USD", unit="currency"))
    generator = AnalysisCandidateGenerator()
    candidates = generator._category_candidates("Revenue", "category", rows)
    assert len(candidates) == 6
    assert {tuple(c.observation_ids) for c in candidates} == {("0", "1"), ("2", "3")}
    assert {c.id for c in candidates} == {
        c.id for c in generator._category_candidates("Revenue", "category", rows[::-1])}
    _run(rows, candidates)


def test_scope_comparison_and_zero_total_are_never_proposed_as_contribution_shares():
    rows = [observation(str(i), period="2023", entity=group, value=v,
                        dimensions={"reporting_basis": group}) for i, (group, v)
            in enumerate([("Group", 45), ("Company", 51)])]
    gen = AnalysisCandidateGenerator()
    scope = gen._category_candidates("Revenue", "reporting_basis", rows)
    assert {c.analysis_type for c in scope} == {"compare_categories", "rank_values"}
    _run(rows, scope)
    grouped = [observation(str(i), period="2023", value=v, dimensions={"area": name})
               for i, (name, v) in enumerate([("East", 10), ("West", -10)])]
    candidates = gen._category_candidates("Revenue", "area", grouped)
    assert {c.analysis_type for c in candidates} == {"compare_categories", "rank_values"}
    _run(grouped, candidates)
    assert not gen._category_candidates("Revenue", "area", grouped + grouped[:1])


def test_day_first_dates_use_calendar_order_and_respect_minimum_sample_sizes():
    rows = [observation("later", period="30 Jun 2024", value=75),
            observation("earlier", period="31 Dec 2023", value=0)]
    gen = AnalysisCandidateGenerator()
    candidates = gen._period_candidates("Revenue", rows)
    assert [c.analysis_type for c in candidates] == ["absolute_change"]
    assert _run(rows, candidates)[0].result == 75


@pytest.mark.parametrize("subtotal", ["", "Subtotal"])
@pytest.mark.parametrize("raw_only", [True, False])
def test_a_bulleted_breakdown_does_not_absorb_items_beyond_its_total(subtotal, raw_only):
    rows = [["Current assets . . . .", ""], ["– Deposits", "12"], ["– Materials", "7"],
            [subtotal, "19"], ["Other obligations", "84"]]
    table = analytical(literal([["", "2023"], ["", "USD"]], rows))
    if raw_only:
        table.rows.pop(3)
    facts = ObservationExtractor()._table_observations(table)
    assert [f.parent_section for f in facts] == ["Current assets", "Current assets", None]
    assert facts[-1].metric_original == "Other obligations"
    assert table.raw_cells[3] == [subtotal, "19"]


def test_new_calendar_and_entity_are_not_columns_of_the_preceding_flow():
    lines = [_line(0, (170, "2022"), (230, "2023")),
             _line(10, (35, "Sales"), (170, "100"), (230, "200")),
             _line(20, (170, "100"), (230, "200")),
             _line(45, (50, "The Group")),
             _line(55, (162, "31"), (176, "May"), (222, "30"), (236, "June")),
             _line(65, (170, "2023"), (230, "2024")),
             _line(75, (170, "USD"), (230, "USD")),
             _line(90, (60, "–"), (92, "Equipment"), (170, "85"), (230, "120"))]
    first, second = _split_calendar_schedules((10, 0, 300, 110, lines))
    assert first[-1] == lines[:3] and second[-1] == lines[3:]
    assert [w.text for w in value_words(lines[-1], 10)] == ["85", "120"]
    lines[5].words[0].left -= 45
    assert len(_split_calendar_schedules((10, 0, 300, 110, lines))) == 1
