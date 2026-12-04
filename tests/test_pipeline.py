import pymupdf
import pytest

from adaptive_document_agent.agent.executor import AnalysisExecutor
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.agent.presentation_planner import PresentationPlanner
from adaptive_document_agent.agent.presentation_topic_selector import series_directory
from adaptive_document_agent.document_model import DocumentIndex
from adaptive_document_agent.models import AnalysisTask, Observation, ValidationIssue
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings, MockLLMClient, ProviderName
from adaptive_document_agent.utils.ids import stable_id


def synthetic_time_series_pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Revenue 2023 = 100\nRevenue 2024 = 120\nRevenue 2025 = 150")
    value = document.tobytes()
    document.close()
    return value


def test_complete_mock_free_pipeline_uses_python_for_calculations() -> None:
    result = DocumentOrchestrator().analyse_pdf(synthetic_time_series_pdf())
    from adaptive_document_agent.utils.pipeline_version import PIPELINE_VERSION
    assert result.pipeline_version == PIPELINE_VERSION
    assert result.document.page_count == 1
    assert len(result.observations) == 3
    assert any(task.analysis_type == "percentage_change" for task in result.analysis_plan)
    growth = next(item for item in result.analysis_results if item.task_id == next(task.id for task in result.analysis_plan if task.analysis_type == "percentage_change"))
    assert growth.result == 50
    assert growth.result_type == "calculated_result"
    assert growth.evidence
    assert "Calculated Result" in result.report_markdown


def test_scope_preview_selects_complete_small_document_without_deep_analysis() -> None:
    preview = DocumentOrchestrator().preview_scope(synthetic_time_series_pdf())
    assert preview.page_count == 1
    assert preview.selected_page_count == 1
    assert [(item.start_page, item.end_page) for item in preview.page_ranges] == [(1, 1)]


def test_monetary_share_pipeline_skips_old_table_cache_and_reuses_new_cache(monkeypatch):
    from adaptive_document_agent.agent import orchestrator
    from adaptive_document_agent.models.table import ExtractedTable, TableRow

    class MemoryCache:
        def __init__(self):
            self.values = {}
            self.requested = []

        def get_model(self, key, model):
            self.requested.append(key)
            assert not key.startswith(("tables-v9-", "tables-v10-")), "Old inferred roles and mixed periods must not be reused"
            value = self.values.get(key)
            return value.model_copy(deep=True) if value is not None else None

        def set_model(self, key, value):
            self.values[key] = value.model_copy(deep=True)

    calls = []

    def extract_tables(self, raw, *, page_numbers=None):
        calls.append(page_numbers)
        return {1: [ExtractedTable(
            table_id="share_amount", page=1, headers=["Metric", "2023", "2024"],
            column_periods=[None, "2023", "2024"], column_types=["label", "amount", "amount"],
            default_unit="currency", default_currency="USD", default_raw_unit="USD '000",
            default_unit_scale=1000,
            rows=[TableRow(cells=["Share of profit of an associate", "100", "125"], page=1)],
        )]}

    monkeypatch.setattr(orchestrator.TableExtractor, "extract", extract_tables)
    cache = MemoryCache()
    raw = synthetic_time_series_pdf()
    for _ in range(2):
        result = DocumentOrchestrator(cache=cache).analyse_pdf(raw)
        observations = [o for o in result.observations if o.metric_original == "Share of profit of an associate"]
        assert [o.value for o in observations] == [100000, 125000]
        assert all(o.unit_family == "currency" and o.unit_scale == 1000 for o in observations)
    assert len(calls) == 1
    from adaptive_document_agent.utils.pipeline_version import EXTRACTION_VERSION
    assert any(key.startswith(f"tables-{EXTRACTION_VERSION}-") for key in cache.values)


def test_targeted_observations_extend_instead_of_replace_fact_base() -> None:
    broad = [Observation(id="broad", metric_original="Revenue", value=100, raw_value="100", confidence=0.9)]
    targeted = [
        Observation(id="broad", metric_original="Revenue", value=100, raw_value="100", confidence=0.9),
        Observation(id="new", metric_original="Margin", value=20, raw_value="20", unit="percent", confidence=0.9),
    ]
    merged = DocumentOrchestrator._merge_observations(broad, targeted)
    assert {item.id for item in merged} == {"broad", "new"}


def test_conflicting_same_context_values_block_calculation() -> None:
    observations = [
        Observation(id="a", metric_original="Measure", value=100, raw_value="100", period="2024", confidence=0.9),
        Observation(id="b", metric_original="Measure", value=120, raw_value="120", period="2024", confidence=0.9),
        Observation(id="c", metric_original="Measure", value=140, raw_value="140", period="2025", confidence=0.9),
    ]
    task = AnalysisTask(
        id="task_conflict",
        title="Measure change",
        description="Compare periods",
        analysis_type="absolute_change",
        tool_name="absolute_change",
        required_metrics=["measure"],
        observation_query={"observation_ids": [item.id for item in observations]},
        reason="Multiple periods exist",
        expected_output="number",
    )
    result = AnalysisExecutor().execute([task], DocumentIndex(observations))[0]
    assert result.result is None
    assert "conflict" in result.warnings[0].casefold()


