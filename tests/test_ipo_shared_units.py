"""Supplemental PDF proof for an otherwise ambiguous shared unit."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from tools.ipo_insight_v2.source_audit import match_row, require_source_matches
from tools.ipo_insight_v2.source_units import needs_percent_proof, shared_percent_header


def word(text, x, y):
    return dict(text=text,x0=x-3,x1=x+3,top=y-7,bottom=y)


def example():
    row = NS(page=9,alignment_status="resolved",cells=["Rate","(5.0)","4.3","1.2"])
    table = NS(table_id="T",headers=["label","column_2","%","column_4"],
               column_types=["label","amount","percentage","amount"],
               column_periods=[None,"FY2016","FY2017","FY2018"],
               column_scales=[None,None,1,None], column_currencies=[None]*4,
               default_currency=None,default_unit=None,default_raw_unit=None,default_unit_scale=None,
               unit_header=None,raw_header_lines=["Year ended","2016 2017 2018","%"],rows=[row])
    observations = [NS(table_id="T",id=f"o{j}",row_id=0,column_id=j,raw_unit="%",unit_scale=1,
                       currency=None,raw_value=row.cells[j],period=table.column_periods[j],
                       value=value,unit="percent") for j,value in enumerate([-5,4.3,1.2],1)]
    lines = [[word(s,50*j,12) for j,s in enumerate(["2016","2017","2018"],1)],
             [word("%",100,23)], [word(s,50*j,42) for j,s in enumerate(row.cells)]]
    return table, observations, lines


def test_centered_header_requires_all_columns_and_preserves_raw_input():
    table, obs, lines = example()
    assert needs_percent_proof(table,1) and not needs_percent_proof(table,2)
    original = deepcopy((table, obs, lines))
    proof = shared_percent_header(table, obs, lines, match_row)
    assert proof["observation_ids"] == ["o1","o2","o3"] and proof["unit_box"] == [97,16,103,23]
    assert proof["raw_columns"][0]["role"] == "amount" and original == (table, obs, lines)
    section = dict(total=0,manual_review=[],uniquely_located=0)
    trace = dict(verified_series_cells=0,narrative_numeric_bindings=0)
    info = dict(displayed=["o1"],proof=proof)
    audit = dict(**section,narrative=section,shared_percentage_headers={"T":info})
    require_source_matches(audit, trace)
    info["displayed"].append("other")
    with pytest.raises(ValueError,match="percentage"):
        require_source_matches(audit, trace)
    info["proof"] = None
    with pytest.raises(ValueError,match="percentage"):
        require_source_matches(audit, trace)


@pytest.mark.parametrize("case",["mixed","scale","currency","duplicate","missing","sign","period",
                                "unit","off_center","changed_year","interleaved","wrong_row",
                                "adjacent","ambiguous","other_header","unresolved","two_percent"])
def test_no_guess_from_a_single_percent_glyph(case):
    t, obs, lines = example()
    if case=="mixed": obs[0].unit = "currency"
    if case=="scale": t.column_scales[-1] = 1000
    if case=="currency": t.column_currencies[1] = "GBP"
    if case=="duplicate": obs.append(obs[1])
    if case=="missing": obs.pop()
    if case=="sign": obs[0].value = 5
    if case=="period": obs[0].period = "FY2018"
    if case=="unit": t.raw_header_lines.pop()
    if case=="off_center": lines[1] = [word("%",90,23)]
    if case=="changed_year": lines[0][0]["text"] = "2015"
    if case=="interleaved": lines.insert(2,[word("USD",90,34)])
    if case=="wrong_row": lines[-1][-1]["text"] = "1.7"
    if case=="adjacent": lines[-1][-1] = word("1.2",117,42)
    if case=="ambiguous": lines.append(lines[-1])
    if case=="other_header": t.headers[1] = "Units"
    if case=="unresolved": t.rows[0].alignment_status = "partial"
    if case=="two_percent": lines[1].append(word("%",120,23))
    assert shared_percent_header(t,obs,lines,match_row) is None
