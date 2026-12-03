"""Capital losses (offset, limit, carryforward) and the Social Security provisional-income formula."""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "projections" / "new"))

import projection as P  # noqa: E402
from taxes import Income, TaxContext, net_capital, tax_breakdown, taxable_social_security  # noqa: E402

SAMPLE = json.loads((ROOT / "projections" / "new" / "sample_input.json").read_text())


def tax(inc, status="SINGLE", age=50, state=""):
    return tax_breakdown(inc, TaxContext(status, state, age, 2026, 1.0))


# --- Social Security
def test_social_security_irs_worksheet_cases():
    assert taxable_social_security(30000, 10000, "SINGLE") == 0                       # provisional 25,000: at the first threshold
    assert taxable_social_security(24000, 30000, "SINGLE") == pytest.approx(11300)    # worked example: .85*8,000 + 4,500
    assert taxable_social_security(30000, 30000, "SINGLE") == pytest.approx(13850)
    assert taxable_social_security(30000, 100000, "SINGLE") == pytest.approx(25500)   # capped at 85%
    assert taxable_social_security(30000, 20000, "MFJ") == pytest.approx(0.5 * (35000 - 32000))
    assert taxable_social_security(30000, 1000, "MFS") == pytest.approx(0.85 * (1000 + 15000))  # no threshold: 85%-formula, capped
    assert taxable_social_security(0, 50000, "SINGLE") == 0


def test_moderate_income_pays_less_than_the_old_flat_85_percent():
    inc = Income(ordinary=30000, social_security=30000)
    flat = tax(Income(ordinary=30000 + 0.85 * 30000))["federal"]
    assert tax(inc, age=70)["federal"] < flat
    assert tax(inc, age=70)["taxable_social_security"] == pytest.approx(13850)


def test_high_income_still_hits_85_percent():
    assert tax(Income(ordinary=150000, social_security=36000), age=70)["taxable_social_security"] == pytest.approx(30600)


# --- capital losses
def test_loss_offsets_3000_of_ordinary_income_and_carries_the_rest():
    base = tax(Income(ordinary=50000))["federal"]
    out = tax(Income(ordinary=50000, ltcg=-10000))
    assert out["loss_carryforward"] == pytest.approx(7000)
    assert base - out["federal"] == pytest.approx(0.12 * 3000)      # 12% bracket


def test_loss_cancels_gains_before_anything_else():
    out = tax(Income(ordinary=50000, ltcg=10000, collectibles=-4000))
    assert out["loss_carryforward"] == 0
    assert out["federal"] == pytest.approx(tax(Income(ordinary=50000, ltcg=6000))["federal"])
    assert net_capital(-100, 40) == (0.0, 0.0, 60) and net_capital(30, -50) == (0.0, 0.0, 20) and net_capital(5, 7) == (5, 7, 0)


def test_a_loss_cannot_be_used_where_there_is_no_taxable_income():
    assert tax(Income(ordinary=10000, ltcg=-5000))["loss_carryforward"] == pytest.approx(5000)


def test_married_filing_separately_limit_is_1500():
    out = tax(Income(ordinary=200000, ltcg=-10000), status="MFS")
    assert out["loss_carryforward"] == pytest.approx(8500)


def test_a_loss_does_not_reduce_qualified_dividends_or_go_negative_on_state_tax():
    out = tax(Income(ordinary=60000, qualified_div=5000, ltcg=-2000), state="CA")
    assert out["state"] >= 0 and out["federal"] > 0


def with_loss(basis):
    cur = copy.deepcopy(SAMPLE["current_portfolio"])
    cur[0]["cost_basis"] = basis                      # h1: $50,000 of S&P mutual fund
    plan = [{"id": "p1", "name": "x", "asset_type": "ETF", "account": "TAXABLE", "value": 50000, "expense_ratio": 0.0003,
             "income_yield": 0.013, "funded_from": "TAXABLE"}] + [{"id": f"p{i}", "keep": f"h{i}"} for i in range(2, 8)]
    return P.run(SAMPLE["client"], cur, plan, [SAMPLE["scenarios"][1]])["scenarios"][0]["strategies"]["PI"]


def test_selling_at_a_loss_saves_tax_and_selling_at_a_gain_costs_tax():
    loss, gain, flat = (with_loss(b)["day1_charges"]["tax_capital_gains_tax"] for b in (80000, 10000, 50000))
    # sold at its cost basis, the fund's 1% exit fee ($500) lowers what is received, so the sale is a $500 loss
    assert loss < 0 < gain and -0.5 * 500 < flat < 0


def test_the_carried_loss_is_used_in_later_years():
    big = with_loss(150000)                           # a $100,000 loss: $3,000 a year, plus any gains
    none = with_loss(50000)
    assert all(n["taxes"] - b["taxes"] > 500 for b, n in zip(big["yearly"][:5], none["yearly"][:5]))  # $3,000 a year, ~31%
    assert big["ages"][90]["cumulative_taxes"] < none["ages"][90]["cumulative_taxes"] - 5000


def test_loss_in_a_holding_lowers_the_tax_owed_on_exit():
    # per dollar of wealth: the loss case keeps more money invested (less tax paid along the way), so its exit tax in
    # dollars can be a little higher while the share of the portfolio still owed to the tax man is lower
    def owed(basis):
        at60 = with_loss(basis)["ages"][60]
        return at60["tax_owed_on_exit"] / at60["wealth"]
    assert owed(150000) <= owed(50000)


# --- the intake form
def test_form_social_security_reaches_the_engine():
    from server import compare_intake as intake
    data = json.loads((ROOT / "data" / "sample_inputs" / "p102_mid_career.json").read_text())
    data["client"].update(social_security_income=30000, social_security_start_age=70)
    client, _, _ = intake.convert(data)
    assert client["social_security"] == 30000 and client["social_security_start_age"] == 70
    data["client"].update(social_security_start_age=None)
    assert intake.convert(data)[0]["social_security_start_age"] == 67
    data["client"].pop("social_security_income")
    assert "social_security" not in intake.convert(data)[0]


def test_social_security_changes_the_projection():
    cur, plan = SAMPLE["current_portfolio"], [{"id": f"p{i}", "keep": f"h{i}"} for i in range(1, 8)]
    zero = {**SAMPLE["client"], "annual_income_need": 30000, "social_security": 0.0}
    paid = {**SAMPLE["client"], "annual_income_need": 30000, "social_security": 36000}
    a = P.run(zero, cur, plan, [SAMPLE["scenarios"][1]])["scenarios"][0]["strategies"]["CI"]["ages"][90]["after_tax_wealth"]
    b = P.run(paid, cur, plan, [SAMPLE["scenarios"][1]])["scenarios"][0]["strategies"]["CI"]["ages"][90]["after_tax_wealth"]
    assert b > a
