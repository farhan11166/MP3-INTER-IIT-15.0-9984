"""Offline checks for market ingestion, transition decisions, and CLI outputs."""

import csv
import json
import math
from datetime import date, timedelta
from pathlib import Path

import pytest

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end
from backtest.engine import (
    Holding, IncompleteHistory, Sleeve, StockTaxRates, breakeven_years, cagr,
    empirical_breakeven, max_drawdown, metrics, real_backtest, run_backtest, sortino_ratio,
)
from backtest.projection import project_retirement
from backtest.registry import Registry
from backtest.runner import clients_from_data, evaluate_client, main
from core.inflation import load_monthly_cpi

ROOT = Path(__file__).resolve().parents[1]
START = date(2016, 1, 4)
END = date(2025, 12, 31)


class ControlledMarket:
    """Controlled price paths for decisions whose outcome depends on historical returns."""

    def __init__(self, start=START, end=END, volatile=False):
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        days = [day for day in days if day.weekday() < 5]
        self.levels = {
            identifier: {day: 100 * (1 + rate) ** ((day - start).days / 365.25) for day in days}
            for identifier, rate in (("KEEP", 0.04), ("SWITCH", 0.12))
        }
        if volatile:
            self.levels["SWITCH"][days[10]] *= 0.65

    def default_frequency(self, kind):
        return "daily"

    def history(self, request, start, end, frequency):
        points = tuple((day, value) for day, value in self.levels[request.identifier].items() if start <= day <= end)
        return HistoricalSeries(request, frequency, "price_return", "controlled test data", points)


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
    assert metrics(dates, [100, 80, 100], periods_per_year=12).volatility_10yr == pytest.approx(0.45 * math.sqrt(6))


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


def test_sp500_price_path_runs_with_industry_module_removed(tmp_path):
    config = json.loads((ROOT / "backtest" / "providers.json").read_text(encoding="utf-8"))
    config["FF49_INDUSTRY"]["module"] = "backtest.providers.removed_industry_module"
    config["FF49_INDUSTRY"]["files"] = []
    config["LISTED_EQUITY"]["files"] = []
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    market = Registry(path)
    start, end = date(2024, 12, 31), date(2025, 12, 31)
    asset = AssetRequest("SP500_INDEX", "SP500")
    series = market.history(asset, start, end)
    assert series.return_basis == "price_return"
    assert len(series.points) == 251
    assert series.points[0] == (start, 5881.63)
    assert series.points[-1] == (end, 6845.50)
    with pytest.raises(HistoryUnavailable) as missing:
        market.history(AssetRequest("LISTED_EQUITY", "MSFT", "industry_proxy", True), start, end)
    assert missing.value.code == "dependency_unavailable"
    with pytest.raises(HistoryUnavailable) as unsupported:
        market.history(AssetRequest("BOND_FUND", ""), start, end)
    assert unsupported.value.code == "provider_disabled"


def test_same_benchmark_fee_and_upfront_friction_path():
    start, end = date(2024, 12, 31), date(2025, 12, 31)
    old = Holding("SP500_INDEX", 50_000, cost_basis=42_000, exit_charge=0.01)
    new = Holding("SP500_INDEX", 50_000, advisory_fee=0.0025)
    result = run_backtest([Sleeve("index", old, new, "LIQUIDATE_AND_REBUY")], Registry(),
                          start, end, current_age=50, retirement_age=60)
    current, proposed = result.portfolios["CI"], result.portfolios["PI"]
    growth = 6845.50 / 5881.63
    assert proposed.friction.capital_gains == pytest.approx(0.15 * (50_000 * 0.99 - 42_000))  # the gain is after the 1% exit charge
    assert proposed.friction.exit_cost == pytest.approx(500)
    assert proposed.values[0] == pytest.approx(48_375)
    assert proposed.before_drag_values[-1] == pytest.approx(48_375 * growth)
    assert proposed.values[-1] == pytest.approx(48_375 * growth * (1 - 0.0025) ** (365 / 365.25))
    assert current.values[-1] == pytest.approx(50_000 * growth)
    assert result.portfolios["RI"] == current
    assert result.decisions[0].first_breakeven_date is None


