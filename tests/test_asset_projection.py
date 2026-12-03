from datetime import date
from pathlib import Path

import numpy as np
import pytest

from core.asset_projection import (
    ASSET_MODELS, Market, ProjectionResult, build_market, build_replay_market, load_sp500_monthly, project, project_portfolio,
)
from core.inflation import load_monthly_cpi
from core import asset_projection as core

NOISY = np.random.default_rng(1).normal(0.007, 0.04, 400)


def market(scenario="base", years=10, log_r=NOISY, **kw):
    return build_market(log_r, years, scenario=scenario, n_paths=500, **kw)


def test_retirement_funding_counts_shortfalls_and_excludes_survivors_from_average_age():
    # ages 88 and 89 are the two withdrawals that must be paid for the money to last to 90 (core/retirement_rule.py)
    paths = np.array([[100, 80, 80, 80], [100, 100, 80, 80], [100, 200, 400, 800]])
    projection = ProjectionResult("Test portfolio", 100, paths, inflation=0)
    assert projection.retirement_funding(88, 88, 90) == {
        "probability_through_age_90": pytest.approx(1 / 3),   # path 0 is short at 88, path 1 at 89, path 2 pays both
        "average_shortfall_age": 88.5,                        # the survivor is left out of the average
    }
    late = projection.retirement_funding(88, 89, 90)   # retiring at 89: only the withdrawal at 89 is tested, not 90
    assert late == {"probability_through_age_90": pytest.approx(1 / 3), "average_shortfall_age": 89.0}


def test_retirement_funding_models_inflation_through_the_age_90_withdrawal():
    paths = np.array([[100, 100], [100, 100]])
    projection = ProjectionResult("Test portfolio", 100, paths, inflation=0.10)
    assert projection.retirement_funding(90, 90, 95) == {
        "probability_through_age_90": 0, "average_shortfall_age": 90,
    }
    assert projection.retirement_funding(90, 90, 0) == {
        "probability_through_age_90": 1, "average_shortfall_age": None,
    }


def test_sp500_has_its_own_projection_model():
    assert ASSET_MODELS["SP500_INDEX"].kind == "equity"


def test_real_1970s_replay_uses_observed_cpi_before_percentiles():
    months = [f"1974-{month:02d}" for month in range(1, 13)] + ["1975-01"]
    returns = np.log1p(np.linspace(-0.02, 0.03, len(months)))
    result = project(build_replay_market(returns, months, 1), "SP500_INDEX", 1000, inflation=0.025)
    cpi = load_monthly_cpi(Path(__file__).resolve().parents[1] / "data" / "shiller-monthly.csv")
    deflators = [cpi[date(1974, 12, 31)] / cpi[date(1973, 12, 31)],
                 cpi[date(1975, 1, 31)] / cpi[date(1974, 1, 31)]]
    assert result.real(50)[1] == pytest.approx(np.median(result.paths[:, 1] / deflators))
    assert result.real(50)[1] < result.nominal(50)[1] / 1.025
    partial_cpi = {day: value for day, value in cpi.items() if day >= date(1974, 1, 31)}
    partial = project(build_replay_market(returns, months, 1, cpi=partial_cpi), "SP500_INDEX", 1000)
    assert partial.real(50)[1] == pytest.approx(result.paths[1, 1] / deflators[1])
    assert "1974-02-28 to 1975-01-31" in partial.real_note
    missing = project(build_replay_market(returns, months, 1, cpi={}), "SP500_INDEX", 1000)
    np.testing.assert_array_equal(missing.paths, result.paths)
    assert np.isnan(missing.real(50)[1])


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
    assert np.allclose(result.paths[:, 10], 5000 * (1 + core.SCENARIOS['base']) ** 10)


def test_equity_median_hits_scenario_target():
    result = project(market(years=10), "EQUITY_MUTUAL_FUND", 1000)
    assert result.nominal(50)[10] == pytest.approx(1000 * (1 + core.SCENARIOS['base']) ** 10, rel=0.01)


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
    returns = load_sp500_monthly(path)[1]
    assert len(returns) == 2  # January and February; partial March dropped
    assert returns[0] == pytest.approx(np.log(1000 / 990))
    assert returns[1] == pytest.approx(np.log(1100 / 1000))


def test_real_sp500_file_loads_and_builds_a_market():
    returns = load_sp500_monthly()[1]
    assert len(returns) > 400 and np.isfinite(returns).all()
    assert isinstance(build_market(returns, 5, n_paths=100), Market)


