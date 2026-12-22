"""A rebound and a coordinated interval must have independent, dated evidence."""
import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.models import DocumentPage, ExtractedTable, TableRow
from tests.test_exhibit_causality import whole
from tests.test_exhibit_graph import branch
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_plan import scoped, submit


EVENT = ("Our project grants rebounded significantly, rising by 50.0% from USD 2.0 million "
         "for the year ended June 30, 2019 to USD 3.0 million for the year ended June 30, 2020")
SECOND = (", and further increased by 27.3% from USD 1.1 million for the six months ended "
          "December 31, 2019 to USD 1.4 million for the six months ended December 31, 2020")


def _table(rows):
    cells = ["Project grants", *(row.raw_value for row in rows)]
    labels = [row.period for row in rows]
    years = [p[-4:] for p in labels]
    headings = ["For the six months", "For the year ended June 30, ended December 31,", " ".join(years)]
    lines = [
        dict(text=headings[0], bbox=[420, 0, 480, 10]),
        dict(text="For the year ended June 30,", bbox=[155, 12, 245, 22]),
        dict(text="ended December 31,", bbox=[420, 12, 480, 22]),
        *(dict(text=year, bbox=[x-10, 25, x+10, 35]) for x, year in zip(range(100, 501, 100), years)),
    ]
    table = ExtractedTable(table_id="source", page=2, headers=["label", *labels], raw_header_lines=headings,
                           column_periods=[None, *labels], rows=[TableRow(cells=cells, page=2)],
                           raw_cells=[cells.copy()], bbox=(0, 100, 550, 160))
    return DocumentPage(page_number=2, text="\n".join([*headings, " ".join(cells)]),
                        text_blocks=[dict(lines=lines)], tables=[table], raw_tables=[table.model_copy(deep=True)])


def recovery(event=EVENT, companion=SECOND, prefix="However, "):
    link, reason = "mainly due to", "local donations"
    text = f"{prefix}{event}{companion}, {link} {reason}."
    case = whole(text, "FY")
    driver, = case[3]["drivers"]
    driver["scope"] = "FY2019 to FY2020"
    driver["movement"].update(source_subject="Our project grants", graph=dict(
        event=event, selected=1, branches=[branch(1, 0, "contributes", link, reason)]))
    copy = case[4]["driver_1"]
    del copy["reason"]
    copy.update(emphasis="mainly", phrases=[dict(node=1, phrase=reason)])
    rows = case[2].observations
    for column, (row, value) in enumerate(zip(list(rows.values()), [1000, 2000, 3000, 1100, 1400],
                                              strict=True), 1):
        proof, = row.evidence
        proof = proof.model_copy(update=dict(page=2, text=str(value), column_label=row.period))
        rows[row.id] = row.model_copy(update=dict(value=value * 1000, raw_value=str(value),
                                                   row_id=0, column_id=column, evidence=[proof]))
    case[2].pages.extend([DocumentPage(page_number=1, text=text), _table(list(rows.values()))])
    case[2].result.observations = list(rows.values())
    case[2].result.document.pages = case[2].pages
    return scoped(case)


@pytest.mark.parametrize("predicate,companion", [
    ("rebounded significantly, rising by 50.0%", SECOND),
    ("recovered", ""), ("rebounded", ""), ("rebounded by 50%", SECOND),
    ("recovered, growing by 50.00%", SECOND.replace("further increased", "rose")),
])
def test_recovery_retains_only_its_dated_levels_and_rechecks_entire_source(predicate, companion):
    event = EVENT.replace("rebounded significantly, rising by 50.0%", predicate)
    case = recovery(event, companion)
    result = verify(case)
    assert [(e.period, e.raw) for e in result.levels] == [("FY2019", "2000"), ("FY2020", "3000")]
    assert result.causal.marker.text == predicate.split()[0].rstrip(",")
    assert result.causal.event.text == event
    text = case[0].pages[1]
    assert result.causal.excerpt.text == text
    for item in result.levels:
        for ref in (item.source_amount, item.source_name, item.source_period):
            assert ref.text == text[ref.start:ref.end]
    _, facts = submit(case, native=True)
    driver, = facts.drivers
    rows = case[2].observations
    pages = case[2].pages
    validate_published_change(driver, facts.coordinates, rows, pages)
    if companion:
        # The second interval never becomes a third endpoint, even on reload.
        row = next(r for r in rows.values() if r.period == "6M2020")
        rows[row.id] = row.model_copy(update=dict(raw_value="1500", value=1500000))
        with pytest.raises(ValueError):
            validate_published_change(driver, facts.coordinates, rows, pages)


