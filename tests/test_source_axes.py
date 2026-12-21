"""General source axes: preserve distinctions and block actual contradictory facts."""
from types import SimpleNamespace
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
from adaptive_document_agent.extraction.comparison_context import paired_schedule_context
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.table_extractor import TableExtractor
from adaptive_document_agent.models import DocumentPage, ParsedDocument, DocumentProfile, PipelineResult, ValidationIssue
from adaptive_document_agent.models.table import ExtractedTable, TableRow
from adaptive_document_agent.services.pipeline_completion import is_complete, is_reporting_ready
from adaptive_document_agent.validation import ExtractionValidator


def grid(headers, rows, spans=()):
    source = ExtractedTable(table_id='sample', page=1, confidence=.9,
        raw_header_cells=headers, raw_cells=rows, raw_header_spans=list(spans))
    before = deepcopy(source.model_dump())
    table = TableExtractor()._analytical_copy(source)
    assert source.model_dump() == before
    assert table.raw_cells == source.raw_cells
    return table


def observations(*tables):
    return [o for t in tables for o in ObservationExtractor()._table_observations(t)]


def errors(items):
    return [i for i in ExtractionValidator().validate(items).issues if i.severity == 'error']


@pytest.mark.parametrize("left,right", [("Inflow","Outflow"),("入库","出库")])
def test_multiple_peer_measures_same_unit_same_date(left,right):
    table = grid([["", "2021", "", "2022", ""], ["", left,right,left,right],
                  ["","GBP","GBP","GBP","GBP"]],
                 [["Plant East","16","11","18","3"]], [(0,1,2),(0,3,4)])
    facts = observations(table)
    assert [(o.period,o.metric_original,o.raw_value) for o in facts] == [
        ("2021",left,"16"),("2021",right,"11"),("2022",left,"18"),("2022",right,"3")]
    assert all(o.evidence[0].column_label == o.metric_original for o in facts)
    assert not errors(facts)


def test_split_name_schedules_preserve_components_and_printed_time_anchors():
    table = grid([["", "Processing", "Storage", ""], ["", "equipment","equipment","Total"],
                  ["","EUR","EUR","EUR"]],
        [["At January 1, 2019","10","11","21"],["Additions","2","3","5"],
         ["At December 31, 2019","12","14","26"],["Additions","1","1","2"],
         ["At December 31, 2020","13","15","28"]])
    facts = observations(table)
    assert table.headers[1:3] == ["Processing equipment","Storage equipment"]
    assert len(facts) == 15 and not errors(facts)
    assert {o.dimensions["opening_row"] for o in facts if o.row_id in (1,3)} == {
        "At January 1, 2019", "At December 31, 2019"}
    assert all(o.period is None for o in facts)


def test_conventional_grid_preserves_same_unit_fields_even_after_semantic_alias():
    from adaptive_document_agent.extraction.table_reconstructor import TableReconstructor
    from adaptive_document_agent.document_model.series import group_comparable_series
    labels, periods, rows, roles, *_ = TableReconstructor.reconstruct_multi_tier_headers([
        ["", "2021", "", "2022", ""], ["", "Arrivals", "Departures", "Arrivals", "Departures"],
        ["Station Alpha", "14", "15", "42", "30"]])
    assert labels[1:] == ["Arrivals","Departures","Arrivals","Departures"]
    table = ExtractedTable(table_id="test",page=1,headers=labels,column_periods=periods,
        column_types=roles,rows=[TableRow(cells=r,page=1) for r in rows])
    facts = observations(table)
    for item in facts:
        item.metric_canonical = "Traffic"
    assert len(facts) == 4
    assert not errors(facts)
    assert len(group_comparable_series(facts)) == 2


def test_no_field_invented_for_unaligned_grid():
    table = grid([["","West","East",""],["","","USD","USD"]],
                 [["Area","", "9","15"]])
    assert table.rows[0].alignment_status == 'ambiguous'
    assert table.raw_cells[0] == ["Area","", "9","15"] and not observations(table)


def test_only_row_with_mixed_prose_is_withheld():
    table = grid([["Site","Output","Ratio","Description"],["","USD","%",""]],
                 [["West","125","20.1 see","next item"],["East","240","31.7","example"]])
    assert [row.alignment_status for row in table.rows] == ["ambiguous","resolved"]
    assert {o.raw_value for o in observations(table)} == {"240","31.7"}
    assert table.raw_cells[0][2] == "20.1 see"


def test_calendar_record_fields_and_identifiers_are_not_amounts():
    table = grid([["Record","Registration number","Start date","Expiry date"]],
                 [["Project X","1234567","2019","2031"],["Project Y","9876543","2021","2033"]])
    assert not observations(table)
    assert table.raw_cells[1][-1] == "2033"


def test_repeated_leaf_after_unaligned_stub_and_note_markers():
    read = BorderlessTableExtractor()
    assert read._headers(["2019 2020","City Facility Input Output Input Output"],0,2,4) == [
        "Input","Output","Input","Output"]
    assert read._headers(["2019 2020","City Facility Input Output Other Output"],0,2,4) != [
        "Input","Output","Input","Output"]
    row = read._parse_row(2,"Heat losses (Note 17) 125 (12) 66")
    assert row.label == "Heat losses (Note 17)" and row.values == ["125","(12)","66"]


