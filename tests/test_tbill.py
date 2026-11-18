import csv
import json
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from backtest.contracts import AssetRequest, HistoryUnavailable
from backtest.registry import Registry
from backtest.sources.french import shift_month_end
from core import tbill
from core.asset_projection import build_fixed_market, build_market, project
from server import service

LOG = np.random.default_rng(1).normal(0.007, 0.04, 400)
ROOT = Path(__file__).resolve().parent.parent


def test_deterministic_path_matches_the_standalone_projection_script():
    ref = ROOT / "projections" / "TBill" / "tbill_projection.csv"
    if not ref.exists():
        pytest.skip("projections/TBill output not present")
    expected = [float(r["nominal_rate_%"]) for r in csv.DictReader(open(ref))]
    assert np.allclose(tbill.rate_paths(len(expected))[0] * 100, expected, atol=1e-9)


def test_rate_paths_start_at_the_latest_yield_stay_nonnegative_and_repeat_with_a_seed():
    years, rates, mu, phi, sigma = tbill.model()
    assert years[-1] >= 2026 and 0 < phi < 1 and sigma > 0
    flat = tbill.rate_paths(30)
    assert flat[0, 0] == rates[-1] and np.all(np.diff(np.abs(flat[0] - mu)) <= 1e-12)  # drifts toward mu, no shocks
    a = tbill.rate_paths(30, 500, np.random.default_rng(3))
    b = tbill.rate_paths(30, 500, np.random.default_rng(3))
    assert np.array_equal(a, b) and (a >= 0).all() and np.allclose(a[:, 0], rates[-1])
    assert a[:, -1].std() > 0.005


def test_treasury_and_money_market_projections_use_the_model_with_one_shared_rate_path():
    m = build_market(LOG, 15, n_paths=800)
    t, c = project(m, "TREASURY", 1000), project(m, "MONEY_MARKET", 1000)
    assert t.basis == tbill.BASIS and np.allclose(t.paths, c.paths)
    assert t.paths[:, -1].std() > 0  # rate shocks give a range, unlike a fixed rate
    assert any("AR(1)" in n for n in t.notes)
    fixed = project(build_fixed_market(LOG, 15), "TREASURY", 1000)  # no shocks: a single smooth path
    assert fixed.paths.shape[0] == 1 and np.median(t.paths[:, -1]) == pytest.approx(fixed.paths[0, -1], rel=0.1)
    expected = 1000 * np.exp(np.log1p(tbill.rate_paths(15)[0]).sum())
    assert fixed.paths[0, -1] == pytest.approx(expected, rel=1e-9)


def test_an_explicit_rate_or_a_missing_data_file_gives_a_plain_fixed_rate(monkeypatch):
    m = build_market(LOG, 10, n_paths=200)
    explicit = project(m, "TREASURY", 1000, assumptions={"median_cagr": 0.04})
    assert explicit.basis == "assumed rate" and np.allclose(explicit.paths[:, 10], 1000 * 1.04 ** 10)
    monkeypatch.setattr(tbill, "model", lambda *a: (_ for _ in ()).throw(ValueError("missing")))
    missing = project(m, "MONEY_MARKET", 1000)
    assert missing.basis == "assumed rate" and np.allclose(missing.paths[:, 10], 1000 * 1.04 ** 10)


def test_provider_history_is_the_compounded_yearly_yield_by_month():
    years, rates, *_ = tbill.model()
    series = Registry().history(AssetRequest("TREASURY", ""), date(2018, 12, 31), date(2021, 12, 31))
    assert series.frequency == "monthly" and series.return_basis == "total_return" and len(series.points) == 37
    days, levels = zip(*series.points)
    assert days[0] == date(2018, 12, 31) and days[-1] == date(2021, 12, 31)
    year_index = years.index(2019)
    assert levels[-1] / levels[0] == pytest.approx(np.prod(1 + rates[year_index:year_index + 3]), rel=1e-12)
    assert levels[12] / levels[0] == pytest.approx(1 + rates[year_index], rel=1e-12)  # a full year at that year's yield
    assert levels[1] / levels[0] == pytest.approx((1 + rates[year_index]) ** (1 / 12), rel=1e-12)  # and smoothly in between
    money = Registry().history(AssetRequest("MONEY_MARKET", "tbill"), date(2018, 12, 31), date(2021, 12, 31))
    assert money.points == series.points


