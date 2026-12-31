"""A research grid must have a provable comparison axis, even with a repeated caption."""
from itertools import chain

import pytest

from adaptive_document_agent.agent.guided.comparison import EXCLUDED, validate_sources
from adaptive_document_agent.agent.guided.positioned_numbers import with_positions
from adaptive_document_agent.agent.guided.reading import Reading
from adaptive_document_agent.agent.guided.rows import row_choices
from adaptive_document_agent.models import DocumentPage, Observation, ParsedDocument, SourceEvidence
from adaptive_document_agent.models.table import ExtractedTable, TableRow
from adaptive_document_agent.validation import ExtractionValidator


def grid(rows, *, page=1, tid="a", periods=("FY2022", "FY2023"), header=(), body=()):
    raw = [TableRow(page=page, cells=list(row)) for row in rows]
    t = ExtractedTable(table_id=tid, page=page, rows=raw, confidence=.95, column_periods=[None, *periods],
                       headers=["label", *[p or f"column_{c}" for c, p in enumerate(periods, 1)]],
                       raw_header_lines=list(header), raw_body_lines=list(body))
    facts = []
    for i, row in enumerate(raw):
        for j, cell in enumerate(row.cells[1:], 1):
            if not cell:
                continue
            evidence = SourceEvidence(page=page, table_id=tid, text=cell, row_label=row.cells[0],
                                      column_label=t.headers[j], extraction_method="digital_table", confidence=.95)
            facts.append(Observation(id=f"{tid}.{i}.{j}", table_id=tid, row_id=i, column_id=j,
                metric_original=row.cells[0], raw_value=cell, value=float(cell), unit="currency",
                unit_family="currency", currency="USD", unit_scale=1, raw_unit="USD", confidence=.95,
                period=periods[j-1], evidence=[evidence]))
    return t, facts


def document(*fixtures):
    pages = []
    for n in range(1, max(t.page for t, _ in fixtures) + 1):
        tables = [t for t, _ in fixtures if t.page == n]
        lines = [line for t in tables for line in [*t.raw_header_lines, *t.raw_body_lines,
                 *[" ".join(filter(None, r.cells)) for r in t.rows if not t.raw_body_lines]]]
        pages.append(DocumentPage(page_number=n, text="\n".join(lines), tables=tables))
    return ParsedDocument(document_id="test", page_count=len(pages), pages=pages, sha256="test",
        safe_filename="test.pdf"), list(chain.from_iterable(items for _, items in fixtures))


@pytest.mark.parametrize("prior,current,field", [
    ("CONSOLIDATED STATEMENTS OF FINANCIAL POSITION", "STATEMENTS OF FINANCIAL POSITION OF THE COMPANY",
     "statement_scope"),
    ("Aging analysis of open orders based on shipment date as of the dates shown.",
     "Aging analysis of open orders based on payment date as of the dates shown.", "comparison_basis"),
    ("Aging analysis of open orders based on invoice date as of the dates shown.",
     "Aging analysis of open invoices based on invoice date as of the dates shown.", "comparison_subject"),
    ("Operations", "If the expansion were completed, the costs would be:", "conditional_caption"),
])
def test_evidenced_roles_are_literal_and_can_be_revalidated(prior, current, field):
    doc, facts = document(grid([["Amount", "10", "20"]], header=[prior]),
                          grid([["Amount", "10", "18"]], page=3, tid="b", header=[current]))
    assert not ExtractionValidator().validate(facts).valid
    kept, report = validate_sources(doc, facts)
    assert report.valid and len(kept) == 4 and len(row_choices(doc, kept)) == 2
    assert kept[0].dimensions.get(field) != kept[-1].dimensions[field]
    assert kept[-1].dimensions[field].casefold() in current.casefold()
    assert all(a.evidence == b.evidence and a.raw_value == b.raw_value for a, b in zip(kept, facts))
    assert all(not o.dimensions for o in facts)
    assert validate_sources(doc, kept) == (kept, report)


