"""Proof comes from the page, never the issuer, page number or order of conflicting facts."""
import pytest

from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.ruled_header_bands import recover_band, scoped_caption
from adaptive_document_agent.extraction.source_geometry import GeometryLine, Glyph
from adaptive_document_agent.extraction.table_extractor import TableExtractor
from adaptive_document_agent.extraction.table_reconstructor import TableReconstructor
from adaptive_document_agent.models.table import ExtractedTable, TableRow
from adaptive_document_agent.validation import ExtractionValidator


def line(y, *parts):
    words = [Glyph(s, a, y, b, y + 7, 9) for a, b, s in parts]
    return GeometryLine(words, y, y + 7, 9)


def read(t):
    return ObservationExtractor()._table_observations(t)


def conflicts(obs):
    return [i for i in ExtractionValidator().validate(obs).issues if i.code == "conflicting_values"]


def literal(headers, body, *, spans=(), page=7, records=False):
    t = ExtractedTable(
        table_id=f"source_{page}", page=page, source_layout_status="checked",
        source_record_grid=records, raw_header_cells=headers, raw_header_spans=spans, raw_cells=body,
        raw_header_lines=[" ".join(filter(None, row)) for row in headers],
        raw_body_lines=[" ".join(filter(None, row)) for row in body], confidence=.95)
    analytical = TableExtractor()._analytical_copy(t)
    assert analytical.raw_cells == t.raw_cells == body and t.raw_header_cells == headers
    return analytical


def test_separated_periods_require_unique_underline_partitions():
    years = line(76, (136,176,"FY2016"), (280,320,"FY2017"))
    units = line(100, (106,144,"USD"), (190,200,"%"), (250,280,"USD"), (350,360,"%"))
    region = (28,95,380,240,[units])
    rules = [(28,65,380),(28,95,380)]
    guides = [(95,86,222),(238,86,372)]
    result, grid = recover_band(region, [years,units], rules, guides)
    assert grid is None and result[1] == 65 and result[-1] == [years,units]
    for incomplete in [[], guides[:1], [(95,86,372)], [(95,86,269),guides[1]],
                       [*guides,(118,86,179)], [(95,86,177),guides[1]]]:
        assert recover_band(region, [years,units], rules, incomplete) == (region, None)
    assert recover_band(region, [years,units], [(40,65,380)], guides) == (region, None)


@pytest.mark.parametrize("count,scale", [("Unit",1), ("Units",1), ("Unit’000",1000), ("Units'000",1000)])
@pytest.mark.parametrize("split", [True, False])
def test_scale_is_bound_to_one_column_under_each_date(count,scale,split):
    hdr = [["","FY2015","","","FY2016","",""],
           ["","Turnover","Volume shipped","Price","Turnover","Volume shipped","Price"],
           ["",*(["USD'000",count,"USD/" if split else "USD/unit"]*2)]]
    if split:
        hdr.append(["","","","unit","","","unit"])
    t = literal(hdr, [["North","46,320","12","3,860","90,000","20","4,500"]], spans=[(0,1,3),(0,4,6)])
    obs = read(t)
    assert len(obs) == 6
    assert [o.period for o in obs] == ["FY2015"]*3 + ["FY2016"]*3
    assert [o.unit_scale for o in obs] == [1000,scale,1]*2
    assert [o.value for o in obs] == [46_320_000,12*scale,3860,90_000_000,20*scale,4500]
    assert [o.currency for o in obs] == ["USD",None,"USD"]*2
    assert obs[1].raw_value == "12" and obs[1].raw_unit == count
    assert obs[2].raw_unit == "USD/unit"
    assert all(o.evidence[0].page == 7 for o in obs)
    assert t.column_scales[1:] == [1000,scale,1]*2
    assert not conflicts(obs)


def test_percentages_with_different_printed_fields_remain_distinct_in_each_group():
    hdr = [["","FY2016","","","","FY2017","","",""],
           ["","Sales","","Gross","Gross","Sales","","Gross","Gross"],
           ["","","","profit","margin","","","profit","margin"],
           ["","USD'000","%(1)","USD'000","%","USD'000","%(1)","USD'000","%"]]
    t = literal(hdr,[["North","320","64","80","25","400","40","160","40"]],spans=[(0,1,4),(0,5,8)])
    obs = read(t)
    assert len(obs) == 8 and not conflicts(obs)
    assert obs[1].metric_original != obs[3].metric_original == "Gross margin %"
    assert obs[1].raw_value == "64" and obs[3].raw_value == "25"