def test_cpi_deflator_is_shared_and_preserves_nominal_portfolio_paths():
    old = Holding("TEST_ASSET", 100_000, ticker="KEEP")
    new = Holding("TEST_ASSET", 100_000, ticker="SWITCH", lockup_years=5)
    test = run_backtest(
        [Sleeve(sleeve_id, old, new, "LIQUIDATE_AND_REBUY") for sleeve_id in ("a", "b")],
        ControlledMarket(), START, END, current_age=50, retirement_age=60, min_liquidity_buffer=75_000,
    )
    cpi = load_monthly_cpi(ROOT / "data" / "shiller-monthly.csv")
    factors = [cpi[month_end(START)] / cpi[month_end(day)] for day in test.dates]
    years = (END - START).days / 365.25
    cpi_cagr = (cpi[END] / cpi[month_end(START)]) ** (1 / years) - 1
    assert test.real["dates"] == test.dates
    elapsed_years = [(day - START).days / 365.25 for day in test.dates]
    for strategy, keep_count, switch_count in (("CI", 2, 0), ("PI", 0, 2), ("RI", 1, 1)):
        nominal = test.portfolios[strategy].values
        assert nominal == pytest.approx([
            100_000 * (keep_count * 1.04 ** elapsed + switch_count * 1.12 ** elapsed)
            for elapsed in elapsed_years
        ])
        real = test.real["values"][strategy]
        assert real == pytest.approx([value * factor for value, factor in zip(nominal, factors, strict=True)])
        result = test.real["metrics"][strategy]
        assert result["ending_value"] == real[-1]
        assert result["max_drawdown"] == max_drawdown(real)
        assert result["cagr"] == pytest.approx((1 + cagr(test.dates, nominal)) / (1 + cpi_cagr) - 1)


def test_cpi_gaps_keep_the_nominal_path_and_report_real_coverage():
    dates = [date(2026, month, day) for month, day in ((6, 30), (7, 31), (8, 31), (9, 30), (10, 31))]
    nominal = {"CI": [100, 105, 110, 120, 140]}
    cpi = dict(zip(dates[1:4], (100, 102, 103), strict=True))
    result = real_backtest(dates, nominal, cpi)
    assert result["dates"] == dates[1:4]
    assert result["values"]["CI"] == pytest.approx([105, 110 / 1.02, 120 / 1.03])
    assert "2026-07-31 to 2026-09-30" in result["note"]
    assert nominal["CI"] == [100, 105, 110, 120, 140]
    assert real_backtest(dates, nominal, {})["metrics"] == {}


def test_expenses_already_in_returns_and_roth_tax_drag():
    holding = Holding("LISTED_EQUITY", 100, wrapper="ROTH_IRA", turnover_tax=0.01,
                      expense_ratio=0.02, expense_in_price=True, advisory_fee=0.005)
    assert holding.annual_drag == pytest.approx(0.005)


def test_liquidity_accounts_for_combined_approved_changes():
    old = Holding("TEST_ASSET", 100_000, ticker="KEEP")
    new = Holding("TEST_ASSET", 100_000, ticker="SWITCH", lockup_years=5)
    test = run_backtest(
        [Sleeve(sleeve_id, old, new, "LIQUIDATE_AND_REBUY") for sleeve_id in ("a", "b")],
        ControlledMarket(), START, END, current_age=50, retirement_age=60, min_liquidity_buffer=75_000,
    )
    assert [decision.reason for decision in test.decisions] == ["approved", "liquidity_buffer"]
    assert test.portfolios["CI"].values[-1] < test.portfolios["RI"].values[-1] < test.portfolios["PI"].values[-1]


def test_gate_rejects_higher_return_with_worse_downside():
    sleeve = Sleeve("risk", Holding("TEST_ASSET", 50_000, ticker="KEEP"),
                    Holding("TEST_ASSET", 50_000, ticker="SWITCH"), "LIQUIDATE_AND_REBUY")
    for allowance, reason in ((0.0, "drawdown_limit"), (0.40, "sortino_below_current")):
        test = run_backtest([sleeve], ControlledMarket(volatile=True), START, END, current_age=50,
                            retirement_age=65, max_drawdown_increase=allowance)
        assert test.portfolios["PI"].values[-1] > test.portfolios["CI"].values[-1]
        assert test.decisions[0].reason == reason
        assert test.portfolios["RI"] == test.portfolios["CI"]