# ----------------------------- several methods on one holding -----------------------------
from core.asset_projection import (  # noqa: E402
    STRESS_EPISODES, build_fixed_market, build_stress_market, project_all_methods,
)

MONTHS = [f"{1999 + i // 12}-{i % 12 + 1:02d}" for i in range(144)]  # 1999-01 .. 2010-12
HIST = np.random.default_rng(3).normal(0.006, 0.04, 144)


def test_fixed_market_grows_by_the_scenario_rate_and_assets_follow_their_own_rate():
    m = build_fixed_market(HIST, 10, scenario="base")
    assert np.allclose(project(m, "EQUITY_ETF", 1000).paths[0, 10], 1000 * (1 + core.SCENARIOS['base']) ** 10)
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
    assert np.allclose(m.equity_log[0, len(in_window):], np.log1p(core.SCENARIOS['base']) / 12)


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
    expected = {f"{kind}_{sc}" for kind in ("fixed", "bootstrap", "bad_years", "early_bad_years") for sc in ("low", "base", "historical")}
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


# ----------------------------- calendar-month steps: a partial first step ---------------------
from core.asset_projection import stub_fraction  # noqa: E402


@pytest.mark.parametrize("last,expected", [
    (date(2026, 11, 11), 13 / 21),  # Wed 11 Nov: 13 of November's 21 weekdays are still to come
    (date(2027, 3, 29), 2 / 23),    # Mon 29 Mar: Tue 30 and Wed 31 remain
    (date(2026, 10, 30), 0.0),      # Fri; 31 Oct is a Saturday
    (date(2026, 12, 31), 0.0),      # calendar month-end
])
def test_stub_fraction(last, expected):
    assert stub_fraction(last) == pytest.approx(expected)


def test_without_a_stub_nothing_changes():
    m = build_market(NOISY, 5, n_paths=50)
    assert m.stub == 0 and m.stub_steps == 0 and m.equity_log.shape == (50, 60)
    assert np.array_equal(m.weights, np.ones(60)) and m.years == 5


def test_stub_adds_one_short_first_step_and_still_pins_the_median_to_the_target():
    m = build_market(NOISY, 10, n_paths=500, stub=0.6)
    assert m.equity_log.shape == (500, 121) and m.stub_steps == 1 and m.years == 10
    assert m.weights[0] == 0.6 and m.weights[1:].sum() == 120
    # total time is 120.6 months, so the horizon median equals the target compounded for 10.05 years
    assert np.median(m.equity_log.sum(axis=1)) == pytest.approx(np.log1p(core.SCENARIOS['base']) / 12 * 120.6)


def test_first_step_is_shorter_in_drift_and_in_volatility():
    m = build_market(NOISY, 10, n_paths=6000, stub=0.5, mean_uncertainty=False)
    first, second = m.equity_log[:, 0], m.equity_log[:, 1]
    assert first.std() / second.std() == pytest.approx(np.sqrt(0.5), rel=0.08)
    assert first.mean() == pytest.approx(0.5 * second.mean(), abs=0.002)


def test_fixed_growth_reads_each_year_after_the_stub_plus_whole_months():
    m = build_fixed_market(NOISY, 10, stub=0.5)
    result = project(m, "EQUITY_ETF", 1000)
    assert result.paths.shape == (1, 11)
    for year in (1, 5, 10):
        assert result.paths[0, year] == pytest.approx(1000 * (1 + core.SCENARIOS['base']) ** (year + 0.5 / 12))


def test_replay_and_stress_get_a_scaled_first_step():
    stub, normal = 0.4, float(HIST.mean())
    replay = build_replay_market(HIST, MONTHS, 5, stub=stub)
    assert replay.equity_log.shape[1] == 61 and replay.n_paths == 144 - 61 + 1
    assert replay.equity_log[0, 0] == pytest.approx(stub * normal + np.sqrt(stub) * (HIST[0] - normal))
    assert np.array_equal(replay.equity_log[0, 1:], HIST[1:61])
    first, last = STRESS_EPISODES["gfc"]
    crash = [i for i, mo in enumerate(MONTHS) if first <= mo <= last]
    stress = build_stress_market(HIST, MONTHS, 5, "gfc", stub=stub)
    base = np.log1p(core.SCENARIOS['base']) / 12
    assert stress.equity_log[0, 0] == pytest.approx(stub * base + np.sqrt(stub) * (HIST[crash[0]] - base))
    assert np.array_equal(stress.equity_log[0, 1:len(crash)], HIST[crash[1:]])


