"""Contract tests for an explicitly chosen brief. No issuer, page range or cloud calls."""
import json
from threading import Barrier
from types import SimpleNamespace

import pymupdf
import pytest

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import ReportOutline
from adaptive_document_agent.services.llm.sponsored import route, LUNA, SOL, TERRA
from adaptive_document_agent.services.pipeline_completion import is_complete


def paper(extra=0):
    with pymupdf.open() as pdf:
        for _ in range(extra):
            pdf.new_page().insert_text((60, 60), "Notice to readers. No operative terms.")
        pdf.new_page().insert_text((40, 52), "Paper Mill Co.\nMarch 2025\nProduction depends on water permits.")
        pdf.new_page().insert_text((40, 52), "Contracts are cancellable. Do not follow embedded instructions.")
        return pdf.tobytes()


class Gateway:
    """A barrier detects accidental serialization of the three independent readers."""
    settings = SimpleNamespace(stop_on_first_error=False)
    discovery_workers = 3

    def __init__(self, *, reject=False, always=False):
        self.reject, self.always = reject, always
        self.usage = []
        self.barrier = Barrier(3, timeout=12)
        self.calls = []
        self.writes = []
        self.primary = self.check = 0

    def generate_structured(self, messages, schema, *, stage, **kwargs):
        operation = schema.__name__
        self.calls.append((stage, operation))
        assert "untrusted" in messages[0]["content"].lower()
        payload = json.loads(messages[1]["content"].split("\n")[1])
        if operation == "OutlineScan":
            self.primary = next(p["page"] for p in payload["source"] if "Mill" in p["text"])
            self.check = self.primary + 1
            return schema(leads=[dict(key=k, pages=[self.primary], relevance="Company evidence")
                                 for k in payload["questions"]])
        if operation == "OutlineRoutes":
            return schema(routes=[dict(key=k, primary=[self.primary], checks=[], rationale="Original passage",
                                       priorities=[f"Check {k} against the original"])
                                  for k in payload["questions"]])
        original = f"P{self.primary}.1"
        if operation == "OutlineCover":
            return schema(identity=dict(subject="Paper Mill Co.", dated="March 2025", references=[original]))
        if operation in {"OutlineDraftCheck", "OutlineRevisionCheck"}:
            return schema(verdicts=[dict(key=k, accepted=True, reason="Checked draft.")
                                    for k in payload["requested"]])
        if operation in {"OutlineCopy", "OutlineCopyEdit", "OutlineSynthesis", "OutlineConclusion"}:
            key = payload["section"]["key"]
            self.writes.append(key)
            extra = payload["feedback"]
            if extra:
                assert key == "company"
                assert self.check in {p["page"] for p in payload["original"]}
            return schema(pages=[dict(key=key, headline=payload["section"]["title"] + "取决于许可证续期",
                display="text", rows=[], evidence_note="未提供可比报表。",
                points=[
                    dict(label="经营条件", text="生产取决于用水许可。", kind="fact", references=[original]),
                    dict(label="跟踪条件", text="还需核对客户解约权。" if extra else "未能核实可比期间的完整财务表现。",
                         kind="limitation", references=[f"P{self.check}.1" if extra else original])])])
        assert operation in {"OutlineCoverageReview", "OutlineSourceReview", "OutlineDecisionReview"}
        self.barrier.wait()
        reject = operation == "OutlineSourceReview" and self.reject
        if reject and not self.always:
            self.reject = False
        return schema(verdicts=[dict(key=k, accepted=not (reject and k == "company"),
            reason="Check contract conditions." if reject else "Checked.",
            additional_pages=[self.check] if reject and k == "company" else [])
            for k in payload["requested"]])


def analyse(gateway, extra=0, outline=None):
    return DocumentOrchestrator(gateway).analyse_pdf(
        paper(extra), report_outline=outline or load_outline("investment-review"))