def test_stock_proxy_tax_inputs_are_explicit_and_proxy_does_not_trigger_approval():
    stock = {"mode": "industry_proxy", "confirmed_us_common_stock": True}
    old = Holding("LISTED_EQUITY", 50_000, ticker="MSFT", cost_basis=42_000, gain_term="long", **stock)
    new = Holding("LISTED_EQUITY", 50_000, ticker="NVDA", **stock)
    sleeves = [Sleeve("stock", old, new, "LIQUIDATE_AND_REBUY")]
    market = Registry()
    if not next(item for item in market.capabilities() if item["kind"] == "LISTED_EQUITY")["available"]:
        pytest.skip("Install the offline equity source files")
    args = (sleeves, market, date(2024, 12, 31), END)
    with pytest.raises(IncompleteHistory) as missing:
        run_backtest(*args, current_age=50, retirement_age=60)
    assert [issue["code"] for issue in missing.value.issues] == ["stock_tax_inputs_required"]
    result = run_backtest(*args, current_age=50, retirement_age=60,
                          stock_rates=StockTaxRates(long_term=0.15, effective_niit=0.038))
    assert result.portfolios["PI"].friction.capital_gains == pytest.approx(8_000 * 0.188)
    assert result.return_basis == "price_return"   # both stocks replay their own saved prices (price only)
    assert result.periods_per_year == 12
    assert "own month-end closes" in result.decisions[0].current_source
    assert result.decisions[0].reason != "industry_proxy_history"
    assert result.portfolios["RI"] == result.portfolios["CI"]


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
                                 annual_income_need=25, guaranteed_annuity_income=25, inflation_assumption=0)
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


def test_missing_inflation_assumption_uses_two_and_a_half_percent():
    client_data = {"persona_id": "CPI", "current_age": 50, "retirement_age": 60}
    payload = {"client": client_data, "current_holdings": [
        {"holding_id": "h1", "asset_class": "SP500_INDEX", "current_market_value": 100_000}
    ]}
    assert clients_from_data(payload)[0].inflation == 0.025
    assert clients_from_data({**payload, "client": {**client_data, "inflation_assumption": 0}})[0].inflation == 0
    result = project_retirement(100_000, 0, current_age=50, retirement_age=60, eval_ages=[60],
                                annual_income_need=1000)
    assert result.real_snapshots[60] == pytest.approx(100_000 / 1.025 ** 10)
    assert result.withdrawals[60] == pytest.approx(1000 * 1.025 ** 10)


def _run(input_path, output_dir, expected_status=0):
    assert main([str(input_path), "--offline", "--start", str(START), "--end", str(END),
                 "--output-dir", str(output_dir)]) == expected_status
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
                    "sortino_ratio_10yr,backtest_window_years,backtest_window_net_cagr,"
                    "backtest_window_max_drawdown,net_wealth_age_60_nominal,net_wealth_age_70_nominal,"
                    "net_wealth_age_80_nominal,net_wealth_age_90_nominal,net_wealth_age_60_real,"
                    "net_wealth_age_70_real,net_wealth_age_80_real,net_wealth_age_90_real,"
                    "implied_withdrawal_rate_age_60,implied_withdrawal_rate_age_70,"
                    "implied_withdrawal_rate_age_80,implied_withdrawal_rate_age_90,"
                    "survival_prob_age_90,composite_utility_score,recommendation_verdict,"
                    "real_ending_value,real_cagr,real_max_drawdown,real_start,real_end,real_note"
                ).split(",")
            outputs.append(list(reader))
    return outputs


