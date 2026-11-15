"""Offline checks for market ingestion, transition decisions, and CLI outputs."""

import csv
import json
import math
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from backtest import market_data, prototype
from backtest.engine import (
    Holding, Sleeve, break_even_deadline, breakeven_years, cagr, empirical_breakeven, max_drawdown,
    metrics, run_backtest, sortino_ratio,
)
from backtest.market_data import ASSET_CLASS_PROXIES, MarketData, PriceSeries, fixed_rate_series, load_local_sp500_csv
from backtest.projection import project_retirement
from backtest.runner import main

ROOT = Path(__file__).resolve().parents[1]
START = date(2016, 1, 4)
END = date(2025, 12, 31)


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("Offline tests must never attempt an HTTP request")

    monkeypatch.setattr(market_data, "urlopen", fail)


@pytest.fixture
def cached_market(tmp_path):
    dates = [START + timedelta(days=i) for i in range((END - START).days + 1)]
    dates = [day for day in dates if day.weekday() < 5]
    cache = tmp_path / "cache"
    cache.mkdir()
    for ticker, rate in (("VFIAX", 0.06), ("FNCMX", 0.10), ("BTC-USD", 0.08)):
        prices = fixed_rate_series(dates, rate)
        (cache / f"{ticker}.json").write_text(
            json.dumps({day.isoformat(): value for day, value in prices.items()}), encoding="utf-8",
        )
    return MarketData(cache_dir=cache, offline=True)


def test_drawdown_cagr_volatility_and_sortino():
    dates = [date(2023, 1, 1), date(2023, 7, 1), date(2024, 1, 1)]
    assert cagr(dates, [100, 80, 110]) == pytest.approx(1.1 ** (365.25 / 365) - 1)
    assert max_drawdown([100, 120, 90, 130, 110]) == pytest.approx(0.25)
    assert sortino_ratio([-0.01, 0.03], rf_annual=0) == pytest.approx(
        0.01 * 252 / (0.01 / math.sqrt(2) * math.sqrt(252))
    )
    assert sortino_ratio([0.01, 0.02], guaranteed=True) == 5
    assert sortino_ratio([0.01, 0.02]) is None
    # Returns of -20% and +25% give sample standard deviation 0.45/sqrt(2).
    assert metrics(dates, [100, 80, 100]).volatility_10yr == pytest.approx(0.45 * math.sqrt(126))


@pytest.mark.parametrize(("old", "new", "cost", "expected"), [
    (0.05, 0.10, 10, 2.3), (0.10, 0.10, 10, 99.0),
    (0.10, 0.09, 10, 99.0), (0.05, 0.10, 0, 0.0),
    (0.05, 0.10, 100, 99.0),
])
def test_analytical_breakeven(old, new, cost, expected):
    assert breakeven_years(old, new, 100, cost) == expected


def test_empirical_breakeven_after_temporary_lead():
    dates = [date(2024, 1, i) for i in range(1, 6)]
    assert empirical_breakeven(dates, [100] * 5, [98, 101, 99, 100, 102]) == (dates[1], dates[3])
    assert empirical_breakeven(dates, [100] * 5, [98, 101, 99, 100, 98]) == (dates[1], None)


def test_sp500_csv_and_fallback_sources(tmp_path):
    prices = load_local_sp500_csv(ROOT / "data" / "S&P_500_Historical_Data.csv")
    assert prices[date(1990, 1, 2)] == 359.70
    assert prices[date(2026, 11, 11)] == 7619.38
    market = MarketData(cache_dir=tmp_path, offline=True)
    equity = market.series("EQUITY_ETF", START, END)
    assert equity.source == "local:S&P_500_price_index"
    assert equity.prices[START] == prices[START]
    bond = market.series("BOND_FUND", START, END)
    assert bond.source.startswith("synthetic:BOND_FUND:")
    assert cagr(list(bond.prices), list(bond.prices.values())) == pytest.approx(0.035)
    assert len(ASSET_CLASS_PROXIES) == 17