@pytest.mark.parametrize("periods", [(None,), ("FY2025",), ("2025-03-31",), ("2025",)])
@pytest.mark.parametrize("separate", [False, True])
def test_same_unqualified_source_is_still_a_hard_failure_even_across_tables(periods, separate):
    a, b = ["Output", "30"], ["Output", "29"]
    source = (grid([a], periods=periods, header=["Summary of performance."]),
              grid([b], page=2, tid="b", periods=periods, header=["Summary of operations."])) if separate else (
        grid([a, b], periods=periods, body=["Output 30", "Output 29"]),)
    doc, facts = document(*source)
    kept, report = validate_sources(doc, facts)
    assert not report.valid and kept == facts
    issue, = report.issues
    assert issue.code == "conflicting_values" and issue.severity == "error"
    assert {e.text for e in issue.evidence} == {"30", "29"}


@pytest.mark.parametrize("damage", ["missing", "moved", "raw", "label", "renamed", "unresolved"])
def test_unverifiable_source_binding_must_not_resolve_a_conflict(damage):
    doc, facts = document(grid([["Orders", "10", "14"]], periods=[None, None]))
    t = doc.pages[0].tables[0]
    if damage == "missing":
        t.rows.clear()
    elif damage == "moved":
        t.rows[0].page = 2
    elif damage == "raw":
        t.rows[0].cells[1] = "100"
    elif damage == "label":
        t.rows[0].cells[0] = "Units"
    elif damage == "renamed":
        t.table_id = "other"
    else:
        t.rows[0].alignment_status = "ambiguous"
    assert not validate_sources(doc, facts)[1].valid


@pytest.mark.parametrize("damage", ["raw", "column", "period", "id"])
def test_qualification_cannot_split_off_a_damaged_counterpart(damage):
    doc, facts = document(
        grid([["Orders", "10", "14"]], header=["CONSOLIDATED STATEMENTS OF FINANCIAL POSITION"]),
        grid([["Orders", "10", "19"]], tid="b", page=2,
             header=["STATEMENTS OF FINANCIAL POSITION OF THE COMPANY"]))
    t = doc.pages[1].tables[0]
    if damage == "raw":
        t.rows[0].cells[2] = "99"
    elif damage == "column":
        t.headers[2] = "Other basis"
    elif damage == "period":
        t.column_periods[2] = "FY2024"
    else:
        facts[-1].id = facts[1].id
    retained, report = validate_sources(doc, facts)
    assert retained == facts and not report.valid
    assert [issue.code for issue in report.issues] == ["conflicting_values"]


def test_repeated_bare_year_or_unrelated_mixed_columns_cannot_hide_a_contradiction():
    doc, facts = document(grid([["Output", "5", "6"]], periods=["2020", "2020"]))
    assert not validate_sources(doc, facts)[1].valid
    setup = dict(periods=["2020", "2021", "2021", "2022"],
                 header=["Year ended", "Six months ended", "2020 2021 2021 2022"])
    doc, facts = document(grid([["Output", "5", "6", "6", "7"]], **setup),
                          grid([["Output", "4", "6", "6", "7"]], tid="b", page=2, **setup))
    assert not validate_sources(doc, facts)[1].valid


def test_removing_a_reviewed_grid_warning_invalidates_the_export():
    from adaptive_document_agent.agent.guided.publication import _lock, require_approved
    from tests.test_guided_report import Gateway, analyse
    doc, facts = document(grid([["Orders", "10", "14"]], periods=[None, None]))
    _, report = validate_sources(doc, facts)
    result = analyse(Gateway())
    result.validation_warnings.extend(report.issues)
    result.guided_report.approval = _lock(result)
    result.validation_warnings.clear()
    with pytest.raises(ValueError, match="evidence or wording changed"):
        require_approved(result)


