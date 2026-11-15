from datetime import date

import numpy as np
import pytest

from backtest.market_data import ASSET_CLASS_PROXIES
from core.asset_projection import (
    ASSET_MODELS, Market, build_market, load_sp500_monthly_log_returns, project, project_portfolio,
)

NOISY = np.random.default_rng(1).normal(0.007, 0.04, 400)


def market(scenario="base", years=10, log_r=NOISY, **kw):
    return build_market(log_r, years, scenario=scenario, n_paths=500, **kw)


def test_every_backtest_asset_type_has_a_projection_model():
    assert set(ASSET_MODELS) == set(ASSET_CLASS_PROXIES)


def test_fixed_rate_is_exact_compounding_and_fees_reduce_it():
    m = market()
    result = project(m, "FIXED_ANNUITY", 1000, assumptions={"median_cagr": 0.04})
    assert np.allclose(result.paths[:, 10], 1000 * 1.04 ** 10)
    assert np.allclose(result.nominal(10), result.nominal(90))
    net = project(m, "FIXED_ANNUITY", 1000, expense_ratio=0.01, assumptions={"median_cagr": 0.04})
    assert np.allclose(net.paths[:, 10], 1000 * 1.04 ** 10 * 0.99 ** 10)


def test_zero_volatility_equity_equals_scenario_growth():
    flat = np.full(120, 0.01)
    m = build_market(flat, 10, scenario="base", n_paths=50)
    result = project(m, "EQUITY_ETF", 5000)
    assert np.allclose(result.paths[:, 10], 5000 * 1.055 ** 10)


def test_equity_median_hits_scenario_target():
    result = project(market(years=10), "EQUITY_MUTUAL_FUND", 1000)
    assert result.nominal(50)[10] == pytest.approx(1000 * 1.055 ** 10, rel=0.01)


def test_base_scenario_beats_low_scenario():
    low = project(market("low"), "EQUITY_ETF", 1000).nominal(50)[10]
    base = project(market("base"), "EQUITY_ETF", 1000).nominal(50)[10]
    assert base > low


def test_same_market_gives_same_paths_for_current_and_proposed():
    m = market()
    a = project(m, "EQUITY_ETF", 1000)
    b = project(m, "EQUITY_ETF", 1000)
    assert np.array_equal(a.paths, b.paths)
    assert np.array_equal(project(m, "REAL_ESTATE", 1000).paths, project(m, "REAL_ESTATE", 1000).paths)


def test_mean_uncertainty_widens_the_spread_but_not_the_median():
    narrow = project(market(mean_uncertainty=False, years=20), "EQUITY_ETF", 1000)
    wide = project(market(mean_uncertainty=True, years=20), "EQUITY_ETF", 1000)
    spread = lambda r: r.nominal(95)[20] - r.nominal(5)[20]
    assert spread(wide) > spread(narrow)
    assert wide.nominal(50)[20] == pytest.approx(narrow.nominal(50)[20], rel=0.02)


def test_indexed_annuity_stays_between_floor_and_cap():
    result = project(market(years=15), "INDEXED_ANNUITY", 1000, assumptions={"floor": 0.01, "cap": 0.05})
    yearly = result.paths[:, 1:] / result.paths[:, :-1] - 1
    assert yearly.min() >= 0.01 - 1e-12 and yearly.max() <= 0.05 + 1e-12


def test_variable_annuity_is_equity_path_minus_contract_fee():
    m = market()
    equity = project(m, "EQUITY_ETF", 1000)
    variable = project(m, "VARIABLE_ANNUITY", 1000)
    fee = ASSET_MODELS["VARIABLE_ANNUITY"].contract_fee
    assert np.allclose(variable.paths, equity.paths * (1 - fee) ** np.arange(11))