@pytest.mark.parametrize('brief_outcome', ['normal', 'audit_success', 'audit_failure'])
def test_missing_introduction_stops_after_semantic_selection_without_purchasing_brief(monkeypatch, brief_outcome) -> None:
    from adaptive_document_agent.agent.executive_brief import ExecutiveBriefWriter
    generate = ExecutiveBriefWriter.generate
    brief_calls = []

    def audited_brief(self, snapshot, **kwargs):
        brief_calls.append(brief_outcome)
        brief = generate(self, snapshot, **kwargs)
        if brief_outcome != 'normal':
            issue = ValidationIssue(code='executive_brief_repair_audit', stage='report',
                message='Original brief and item patch must survive the separate snapshot.')
            snapshot.validation_warnings.extend([issue, issue])
            if brief_outcome == 'audit_failure':
                raise ValueError('Brief repair rejected after recording its audit.')
        return brief

    monkeypatch.setattr(ExecutiveBriefWriter, 'generate', audited_brief)
    pdf = synthetic_time_series_pdf()
    baseline = DocumentOrchestrator().analyse_pdf(pdf)
    candidate_ids = [item.id for item in baseline.candidates]
    task = baseline.analysis_plan[0]
    topic_directory, topic_lookup = series_directory(baseline)
    topic_series_id = topic_directory[0]["id"]
    topic_chart_id = stable_id("chart", "topic_series", *(item.id for item in topic_lookup[topic_series_id]))
    plan_presentation = PresentationPlanner.plan

    def plan_with_display_chart(planner, snapshot):
        plan = plan_presentation(planner, snapshot)
        base = next(chart for chart in snapshot.charts if chart.id == topic_chart_id)
        display = base.model_copy(update={'id': 'display_chart', 'chart_type': 'bar'})
        snapshot.charts.append(display)
        for slide in plan.slides:
            slide.chart_ids = [display.id if cid == base.id else cid for cid in slide.chart_ids]
        return plan

    monkeypatch.setattr(PresentationPlanner, 'plan', plan_with_display_chart)
    responses = [
        {"summary": "Three-year revenue series", "metrics": ["Revenue"], "time_periods": ["2023", "2024", "2025"]},
        {
            "document_type": "Revenue performance report",
            "document_purpose": "Review revenue changes",
            "overview_title": "Revenue overview",
            "document_summary": "The document reports a three-year revenue series.",
            "document_summary_pages": [1],
        },
        {"mappings": [{"original_name": "Revenue", "canonical_name": "revenue", "confidence": 0.95, "reason": "Explicit context"}]},
        {"scores": [{"candidate_id": identifier, "score": 0.9, "reasons": ["Relevant and complete"], "rejected": False} for identifier in candidate_ids]},
        {"insights": [{"id": "insight_mock", "title": task.title, "narrative": "The validated series changed over the reported period.", "kind": "calculated_result", "confidence": 0.9, "result_ids": [task.id]}]},
        {"title": "Revenue Performance Analysis", "sections": [{"title": "Revenue Performance", "purpose": "Explain the validated change.", "insight_ids": ["insight_mock"]}]},
        {"topics": [{"id": "revenue", "title": "Revenue movement", "question": "How did revenue change?",
                     "rationale": "The document contains one comparable series.", "series_ids": [topic_series_id]}]},
        {"decisions": [{"topic_id": "revenue", "supported": True,
                        "reason": "The selected literal revenue rows support this revenue question."}]},
        {"pages": []},  # No introductory source pages in this synthetic document.
        {"title": "Key takeaways", "items": [{"label": "Revenue",
            "text": "Revenue was 150 in 2025, compared with 100 in 2023.",
            "evidence": [{"page": 1, "text": baseline.document.pages[0].text}]}]},
        {"items": [{"index": 0, "accepted": True, "numeric_comparison": True,
            "reason": "Revenue compares the same annual metric and units.",
            "comparisons": [{"claim": "Revenue was 150 in 2025, compared with 100 in 2023.",
                "start_value": "100", "end_value": "150", "direction": "increase",
                "start_context": baseline.document.pages[0].text,
                "end_context": baseline.document.pages[0].text,
                "start_duration_months": 12, "end_duration_months": 12}]}]},
    ]
    client = MockLLMClient(responses)
    settings = LLMSettings(provider=ProviderName.MOCK, model="mock", presentation_strategy='full_catalog')
    result = DocumentOrchestrator(LLMGateway(client, settings)).analyse_pdf(pdf)
    assert result.profile.document_type == "Revenue performance report"
    assert result.analysis_plan
    assert result.insights[0].evidence
    assert result.report_plan.sections[0].title == "Revenue Performance"
    assert result.presentation_plan is not None
    assert result.presentation_plan.slides[1].title == "Document at a Glance"
    assert "## Revenue overview" in result.report_markdown
    # No mandatory opening was sourced. Do not spend another generation/review
    # pair regardless of what the optional briefing writer would have done.
    assert len(client.calls) == 9 and len(client.responses) == 2
    assert not brief_calls and result.executive_brief is None
    assert result.pipeline_state == 'partial' and result.retry_from == 'reporting'
    codes = {issue.code for issue in result.validation_warnings}
    assert {'company_introduction_unavailable', 'editorial_stages_skipped'} <= codes
    assert not {'executive_brief_repair_audit', 'executive_brief_unavailable'} & codes
    assert result.model_validate_json(result.model_dump_json()).validation_warnings == result.validation_warnings
    assert [(o.id, o.raw_value, o.value, o.period, o.evidence) for o in result.observations] == [
        (o.id, o.raw_value, o.value, o.period, o.evidence) for o in baseline.observations]
    assert result.analysis_results and all(item.result is not None for item in result.analysis_results)
    assert result.presentation_plan.planning_origin == "topic_compilation"
    assert 'display_chart' in {chart.id for chart in result.charts}
    assert any('display_chart' in slide.chart_ids for slide in result.presentation_plan.slides)
    assert result.pipeline_total_ms >= max(result.timings_ms.values())
    assert {"insights", "report_outline", "topic_selection", "slide_plan"} <= result.stage_details_ms.keys()