def test_sample_csv_cli_end_to_end(tmp_path):
    rows, decisions = _run(ROOT / "data" / "sample_clients.csv", tmp_path / "out")
    benchmark = [row for row in rows if row["persona_id"] == "P202"]
    assert [row["strategy_type"] for row in benchmark] == ["CI", "PI", "RI"]
    assert float(benchmark[1]["day1_cap_gains_tax"]) == pytest.approx(6000 - 0.15 * 500)  # the gain is after the $500 exit charge
    assert float(benchmark[1]["day1_exit_surrender_cost"]) == pytest.approx(500)
    assert float(benchmark[0]["net_invested_principal_day1"]) == 50_000
    assert float(benchmark[2]["net_invested_principal_day1"]) == pytest.approx(
        50_000 - float(benchmark[2]["total_day1_friction"])
    )
    decision = next(d for d in decisions if d["persona_id"] == "P202")
    assert decision["current_price_source"] == "data/S&P_500_Historical_Data.csv"
    assert rows[int(decision["pi_results_row"]) - 2] == benchmark[1]
    with (tmp_path / "out" / "backtest_windows.csv").open(newline="", encoding="utf-8") as stream:
        windows = list(csv.DictReader(stream))
    benchmark_stress = [row for row in windows if row["persona_id"] == "P202" and row["window"] == "calendar_2022"]
    assert len(benchmark_stress) == 3
    assert {(row["actual_start"], row["actual_end"], row["coverage"]) for row in benchmark_stress} == {
        ("2021-12-31", "2022-12-30", "complete"),
    }
    assert benchmark_stress[1]["net_cagr"] == ""
    assert float(benchmark_stress[1]["before_account_drag_return"]) > float(benchmark_stress[1]["net_return"])


def test_short_history_stays_out_of_ten_year_fields(tmp_path):
    out = tmp_path / "out"
    assert main([str(ROOT / "data" / "sample_clients.csv"), "--offline", "--start", "2022-01-01",
                 "--end", str(END), "--output-dir", str(out)]) == 0
    with (out / "results.csv").open(newline="", encoding="utf-8") as stream:
        benchmark = next(csv.DictReader(stream))
    assert benchmark["backtest_3yr_net_cagr"]
    assert (benchmark["backtest_5yr_net_cagr"] == benchmark["backtest_10yr_net_cagr"]
            == benchmark["max_drawdown_10yr"] == "")
    with (out / "backtest_windows.csv").open(newline="", encoding="utf-8") as stream:
        stress = next(row for row in csv.DictReader(stream) if row["window"] == "covid_crash_2020")
    assert stress["coverage"] == "unavailable"
    assert stress["net_return"] == ""


def test_json_v3_multiple_options_and_explicit_zero(tmp_path):
    input_path = tmp_path / "client-intake.json"
    input_path.write_text(json.dumps({
        "schema_version": 3,
        "client": {"persona_id": "T1", "current_age": 50, "retirement_age": 60, "eval_ages": [60, 75, 90]},
        "current_holdings": [{"holding_id": "h1", "asset_class": "SP500_INDEX",
                              "current_market_value": 50_000, "cost_basis": 42_000}],
        "proposed_options": [
            {"option_id": "pi1", "holdings": [{"replaces": "h1", "proposed_value": 0},
                                              {"asset_class": "SP500_INDEX", "proposed_value": 50_000}]},
            {"option_id": "pi2", "holdings": [{"replaces": "h1", "advisory_fee": 0.005, "proposed_value": 50_000}]},
        ],
    }), encoding="utf-8")
    rows, decisions = _run(input_path, tmp_path / "out")
    assert [row["strategy_type"] for row in rows] == ["CI", "PI", "RI", "PI", "RI"]
    assert float(rows[1]["day1_cap_gains_tax"]) == 1200
    assert float(rows[1]["net_invested_principal_day1"]) == 48_800
    assert rows[1]["net_wealth_age_70_nominal"] == ""
    assert rows[1]["net_wealth_age_70_real"] == ""
    assert rows[1]["implied_withdrawal_rate_age_70"] == ""
    assert "75" in json.loads(decisions[0]["pi_wealth_by_eval_age"])
    assert [row["pi_results_row"] for row in decisions] == ["3", "3", "5"]


def test_checked_in_json_without_proposal(tmp_path):
    rows, decisions = _run(ROOT / "tests" / "fixtures" / "benchmark_intake.json", tmp_path / "out")
    assert [row["strategy_type"] for row in rows] == ["CI"]
    assert rows[0]["persona_id"] == "001"
    assert rows[0]["net_wealth_age_60_nominal"]
    assert rows[0]["net_wealth_age_60_real"]
    assert decisions[0]["pi_results_row"] == ""


