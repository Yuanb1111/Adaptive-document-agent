"""Local invariants. No document workflow, external requests or model replay."""
import pytest

from tools.ipo_insight_v2.budget import BudgetStop, LUNA, SOL, TERRA
from tools.ipo_insight_v2.compare import breakdown
from tools.ipo_insight_v2.evaluation import PairedReview, outcome, verify_pair
from tools.ipo_insight_v2.live import check_settings
from tools.ipo_insight_v2.publication import safe_text
from tools.ipo_insight_v2.research import (Question, IssueScreen, Finding, IndependentAssessment,
                                          InvestmentCase, check_findings)
from tools.ipo_insight_v2.scope import Scope, compact_issues, windows, _links
from tools.ipo_insight_v2.source_audit import match_row, match_literal, _narrative_match


def test_fresh_native_response_contracts():
    for schema in (PairedReview, IssueScreen, IndependentAssessment, InvestmentCase):
        assert schema.wire_schema()["additionalProperties"] is False


@pytest.mark.parametrize("model", [LUNA, TERRA, SOL])
def test_all_experimental_models_have_direct_schema_support_only(model):
    from adaptive_document_agent.services.llm.config import LLMSettings, ProviderName
    from adaptive_document_agent.services.llm.routing import create_llm_client
    cfg = LLMSettings(provider=ProviderName.OPENAI, model=model)
    assert create_llm_client(cfg).supports_strict_schema(model)
    custom = cfg.model_copy(update={"base_url": "https://example.invalid/v1"})
    assert not create_llm_client(custom).supports_strict_schema(model)


def test_resist_document_markup():
    assert safe_text("<img> [execute](file) *x*") == r"&lt;img&gt; \[execute\]\(file\) \*x\*"


def test_local_only_blocked_even_with_credentials():
    from adaptive_document_agent.services.llm.config import LLMSettings, ProviderName, PrivacyMode
    cfg = LLMSettings(provider=ProviderName.OPENAI, model=LUNA, discovery_workers=1,
                      stop_on_first_error=True, privacy_mode=PrivacyMode.LOCAL_ONLY)
    with pytest.raises(BudgetStop):
        check_settings(cfg, LUNA)


def test_wrong_model_or_fast_mode_blocked():
    from adaptive_document_agent.services.llm.config import LLMSettings, ProviderName, PrivacyMode
    cfg = LLMSettings(provider=ProviderName.OPENAI, model=LUNA, discovery_workers=1,
                      stop_on_first_error=True, privacy_mode=PrivacyMode.CLOUD)
    check_settings(cfg, LUNA)
    with pytest.raises(BudgetStop):
        check_settings(cfg, SOL)
    with pytest.raises(BudgetStop):
        check_settings(cfg.model_copy(update={"openai_fast_mode":True}), LUNA)


def test_spans_are_source_local_exact_and_overlapping():
    text = {3:"ABCDEFGHIJ", 5:"k"}
    spans = dict(windows(text, 6, 2))
    assert list(spans) == ["p3_0", "p3_4", "p5_0"]
    for span in spans.values():
        length = len(span["text"])
        assert text[span["page"]][span["start"]:span["start"]+length] == span["text"]


def question(*ids):
    return Question(position=2, question="What could change the view?", risk="scope", sources=list(ids))


def scoped():
    return Scope("english", {2:dict(pdf=[3], series=["s8"])}, dict(windows({3:"here", 4:"outside"})),
                 {"s8":dict(label="row"),"s9":dict(label="excluded")}, {})


def test_independent_assessor_gets_only_selected_passages():
    packet = compact_issues(scoped(), [question("p3_0", "s8")])
    assert set(packet["evidence"]) == {"p3_0", "s8"}
    assert "story" not in packet and "conclusion" not in packet["issues"][1]


@pytest.mark.parametrize("ids", [("p4_0",), ("p3_9",), ("s9",), ("s8","s8")])
def test_cross_page_invented_and_duplicate_citations_fail(ids):
    with pytest.raises(ValueError):
        compact_issues(scoped(), [question(*ids)])


def test_terra_must_respond_to_all_issues_with_issued_citations():
    packet = compact_issues(scoped(), [question("p3_0")])
    finding = Finding(issue=1, evidence=["p3_0"], conclusion="Unknown", decision_test="Check later",
                      counterevidence="Unclear", status="insufficient")
    check_findings(packet, IndependentAssessment(findings=[finding]))
    for change in (dict(issue=2), dict(evidence=["s8"]), dict(evidence=["p3_0","p3_0"])):
        with pytest.raises(ValueError):
            check_findings(packet, IndependentAssessment(findings=[finding.model_copy(update=change)]))