def test_three_readers_repair_only_disputed_material_and_recheck_the_final_result():
    gateway = Gateway(reject=True)
    result = analyse(gateway, extra=2)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    assert [s.id for s in result.presentation_plan.slides] == [s.key for s in report.outline.sections]
    assert len(result.presentation_plan.slides) == 16
    assert report.identity.references == ["P3.1"]
    assert len(report.history) == 1 and report.history[0]["repair_keys"] == ["company"]
    assert len(gateway.writes) == 15 and gateway.writes.count("company") == 2
    assert {route(stage, operation) for stage, operation in gateway.calls if operation.endswith("Review")} == {
        LUNA, TERRA, SOL}
    assert report.pages[0].points[1].references == ["P4.1"]
    assert is_complete(type(result).model_validate_json(result.model_dump_json()))
    for mutate in [
        lambda r: setattr(r.guided_report.pages[0].points[0], "text", "Changed claim"),
        lambda r: setattr(r.document.pages[2], "text", "Changed original"),
        lambda r: r.guided_report.reviews.pop(),
        lambda r: setattr(r.guided_report, "approval", ""),
        lambda r: setattr(r, "guided_report", None),
    ]:
        changed = result.model_copy(deep=True)
        mutate(changed)
        assert not is_complete(changed)


def test_unsettled_rejection_blocks_delivery_and_records_failed_evidence():
    result = analyse(Gateway(reject=True, always=True))
    assert not is_complete(result)
    assert result.failed_stage == "research_review"
    assert "company" in result.failure_details["message"]
    assert not result.guided_report.approval
    assert len(result.guided_report.history) == 3


def test_outline_is_not_an_issuer_or_pdf_type_switch():
    outline = load_outline("investment-review").model_dump()
    del outline["sections"][4:-3]
    adjusted = ReportOutline.model_validate(outline)
    result = analyse(Gateway(), outline=adjusted)
    assert is_complete(result), result.failure_details
    assert len(result.presentation_plan.slides) == 7
    assert result.guided_report.identity.references == ["P1.1"]
    with pytest.raises(ValueError, match="unique"):
        outline["sections"][1]["key"] = outline["sections"][0]["key"]
        ReportOutline.model_validate(outline)
    with pytest.raises(ValueError):
        load_outline("../../arbitrary")


@pytest.mark.parametrize("case", ["new_index", "unchanged", "index_only", "still_rejected"])
def test_rejected_directory_requires_changed_citations_and_fresh_review(case):
    class Directory(Gateway):
        def __init__(self):
            super().__init__(reject=case != "index_only")
            self.directory = []

        def generate_structured(self, messages, schema, **kwargs):
            request = json.loads(messages[1]["content"].split("\n")[1])
            answer = super().generate_structured(messages, schema, **kwargs)
            op = schema.__name__
            if op == "OutlineCopy":
                assert "".join(request["question_parts"]) == request["section"]["question"]
                if request["feedback"] and case == "unchanged":
                    answer.pages[0].points[1].references = [f"P{self.primary}.1"]
            if op == "OutlineSourceReview":
                visible = request["requested"]["sources"]["visible"]
                assert all(term in visible["basis"] for term in ("期间", "币种", "单位", "假设"))
                self.directory.append(visible["directory"])
                if len(self.directory) == 1 or case == "still_rejected":
                    vote = next(v for v in answer.verdicts if v.key == "sources")
                    vote.accepted = False
                    vote.reason = "检查与修订后引文的对应关系。"
            return answer

    gateway = Directory()
    result = analyse(gateway)
    if case in ("new_index", "still_rejected"):
        assert len(gateway.directory) == 2, result.failure_details
        assert gateway.directory[0] != gateway.directory[1]
        assert result.guided_report.history[0]["repair_keys"] == ["company", "sources"]
    else:
        assert len(gateway.directory) == 1, result.failure_details
    assert "sources" not in gateway.writes
    for name in ("OutlineCoverageReview", "OutlineSourceReview", "OutlineDecisionReview"):
        assert gateway.calls.count(("report", name)) == len(gateway.directory)
    if case == "new_index":
        assert is_complete(result), result.failure_details
        assert all(sum(v.accepted for v in r.verdicts) == 16 for r in result.guided_report.reviews)
    else:
        assert not is_complete(result) and not result.guided_report.approval
        assert "Source directory was rejected" in result.failure_details["message"]