def test_cache_hit_and_atomic_download(cached_market, monkeypatch):
    market = MarketData(cache_dir=cached_market.cache_dir)
    assert market.series("EQUITY_MUTUAL_FUND", START, END).source == "cache:VFIAX"
    calls = []

    def fetch(ticker, start, end):
        calls.append((ticker, start, end))
        return {start: 100, end: 130}

    monkeypatch.setattr(market_data, "_download", fetch)
    assert market.series("BOND_FUND", START, END).source == "yahoo:BND"
    assert calls == [("BND", START, END)]
    cache = market.cache_dir / "BND.json"
    assert json.loads(cache.read_text()) == {START.isoformat(): 100, END.isoformat(): 130}


def test_guaranteed_annuity_rejected_and_drawdown_zero(cached_market):
    old = Holding("FIXED_ANNUITY", 100_000, fixed_rate=0.03, guaranteed=True, exit_charge=0.01)
    new = Holding("FIXED_ANNUITY", 100_000, fixed_rate=0.08, lockup_years=5)
    test = run_backtest(
        [Sleeve("annuity", old, new, "SEC_1035_EXCHANGE")],
        cached_market, START, END, current_age=50, retirement_age=60,
    )
    decision = test.decisions[0]
    assert not decision.approve_sleeve and decision.reason == "lifetime_guarantee_lost"
    assert decision.keep_metrics.max_drawdown_10yr == 0
    assert decision.switch_metrics.max_drawdown_10yr == 0
    assert test.portfolios["CI"].guaranteed_income == 3000
    assert test.portfolios["PI"].guaranteed_income == 0
    assert test.portfolios["RI"] == test.portfolios["CI"]


def test_variable_annuity_default_fee_and_roth_adjustment():
    assert Holding("VARIABLE_ANNUITY", 100).annual_drag == pytest.approx(0.0225)
    roth = Holding("VARIABLE_ANNUITY", 100, wrapper="ROTH_IRA", turnover_tax=0.01, contract_fee=0.02)
    assert roth.annual_drag == pytest.approx(0.0155)


def test_liquidity_accounts_for_combined_approved_changes(cached_market):
    old = Holding("EQUITY_MUTUAL_FUND", 100_000)
    new = Holding("EQUITY_MUTUAL_FUND", 100_000, ticker="FNCMX", lockup_years=5)
    test = run_backtest(
        [Sleeve(sleeve_id, old, new, "LIQUIDATE_AND_REBUY") for sleeve_id in ("a", "b")],
        cached_market, START, END, current_age=50, retirement_age=60, min_liquidity_buffer=75_000,
    )
    assert [decision.reason for decision in test.decisions] == ["approved", "liquidity_buffer"]
    assert test.portfolios["CI"].values[-1] < test.portfolios["RI"].values[-1] < test.portfolios["PI"].values[-1]


def test_gate_rejects_higher_return_with_worse_downside(cached_market, monkeypatch):
    dates = [date(2022, 1, 3) + timedelta(days=i) for i in range(366)]
    dates = [day for day in dates if day.weekday() < 5]
    old = fixed_rate_series(dates, 0.04)
    new = fixed_rate_series(dates, 0.12)
    new[dates[10]] *= 0.65
    monkeypatch.setattr(cached_market, "series", lambda asset, start, end, *, ticker, fixed_rate:
                        PriceSeries(new if ticker == "FNCMX" else old, f"cache:{ticker}"))
    sleeve = Sleeve("risk", Holding("EQUITY_MUTUAL_FUND", 50_000, ticker="VFIAX"),
                    Holding("EQUITY_MUTUAL_FUND", 50_000, ticker="FNCMX"), "LIQUIDATE_AND_REBUY")
    for allowance, reason in ((0.0, "drawdown_limit"), (0.40, "sortino_below_current")):
        test = run_backtest([sleeve], cached_market, dates[0], dates[-1], current_age=50,
                            retirement_age=65, max_drawdown_increase=allowance)
        assert test.portfolios["PI"].values[-1] > test.portfolios["CI"].values[-1]
        assert test.decisions[0].reason == reason
        assert test.portfolios["RI"] == test.portfolios["CI"]