def test_mixed_units_in_quoted_table_bind_per_item_only_to_the_price_column():
    from adaptive_document_agent.services.brief_table_evidence import _column_basis, _unit_supported, canonical_quantity
    from adaptive_document_agent.extraction.numeric_parser import parse_number

    hdr = [["", "FY2016", "", "", "FY2017", "", ""],
           ["", "Sales", "Volume", "Price", "Sales", "Volume", "Price"],
           ["", "", "", "USD/", "", "", "USD/"],
           ["", "USD'000", "Unit'000", "unit", "USD'000", "Unit'000", "unit"]]
    t = literal(hdr, [["West", "63,239", "23", "2,750", "63,212", "26", "2,431"]],
                spans=[(0, 1, 3), (0, 4, 6)])
    source = "\n".join(t.raw_header_lines + t.raw_body_lines)
    assert _column_basis(t, 1, source) == ""
    assert _column_basis(t, 3, source) == "unit"
    amount = parse_number("63,239")
    usd = canonical_quantity("USD", "", "")[0]
    eur = canonical_quantity("EUR", "", "")[0]
    assert _unit_supported(t, 1, usd, 1000, source, amount)
    assert not _unit_supported(t, 1, usd, 1, source, amount)
    assert not _unit_supported(t, 1, eur, 1000, source, amount)
    assert not _unit_supported(t, 1, usd, 1000, t.raw_body_lines[0], amount)
    assert not _unit_supported(t, 3, usd, 1000, source, parse_number("2,750"))


def test_record_strips_keep_establishment_year_and_wrapped_prose_out_of_measures():
    hdr = line(80,(41,99,"Laboratory"),(120,185,"Opened"),(223,265,"Grants"),(315,370,"Share"))
    unit = line(103,(222,257,"USD'000"),(335,347,"%"))
    row = line(120,(41,80,"Marsh"),(135,167,"1981"),(243,263,"345"),(332,350,"11"))
    prose = line(131,(42,98,"Institute"))
    other = line(155,(43,85,"Field"),(134,168,"1954"),(245,263,"615"),(332,350,"15"))
    section = line(114,(42,98,"For FY2017"))
    block = [unit,section,row,prose,other]
    _, grid = recover_band((30,98,380,220,block),[hdr,*block],[(30,70,380),(30,98,380)],[])
    assert grid
    header, body, spans = grid
    assert body[1] == ["Marsh Institute","1981","345","11"]
    t = literal(header, body, spans=spans, records=True)
    obs = read(t)
    assert [o.raw_value for o in obs] == ["345","11","615","15"]
    assert {o.period for o in obs} == {"FY2017"}
    assert {o.metric_original for o in obs} == {"Grants","Share %"}
    assert t.raw_cells[2][1] == "1954"


def test_date_attributes_are_row_periods_and_repeated_names_need_full_matching_blocks():
    hdr = [["Lab","Location","Period","Grants","Costs"],["","","","EUR'000","EUR'000"]]
    rows = [["Blue","East","FY2018","20","3"],["Lagoon","","FY2019","34","6"],
            ["Green","West","FY2018","17","4"],["Fields","","FY2019","27","6"]]
    t = literal(hdr,rows,records=True)
    obs = read(t)
    assert [o.period for o in obs] == ["FY2018"]*2 + ["FY2019"]*2 + ["FY2018"]*2 + ["FY2019"]*2
    assert {o.category_dimensions["lab"] for o in obs} == {"Blue Lagoon","Green Fields"}
    assert not conflicts(obs)
    rows[-1][2] = "FY2020"
    assert "Blue Lagoon" not in str([o.category_dimensions for o in read(literal(hdr,rows,records=True))])


def test_same_measure_in_the_same_business_scope_still_blocks_despite_different_pages():
    def observations(p, subject, number):
        caption = scoped_caption([line(45,(36,315,"The following table shows the details of our")),
            line(56,(36,395,f"orders for {subject} during the reporting period:"))],80)
        assert caption
        return read(ExtractedTable(
            table_id=f"orders_{p}",page=p,headers=["label","FY2017"],confidence=.95,
            column_periods=[None,"FY2017"],rows=[TableRow(cells=["Submitted orders",number],page=p)],
            raw_context_lines=[caption],table_title=caption))
    a,b,c = observations(1,"remote meters","10"), observations(27,"water gauges","12"), observations(46,"remote meters","13")
    assert not conflicts(a+b)
    assert len(conflicts(a+c)) == 1
    assert scoped_caption([line(20,(45,290,"The following table shows unfinished details"))],54) is None


def test_repeated_headers_cannot_merge_different_volume_scales():
    def measure(page,count):
        return literal([["","2011","","","2012","",""],
                        ["","Income","Volume","Price","Income","Volume","Price"],
                        ["",*(["EUR'000",count,"EUR/unit"]*2)]],
                       [["Park","30","3","10","60","12","5"]],spans=[(0,1,3),(0,4,6)],page=page)
    assert len(TableReconstructor().combine_continuations([measure(4,"Unit"),measure(5,"Unit'000")])) == 2


@pytest.mark.parametrize("scope", ["the periods indicated", "the financial year ended", "FY2017"])
def test_period_only_caption_does_not_hide_a_real_contradiction(scope):
    def values(page, caption, value):
        return read(ExtractedTable(
            table_id=f"orders_{page}", page=page, headers=["label", "FY2017"], confidence=.95,
            column_periods=[None, "FY2017"], rows=[TableRow(cells=["Fulfilled orders", value], page=page)],
            raw_context_lines=[caption], table_title=caption))
    first = values(1, f"The following table shows orders for {scope}:", "40")
    second = values(2, "The following table presents a summary of our operations:", "46")
    assert len(conflicts(first + second)) == 1


