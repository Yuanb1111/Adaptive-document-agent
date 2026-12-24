"""The isolated research account funds both runs, never one budget per retry."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from tools.ipo_insight_v2.budget import BudgetStop, Ledger, LUNA, SOL, TERRA, Usage, USD, LIMIT
from tools.ipo_insight_v2.meter import reconcile_response, reserve_text


def payload(model):
    return dict(model=model, max_completion_tokens=8000, messages=[dict(role="user", content="Review this.")])

@pytest.mark.parametrize("model,regular,read,write,longwrite,out", [
    (LUNA,100,10,125,250,500), (TERRA,1000,50,1250,2500,5000), (SOL,2000,100,2500,5000,10000),
])
def test_cost_brackets_are_per_call_and_input_types_are_disjoint(model,regular,read,write,longwrite,out):
    assert Usage(272000, 10, 2, 3, 4).price(model) == 271991*regular+2*read+3*write+4*longwrite+10*out
    assert Usage(272001, 10, 2, 3, 4).price(model) == 2*(271992*regular+2*read+3*write+4*longwrite)+15*out
    assert Usage(10, 5, 2).price(model, conservative=True) == 8*write + 2*read + 5*out


def test_resume_never_refunds_unknown_and_settles_reasoning_once(tmp_path):
    path = tmp_path/"ledger.sqlite"
    ledger = Ledger(path, "sample")
    before = reserve_text(ledger, "cold", 1, "A","source","extract",payload(LUNA))
    with pytest.raises(BudgetStop):
        reconcile_response(ledger,"cold",1,{})
    assert Ledger(path,"sample").report()["committed_usd"] == before/USD
    reply = dict(usage=dict(prompt_tokens=4000,completion_tokens=500,total_tokens=4500,
                            completion_tokens_details=dict(reasoning_tokens=300)))
    reconcile_response(ledger,"cold",1,reply)
    after = ledger.report()
    assert after["estimated_usd"] == 650000/USD
    assert after["committed_usd"] == 750000/USD
    with pytest.raises(BudgetStop):
        reserve_text(ledger,"cold",1,"A","source","extract",payload(LUNA))
    with pytest.raises(BudgetStop):
        Ledger(path,"different")


@pytest.mark.parametrize("bad", [{"n":2},{"stream":True},{"tools":["a"]},{"model":"other"},
                                  {"service_tier":"priority"},{"max_completion_tokens":None}])
def test_disallow_unpriced_routes(tmp_path,bad):
    with pytest.raises(BudgetStop):
        reserve_text(Ledger(tmp_path/"ledger.sqlite","test"),"v",1,"B","review","verify",
                     {**payload(TERRA),**bad})


def test_contention_cannot_double_spend_final_stage_and_no_auto_retry(tmp_path):
    ledger=Ledger(tmp_path/"ledger.sqlite","d")
    def take(i):
        try:
            return reserve_text(ledger,"v",i,"B","review","verify",payload(SOL))
        except BudgetStop:
            return 0
    with ThreadPoolExecutor(max_workers=5) as pool:
        amounts=list(pool.map(take, range(1,17)))
    assert 4*USD <= sum(amounts) <= LIMIT
    assert ledger.report()["strict"] and not take(17)
    with pytest.raises(BudgetStop):
        reserve_text(ledger,"v",18,"B","extra","optional",payload(LUNA),essential=False)
    with pytest.raises(BudgetStop):
        reserve_text(ledger,"v",19,"B","review","verify",payload(LUNA),protected=USD)


def test_import_is_idempotent_and_an_arm_cannot_reset_the_balance(tmp_path):
    ledger=Ledger(tmp_path/"ledger.sqlite","d")
    rows=[("old",1,"read","classify",Usage(12,7))]
    ledger.import_observed(rows)
    first=ledger.report()
    ledger.import_observed(rows)
    assert ledger.report()==first
    with pytest.raises(BudgetStop):
        ledger.import_observed([("old",1,"read","classify",Usage(11,7))])
    with pytest.raises(BudgetStop):
        reserve_text(ledger,"new",1,"A","review","verify",payload(SOL))