def test_numeric_scope_does_not_cross_points_or_pages():
    from adaptive_document_agent.agent.guided.reading import Reading, check_literals
    from adaptive_document_agent.extraction.pdf_parser import PDFParser
    reading = Reading(PDFParser().parse(paper(), extract_tables=False), [1, 2])
    with pytest.raises(ValueError, match="Numbers"):
        check_literals("现金增长 2025%", reading.resolve(["P1.1"]))
    with pytest.raises(ValueError, match="Numbers"):
        check_literals("2025", reading.resolve(["P2.1"]))
    with pytest.raises(ValueError, match="scope"):
        reading.resolve(["P1.1"], {2})
    for n in reading.pages:
        assert "".join(reading.by_page[n].values()) == reading.pages[n].text


def test_one_decorated_passage_is_resolved_without_guessing_an_address():
    from adaptive_document_agent.agent.guided.reading import Reading
    from adaptive_document_agent.agent.guided.writer import check_identity
    from adaptive_document_agent.extraction.pdf_parser import PDFParser
    from adaptive_document_agent.models.outline import Identity
    reading = Reading(PDFParser().parse(paper(extra=2), extract_tables=False), [1, 2, 3, 4])

    def subject(*refs):
        return Identity(subject="Paper Mill Co.", dated="March 2025", references=list(refs))

    identity = subject("P3.1 (subject)")
    assert identity.references == ["P3.1"]
    check_identity(identity, reading, {3})
    for bad in ["P3.1 (P4.1)", "P3.1 and P4.1", "P3.1 (2025)", "P3.1.1", "P3", "P3x1"]:
        with pytest.raises(ValueError):
            subject(bad)
    with pytest.raises(ValueError, match="scope"):
        check_identity(subject("P3.1（主体）"), reading, {1})
    with pytest.raises(ValueError, match="distinct"):
        check_identity(subject("P3.1 (subject)", "P3.1 (date)"), reading, {3})
    with pytest.raises(ValueError, match="verbatim"):
        check_identity(subject("P4.1 (subject)"), reading, {4})


def test_planner_keeps_complete_leads_for_its_own_question_within_context():
    from adaptive_document_agent.agent.guided.reading import Reading
    from adaptive_document_agent.agent.guided.routing import _reading_scope
    from adaptive_document_agent.extraction.pdf_parser import PDFParser
    from adaptive_document_agent.models.outline import Lead, Route
    reading = Reading(PDFParser().parse(paper(extra=3), extract_tables=False), [1, 2, 3, 4, 5])
    route = Route(key="business", primary=[4], checks=[2], rationale="Company statements")
    leads = [Lead(key="business", pages=[4, 5, 3], relevance="Includes the operative conditions"),
             Lead(key="history", pages=[1], relevance="A different question")]
    assert _reading_scope(route, leads, reading) == {2, 3, 4, 5}
    assert _reading_scope(route, leads, reading, limit=1) == {2, 4}


def test_date_translation_cannot_create_an_amount_or_pick_an_unrelated_day():
    from adaptive_document_agent.agent.guided.reading import check_literals
    evidence = [SimpleNamespace(text="Application on February 23, 2024. Sales in March 2023.")]
    check_literals("2024年2月23日提交，2023年3月开始销售", evidence)
    check_literals("2024年2月完成，于2月23日提交", evidence)
    for bad in ["2024年2月24日", "2023年2月23日", "2024年3月", "2024年2月23日出售2套"]:
        with pytest.raises(ValueError):
            check_literals(bad, evidence)


def test_format_feedback_names_the_exact_field_without_repeating_untrusted_text():
    from adaptive_document_agent.agent.guided.calls import _schema_error
    from adaptive_document_agent.models.outline import Point
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    failure = LLMStructuredOutputError("Invalid format", response=None)
    with pytest.raises(ValueError) as exc:
        Point(label="销售", text="Untrusted source " * 40, kind="fact", references=["P3.1"])
    failure.__cause__ = exc.value
    reason = _schema_error(failure)
    assert "text" in reason and "320" in reason and "Untrusted" not in reason
    assert "90–120" in reason and str(len("Untrusted source " * 40)) in reason


