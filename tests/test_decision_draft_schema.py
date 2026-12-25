"""The experimental writer cannot exceed a native layout's physical row count."""
from copy import deepcopy
from types import SimpleNamespace

from pydantic import ValidationError
import pytest

from adaptive_document_agent.agent.decision_draft_schema import draft_schema, read_draft
from adaptive_document_agent.models.decision import EXHIBIT_LIMITS, DecisionDraft
from tools.ipo_insight_v2.baseline import paid_agenda
from tools.ipo_insight_v2.budget import BudgetStop, LUNA
from tools.ipo_insight_v2.live import save


@pytest.fixture(scope="module")
def contract():
    schema = draft_schema(4)
    schema.wire_schema()
    return schema


def proposal(layout, n):
    rows = [dict(series=k+1, label=f"Label {k}", mark="bar") for k in range(n)]
    chart = {layout: rows, "title": "Evidence", "takeaway": "Supported comparison",
             "implication": "Check the next period", "context_pages": [5]}
    if layout == "statement":
        chart["reconciliation"] = None
    prose = dict(points=[dict(heading="Question", text="Terms are unclear.", exhibit=None,
                              context_pages=[7], supporting_series=[], passages=[dict(disclosure=1, passage="p7b2")])],
                 title="Terms", takeaway="Access is conditional")
    return dict(subject="Review", introduction_after=1, pages=[prose, chart], coverage=["Terms"])


@pytest.mark.parametrize("layout", EXHIBIT_LIMITS)
def test_bounds_and_lossless_domain_projection(contract, layout):
    lower, upper = EXHIBIT_LIMITS[layout]
    for n in (lower, upper):
        raw = proposal(layout, n)
        expected = deepcopy(raw)
        expected["pages"][0]["layout"] = "narrative"
        page = expected["pages"][1]
        page["layout"] = layout
        page["measures"] = page.pop(layout)
        assert read_draft(contract.model_validate(raw)) == DecisionDraft.model_validate(expected)
    for n in (lower-1, upper+1):
        with pytest.raises(ValidationError):
            contract.model_validate(proposal(layout, n))


def test_reject_multiple_layouts_and_page_overruns(contract):
    data = proposal("balances", 5)
    page = data["pages"][1]
    page["charts"] = page["balances"][:2]
    with pytest.raises(ValidationError):
        contract.model_validate(data)
    del page["charts"]
    point = data["pages"][0]["points"][0]
    point["text"] = "Rule 9 requires compliance."
    with pytest.raises(ValidationError):
        contract.model_validate(data)
    point["text"] = "The estimate assumes [[p18q9]] and [[o12-3]]."
    assert read_draft(contract.model_validate(data)).pages[0].points[0].text == point["text"]
    data["pages"] *= 3
    with pytest.raises(ValidationError):
        contract.model_validate(data)


def test_agenda_resume_requires_a_real_draft_attempt_and_same_paid_model(tmp_path, monkeypatch):
    import tools.ipo_insight_v2.baseline as baseline
    monkeypatch.setattr(baseline, "is_complete", lambda x: True)
    prior = SimpleNamespace(decision_edition=None)
    with pytest.raises(BudgetStop):
        paid_agenda(tmp_path, None, prior, "pin")
    folder = tmp_path / "A-failed" / "live"
    folder.mkdir(parents=True)
    request = dict(operation="DecisionAgenda", request=1, model=LUNA, state="settled", inputs=18, outputs=7)
    receipt = dict(operation="DecisionAgenda", resolved_model=LUNA, status="success", input_tokens=18, output_tokens=7)
    save(folder / "calls.json", [request])
    save(folder / "llm_usage.json", [receipt])
    with pytest.raises(BudgetStop):
        paid_agenda(tmp_path, "A-failed", prior, "pin")
    save(folder / "calls.json", [request, dict(operation="DecisionDraft")])
    save(folder / "llm_usage.json", [dict(receipt, output_tokens=6)])
    with pytest.raises(BudgetStop):
        paid_agenda(tmp_path, "A-failed", prior, "pin")