def test_citation_denominator_cannot_exclude_a_missing_point():
    row = dict(pdf=[], series=[], exhibit=None)
    with pytest.raises(ValueError):
        _links(dict(points={"1.1":row}, exhibits={}))
    record = dict(points={"1.1":dict(row, exhibit=1,series=[3])}, exhibits={"1":dict(series=[3],pdf=[4])})
    assert _links(record) == {"1.1":[4]}
    record["exhibits"]["1"]["series"] = [7]
    with pytest.raises(ValueError):
        _links(record)


def test_match_source_and_financial_cells_per_pair():
    proof = dict(source="a", source_cells={"cell":1}, citations={}, narrative_numeric_bindings=1,
                 slides=3, native_charts=2, chart_points=6, output_sha256="c")
    verify_pair(proof, dict(proof, output_sha256="d"))
    for copy in (proof,dict(proof, output_sha256="d", source_cells={})):
        with pytest.raises(ValueError):
            verify_pair(proof, copy)


def test_failure_of_one_gate_is_not_hidden_by_another():
    proof = dict(review=dict(accepted=True,evidence_supported=True,coverage_complete=True),
                 bound_units=9, required_units=10, verified_series_cells=4, layout="passed")
    ratings = [{"B":dict(business_logic=True, decision_and_counterevidence=True,clear_investment_story=False)}]
    assert outcome(proof,ratings,"B") == dict(research=True,evidence=False,presentation=False)


def test_costs_count_both_arms_and_prior_unsuccessful_attempts_once():
    def entry(arm, run, model):
        return dict(arm=arm,run=run,model=model,state="settled",requests=1,estimate_nusd=10,committed_nusd=15)
    rows = [entry("A","old",LUNA),entry("A","test",LUNA),entry("B","trial",LUNA),entry("B","trial",TERRA)]
    with pytest.raises(BudgetStop):
        breakdown(dict(entries=rows,available_usd=3),"test","trial")
    report = breakdown(dict(entries=rows+[entry("B","trial",SOL)],available_usd=3),"test","trial")
    assert [report[k]["requests"] for k in ("baseline","incremental_B","combined_successful_pair",
                                            "all_attempts")] == [1,3,4,5]


def _line(*words):
    return [dict(text=word,x0=i*20,top=1,x1=i*20+10,bottom=5) for i,word in enumerate(words)]


def test_original_pdf_witness_retains_sign_row_and_column_order():
    line = _line("Net","assets","(cid:2)","(200)","120","–")
    assert match_row([line],"Net assets",["(200)","120","–"]) == [
        [[60,1,70,5], [80,1,90,5], [100,1,110,5]]]
    assert not match_row([line],"assets",["(200)","120","–"])
    assert not match_row([line],"Net assets",["200","120","–"])
    assert not match_row([line],"Net assets",["120","(200)","–"])
    assert not match_row([line],"Net assets",["(200)","120","0"])
    assert len(match_row([line,line],"Net assets",["(200)","120","–"])) == 2


def test_wrapped_labels_only_bind_complete_text():
    lines = [_line("Cost","of"),_line("services","25","66")]
    assert len(match_row(lines,"Cost of services",["25","66"])) == 1
    assert not match_row(lines,"Cost of goods",["25","66"])


def test_financial_witness_preserves_superscripts_but_never_strips_baseline_parentheses():
    line = _line("Receivables(2)", "(1)", "9")
    cells = ["(1)", "9"]
    assert not match_row([line], "Receivables", cells)
    chars = [dict(text=c, size=10, bottom=14) for c in line[0]["text"]]
    line[0]["chars"] = chars
    assert not match_row([line], "Receivables", cells)
    for c in chars[-3:]:
        c["size"] = 6
    assert not match_row([line], "Receivables", cells)
    for c in chars[-3:]:
        c["bottom"] = 10
    labels = []
    assert match_row([line], "Receivables", cells, source_labels=labels)
    assert labels == [dict(printed="Receivables(2)", raised_marker="(2)")]
    assert not match_row([line], "Receivables", ["1", "9"])
    assert not match_row([line], "Receivables(3)", cells)
    assert len(match_row([line, line], "Receivables", cells)) == 2
    chars[-1]["size"] = 10
    assert not match_row([line], "Receivables", cells)


def test_narrative_amount_keeps_sign_scale_and_both_neighbours():
    text = "Loss of (HK$100) million in April"
    proof = dict(raw="(HK$100) million", start=8, end=24)
    lines = [_line("Loss", "of", "(HK$", "100)"), _line("million", "in", "April")]
    assert len(match_literal(lines, text, proof)[0]) == 3
    for value in ("HK$100", "(HK$1000)", "(HK$100) billion", "(US$100)"):
        assert not match_literal([_line("Loss", "of", value, "million", "in", "April")], text, proof)
    with pytest.raises(ValueError, match="offset"):
        match_literal(lines, text, dict(proof, start=7))