def test_prototype_parity_with_its_assumptions(cached_market, monkeypatch, capsys):
    old = Holding("EQUITY_MUTUAL_FUND", 50_000, ticker="VFIAX", cost_basis=42_000, exit_charge=0.01)
    new = Holding("EQUITY_MUTUAL_FUND", 50_000, ticker="FNCMX", advisory_fee=0.0025)
    monkeypatch.setattr(prototype, "adjusted_prices", lambda ticker: cached_market.series(
        "EQUITY_MUTUAL_FUND", START, END, ticker=ticker,
    ).prices)
    prototype.main()
    output = capsys.readouterr().out
    result = run_backtest(
        [Sleeve("SLV_01", old, new, "LIQUIDATE_AND_REBUY")],
        cached_market, START, END, current_age=50, retirement_age=60,
    )
    assert result.portfolios["PI"].friction.total == pytest.approx(1700)
    assert result.portfolios["PI"].values[0] == pytest.approx(48_300)
    assert result.portfolios["PI"] == result.portfolios["RI"]
    for strategy, label in (("CI", "Keep VFIAX"), ("PI", "Switch to FNCMX")):
        assert f"{label}: ends at ${result.portfolios[strategy].values[-1]:,.2f}" in output
    assert f"First break-even date: {result.decisions[0].first_breakeven_date}" in output


def test_projection_inflates_net_spending_and_keeps_paying_annuity():
    projection = project_retirement(
        140, 0, current_age=59, retirement_age=60, eval_ages=[60, 61, 62, 90],
        annual_income_need=100, other_retire_income=20,
        guaranteed_annuity_income=25, inflation_assumption=0.1,
    )
    assert projection.snapshots[60] == 140
    assert projection.snapshots[61] == pytest.approx(77)
    assert projection.snapshots[62] == pytest.approx(5.2)
    assert projection.snapshots[90] == 0
    # real values are today's dollars at current_age 59: divide by 1.1 ** (age - 59)
    assert projection.real_snapshots[60] == pytest.approx(140 / 1.1)
    assert projection.real_snapshots[62] == pytest.approx(5.2 / 1.1 ** 3)
    # planned withdrawal at 60 is (100 - 20) * 1.1 - 25 = 63, i.e. 45% of the 140 opening balance
    assert projection.withdrawals[60] == pytest.approx(63)
    assert projection.withdrawals[60] / projection.snapshots[60] == pytest.approx(0.45)
    assert projection.first_unfunded_age == 62
    assert projection.survival_prob_age_90 == 0
    covered = project_retirement(0, 0, current_age=60, retirement_age=60, eval_ages=[90],
                                 annual_income_need=25, guaranteed_annuity_income=25)
    assert covered.survival_prob_age_90 == 1


def test_projection_real_value_matches_deflated_nominal_and_no_withdrawal_before_retirement():
    projection = project_retirement(
        700_000, 0.06, current_age=50, retirement_age=60, eval_ages=[50, 60],
        annual_income_need=42_000, inflation_assumption=0.025,
    )
    assert projection.snapshots[60] == pytest.approx(700_000 * 1.06 ** 10)
    assert projection.real_snapshots[60] == pytest.approx(700_000 * 1.06 ** 10 / 1.025 ** 10)
    assert projection.real_snapshots[50] == 700_000
    assert projection.withdrawals[50] == 0
    assert projection.withdrawals[60] == pytest.approx(42_000 * 1.025 ** 10)


def _run(input_path, output_dir, cache_dir):
    assert main([str(input_path), "--offline", "--start", str(START), "--end", str(END),
                 "--cache-dir", str(cache_dir), "--output-dir", str(output_dir)]) == 0
    outputs = []
    for name in ("results.csv", "sleeve_decisions.csv"):
        with (output_dir / name).open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            if name == "results.csv":
                assert reader.fieldnames == (
                    "persona_id,strategy_type,day1_cap_gains_tax,day1_conversion_income_tax,"
                    "day1_early_penalty_tax,day1_exit_surrender_cost,day1_tx_cost,total_day1_friction,"
                    "net_invested_principal_day1,annual_fee_drag_bps,breakeven_years,backtest_1yr_net_cagr,"
                    "backtest_3yr_net_cagr,backtest_5yr_net_cagr,backtest_10yr_net_cagr,max_drawdown_10yr,"
                    "sortino_ratio_10yr,net_wealth_age_60_nominal,net_wealth_age_70_nominal,"
                    "net_wealth_age_80_nominal,net_wealth_age_90_nominal,net_wealth_age_60_real,"
                    "net_wealth_age_70_real,net_wealth_age_80_real,net_wealth_age_90_real,"
                    "implied_withdrawal_rate_age_60,implied_withdrawal_rate_age_70,"
                    "implied_withdrawal_rate_age_80,implied_withdrawal_rate_age_90,"
                    "survival_prob_age_90,composite_utility_score,recommendation_verdict"
                ).split(",")
            outputs.append(list(reader))
    return outputs