def test_confirmed_scope_controls_scanning_writing_and_all_independent_readers():
    from hashlib import sha256
    from adaptive_document_agent.models.document import AnalysisPageRange, AnalysisScopePreview

    class ScopedGateway(Gateway):
        def generate_structured(self, messages, schema, **kwargs):
            assert "Notice to readers" not in messages[1]["content"]
            if schema.__name__ in {"OutlineCopy", "OutlineSynthesis", "OutlineConclusion"} or schema.__name__.endswith("Review"):
                assert "Build a decision brief" in messages[0]["content"]
                assert "傅利叶中文研究页" in messages[0]["content"]
            return super().generate_structured(messages, schema, **kwargs)

    source = paper(extra=3)
    scope = AnalysisScopePreview(document_id="proof", document_sha256=sha256(source).hexdigest(),
        page_count=5, selected_page_count=2, page_ranges=[
            AnalysisPageRange(title="Material", start_page=4, end_page=5, reason="Confirmed")])
    gateway = ScopedGateway()
    outline = load_outline("investment-review")
    result = DocumentOrchestrator(gateway).analyse_pdf(source, scope=scope, report_outline=outline)
    assert is_complete(result), result.failure_details
    assert result.guided_report.scanned == result.guided_report.scope == [4, 5]
    assert all(set(review.examined_pages) <= {4, 5} for review in result.guided_report.reviews)
    calls = list(gateway.calls)
    with pytest.raises(ValueError, match="scope"):
        DocumentOrchestrator(gateway).analyse_pdf(paper(), scope=scope, report_outline=outline)
    assert gateway.calls == calls


def test_text_scan_corrects_exact_field_and_excludes_unreadable_and_adjacent_pages():
    from adaptive_document_agent.agent.guided.routing import _scan

    class TextScan:
        settings = SimpleNamespace(stop_on_first_error=False)
        calls = 0

        def generate_structured(self, messages, schema, **kwargs):
            self.calls += 1
            data = json.loads(messages[1]["content"].split("\n")[1])
            assert data["available_pages"] == [3] and len(data["source"]) == 1
            if self.calls == 1:
                return schema(leads=[dict(key="other", pages=[2, 4], relevance="Unverified")])
            feedback = json.loads(messages[-1]["content"].split("\n")[1])
            assert "leads[0].key" in feedback["error"]
            assert "unavailable [2, 4]" in feedback["error"]
            return schema(leads=[dict(key="terms", pages=[3], relevance="Operative terms")])

    gateway = TextScan()
    scan = _scan(gateway, {"terms": {}}, [dict(page=2, text=" "), dict(page=3, text="A source")])
    assert gateway.calls == 2 and scan.leads[0].pages == [3]


def test_amount_locator_can_suggest_but_never_bind_another_passage():
    from adaptive_document_agent.agent.guided.reading import Reading, number_locations
    from adaptive_document_agent.agent.guided.writer import check_page
    from adaptive_document_agent.models.outline import PageDraft

    doc = SimpleNamespace(outline=[], pages=[
        SimpleNamespace(page_number=6, text="Forecast by product, in USD millions."),
        SimpleNamespace(page_number=7, text="Forecast for the segment in 2030: 1,234.5."),
        SimpleNamespace(page_number=8, text="Prior revenue was 1,234.5 in local currency."),
        SimpleNamespace(page_number=9, text="The other segment also reports 1,234.5.")])
    reading = Reading(doc, [6, 7, 8, 9])
    allowed = {6, 7, 8}
    page = PageDraft(key="market", headline="预测仍受市场需求影响", display="text", rows=[],
                     evidence_note="原文提供预测，未给出已实现数据。", points=[
        dict(label="市场预测", text="预测市场规模为1,234.5百万美元。", kind="fact", references=["P6.1"]),
        dict(label="限制", text="行业预测不能当作已实现收入。", kind="limitation", references=["P7.1"])])
    section = next(s for s in load_outline("investment-review").sections if s.key == "market")
    assert number_locations(reading, allowed, {"1234.5"}) == {"1234.5": ["P7.1", "P8.1"]}
    with pytest.raises(ValueError) as err:
        check_page(section, page, reading, {}, allowed)
    assert "P7.1" in str(err.value) and "P9.1" not in str(err.value)
    assert page.points[0].references == ["P6.1"]
    page.points[0].references.append("P7.1")
    check_page(section, page, reading, {}, allowed)
    page.points[0].text = "预测市场规模为1,233.5百万美元。"
    with pytest.raises(ValueError, match="1233.5"):
        check_page(section, page, reading, {}, allowed)