@pytest.mark.parametrize(("proposed", "code"), [
    ({"asset_class": "BOND_FUND"}, "provider_disabled"),
])
def test_cli_withholds_incomplete_portfolio_rows(tmp_path, proposed, code):
    # An S&P 500 price index beside a total-return holding is no longer incomplete: it is replayed on the
    # total-return proxy (tests/test_sp500_total_return.py).
    input_path = tmp_path / "client-intake.json"
    input_path.write_text(json.dumps({
        "client": {"persona_id": "INCOMPLETE", "current_age": 50, "retirement_age": 60},
        "current_holdings": [{"holding_id": "h1", "asset_class": "SP500_INDEX", "current_market_value": 10_000}],
        "proposed_options": [{"holdings": [{"replaces": "h1", "proposed_value": 10_000, **proposed}]}],
    }), encoding="utf-8")
    out = tmp_path / "out"
    rows, decisions = _run(input_path, out, expected_status=2)
    assert rows == decisions == []
    issues = json.loads((out / "unavailable_holdings.json").read_text(encoding="utf-8"))
    assert {issue["persona_id"] for issue in issues} == {"INCOMPLETE"}
    assert {issue["code"] for issue in issues} == {code}


def _verdict_client(*options):
    holding = {"holding_id": "h1", "asset_class": "TEST_ASSET", "ticker": "KEEP", "current_market_value": 100_000}
    return clients_from_data({
        "client": {"persona_id": "V1", "current_age": 50, "retirement_age": 60, "risk_tolerance": 5},
        "current_holdings": [holding],
        "proposed_options": [{"option_id": f"pi{i}", "holdings": [{"replaces": "h1", **row}]}
                             for i, row in enumerate(options, 1)],
    })[0]


PROXY_SWITCH = {"ticker": "SWITCH", "mode": "industry_proxy"}
COSTLY_KEEP = {"ticker": "KEEP", "transition_action": "LIQUIDATE_AND_REBUY", "tx_flat_fee": 5_000}


@pytest.mark.parametrize(("options", "verdicts"), [
    ((PROXY_SWITCH,), ["NOT_SELECTED", "HISTORY_REVIEW", "NOT_SELECTED"]),
    ((PROXY_SWITCH, COSTLY_KEEP), ["RETAIN_CURRENT", "HISTORY_REVIEW", "NOT_SELECTED", "NOT_SELECTED", "NOT_SELECTED"]),
    ((COSTLY_KEEP,), ["RETAIN_CURRENT", "NOT_SELECTED", "NOT_SELECTED"]),
])
def test_retain_current_needs_one_fully_evaluated_proposal(options, verdicts):
    results, _ = evaluate_client(_verdict_client(*options), ControlledMarket(), START, END)
    assert [row["recommendation_verdict"] for row in results] == verdicts


def test_summary_return_counts_day1_costs_from_starting_capital():
    series = []
    evaluate_client(_verdict_client(COSTLY_KEEP), ControlledMarket(), START, END, series=series)
    row = series[0]
    metrics_by_strategy = row["window_metrics"]
    assert metrics_by_strategy["PI"]["cagr"] == pytest.approx(cagr(row["dates"], [100_000, *row["PI"][1:]]))
    assert metrics_by_strategy["PI"]["cagr"] < metrics_by_strategy["CI"]["cagr"]
    assert metrics_by_strategy["CI"]["cagr"] == pytest.approx(cagr(row["dates"], row["CI"]))


def test_chart_windows_restart_both_strategies_and_rebase_cpi():
    series = []
    client = _verdict_client(COSTLY_KEEP)
    evaluate_client(client, ControlledMarket(), START, END, series=series)
    full = series[0]
    assert set(full["windows"]) == {"1yr", "3yr", "5yr", "10yr"}
    for years in (1, 3, 5, 10):
        window = full["windows"][f"{years}yr"]
        assert window["dates"][-1] == full["dates"][-1] == END
        assert abs((window["dates"][0] - date(END.year - years, END.month, END.day)).days) <= 7
        assert window["CI"][0] == window["RI"][0] == 100_000
        assert window["PI"][0] == 95_000
        assert window["window_metrics"]["PI"]["ending_value"] == pytest.approx(window["CI"][-1] * 0.95)
        assert window["window_metrics"]["PI"]["cagr"] == pytest.approx(
            cagr(window["dates"], [100_000, *window["PI"][1:]])
        )
        assert window["real"]["dates"] == window["dates"]
        assert window["real"]["values"]["PI"][0] == window["PI"][0]
        assert window["real"]["values"]["PI"][-1] / window["PI"][-1] == pytest.approx(
            window["real"]["values"]["CI"][-1] / window["CI"][-1]
        )