def test_sample_csv_cli_end_to_end(cached_market, tmp_path):
    rows, decisions = _run(ROOT / "data" / "sample_clients.csv", tmp_path / "out", cached_market.cache_dir)
    p001 = [row for row in rows if row["persona_id"] == "P001"]
    assert [row["strategy_type"] for row in p001] == ["CI", "PI", "RI"]
    assert float(p001[1]["day1_cap_gains_tax"]) == pytest.approx(1200)
    assert float(p001[1]["day1_conversion_income_tax"]) == pytest.approx(48_000)
    assert float(p001[0]["net_invested_principal_day1"]) == 700_000
    assert float(p001[2]["net_invested_principal_day1"]) == pytest.approx(
        700_000 - float(p001[2]["total_day1_friction"])
    )
    annuity = next(d for d in decisions if d["persona_id"] == "P001" and d["sleeve_id"] == "SLV_02")
    assert annuity["reason"] == "lifetime_guarantee_lost"
    assert rows[int(annuity["pi_results_row"]) - 2] == p001[1]
    with (tmp_path / "out" / "backtest_windows.csv").open(newline="", encoding="utf-8") as stream:
        windows = list(csv.DictReader(stream))
    p001_stress = [row for row in windows if row["persona_id"] == "P001" and row["window"] == "calendar_2022"]
    assert len(p001_stress) == 3
    assert {(row["actual_start"], row["actual_end"], row["coverage"]) for row in p001_stress} == {
        ("2021-12-31", "2022-12-30", "complete"),
    }
    assert p001_stress[1]["net_cagr"] == ""
    assert float(p001_stress[1]["before_account_drag_return"]) > float(p001_stress[1]["net_return"])


def test_short_history_stays_out_of_ten_year_fields(cached_market, tmp_path):
    out = tmp_path / "out"
    assert main([str(ROOT / "data" / "sample_clients.csv"), "--offline", "--start", "2022-01-01",
                 "--end", str(END), "--cache-dir", str(cached_market.cache_dir), "--output-dir", str(out)]) == 0
    with (out / "results.csv").open(newline="", encoding="utf-8") as stream:
        p001 = next(csv.DictReader(stream))
    assert p001["backtest_3yr_net_cagr"]
    assert p001["backtest_5yr_net_cagr"] == p001["backtest_10yr_net_cagr"] == p001["max_drawdown_10yr"] == ""
    with (out / "backtest_windows.csv").open(newline="", encoding="utf-8") as stream:
        stress = next(row for row in csv.DictReader(stream) if row["window"] == "covid_crash_2020")
    assert stress["coverage"] == "unavailable"
    assert stress["net_return"] == ""


def test_json_v3_multiple_options_and_explicit_zero(cached_market, tmp_path):
    input_path = tmp_path / "client-intake.json"
    input_path.write_text(json.dumps({
        "schema_version": 3,
        "client": {"persona_id": "T1", "current_age": 50, "retirement_age": 60, "eval_ages": [60, 75, 90]},
        "current_holdings": [{"holding_id": "h1", "asset_class": "EQUITY_MUTUAL_FUND",
                              "current_market_value": 50_000, "cost_basis": 42_000}],
        "proposed_options": [
            {"option_id": "pi1", "holdings": [{"replaces": "h1", "proposed_value": 0},
                                              {"asset_class": "CD", "proposed_value": 50_000}]},
            {"option_id": "pi2", "holdings": [{"replaces": "h1", "ticker": "FNCMX", "proposed_value": 50_000}]},
        ],
    }), encoding="utf-8")
    rows, decisions = _run(input_path, tmp_path / "out", cached_market.cache_dir)
    assert [row["strategy_type"] for row in rows] == ["CI", "PI", "RI", "PI", "RI"]
    assert float(rows[1]["day1_cap_gains_tax"]) == 1200
    assert float(rows[1]["net_invested_principal_day1"]) == 48_800
    assert rows[1]["net_wealth_age_70_nominal"] == ""
    assert rows[1]["net_wealth_age_70_real"] == ""
    assert rows[1]["implied_withdrawal_rate_age_70"] == ""
    assert "75" in json.loads(decisions[0]["pi_wealth_by_eval_age"])
    assert [row["pi_results_row"] for row in decisions] == ["3", "3", "5"]