@pytest.mark.parametrize("old,new", [
    ("rebounded", "did not rebound"), ("rebounded", "may have rebounded"),
    ("rebounded", "rose and rebounded"),
    ("rebounded", "is expected to have rebounded"), ("rising", "falling"),
    ("rebounded significantly, rising", "rising"), ("rising", "and costs rising"),
    ("50.0%", "50.1%"), ("50.0%", "49.999%"), ("50.0%", "0.5%"),
    ("USD 2.0", "USD 2.1"), ("USD 3.0", "EUR 3.0"), ("USD 3.0 million", "USD 3.0 thousand"),
    ("June 30, 2019", "June 30, 2018"), ("June 30, 2020", "June 29, 2020"),
    (" for the year", " projected for the year"), (" to USD", " to forecasts of USD"),
    ("2019 to", "2019 and other grants rose to"),
])
def test_unverified_or_qualified_recovery_is_blocked(old, new):
    with pytest.raises(ValueError):
        verify(recovery(EVENT.replace(old, new)))


@pytest.mark.parametrize("old,new", [
    ("27.3%", "27.2%"), ("increased", "decreased"), ("increased", "might increase"),
    ("and further", "and loans further"), ("and further", "and projected grants further"),
    ("USD 1.1", "USD 2.0"), ("USD 1.4", "USD 3.0"), ("1.4 million", "1.4 thousand"),
    ("December 31, 2019", "December 31, 2020"), ("December 31, 2020", "December 30, 2020"),
    ("six months", "year"), ("and further", "but further"), ("and further", "\n\nand further"),
    ("2020", "2020, while donations rose"), ("2020", "2020, because grants increased"),
])
def test_another_interval_cannot_supply_or_divert_a_cause(old, new):
    with pytest.raises(ValueError):
        verify(recovery(companion=SECOND.replace(old, new)))


@pytest.mark.parametrize("update", [
    {"table_id": "other"}, {"row_id": 2}, {"entity": "another"},
    {"category_dimensions": {"region": "east"}}, {"metric_original": "Other grants"},
    {"currency": "EUR"}, {"period_end": "2020-12-30"}, {"validation_status": "invalid"},
])
def test_independent_second_pair_must_come_from_the_same_series(update):
    case = recovery()
    rows = case[2].observations
    row = next(r for r in rows.values() if r.period == "6M2020")
    rows[row.id] = row.model_copy(update=update)
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("prefix", ["Forecasts suggest that ", "On a pro forma basis, ",
                                    "If the contract is signed, ", "Contrary to the report, "])
def test_graph_must_not_omit_a_qualifier_before_the_subject(prefix):
    with pytest.raises(ValueError):
        verify(recovery(prefix=prefix))


@pytest.mark.parametrize("field", ["raw", "physical", "page", "geometry", "dates"])
def test_both_growth_intervals_must_match_the_original_table(field):
    case = recovery()
    page = case[2].pages[1]
    if field == "raw":
        page.raw_tables[0].raw_cells[0][4] = "1170"
    elif field == "physical":
        page.tables[0].rows[0].cells[2] = "2100"
    elif field == "page":
        page.text = page.text.replace("1400", "1499")
    elif field == "geometry":
        page.text_blocks = []
    else:
        page.raw_tables[0].column_periods[2] = "6M2019"
    with pytest.raises(ValueError):
        verify(case)
