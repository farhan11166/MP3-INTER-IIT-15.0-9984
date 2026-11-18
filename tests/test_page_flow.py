"""What the page sends and shows for the supported kinds: S&P 500, stocks, Treasury, mutual funds."""
import json
from pathlib import Path

import pytest

from backtest.registry import Registry
from server import service

ROOT = Path(__file__).resolve().parent.parent
HIDDEN = {"ticker": None, "industry": None, "stock_size": None, "confirmed_us_common_stock": None}  # blank page fields


def run(current, proposed=None):
    data = json.load(open(ROOT / "data" / "sample_inputs" / "p102_mid_career.json"))
    data["current_holdings"] = [{**HIDDEN, "holding_id": f"h{i + 1}", "current_market_value": 50000, **h} for i, h in enumerate(current)]
    data["proposed_options"] = [{"option_id": "pi1", "option_name": "Proposal", "holdings": [
        {**HIDDEN, "replaces": f"h{i + 1}", "proposed_value": 50000, **h} for i, h in enumerate(proposed or current)]}]
    return service.analyze(data)


def issue_codes(out):
    return {i["code"] for i in out.get("holdings", [])}


def test_the_page_sends_blank_fields_as_null_and_the_supported_kinds_run():
    sp = {"asset_class": "SP500_INDEX"}
    assert run([sp, sp])["status"] == "ok"
    assert run([{"asset_class": "TREASURY"}, {"asset_class": "MONEY_MARKET"}])["status"] == "ok"
    mixed = run([sp, {"asset_class": "TREASURY"}])
    assert mixed["status"] == "ok" and any("shown as total return" in n for n in mixed["notes"])


def test_a_stock_runs_only_once_the_advisor_confirms_it_is_us_common_stock():
    stock = {"asset_class": "INDIVIDUAL_STOCK", "ticker": "AAPL"}
    assert issue_codes(run([stock])) == {"eligibility_unconfirmed"}
    assert run([{**stock, "confirmed_us_common_stock": True}])["status"] == "ok"
    picked = {"asset_class": "INDIVIDUAL_STOCK", "ticker": "SPY", "industry": "Drugs", "stock_size": "small"}
    assert run([picked])["status"] == "ok"  # an industry the advisor picked needs no confirmation


def test_mutual_funds_run_when_their_data_is_installed_and_say_why_when_it_is_not():
    out = run([{"asset_class": "MUTUAL_FUND", "ticker": "VFIAX"}])
    if next(c for c in Registry().capabilities() if c["kind"] == "MUTUAL_FUND")["available"]:
        assert out["status"] == "ok"
    else:
        assert out["status"] == "incomplete" and issue_codes(out) == {"data_missing"}
        assert "mf_etf_data" in out["holdings"][0]["message"]  # the page shows this reason


def test_unsupported_kinds_come_back_incomplete_with_a_reason_the_page_can_show():
    out = run([{"asset_class": "BOND_FUND"}])
    assert out["status"] == "incomplete" and issue_codes(out) == {"provider_disabled"}
    assert out["holdings"][0]["asset"]["kind"] == "BOND_FUND" and out["holdings"][0]["message"]


def test_projections_accept_the_page_codes_and_answer_in_them():
    for code in ("SP500_INDEX", "ETF", "MUTUAL_FUND"):
        out = service.project({"asset_type": code, "amount": 1000, "years": 10})
        assert out["asset_type"] == code and out["basis"].startswith("S&P 500")
    run_out = service.project_portfolios({"years": 10, "portfolios": [{"name": "x", "holdings": [
        {"asset_type": "SP500_INDEX", "amount": 1000}, {"asset_type": "mutual_fund", "amount": 1000},
        {"asset_type": "TREASURY", "amount": 1000}]}]})
    assert [h["asset_type"] for h in run_out["portfolios"][0]["holdings"]] == ["SP500_INDEX", "MUTUAL_FUND", "TREASURY"]
    with pytest.raises(ValueError):
        service.project({"asset_type": "NOPE", "amount": 1})


@pytest.mark.parametrize(("ticker", "status"), [
    ("JPM", "mapped"),            # NYSE operating company
    ("BFNH", "unsupported_exchange"),   # mapped to an industry, but OTC: the backtest refuses it
    ("BRKH", "unsupported_security"),   # a blank-check shell
    ("SPY", "no_sic"),
    ("ZZZZ9", "not_found"),
])
def test_the_lookup_uses_the_same_rules_as_the_backtest(ticker, status):
    out = service.stock_lookup({"ticker": ticker})
    assert out["status"] == status
    assert ("proxy" in out) == (status == "mapped")


def test_a_mix_of_s_and_p_stock_and_t_bill_gets_the_full_result_including_retirement_values():
    sp, tb = {"asset_class": "SP500_INDEX"}, {"asset_class": "TREASURY"}
    stock = {"asset_class": "INDIVIDUAL_STOCK", "ticker": "AAPL", "confirmed_us_common_stock": True}
    out = run([sp, stock, tb])
    assert out["status"] == "ok" and [r["strategy_type"] for r in out["results"]] == ["CI", "PI", "RI"]
    assert out["series"][0]["return_basis"] == "total_return"
    ci = out["results"][0]
    assert ci["survival_prob_age_90"] is not None and ci["composite_utility_score"] is not None
    assert all(ci[f"net_wealth_age_{age}_nominal"] is not None for age in (60, 70, 80, 90))
    assert any("trailing 10-year rate" in note for note in out["notes"])  # the assumption is stated
    # the mix grows between its slowest and fastest holding, so the retirement rate is a sensible blend
    alone = [run([h])["results"][0]["backtest_10yr_net_cagr"] for h in (sp, stock, tb)]
    assert min(alone) < ci["backtest_10yr_net_cagr"] < max(alone)