def test_invalid_stub_is_rejected():
    for bad in (-0.1, 1.0, 1.5):
        with pytest.raises(ValueError):
            build_market(NOISY, 5, n_paths=10, stub=bad)


def test_other_assets_follow_their_own_median_growth_over_the_stub_horizon():
    m = build_market(NOISY, 20, n_paths=2000, stub=0.6)
    bond = project(m, "BOND_FUND", 1000)
    assert bond.nominal(50)[20] == pytest.approx(1000 * 1.035 ** (20 + 0.6 / 12), rel=0.05)
    for market in (build_fixed_market(NOISY, 20, stub=0.6), build_replay_market(HIST, MONTHS, 5, stub=0.6)):
        for asset in ASSET_MODELS:
            assert np.isfinite(project(market, asset, 1000).paths).all()
    fixed_bond = project(build_fixed_market(NOISY, 20, stub=0.6), "BOND_FUND", 1000)
    assert fixed_bond.paths[0, 20] == pytest.approx(1000 * 1.035 ** (20 + 0.6 / 12))  # no shock: exact rate


def test_project_all_methods_uses_the_stub_when_the_data_ends_mid_month():
    out = project_all_methods("EQUITY_ETF", 1000, 5, log_returns=HIST, months=MONTHS, n_paths=100,
                              last_date=date(2010, 12, 14))
    assert out.results and all(r.years == 5 for r in out.results.values())
    assert all(any("first step covers the rest" in n for n in r.notes) for r in out.results.values())
    assert all(any("2010-12-14" in n for n in r.notes) for r in out.results.values())
    aligned = project_all_methods("EQUITY_ETF", 1000, 5, log_returns=HIST, months=MONTHS, n_paths=100,
                                  last_date=date(2010, 12, 31))
    assert not any("first step" in n for r in aligned.results.values() for n in r.notes)


def test_server_projection_reports_where_it_starts():
    from server import service
    out = service.project({"asset_type": "EQUITY_ETF", "amount": 1000, "years": 5})
    ends_mid_month = stub_fraction(date.fromisoformat(out["start_date"])) > 0  # depends on the data file
    assert any("first step covers the rest" in n for n in out["notes"]) == ends_mid_month


def test_every_asset_kind_and_fee_and_inflation_use_the_same_elapsed_time():
    stub = 0.6
    m = build_fixed_market(NOISY, 10, stub=stub)
    elapsed = lambda k: k + stub / 12
    annuity = project(m, "FIXED_ANNUITY", 1000, expense_ratio=0.01, inflation=0.03, assumptions={"median_cagr": 0.04})
    for k in (1, 5, 10):
        assert annuity.paths[0, k] == pytest.approx(1000 * 1.04 ** elapsed(k) * 0.99 ** elapsed(k))
        assert annuity.real(50)[k] == pytest.approx(annuity.paths[0, k] / 1.03 ** elapsed(k))
    assert annuity.paths[0, 0] == 1000 and annuity.real(50)[0] == 1000
    # the S&P path reaches the same date, so a 0% fee ETF and a 4% fixed rate are on one time axis
    etf = project(m, "EQUITY_ETF", 1000)
    assert etf.paths[0, 5] == pytest.approx(1000 * (1 + core.SCENARIOS['base']) ** elapsed(5))
    total, parts = project_portfolio(m, [{"asset_type": "EQUITY_ETF", "amount": 1000}])
    assert total.offset == pytest.approx(stub / 12) and total.real(50)[5] == pytest.approx(parts[0].real(50)[5])


def test_mean_block_can_be_a_number_or_arch_and_rejects_bad_values():
    from core.asset_projection import MEAN_BLOCK, load_sp500_monthly
    returns = load_sp500_monthly()[1]
    default = build_market(returns, 5, n_paths=300, seed=3)
    assert np.array_equal(default.equity_log, build_market(returns, 5, n_paths=300, seed=3, mean_block=MEAN_BLOCK).equity_log)
    # shorter blocks make a different (more jumbled) set of paths from the same seed
    assert not np.array_equal(default.equity_log, build_market(returns, 5, n_paths=300, seed=3, mean_block=3).equity_log)
    for bad in (0, 0.5, -3, "weekly", True):
        with pytest.raises(ValueError, match="mean_block"):
            build_market(returns, 5, n_paths=50, mean_block=bad)