def test_assumption_assets_follow_their_median_growth_and_correlate_with_equities():
    m = market(years=20)
    bond = project(m, "BOND_FUND", 1000)
    assert bond.nominal(50)[20] == pytest.approx(1000 * 1.035 ** 20, rel=0.05)
    stock = project(m, "REAL_ESTATE", 1000).paths[:, 10]
    equity = project(m, "EQUITY_ETF", 1000).paths[:, 10]
    gold = project(m, "GOLD_COMMODITIES", 1000).paths[:, 10]
    assert np.corrcoef(stock, equity)[0, 1] > abs(np.corrcoef(gold, equity)[0, 1])


def test_real_values_deflate_nominal_by_inflation():
    result = project(market(), "FIXED_ANNUITY", 1000, inflation=0.03, assumptions={"median_cagr": 0.03})
    assert result.real(50)[10] == pytest.approx(1000)
    assert result.real(50)[0] == 1000


def test_portfolio_is_the_pathwise_sum_of_its_holdings():
    m = market()
    total, parts = project_portfolio(m, [{"asset_type": "EQUITY_ETF", "amount": 1000},
                                         {"asset_type": "FIXED_ANNUITY", "amount": 500}])
    assert total.amount == 1500
    assert np.allclose(total.paths, parts[0].paths + parts[1].paths)


def test_rows_have_one_line_per_year_with_assumption_text():
    rows = project(market(), "CRYPTO", 1000).rows()
    assert [r["year"] for r in rows] == list(range(11))
    assert "PLACEHOLDER" in rows[0]["assumption"]


@pytest.mark.parametrize("bad", [
    dict(asset_type="STOCKS", amount=1),
    dict(asset_type="CD", amount=-1),
    dict(asset_type="CD", amount=1, expense_ratio=1.5),
    dict(asset_type="CD", amount=1, assumptions={"nonsense": 1}),
])
def test_invalid_inputs_are_rejected(bad):
    with pytest.raises(ValueError):
        project(market(), **bad)


def test_unknown_scenario_is_rejected():
    with pytest.raises(ValueError):
        build_market(NOISY, 5, scenario="moon")


def test_csv_loader_drops_partial_last_month_and_keeps_first_month(tmp_path):
    path = tmp_path / "sp.csv"
    path.write_text("﻿\"Date\",\"Price\"\n"
                    "\"03/10/2024\",\"1,210.00\"\n\"02/29/2024\",\"1,100.00\"\n"
                    "\"01/31/2024\",\"1,000.00\"\n\"01/02/2024\",\"990.00\"\n", encoding="utf-8")
    returns = load_sp500_monthly_log_returns(path)
    assert len(returns) == 2  # January and February; partial March dropped
    assert returns[0] == pytest.approx(np.log(1000 / 990))
    assert returns[1] == pytest.approx(np.log(1100 / 1000))


def test_real_sp500_file_loads_and_builds_a_market():
    returns = load_sp500_monthly_log_returns()
    assert len(returns) > 400 and np.isfinite(returns).all()
    assert isinstance(build_market(returns, 5, n_paths=100), Market)


# ----------------------------- several methods on one holding -----------------------------
from core.asset_projection import (  # noqa: E402
    STRESS_EPISODES, build_fixed_market, build_replay_market, build_stress_market, project_all_methods,
)

MONTHS = [f"{1999 + i // 12}-{i % 12 + 1:02d}" for i in range(144)]  # 1999-01 .. 2010-12
HIST = np.random.default_rng(3).normal(0.006, 0.04, 144)


def test_fixed_market_grows_by_the_scenario_rate_and_assets_follow_their_own_rate():
    m = build_fixed_market(HIST, 10, scenario="base")
    assert np.allclose(project(m, "EQUITY_ETF", 1000).paths[0, 10], 1000 * 1.055 ** 10)
    assert np.allclose(project(m, "BOND_FUND", 1000).paths[0, 10], 1000 * 1.035 ** 10)  # no noise