@pytest.mark.parametrize("periods,header", [
    ([None, None], []),
    (["FY2022", "FY2023", "FY2022", "FY2023"], ["West East", "2022 2023 2022 2023"]),
    (["2021", "2022", "2022", "2023"], ["Year ended", "Six months ended", "2021 2022 2022 2023"]),
])
def test_an_unresolved_axis_is_retained_and_never_offered_as_an_exhibit(periods, header):
    doc, facts = document(grid([["Output", *map(str, range(10, 10 + len(periods)))]],
                               periods=periods, header=header))
    kept, report = validate_sources(doc, facts)
    assert report.valid and report.issues and all(w.code == EXCLUDED for w in report.issues)
    assert [(o.id, o.evidence, o.raw_value, o.value, o.period) for o in kept] == [
        (o.id, o.evidence, o.raw_value, o.value, o.period) for o in facts]
    assert all(o.validation_status == "ambiguous" and o.chartability_status == "invalid" for o in kept)
    assert not row_choices(doc, kept) and not ExtractionValidator().validate(facts).valid


def test_distinct_subheadings_withhold_entire_rows_without_hiding_a_separate_error():
    a = grid([["Costs", "12", "18", "20"], ["Costs", "14", "18", "20"], ["Items", "10", "20", "30"]],
             header=["Plant A"], body=["Costs 12 18 20", "Plant B", "Costs 14 18 20", "Items 10 20 30"],
             periods=["FY2020", "FY2021", "FY2022"])
    b = grid([["Users", "17", "24"], ["Users", "19", "24"]], page=2, tid="b")
    doc, facts = document(a, b)
    kept, report = validate_sources(doc, facts)
    assert not report.valid
    hard, = [w for w in report.issues if w.severity == "error"]
    assert set(hard.related_ids) == {"b.0.1", "b.1.1"}
    withheld, = [w for w in report.issues if w.code == EXCLUDED]
    assert [e.text for e in withheld.evidence] == ["12", "14"]
    assert all(o.validation_status == "ambiguous" for o in kept[:6])
    assert {r.cells[0].metric_original for r in row_choices(doc, kept).values()} == {"Items", "Users"}
    reading = Reading(doc, [1, 2], report.issues)
    assert with_positions(reading, {"original": reading.packet([1])})["pages_with_unaligned_rows"] == [1]
    assert "pages_with_unaligned_rows" not in with_positions(reading, {"original": reading.packet([2])})


def test_movement_dates_are_bound_to_their_rows_and_never_assigned_as_new_periods():
    body = ["As at 1 January 2026", "Balance 25", "As at 31 January 2026", "Balance 31"]
    doc, facts = document(grid([["Balance", "25"], ["Balance", "31"]], periods=[None], body=body))
    kept, report = validate_sources(doc, facts)
    assert report.valid and report.issues[0].code == EXCLUDED and all(o.period is None for o in kept)
    doc.pages[0].text = "As at 1 January 2026\nAs at 31 January 2026\nBalance 25\nBalance 31"
    assert not validate_sources(doc, facts)[1].valid


def test_conflicting_input_never_spends_or_reaches_the_writer(monkeypatch):
    from adaptive_document_agent.agent.guided import pipeline, load_outline
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    from tests.test_guided_report import Gateway, paper
    _, facts = document(grid([["Costs", "11", "12"], ["Costs", "11", "14"]]))
    monkeypatch.setattr(pipeline.ObservationExtractor, "extract", lambda *a, **kw: facts)
    gateway = Gateway()
    result = DocumentOrchestrator(gateway).analyse_pdf(paper(), report_outline=load_outline("investment-review"))
    assert result.failed_stage == "extraction" and not gateway.calls
    assert result.failure_details["error_count"] == 1 and result.failure_details["pages"] == [1]
    assert result.failure_details["codes"] == ["conflicting_values"] and not result.presentation_plan