def test_arch_block_length_for_the_sp500_is_about_twelve_months():
    pytest.importorskip("arch")
    from core.asset_projection import load_sp500_monthly, optimal_mean_block
    returns = load_sp500_monthly()[1]
    block = optimal_mean_block(returns)
    assert 8 < block < 18  # the data's own optimum is near the fixed default of 12
    assert isinstance(build_market(returns, 5, n_paths=200, mean_block="auto"), Market)
    assert optimal_mean_block(returns, "returns") >= 1.0


def test_auto_without_arch_explains_how_to_get_it(monkeypatch):
    import builtins
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda name, *a, **k: (_ for _ in ()).throw(ImportError("no arch"))
                        if name.startswith("arch") else real(name, *a, **k))
    with pytest.raises(ValueError, match="pip install arch"):
        build_market(NOISY, 5, n_paths=50, mean_block="auto")


def test_bad_years_market_keeps_the_average_and_varies_by_path():
    from core.asset_projection import build_bad_years_market
    market = build_bad_years_market(HIST, 20, scenario="base", n_paths=4000, seed=3)
    growth = market.equity_log.sum(axis=1)
    assert abs(growth.mean() - 20 * np.log1p(core.SCENARIOS['base'])) < 0.1  # the average path grows at the scenario rate
    assert growth.std() > 0.3  # but single paths differ: some have no bad year, some several
    assert not market.deterministic and market.equity_log.shape == (4000, 240)
    same = build_bad_years_market(HIST, 20, n_paths=50, seed=3).equity_log
    assert np.array_equal(same, build_bad_years_market(HIST, 20, n_paths=50, seed=3).equity_log)
    zero = build_bad_years_market(HIST, 5, n_paths=10, bad_prob=0.0)  # no bad years at all
    assert np.isfinite(zero.equity_log).all()


def test_early_bad_years_ends_where_the_plain_formula_ends_but_dips_first():
    from core.asset_projection import build_early_bad_years_market, build_fixed_market
    early = build_early_bad_years_market(HIST, 20, n_bad=2, bad_size=-0.21)
    plain = build_fixed_market(HIST, 20)
    assert abs(early.equity_log.sum() - plain.equity_log.sum()) < 1e-9
    assert early.equity_log[0, :24].sum() < 0 < plain.equity_log[0, :24].sum()
    assert early.deterministic


def test_bad_year_size_can_be_anything_between_one_percent_and_total_loss():
    from core.asset_projection import build_bad_years_market
    for rng_ in ((-0.01, -0.01), (-0.6, -0.01), (-0.95, -0.5)):
        assert np.isfinite(build_bad_years_market(HIST, 10, n_paths=20, bad_range=rng_).equity_log).all()
    for bad in ((-1.0, -0.1), (0.0, -0.1), (-0.3, 0.1)):
        with pytest.raises(ValueError):
            build_bad_years_market(HIST, 10, n_paths=20, bad_range=bad)


def test_exit_charge_is_a_one_time_deduction_and_expense_ratio_is_yearly():
    m = build_fixed_market(NOISY, 10)
    plain = project(m, "EQUITY_MUTUAL_FUND", 1000)
    cdsc = project(m, "EQUITY_MUTUAL_FUND", 1000, exit_charge=0.05)
    assert cdsc.paths[0, 0] == 1000                                          # nothing is deducted at the start
    for year in (1, 5, 10):
        assert cdsc.paths[0, year] == pytest.approx(plain.paths[0, year] * 0.95)  # the same 5%, taken once
    assert any("one-time exit charge (CDSC) of 5.00%" in note for note in cdsc.notes)
    er = project(m, "EQUITY_MUTUAL_FUND", 1000, expense_ratio=0.01)
    assert er.paths[0, 10] == pytest.approx(plain.paths[0, 10] * 0.99 ** 10)  # the expense ratio compounds yearly
    with pytest.raises(ValueError, match="exit_charge"):
        project(m, "EQUITY_MUTUAL_FUND", 1000, exit_charge=1.0)
    total, parts = project_portfolio(m, [{"asset_type": "EQUITY_ETF", "amount": 1000, "exit_charge": 0.02}])
    assert parts[0].paths[0, 3] == pytest.approx(project(m, "EQUITY_ETF", 1000).paths[0, 3] * 0.98)
    from server import service
    base = {"asset_type": "EQUITY_ETF", "amount": 1000, "years": 5, "n_paths": 100}
    median = lambda out: next(r for r in out["table"] if r["method"] == "fixed_base")["median_y5"]  # noqa: E731
    assert median(service.project({**base, "exit_charge": 0.03})) == pytest.approx(median(service.project(base)) * 0.97)