def test_separate_note_column_and_full_years():
    text = "Year ended December 31,\nNote 2020 2021 2022\nEUR EUR EUR\nMaterial ... 7 20 21 22\nLabor ... 9 41 42 43"
    table, = BorderlessTableExtractor().extract(SimpleNamespace(text=text),1)
    assert table.column_types[1] == "reference"
    assert table.column_periods == [None,None,"FY2020","FY2021","FY2022"]
    assert len(observations(table)) == 6
    assert [r[1] for r in table.raw_cells if r[0] in {"Material", "Labor"}] == ["7","9"]


def test_repeated_section_has_parent_but_duplicate_inside_still_conflicts():
    table = grid([["Item","2021","2022"]],
        [["Quantity","10","11"],["Allocated to:","",""],["East","5","5"],
         ["Weight","20","12"],["Allocated to:","",""],["East","7","6"]])
    facts = observations(table)
    assert not errors(facts)
    assert {o.dimensions["breakdown_of"] for o in facts if o.row_id in (2,5)} == {"Weight","Quantity"}
    table.rows.append(TableRow(page=1,cells=["East","8","6"]))
    assert len(errors(observations(table))) == 1


def test_scoped_schedule_requires_consecutive_matching_evidence():
    def schedule(name,scope):
        return ExtractedTable(table_id=name, page=1, headers=["","2020","2021"],
            column_periods=[None,"2020","2021"], context_label=scope,
            rows=[TableRow(page=1,cells=["Opening","4","7"]), TableRow(page=1,cells=["Closing","7","9"])])
    left = schedule("left","The Group")
    left.raw_header_lines=["Movement of retained stock is as follows:", "The Group"]
    left.raw_body_lines=["Closing 7 9"]
    right = schedule("right","The Company")
    right.raw_header_lines=["Closing 7 9","The Company"]
    paired_schedule_context([left,right])
    assert {o.dimensions["table_context"] for o in observations(left,right)} == {"retained stock"}
    assert not errors(observations(left,right))
    other = schedule("other","The Company")
    other.raw_header_lines=["Unrelated section","The Company"]
    paired_schedule_context([left,other])
    assert not other.raw_context_lines


def test_contradiction_within_same_caption_and_unit_remains_blocking():
    def breakdown(subject, amount):
        t = grid([["", "2020", "2021"]], [["Equipment","5",amount]])
        t.raw_header_lines = [f"The following table shows a breakdown of {subject} for the year."]
        return t
    a = breakdown("inspection costs","20")
    b = breakdown("installation costs","12")
    c = breakdown("Inspection costs","19")
    assert not errors(observations(a,b))
    assert len(errors(observations(a,c))) == 1


def test_reference_is_not_an_amount_even_without_a_date_field():
    table = grid([["Object", "Serial number", "Weight"]], [["Bearing", "97467", "4"]])
    assert [o.raw_value for o in observations(table)] == ["4"]
    assert table.raw_cells[0][1] == "97467"


def test_true_contradiction_survives_and_stops_before_scoring(monkeypatch):
    import adaptive_document_agent.agent.orchestrator as module
    table = grid([["","2019","2020"]],[["Cost","10","11"],["Cost","10","13"]])
    document = ParsedDocument(document_id="d",safe_filename="input.pdf",sha256="synthetic",
                              page_count=1,pages=[DocumentPage(page_number=1)])
    runner = DocumentOrchestrator()
    monkeypatch.setattr(runner,"_load_document",lambda *a:document)
    monkeypatch.setattr(module.TableExtractor,"extract",lambda *a,**k:{1:[table]})
    monkeypatch.setattr(module.AnalysisValueScorer,"score",lambda *a,**k:pytest.fail("should not score"))
    result = runner.analyse_pdf(b"input")
    assert result.pipeline_state == "partial" and not is_complete(result)
    assert result.failed_stage == "extraction" and result.retry_from is None
    assert result.failure_details["error_count"] == 1
    assert result.failure_details["pages"] == [1]
    assert len(result.observations) == 4
    assert {s.text for s in result.validation_warnings[0].evidence} == {"11","13"}


def test_archive_with_error_cannot_bypass_publication_even_with_force():
    from adaptive_document_agent.services.export import export_pptx_with_report
    from adaptive_document_agent.services.pptx_export import build_presentation
    document = ParsedDocument(document_id="d",safe_filename="input.pdf",sha256="original",
                              page_count=1,pages=[DocumentPage(page_number=1)])
    result = PipelineResult(document=document,profile=DocumentProfile(),
        validation_warnings=[ValidationIssue(code="ambiguous_source_table_header",stage="extraction",message="Excluded")])
    assert is_reporting_ready(result)
    result.validation_warnings.append(ValidationIssue(code="conflicting_values",stage="extraction",
        message="Different readings",severity="error"))
    assert not is_reporting_ready(result) and not is_complete(result)
    for export in [build_presentation,lambda r: export_pptx_with_report(r,force=True)]:
        with pytest.raises(ValueError, match="conflicting_values"):
            export(result)