def test_presentation_plan_failure_does_not_discard_completed_analysis(monkeypatch: pytest.MonkeyPatch) -> None:
    pdf = synthetic_time_series_pdf()
    baseline = DocumentOrchestrator().analyse_pdf(pdf)
    candidate_ids = [item.id for item in baseline.candidates]
    task = baseline.analysis_plan[0]
    responses = [
        {"summary": "Three-year revenue series", "metrics": ["Revenue"], "time_periods": ["2023", "2024", "2025"]},
        {
            "document_type": "Revenue performance report",
            "document_purpose": "Review revenue changes",
            "overview_title": "Revenue overview",
            "document_summary": "The document reports a three-year revenue series.",
            "document_summary_pages": [1],
        },
        {"mappings": [{"original_name": "Revenue", "canonical_name": "revenue", "confidence": 0.95, "reason": "Explicit context"}]},
        {"scores": [{"candidate_id": identifier, "score": 0.9, "reasons": ["Supported"], "rejected": False} for identifier in candidate_ids]},
        {"insights": [{"id": "insight_mock", "title": task.title, "narrative": "Revenue changed across the period.", "kind": "calculated_result", "confidence": 0.9, "result_ids": [task.id]}]},
        {"title": "Revenue Analysis", "sections": [{"title": "Revenue", "purpose": "Explain the change.", "insight_ids": ["insight_mock"]}]},
    ]
    client = MockLLMClient(responses)
    # Exercise the legacy planner recovery stage deliberately. The default
    # retained-analysis route stops earlier on an unavailable selection; its
    # checkpoint/zero-downstream-call contract is tested in test_retained_analysis_v216.
    gateway = LLMGateway(client, LLMSettings(provider=ProviderName.MOCK, model="mock",
                                            presentation_strategy='full_catalog'))
    generate_report = DocumentOrchestrator._generate_report
    def audited_report(self, *args, **kwargs):
        output = generate_report(self, *args, **kwargs)
        output.validation_warnings.append(ValidationIssue(code='retained_reporting_audit', stage='report',
            message='Completed report diagnostics remain beside later planning failures.'))
        return output
    monkeypatch.setattr(DocumentOrchestrator, '_generate_report', audited_report)

    planning_calls = []
    def fail_plan(self: PresentationPlanner, result: object) -> None:
        planning_calls.append(result)
        result.validation_warnings.append(ValidationIssue(
            code="presentation_insight_recovery_rejected", stage="presentation",
            message="Original draft and evidence-scope rejection must survive the planning snapshot.",
        ))
        raise ValueError("invalid presentation plan")

    monkeypatch.setattr(PresentationPlanner, "plan", fail_plan)
    result = DocumentOrchestrator(gateway).analyse_pdf(pdf)

    assert len(planning_calls) == 1
    assert result.presentation_plan is not None
    assert result.report_markdown
    assert result.pipeline_state == 'partial' and result.retry_from == 'reporting'
    assert result.executive_brief is None
    assert result.observations and result.analysis_results
    assert result.model_validate_json(result.model_dump_json()).analysis_results == result.analysis_results
    assert any(issue.code == "presentation_plan_failed" for issue in result.validation_warnings)
    assert any(issue.code == "presentation_plan_fallback" for issue in result.validation_warnings)
    assert sum(issue.code == "presentation_insight_recovery_rejected" for issue in result.validation_warnings) == 1
    assert sum(issue.code == 'retained_reporting_audit' for issue in result.validation_warnings) == 1
    assert any(issue.code == 'company_introduction_unavailable' for issue in result.validation_warnings)
    assert any(issue.code == 'editorial_stages_skipped' for issue in result.validation_warnings)