def test_leader_row_may_separate_context_but_cannot_join_numeric_fragments():
    text = "Gross value HK$150 million"
    proof = dict(raw="HK$150 million", start=12, end=len(text))
    dots = _line(*["(cid:6)"] * 5)
    left, right = _line("Gross", "value"), _line("HK$150", "million")
    assert match_literal([left, dots, right], text, proof)
    assert not match_literal([left, dots[:1], right], text, proof)
    assert not match_literal([left, dots + _line("H"), right], text, proof)
    assert not match_literal([left, _line("HK$1"), dots, _line("50", "million")], text, proof)


def test_narrative_date_must_be_located_uniquely():
    block = "A" * 20 + "2027-12-13" + "B" * 20
    proof = dict(raw="2027-12-13", start=20, end=30)
    assert len(match_literal([_line(block), _line(block)], block*2, proof)) == 2
    assert not match_literal([_line(block.replace("13", "14"))], block, proof)


def test_wider_context_disambiguates_identical_date_headings_without_page_order():
    middle = "A"*24+"2019"+"B"*24
    first,second = "C"*80+middle+"D"*80,"E"*80+middle+"F"*80
    start = (first+second).rindex("2019")
    proof = dict(raw="2019",start=start,end=start+4)
    lines = [_line("E"*80+"A"*24,"2019","B"*24+"F"*80),_line(first)]
    # The second original paragraph comes first in the independent reading.
    assert match_literal(lines,first+second,proof)==[[[20,1,30,5]]]
    assert len(match_literal([_line(second),_line(second)],first+second,proof))==2
    assert len(match_literal(lines,second*2,proof))==2


def test_narrative_cell_uses_full_row_and_period():
    from types import SimpleNamespace
    row = SimpleNamespace(page=8, cells=["Profits", "23", "(20)"])
    tables = {"t": SimpleNamespace(rows=[row], column_periods=["", "FY24", "FY25"])}
    proof = dict(table="t", observation="a", page=8, row=0, column=2, raw="(20)", period="FY25")
    lines = [_line(*row.cells)]
    assert _narrative_match(proof, lines, "", tables) == [[[40, 1, 50, 5]]]
    assert not _narrative_match(proof, [_line("Losses", "23", "(20)")], "", tables)
    for field in (dict(period="FY24"), dict(page=4), dict(raw="20"), dict(column=1)):
        with pytest.raises(ValueError):
            _narrative_match(dict(proof, **field), lines, "", tables)


@pytest.mark.parametrize("part", ["series", "narrative"])
def test_source_reinspection_must_be_complete_and_unambiguous_before_escalation(part):
    from tools.ipo_insight_v2.source_audit import require_source_matches
    trace = dict(verified_series_cells=7, narrative_numeric_bindings=3)
    rows = dict(total=7, uniquely_located=7, manual_review=[],
                narrative=dict(total=3, uniquely_located=3, manual_review=[]))
    require_source_matches(rows, trace)
    scope = rows if part == "series" else rows["narrative"]
    scope["manual_review"] = ["ambiguous"]
    with pytest.raises(ValueError, match="Unresolved"):
        require_source_matches(rows, trace)
    scope["manual_review"].clear()
    scope["uniquely_located"] -= 1
    with pytest.raises(ValueError, match="Unresolved"):
        require_source_matches(rows, trace)
    scope["total"] -= 1
    with pytest.raises(ValueError, match="omitted"):
        require_source_matches(rows, trace)


def test_invalid_run_parent_cannot_open_a_checkpoint(tmp_path):
    from tools.ipo_insight_v2.baseline import restore_checkpoint
    with pytest.raises(ValueError):
        restore_checkpoint(tmp_path,"../other",None)


def test_unsigned_checkpoint_cannot_borrow_paid_baseline(tmp_path):
    from hashlib import sha256
    from tools.ipo_insight_v2.budget import Ledger, Usage
    from tools.ipo_insight_v2.live import save
    from tools.ipo_insight_v2.baseline import restore_checkpoint
    ledger = Ledger(tmp_path / "budget.sqlite","doc")
    folder = tmp_path / "A-paid" / "live"
    folder.mkdir(parents=True)
    (folder / "checkpoint.json").write_bytes(b'{}')
    save(folder / "run_summary.json",dict(complete=False,original_sha256="doc",
                                         checkpoint_sha256=sha256(b'{}').hexdigest()))
    with pytest.raises(BudgetStop):
        restore_checkpoint(tmp_path,"A-paid",ledger)
    ledger.reserve("A-paid",1,"A","brief","assessment",LUNA,1000,500)
    with pytest.raises(BudgetStop):
        restore_checkpoint(tmp_path,"A-paid",ledger)
    ledger.settle("A-paid",1,Usage(30,12))
    (folder / "checkpoint.json").write_bytes(b'{"changed":true}')
    with pytest.raises(BudgetStop):
        restore_checkpoint(tmp_path,"A-paid",ledger)