def test_provider_refuses_what_it_cannot_serve():
    registry = Registry()
    with pytest.raises(HistoryUnavailable) as named_fund:
        registry.history(AssetRequest("TREASURY", "SHY"), date(2018, 12, 31), date(2021, 12, 31))
    assert named_fund.value.code == "unknown_identifier" and "ETF" in str(named_fund.value)
    with pytest.raises(HistoryUnavailable) as daily:
        registry.history(AssetRequest("TREASURY", ""), date(2018, 12, 31), date(2021, 12, 31), "daily")
    assert daily.value.code == "unsupported_frequency"
    with pytest.raises(HistoryUnavailable) as early:
        registry.history(AssetRequest("TREASURY", ""), date(1950, 12, 31), date(1955, 12, 31), "monthly")
    assert early.value.code == "partial_coverage"
    with pytest.raises(HistoryUnavailable) as late:
        registry.history(AssetRequest("TREASURY", ""), date(2025, 12, 31), date(2028, 12, 31), "monthly")
    assert late.value.code == "partial_coverage"
    last_complete = shift_month_end(date.today().replace(day=1), -1)
    assert registry.provider("TREASURY").history_end() == min(date(2026, 12, 31), last_complete)  # no invented months
    assert {c["kind"]: c["available"] for c in registry.capabilities()}["TREASURY"]


def _intake(current, proposed):
    data = json.load(open(ROOT / "data" / "sample_inputs" / "p102_mid_career.json"))
    data["current_holdings"] = [dict(holding_id=f"h{i + 1}", **h) for i, h in enumerate(current)]
    data["proposed_options"] = [{"option_id": "pi1", "option_name": "Proposal", "holdings": [
        dict(replaces=f"h{i + 1}", **h) for i, h in enumerate(proposed)]}]
    return data


def test_analyze_runs_t_bill_holdings_and_reports_the_source():
    out = service.analyze(_intake(
        [{"asset_class": "TREASURY", "current_market_value": 60000}, {"asset_class": "MONEY_MARKET", "current_market_value": 40000}],
        [{"asset_class": "MONEY_MARKET", "proposed_value": 60000}, {"asset_class": "MONEY_MARKET", "proposed_value": 40000}]))
    assert out["status"] == "ok" and [r["strategy_type"] for r in out["results"]] == ["CI", "PI", "RI"]
    assert out["results"][0]["backtest_10yr_net_cagr"] == pytest.approx(0.023, abs=0.004)  # the 2016-2025 yields
    assert all("DGS1" in row["current_price_source"] for row in out["decisions"])


def test_t_bills_replay_beside_an_industry_and_beside_the_s_and_p_total_return_proxy():
    industry = {"asset_class": "FF49_INDUSTRY", "ticker": "Softw", "current_market_value": 40000}
    ok = service.analyze(_intake([{"asset_class": "TREASURY", "current_market_value": 60000}, industry],
                                 [{"asset_class": "MONEY_MARKET", "proposed_value": 60000},
                                  {**industry, "proposed_value": 40000}]))
    assert ok["status"] == "ok"  # both are total-return series
    index = {"asset_class": "SP500_INDEX", "ticker": "SP500", "current_market_value": 40000}
    mixed = service.analyze(_intake([{"asset_class": "TREASURY", "current_market_value": 60000}, index],
                                    [{"asset_class": "MONEY_MARKET", "proposed_value": 60000},
                                     {**index, "proposed_value": 40000}]))
    assert mixed["status"] == "ok"  # the price index switches to its total-return proxy
    assert any(r["current_price_source"].startswith("S&P 500 total return") for r in mixed["decisions"])


def test_setting_the_long_run_mean_at_run_time_takes_effect(monkeypatch):
    fitted = tbill.model()[2]
    monkeypatch.setattr(tbill, "LONG_RUN_MEAN", 0.02)
    assert tbill.model()[2] == 0.02 != fitted
    monkeypatch.setattr(tbill, "LONG_RUN_MEAN", None)
    assert tbill.model()[2] == fitted  # and back again: the cache is keyed on the value


def test_the_t_bill_history_stops_at_the_last_completed_month():
    series = Registry().history(AssetRequest("TREASURY", ""), date(2025, 12, 31), date(2025, 12, 31) + (date.today() - date(2025, 12, 31)), "monthly")
    assert series.points[-1][0] == shift_month_end(date.today().replace(day=1), -1)