def test_cli_uses_intake_dates_and_rates_and_flags_take_precedence(tmp_path):
    input_path = tmp_path / "intake.json"
    input_path.write_text(json.dumps([{
        "client": {"persona_id": "OPT", "current_age": 50, "retirement_age": 60},
        "current_holdings": [{"holding_id": "h1", "asset_class": "SP500_INDEX", "current_market_value": 10_000,
                              "cost_basis": 6_000}],
        "proposed_options": [{"option_id": "pi1", "holdings": [
            {"replaces": "h1", "asset_class": "SP500_INDEX", "proposed_value": 10_000,
             "transition_action": "LIQUIDATE_AND_REBUY"}]}],
        "options": {"start": "2020-12-31", "end": "2024-12-31", "gain_tax_rate": 0.2},
    }]), encoding="utf-8")

    def run(*flags):
        out = tmp_path / str(len(flags))
        assert main([str(input_path), "--output-dir", str(out), *flags]) == 0
        with (out / "results.csv").open(newline="", encoding="utf-8") as stream:
            pi = next(row for row in csv.DictReader(stream) if row["strategy_type"] == "PI")
        with (out / "sleeve_decisions.csv").open(newline="", encoding="utf-8") as stream:
            decision = next(csv.DictReader(stream))
        return float(pi["day1_cap_gains_tax"]), decision["start_date"], decision["end_date"]

    assert run() == (pytest.approx(800), "2020-12-31", "2024-12-31")
    assert run("--gain-tax-rate", "0.1", "--end", "2023-12-29")[0::2] == (pytest.approx(400), "2023-12-29")


def test_intake_entries_must_be_objects(tmp_path):
    input_path = tmp_path / "intake.json"
    input_path.write_text("[1]", encoding="utf-8")
    assert main([str(input_path), "--output-dir", str(tmp_path / "out")]) == 1
    with pytest.raises(ValueError, match="JSON object"):
        clients_from_data([1])


def test_day1_costs_reach_the_net_cagr_and_the_break_even_counts_them_once():
    """Same asset on both sides, a $1,000 exit cost: PI's CAGR is lower than CI's (measured from the money before the
    cost), while the growth of what was invested is the same, so break-even does not charge the cost twice."""
    old = Holding("TEST_ASSET", 100_000, ticker="KEEP", exit_charge=0.01)
    new = Holding("TEST_ASSET", 100_000, ticker="KEEP")
    result = run_backtest([Sleeve("a", old, new, "LIQUIDATE_AND_REBUY")], ControlledMarket(), START, END,
                          current_age=50, retirement_age=60)
    ci, pi = result.portfolios["CI"].metrics, result.portfolios["PI"].metrics
    assert result.portfolios["PI"].friction.total == pytest.approx(1_000)
    assert pi.observed_cagr < ci.observed_cagr
    assert pi.invested_cagr == pytest.approx(ci.invested_cagr)
    years = (result.dates[-1] - result.dates[0]).days / 365.25
    assert pi.observed_cagr == pytest.approx((1 + ci.observed_cagr) * 0.99 ** (1 / years) - 1)
    assert pi.max_drawdown_10yr >= 0.01 - 1e-9  # the cost shows as a fall from the starting capital


@pytest.mark.parametrize("field, value", [("advisory_fee", 0.75), ("expense_ratio", 1.5), ("exit_surrender_pct", 7),
                                          ("free_withdrawal_pct", 10), ("tax_drag_turnover_pct", 0.5)])
def test_a_percent_typed_where_a_decimal_belongs_is_refused(field, value):
    from backtest.units import check_rate_units
    with pytest.raises(ValueError, match=field):
        check_rate_units({field: value})
    check_rate_units({field: value / 100})  # the decimal form is accepted


def test_a_surrender_schedule_typed_as_decimals_is_refused():
    from backtest.annuity_terms import parse_schedule
    assert parse_schedule("7, 6, 5, 0") == pytest.approx([0.07, 0.06, 0.05, 0.0])
    with pytest.raises(ValueError, match="percents"):
        parse_schedule("0.07, 0.06, 0.05")