# --- edge cases found in the December 2026 review (engine) ---
def _client(**kw):
    return {"current_age": 74, "retirement_age": 65, "annual_income_need": 10000, "filing_status": "SINGLE", "state": "",
            "eval_ages": [74, 80, 90], **kw}


def test_rmd_is_not_taken_from_an_annuitised_ira_contract():
    import recommend  # noqa: F401
    from projection import run
    current = [{"id": "ann", "asset_type": "INCOME_ANNUITY", "account": "TRAD_IRA", "value": 500000, "payout_rate": 0.06},
               {"id": "cash", "asset_type": "MONEY_MARKET", "value": 100000, "income_yield": 0.04}]
    out = run(_client(), current, None, [{"name": "Base", "rates": {"CASH": 0.04}}])
    ci = out["scenarios"][0]["strategies"]["CI"]
    rows = ci["yearly"]
    assert all(abs(r["guaranteed_income"] - 30000) < 1 for r in rows[:5])   # the payment never shrinks
    assert ci["ages"][74]["traditional_balance"] == 0.0                        # the premium is not a balance
    assert ci["ages"][74]["guaranteed_income_this_year"] == pytest.approx(30000, abs=1)   # this year's, not last year's


def test_a_kept_term_policy_keeps_its_death_benefit_and_a_kept_fee_can_be_zero():
    import recommend  # noqa: F401
    from projection import build_portfolio
    current = [{"id": "t", "asset_type": "TERM_LIFE", "value": 0, "death_benefit": 500000, "term_years": 10, "annual_premium": 1000},
               {"id": "f", "asset_type": "ETF", "value": 100000, "advisory_fee": 0.01}]
    positions, _ = build_portfolio(current, [{"id": "t2", "keep": "t"}, {"id": "f2", "keep": "f", "advisory_fee": 0.0}], 60, gross=False)
    by = {p.spec["id"]: p for p in positions}
    assert by["t2"].death_benefit == 500000
    assert by["f2"].spec["advisory_fee"] == 0.0


def test_bracket_fill_uses_the_unused_deduction_and_the_payout_cola_applies():
    import recommend  # noqa: F401
    from projection import run
    from taxes import bracket_top
    client = {"current_age": 62, "retirement_age": 62, "annual_income_need": 0, "filing_status": "SINGLE", "state": "", "eval_ages": [62, 90]}
    current = [{"id": "ira", "asset_type": "ETF", "account": "TRAD_IRA", "value": 400000},
               {"id": "cash", "asset_type": "MONEY_MARKET", "value": 300000, "income_yield": 0.03}]
    pi = [{"id": "ira", "keep": "ira", "roth_conversion": {"years": 3, "bracket": 0.12}}, {"id": "cash", "keep": "cash"}]
    out = run(client, current, pi, [{"name": "Base", "rates": {"EQUITY": 0.07, "CASH": 0.03}}])
    first = out["scenarios"][0]["strategies"]["PI"]["yearly"][0]
    top = bracket_top("SINGLE", 0.12, 1.0)
    assert first["roth_converted"] > top - 9000   # more than the bracket top less the interest: the deduction is used
    paying = [{"id": "a", "asset_type": "INCOME_ANNUITY", "value": 100000, "payout_rate": 0.06, "cola": 0.03}]
    rows = run(_client(current_age=70, eval_ages=[70, 80]), paying, None, [{"name": "Base", "rates": {}}])["scenarios"][0]["strategies"]["CI"]["yearly"]
    assert rows[1]["guaranteed_income"] > rows[0]["guaranteed_income"] * 1.02


def test_after_withdrawals_grows_each_path_then_takes_the_withdrawal_out():
    paths = np.array([[100.0, 110.0, 121.0, 133.1], [100.0, 90.0, 81.0, 72.9]])
    result = core.ProjectionResult("X", 100.0, paths, 0.02)
    assert np.allclose(result.after_withdrawals(np.zeros(4)), paths)           # nothing taken: the plain paths
    out = result.after_withdrawals(np.array([0.0, 0.0, 50.0, 50.0]))
    assert np.allclose(out[0], [100.0, 110.0, 71.0, 28.1])                       # 110 x 1.1 - 50, then 71 x 1.1 - 50
    assert np.allclose(out[1], [100.0, 90.0, 31.0, 0.0])                         # runs out and stays at zero
    with pytest.raises(ValueError):
        result.after_withdrawals(np.zeros(3))

