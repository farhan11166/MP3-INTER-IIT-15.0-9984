"""Regression tests for the defects found in the whole-codebase check of 4 December 2026."""
import http.client
import json
import sys
import threading
from datetime import date
from pathlib import Path

import pytest

from backtest.engine import metrics
from server import service
from server.app import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "projections" / "new"))
from assets import HOLDING_DEFAULTS, gain_income  # noqa: E402
from projection import run  # noqa: E402

FLAT = {"name": "flat", "rates": {"EQUITY": 0.0, "BOND": 0.0, "CASH": 0.0, "GOLD": 0.0, "REAL_ESTATE": 0.0, "CRYPTO": 0.0},
        "inflation": 0.0}


def test_every_backtest_window_is_net_of_day_one_costs_however_long_the_replay_is():
    """$100 before a $10 day-1 cost, then 10% a year. The default replay is 11 years, so the 10-year window starts a
    year in: it must still show the cost, exactly as a replay of 10 years does."""
    def replay(years):
        dates = [date(2025 - years + n, 12, 31) for n in range(years + 1)]
        return metrics(dates, [90 * 1.1 ** n for n in range(years + 1)], starting_capital=100, periods_per_year=1)
    eleven, ten = replay(11), replay(10)
    with_cost = {n: 1.1 * 0.9 ** (1 / n) - 1 for n in (1, 3, 5, 10)}
    near = lambda value: pytest.approx(value, abs=1e-4)   # noqa: E731  (a year is 365.25 days in the CAGR)
    for n in (1, 3, 5, 10):
        assert eleven.cagr[n] == near(with_cost[n]) and ten.cagr[n] == near(with_cost[n])
    assert eleven.observed_cagr == near(ten.observed_cagr) and eleven.observed_cagr < 0.09
    assert eleven.invested_cagr == near(0.1)                 # the growth of the money invested, for the break-even
    assert eleven.max_drawdown_10yr == pytest.approx(0.1)    # the cost is the one fall on this path
    free = metrics([date(2014 + n, 12, 31) for n in range(12)], [100 * 1.1 ** n for n in range(12)], periods_per_year=1)
    assert free.cagr[10] == near(0.1) and free.max_drawdown_10yr == 0   # no cost: nothing changes


def test_a_holding_bought_within_the_last_year_is_short_term_in_the_first_year_only():
    spec = {**HOLDING_DEFAULTS, "short_term_gain": True}
    assert gain_income(spec, "ETF", 1000, 0).ordinary == 1000      # sold this year: ordinary income
    later = gain_income(spec, "ETF", 1000, 1)                      # held a year in the projection: long term
    assert later.ordinary == 0 and later.ltcg == 1000
    client = {"current_age": 60, "retirement_age": 60, "annual_income_need": 60000, "inflation": 0.0, "eval_ages": [60, 70, 90]}

    def taxes(short):
        holding = {"id": "a", "asset_type": "ETF", "value": 1_000_000, "cost_basis": 200_000, "short_term_gain": short}
        out = run(client, [holding], [{"id": "a", "keep": "a"}], [FLAT])
        return [round(year["taxes"]) for year in out["scenarios"][0]["strategies"]["CI"]["yearly"]]
    recent, old = taxes(True), taxes(False)
    assert recent[0] > old[0]            # the first year's sale is short term
    assert recent[1:] == old[1:]         # every later year is taxed like a holding bought long ago


def test_the_spending_search_accepts_a_proposal_that_makes_an_allowed_ira_contribution():
    """$5,000 into a Roth IRA is within the limit. The search for the capital the plan needs scales every amount; it
    must not then refuse the scaled contribution."""
    from server import withdrawal
    payload = {"client": {"current_age": 55, "retirement_age": 60, "annual_income_need": 90000, "current_earned_income": 100000,
                          "inflation_assumption": 0.025, "state_code": "TX", "filing_status": "SINGLE"},
               "current_holdings": [{"asset_class": "SP500_INDEX", "ticker": "SP500", "holding_id": "h1",
                                     "current_market_value": 300000, "cost_basis": 300000}],
               "proposed_options": [{"option_name": "roth", "holdings": [
                   {"asset_class": "SP500_INDEX", "ticker": "SP500", "replaces": "h1", "proposed_value": 295000},
                   {"asset_class": "SP500_INDEX", "ticker": "SP500", "proposed_value": 5000, "account_tax_wrapper": "ROTH_IRA",
                    "funded_from": "TAXABLE"}]}],
               "withdrawal": {"n_draws": 20}}
    out = withdrawal.withdrawal_intake(payload)
    assert out["status"] == "ok" and out["refused"] == {}
    too_much = json.loads(json.dumps(payload))
    too_much["proposed_options"][0]["holdings"][0]["proposed_value"] = 280000
    too_much["proposed_options"][0]["holdings"][1]["proposed_value"] = 20000   # over the limit as entered: still refused
    with pytest.raises(ValueError, match="contribution limit"):
        service.compare_intake({**too_much, "compare": {"n_draws": 8}})


def test_the_recommenders_draw_counts_have_a_ceiling():
    from recommend import api
    data = json.loads((ROOT / "data" / "sample_inputs" / "p101_early_accumulator.json").read_text(encoding="utf-8"))
    data = data[0] if isinstance(data, list) else data
    with pytest.raises(ValueError, match="draws_final must be between 1 and 500"):
        api.recommend_intake({**data, "recommend": {"draws_final": 100000}})


def test_a_request_with_nan_or_infinity_is_bad_input_not_a_server_error():
    server = make_server("127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for token in ("NaN", "Infinity", "-Infinity"):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
            body = '{"client": {"current_age": %s}}' % token
            conn.request("POST", "/api/compare_intake", body=body, headers={"Content-Type": "application/json"})
            reply = conn.getresponse()
            assert reply.status == 400 and "not a valid number" in json.loads(reply.read())["error"]
            conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_a_cost_free_transition_note_does_not_claim_no_cost_basis_was_given():
    row = {"holding_id": "h1", "asset_class": "SP500_INDEX", "ticker": "SP500", "current_market_value": 100000,
           "account_tax_wrapper": "TAXABLE"}
    client = {"persona_id": "N1", "current_age": 50, "retirement_age": 65, "risk_tolerance": 5, "annual_income_need": 40000}
    option = [{"option_id": "p", "option_name": "Half to the Nasdaq", "holdings": [
        {"replaces": "h1", "asset_class": "NASDAQ_INDEX", "ticker": "NASDAQ", "proposed_value": 100000}]}]

    def note(**terms):
        out = service.analyze({"client": client, "current_holdings": [{**row, **terms}], "proposed_options": option})
        return next((text for text in out["notes"] if text.startswith("All day-1 costs are $0")), None)
    assert "no cost basis" in note()                                  # nothing entered: say so
    with_basis = note(cost_basis=100000, purchase_date="2015-01-02")  # a sale at no gain: the $0 is real
    assert with_basis and "with the cost basis entered" in with_basis and "no cost basis, account type" not in with_basis