@pytest.mark.parametrize("fault", ["", "label", "period", "unit", "raw", "text", "quantity", "unresolved"])
@pytest.mark.parametrize("column", ["count", "share"])
def test_cited_row_measure_cannot_switch_period_basis_or_source(column, fault):
    from types import SimpleNamespace
    from adaptive_document_agent.agent.review_source_notes import ReviewSourceNote, render_source_note

    caption = "The table shows turnover and shipments by region:—"
    header = [["", "FY2016", "", "", "FY2017", "", ""],
              ["", "Turnover", "", "Shipments", "Turnover", "", "Shipments"],
              ["", "EUR'000", "%", "Unit’000", "EUR'000", "%", "Unit’000"]]
    table = literal(header, [["Coastal areas", "34,837", "17.6", "36", "45,900", "21.4", "45"]],
                    spans=[(0, 1, 3), (0, 4, 6)])
    page = SimpleNamespace(page_number=7, tables=[table], text="\n".join(
        [caption, *table.raw_header_lines, *table.raw_body_lines]))
    observations = read(table)
    for o in observations:
        o.validation_status = "valid"
    data = SimpleNamespace(document=SimpleNamespace(pages=[page]), observations=observations)
    count = column == "count"
    expected = "36 (Unit’000)" if count else "17.6%"
    obs = next(o for o in observations if o.raw_value == ("36" if count else "17.6"))
    qualifier = "Shipments (Unit’000)" if count else "%"
    note = ReviewSourceNote(page=7, sentence=caption, cells=[dict(
        row_label="Coastal areas — " + qualifier, period="FY2016", raw_value=obs.raw_value)])
    if fault == "label":
        note.cells[0].row_label = "Other — " + qualifier
    if fault == "period":
        note.cells[0].period = "FY2017"
    if fault == "unit":
        table.column_scales[obs.column_id] *= 10
    if fault == "raw":
        note.cells[0].raw_value = "45,900"
    if fault == "text":
        page.text = page.text.replace("Unit’000", "Units")
    if fault == "quantity":
        obs.value *= 10
    if fault == "unresolved":
        table.source_layout_status = "unchecked"
    if fault:
        with pytest.raises(ValueError):
            render_source_note(note, data, {7})
    else:
        text, ids = render_source_note(note, data, {7})
        assert ids == {obs.id} and expected in text and caption in text
        if not count:
            note.cells[0].row_label = "Coastal areas (%)"
            assert render_source_note(note, data, {7}) == (text, ids)


def test_following_columns_do_not_borrow_last_date_or_nearby_percentage_sign():
    from adaptive_document_agent.extraction.ruled_source_tables import _header
    anchors = [(120,140,"right"),(172,190,"right"),(220,240,"right"),(275,295,"right")]
    row, merges = _header(line(72,(253,262,"%"),(266,274,"of"),(281,295,"all")),anchors,[],30,302)
    assert row == ["","","","","% of all"] and not merges
    headers = [["","Funding","","",""],row,["","2018","2019","Total","grants"],
               ["","(EUR","(EUR","(EUR",""],["","million)","million)","million)",""]]
    table = literal(headers,[["Workshops","4","6","10","62.5"]],spans=[(0,1,4)])
    observations = read(table)
    assert [(o.raw_value,o.period,o.unit) for o in observations] == [
        ("4","2018","currency"),("6","2019","currency"),
        ("10",None,"currency"),("62.5",None,"percent")]
    assert table.headers[-2:] == ["Total","% of all grants"]
    assert not conflicts(observations)


def test_continuation_only_inherits_open_section_on_an_identical_record_grid():
    h = [["Lab","Opened","Grants","Costs"],["","","EUR'000","EUR'000"]]
    t = literal(h,[["For FY2017","","",""],["Blue","1996","30","4"]],records=True)
    next_page = literal(h,[["Gold","1983","25","3"],["For FY2018","","",""],
                           ["Silver","1977","8","2"]],records=True,page=8)
    combined, = TableReconstructor().combine_continuations([t,next_page])
    assert [o.period for o in read(combined)] == ["FY2017"]*4+["FY2018"]*2
    assert not next_page.rows[0].column_periods
    next_page.raw_context_lines = ["New reporting schedule"]
    for grid in TableReconstructor().combine_continuations([t,next_page]):
        assert all(o.period is None for o in read(grid) if o.raw_value == "25")


def test_same_named_columns_without_record_geometry_do_not_drop_unmarked_values():
    h = [["Area","Residents","Grants","Costs"],["","","EUR'000","EUR'000"]]
    t = literal(h,[["East","123","40","16"],["West","928","25","10"]])
    assert "123" in {o.raw_value for o in read(t)}