def test_replay_uses_every_start_month_in_order():
    m = build_replay_market(HIST, MONTHS, 5)
    assert m.n_paths == 144 - 60 + 1
    assert np.array_equal(m.equity_log[0], HIST[:60]) and np.array_equal(m.equity_log[-1], HIST[-60:])
    result = project(m, "EQUITY_ETF", 1000)
    assert np.allclose(result.paths[0, 5], 1000 * np.exp(HIST[:60].sum()))
    assert result.extreme("worst")[0] in MONTHS and "independent" in " ".join(result.notes)


def test_replay_needs_enough_history():
    with pytest.raises(ValueError, match="months of history"):
        build_replay_market(HIST, MONTHS, 20)


def test_stress_starts_with_the_real_crash_months_then_steady_growth():
    first, last = STRESS_EPISODES["gfc"]
    in_window = [i for i, m in enumerate(MONTHS) if first <= m <= last]
    m = build_stress_market(HIST, MONTHS, 5, "gfc", scenario="base")
    assert np.array_equal(m.equity_log[0, :len(in_window)], HIST[in_window])
    assert np.allclose(m.equity_log[0, len(in_window):], np.log1p(0.055) / 12)


def test_stress_hurts_correlated_assets_more_than_uncorrelated_ones():
    first, _ = STRESS_EPISODES["gfc"]
    log_r = HIST.copy()
    crash = [i for i, m in enumerate(MONTHS) if STRESS_EPISODES["gfc"][0] <= m <= STRESS_EPISODES["gfc"][1]]
    log_r[crash] = -0.08
    stress = build_stress_market(log_r, MONTHS, 5, "gfc")
    calm = build_fixed_market(log_r, 5)
    hit = lambda a: project(stress, a, 1000).paths[0, 3] / project(calm, a, 1000).paths[0, 3]
    assert hit("EQUITY_ETF") < hit("REAL_ESTATE") < hit("GOLD_COMMODITIES") <= 1.0 + 1e-9
    assert hit("FIXED_ANNUITY") == pytest.approx(1.0)  # contract rate does not care about the crash


def test_unknown_stress_episode_and_too_short_horizon_are_rejected():
    with pytest.raises(ValueError):
        build_stress_market(HIST, MONTHS, 5, "mars")
    with pytest.raises(ValueError, match="at least"):
        build_stress_market(HIST, MONTHS, 1, "dotcom")


def test_project_all_methods_returns_every_method_for_the_same_holding():
    out = project_all_methods("EQUITY_MUTUAL_FUND", 50_000, 5, log_returns=HIST, months=MONTHS, n_paths=200)
    expected = {f"{kind}_{sc}" for kind in ("fixed", "bootstrap") for sc in ("low", "base", "historical")}
    expected |= {"replay_history"} | {f"stress_{e}" for e in STRESS_EPISODES}
    assert set(out.results) | set(out.skipped) == expected
    assert all(r.amount == 50_000 for r in out.results.values())
    fixed = out.results["fixed_base"]
    assert fixed.nominal(10)[5] == fixed.nominal(90)[5]
    assert {row["method"] for row in out.rows()} == set(out.results)
    assert all(row["median_y5"] > 0 for row in out.table((5,)))


def test_project_all_methods_reports_methods_it_cannot_run():
    out = project_all_methods("CD", 1000, 20, log_returns=HIST, months=MONTHS, n_paths=50)
    assert "replay_history" in out.skipped and "months of history" in out.skipped["replay_history"]
    assert "fixed_base" in out.results


def test_every_asset_type_runs_under_every_method():
    for asset in ASSET_MODELS:
        out = project_all_methods(asset, 1000, 5, log_returns=HIST, months=MONTHS, n_paths=50)
        assert out.results and all(np.isfinite(r.paths).all() and (r.paths >= 0).all() for r in out.results.values())


def test_portfolio_works_on_a_replay_market():
    m = build_replay_market(HIST, MONTHS, 5)
    total, parts = project_portfolio(m, [{"asset_type": "EQUITY_ETF", "amount": 1000},
                                         {"asset_type": "REAL_ESTATE", "amount": 500}])
    assert np.allclose(total.paths, parts[0].paths + parts[1].paths)