def test_checked_in_legacy_json_without_proposal(cached_market, tmp_path):
    rows, decisions = _run(ROOT / "input_page" / "tested_csv" / "client-intake.json",
                           tmp_path / "out", cached_market.cache_dir)
    assert [row["strategy_type"] for row in rows] == ["CI"]
    assert rows[0]["persona_id"] == "001"
    assert rows[0]["net_wealth_age_60_nominal"]
    assert rows[0]["net_wealth_age_60_real"]
    assert decisions[0]["pi_results_row"] == ""


def test_sortino_hurdle_accrues_over_the_days_each_return_spans():
    dates = [START + timedelta(days=i) for i in range(400)]
    dates = [day for day in dates if day.weekday() < 5]

    def riskless(rate, guaranteed=False):
        prices = fixed_rate_series(dates, rate)
        return metrics(dates, [prices[day] for day in dates], guaranteed=guaranteed).sortino_ratio_10yr

    # A riskless rate above the 3.5% hurdle never falls short of it, weekends included.
    assert riskless(0.042) is None and riskless(0.043) is None and riskless(0.0351) is None
    assert riskless(0.042, guaranteed=True) == 5
    # Below the hurdle it falls short every day, however small the gap.
    assert riskless(0.0325) < 0 and riskless(0.034) < 0
    with pytest.raises(ValueError):
        sortino_ratio([0.01, 0.02], days=[1])


def test_retired_client_measures_break_even_against_the_planning_horizon(cached_market):
    old = Holding("EQUITY_MUTUAL_FUND", 300_000, ticker="VFIAX", expense_ratio=0.015)
    sleeve = Sleeve("fee_cut", old, replace(old, expense_ratio=0.0003), "LIQUIDATE_AND_REBUY", tx_flat_fee=10)

    def reason(age, retirement, **options):
        return run_backtest([sleeve], cached_market, START, END, current_age=age,
                            retirement_age=retirement, **options).decisions[0].reason

    assert reason(60, 65) == "approved"
    # A 10 dollar ticket is recovered within days; being retired must not make that too slow.
    assert reason(72, 72) == reason(72, 65) == "approved"
    assert reason(72, 72, planning_end_age=72) == "break_even_exceeds_limit"
    assert break_even_deadline(64, 65, 90) == 1
    assert break_even_deadline(65, 65, 90) == 25
    assert break_even_deadline(95, 65, 90) == 0


def test_guaranteed_income_is_drawn_from_the_contract_that_pays_it():
    plan = dict(current_age=72, retirement_age=72, eval_ages=[72, 90], annual_income_need=38_000,
                other_retire_income=32_000, inflation_assumption=0.02)
    annuity = project_retirement(500_000, 0.042, guaranteed_annuity_income=21_000,
                                 guaranteed_principal=500_000, guaranteed_cagr=0.042, **plan)
    account = project_retirement(500_000, 0.042, **plan)
    # While the contract has value, its income is a withdrawal like any other.
    assert annuity.snapshots[90] == pytest.approx(account.snapshots[90])
    assert annuity.snapshots[90] < 500_000 * 1.042 ** 18
    assert annuity.withdrawals[72] == pytest.approx(6_000)
    # A contract inside a larger portfolio changes who pays the income, not how wealth grows.
    mixed = project_retirement(700_000, 0.08, guaranteed_annuity_income=3_000,
                               guaranteed_principal=100_000, guaranteed_cagr=0.03, **plan)
    assert mixed.snapshots[90] == pytest.approx(project_retirement(700_000, 0.08, **plan).snapshots[90])
    # Once the contract is spent the insurer keeps paying, so spending stays funded.
    spent = project_retirement(100, 0, current_age=60, retirement_age=60, eval_ages=[60, 61, 62, 63],
                               annual_income_need=60, guaranteed_annuity_income=60, guaranteed_principal=100)
    assert [spent.snapshots[age] for age in (60, 61, 62, 63)] == [100, 40, 0, 0]
    assert [spent.withdrawals[age] for age in (60, 61, 62)] == [60, 40, 0]
    assert spent.survival_prob_age_90 == 1
    # Spending above the guarantee uses up the contract and then goes unfunded.
    over = project_retirement(100, 0, current_age=60, retirement_age=60, eval_ages=[61],
                              annual_income_need=80, guaranteed_annuity_income=60, guaranteed_principal=100)
    assert over.snapshots[61] == 20 and over.first_unfunded_age == 61
    with pytest.raises(ValueError):
        project_retirement(100, 0, current_age=60, retirement_age=60, guaranteed_principal=101)


