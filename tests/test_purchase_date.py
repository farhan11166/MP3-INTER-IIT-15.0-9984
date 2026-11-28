"""A holding's purchase date is judged against the date of the real switch, not the first date of the replay.

The backtest replays history from years ago, but a stock's short or long term, and a fund's CDSC step, depend on how long
the client has held it when the switch is actually made. Comparing with the replay's first date made any holding bought in
the last ten years look as if it was bought after the trade, and for a listed stock that stopped the whole analysis."""
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from backtest.engine import Holding, Sleeve, StockTaxRates, run_backtest
from backtest.providers.funds.wrapper import trade_charge
from backtest.registry import Registry
from server import service

ROOT = Path(__file__).resolve().parent.parent
RATES = {"stock_short_term_rate": 0.32, "stock_long_term_rate": 0.15, "stock_effective_niit": 0.038}
GAIN = 50000 - 30000


def _stock_available():
    return next(item for item in Registry().capabilities() if item["kind"] == "LISTED_EQUITY")["available"]


pytestmark = pytest.mark.skipif(not _stock_available(), reason="Install the offline equity source files")


def analyze(purchase_date, **extra):
    data = json.loads((ROOT / "data" / "sample_inputs" / "p102_mid_career.json").read_text())
    hidden = {"industry": None, "stock_size": None, "confirmed_us_common_stock": None}
    data["current_holdings"] = [
        {**hidden, "asset_class": "LISTED_EQUITY", "ticker": "AAPL", "holding_id": "h1", "current_market_value": 50000,
         "cost_basis": 30000, "purchase_date": purchase_date, **extra},
        {**hidden, "asset_class": "MONEY_MARKET", "ticker": None, "holding_id": "h2", "current_market_value": 20000}]
    data["proposed_options"] = [{"option_id": "pi1", "option_name": "AAPL to MSFT", "holdings": [
        {**hidden, "replaces": "h1", "asset_class": "LISTED_EQUITY", "ticker": "MSFT", "proposed_value": 50000,
         "transition_action": "LIQUIDATE_AND_REBUY"},
        {**hidden, "replaces": "h2", "asset_class": "MONEY_MARKET", "ticker": None, "proposed_value": 20000}]}]
    data["options"] = {"start": "2015-12-31", "end": "2025-12-31", **RATES}
    return service.analyze(data)


def pi_gain_tax(out):
    return next(r for r in out["results"] if r["strategy_type"] == "PI")["day1_cap_gains_tax"]


def test_a_stock_bought_after_the_replay_start_is_priced_by_how_long_it_has_been_held():
    long_term = GAIN * (0.15 + 0.038)    # held more than a year when the switch is made
    short_term = GAIN * (0.32 + 0.038)
    for bought in ("2019-03-01", "2020-06-01"):       # inside the replayed years: this used to stop the analysis
        out = analyze(bought)
        assert out["status"] == "ok" and pi_gain_tax(out) == pytest.approx(long_term)
    for bought in ("2026-06-01", "2026-11-01"):       # recent: short term, and no longer an error
        out = analyze(bought)
        assert out["status"] == "ok" and pi_gain_tax(out) == pytest.approx(short_term)
    assert pi_gain_tax(analyze("2026-11-01", gain_term="long")) == pytest.approx(long_term)  # an explicit term still wins


def test_a_purchase_date_after_the_switch_is_still_refused_and_says_why():
    out = analyze("2999-01-01")
    assert out["status"] == "incomplete"
    issue = out["holdings"][0]
    assert issue["code"] == "stock_tax_inputs_required" and "after the date of the switch" in issue["message"]


def test_the_holding_period_is_counted_to_the_decision_date_given():
    old = Holding("LISTED_EQUITY", 50_000, ticker="AAPL", cost_basis=30_000, purchase_date="2025-06-01",
                  mode="industry_proxy", confirmed_us_common_stock=True)
    new = Holding("LISTED_EQUITY", 50_000, ticker="MSFT", mode="industry_proxy", confirmed_us_common_stock=True)
    rates = StockTaxRates(short_term=0.32, long_term=0.15, effective_niit=0.038)
    def tax(decision):
        test = run_backtest([Sleeve("s", old, new, "LIQUIDATE_AND_REBUY")], Registry(), date(2024, 12, 31),
                            date(2025, 12, 31), current_age=50, retirement_age=60, stock_rates=rates, decision_date=decision)
        return test.portfolios["PI"].friction.capital_gains
    assert tax(date(2025, 12, 31)) == pytest.approx(GAIN * 0.358)    # seven months held: short term
    assert tax(date(2026, 12, 31)) == pytest.approx(GAIN * 0.188)    # a year and seven months: long term
    assert tax(date(2026, 6, 1)) == pytest.approx(GAIN * 0.358)      # exactly one year is not yet "more than a year"
    assert tax(date(2026, 6, 2)) == pytest.approx(GAIN * 0.188)


def test_a_funds_cdsc_step_is_counted_to_the_decision_date():
    provider = SimpleNamespace(profile=lambda *args: {}, fees=lambda *args: {
        "cdsc_schedule": [[0, .03], [2, .01]], "cdsc_base": "lesser_of_cost_or_value"},
        policy={"etf_half_spread_bps": 2, "etf_commission": 1})
    fund = Holding("MUTUAL_FUND", 10_000, ticker="TESTX", cost_basis=8_000, purchase_date="2022-12-20")
    replay_start = date(2020, 1, 1)  # before the purchase: it used to be reported as an invalid purchase date
    unpriced = []
    assert trade_charge(provider, fund, 5000, False, replay_start, unpriced=unpriced, held_on=date(2024, 12, 31)) == 40
    assert unpriced == []                                             # two years held on the decision date: the 1% step
    assert trade_charge(provider, fund, 5000, False, replay_start, unpriced=unpriced, held_on=date(2023, 6, 1)) == pytest.approx(120)
    trade_charge(provider, fund, 5000, False, replay_start, unpriced=unpriced)   # no decision date: the old behaviour
    assert unpriced and "purchase date on or before 2020-01-01" in unpriced[0]