def test_portfolio_separates_the_guaranteed_contract_for_projection(cached_market, tmp_path):
    annuity = Holding("FIXED_ANNUITY", 100_000, fixed_rate=0.03, guaranteed=True)
    fund = Holding("EQUITY_MUTUAL_FUND", 300_000)
    test = run_backtest([Sleeve("a", annuity, annuity), Sleeve("f", fund, fund)],
                        cached_market, START, END, current_age=50, retirement_age=60)
    current = test.portfolios["CI"]
    assert current.guaranteed_principal == 100_000
    assert current.guaranteed_cagr == pytest.approx(0.03)
    assert current.projection_cagr == pytest.approx((100_000 * 0.03 + 300_000 * 0.06) / 400_000)
    # P004 holds only a 4.2% lifetime annuity: its age-90 value is the contract after
    # paying the spending gap, not the untouched contract plus free income.
    rows, _ = _run(ROOT / "data" / "sample_clients.csv", tmp_path / "out", cached_market.cache_dir)
    p004 = next(row for row in rows if row["persona_id"] == "P004")
    expected = project_retirement(500_000, 0.042, current_age=72, retirement_age=72, eval_ages=[90],
                                  annual_income_need=38_000, other_retire_income=32_000,
                                  inflation_assumption=0.02).snapshots[90]
    assert float(p004["net_wealth_age_90_nominal"]) == pytest.approx(expected, rel=1e-6)
    assert float(p004["implied_withdrawal_rate_age_80"]) > 0


def test_linked_sale_and_purchase_are_judged_as_one_reallocation(cached_market):
    fund = Holding("EQUITY_MUTUAL_FUND", 50_000, ticker="VFIAX", expense_ratio=0.02)
    cheaper = Holding("EQUITY_MUTUAL_FUND", 25_000, ticker="FNCMX")
    sleeves = [Sleeve("h1", fund, replace(fund, value=25_000), "REBALANCE"),
               Sleeve("new", Holding("OTHER", 0), cheaper, "REBALANCE")]
    test = run_backtest(sleeves, cached_market, START, END, current_age=50, retirement_age=60)
    # Judged alone, the sale only loses invested money and the purchase has nothing to pay for it.
    assert [(d.reason, d.evaluated_with) for d in test.decisions] == [("approved", "h1|new")] * 2
    assert test.decisions[0].keep_metrics == test.decisions[1].keep_metrics
    assert test.portfolios["RI"] == test.portfolios["PI"]
    assert test.portfolios["RI"].values[-1] > test.portfolios["CI"].values[-1]
    # A reallocation that cannot earn back its costs in time is rejected as a whole.
    costly = [replace(sleeves[0], current=replace(fund, exit_charge=0.2)), sleeves[1]]
    test = run_backtest(costly, cached_market, START, END, current_age=50, retirement_age=52)
    assert [d.reason for d in test.decisions] == ["break_even_exceeds_limit"] * 2
    assert test.decisions[0].friction.total == pytest.approx(5_000) and test.decisions[1].friction.total == 0
    assert test.portfolios["RI"] == test.portfolios["CI"]
    # Selling to cash, or buying with new money, moves nothing between sleeves.
    alone = run_backtest(sleeves[:1], cached_market, START, END, current_age=50, retirement_age=60)
    assert alone.decisions[0].evaluated_with == ""
