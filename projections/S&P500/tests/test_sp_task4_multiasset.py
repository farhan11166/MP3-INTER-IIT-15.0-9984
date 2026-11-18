"""Task 4: N assets, common sample, shared month index, per-asset targets, portfolio.
All market data here is SYNTHETIC (generated in sp_synthetic.py) except the regression test."""
import numpy as np
import pandas as pd
import pytest

from sp_synthetic import PROJ, ROOT, correlated_daily, with_dividends, write_csv

from sp_projection.cli import run  # noqa: E402
from sp_projection.config import load_config  # noqa: E402
from sp_projection.multiasset import (correlation_check, load_market, portfolio_paths,  # noqa: E402
                                      scenario_targets)
from sp_projection.simulation import mean_standard_error, simulate_assets  # noqa: E402

CORR = [[1.0, 0.6, -0.2], [0.6, 1.0, 0.1], [-0.2, 0.1, 1.0]]


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    d = tmp_path_factory.mktemp("synthetic_multi")
    px = correlated_daily("1998-01-02", "2024-08-14", [0.18, 0.25, 0.06], CORR, [0.07, 0.05, 0.03],
                          seed=21)
    a = write_csv(px[0], d / "SYNTHETIC_A_equity.csv")
    a_tr = write_csv(with_dividends(px[0], 0.015), d / "SYNTHETIC_A_equity_tr.csv")
    # asset B starts mid-month (15 Mar 2005) and uses different column names / date format
    b_px = px[1][px[1].index >= "2005-03-15"]
    b = write_csv(b_px, d / "SYNTHETIC_B_other.csv", date_col="day", price_col="close",
                  date_format="%Y-%m-%d", thousands=False)
    c = write_csv(px[2], d / "SYNTHETIC_C_bond.csv")
    assets = [
        {"key": "a", "name": "SYNTHETIC A", "csv": a, "tr_csv": a_tr, "dividend_source": "SYNTHETIC"},
        {"key": "b", "name": "SYNTHETIC B", "csv": b, "date_col": "day", "price_col": "close",
         "date_format": "%Y-%m-%d", "thousands": None},
        {"key": "c", "name": "SYNTHETIC C", "csv": c},
    ]
    return d, assets


def cfg_for(assets, tmp, **kw):
    cfg = load_config(calendar_backend="fallback", out_dir=str(tmp), n_paths=kw.pop("n_paths", 1001),
                      horizon_years=kw.pop("horizon_years", 10), **kw)
    defaults = {k: v for k, v in cfg["assets"][0].items() if k not in ("key", "name")}
    cfg["assets"] = [{**defaults, **a} for a in assets]
    cfg["scenarios"] = [
        {"key": "low", "label": "Low", "target": 0.035, "targets": {"b": 0.02, "c": 0.01}},
        {"key": "base", "label": "Base", "target": 0.055, "targets": {"b": 0.04, "c": 0.025}},
        {"key": "historical", "label": "Historical", "target": None},
    ]
    return cfg


def test_common_sample_is_truncated_by_shortest_history(synth):
    _, assets = synth
    cfg = cfg_for(assets, ".")
    m = load_market(cfg["assets"], "fallback")
    # B starts 15 Mar 2005 -> March 2005 is partial -> first common month is April 2005
    assert m.sample["common_start"] == pd.Timestamp("2005-04-30").date()
    assert m.sample["truncated_by"] == ["b"]
    assert m.sample["own_start"]["a"] == pd.Timestamp("1998-01-31").date()
    # 14 Aug 2024 is mid-month -> August dropped for everyone
    assert m.sample["common_end"] == pd.Timestamp("2024-07-31").date()
    assert list(m.price_lr.columns) == ["a", "b", "c"]
    assert m.price_lr.index.is_monotonic_increasing and np.isfinite(m.price_lr.values).all()
    assert m.has_div == {"a": True, "b": False, "c": False}
    assert (m.div_lr["b"] == 0).all() and (m.div_lr["a"] > 0).all()


def test_scenario_targets_explicit():
    keys = ["sp500", "bonds"]
    assert scenario_targets({"key": "h", "target": None}, keys) == [None, None]
    assert scenario_targets({"key": "x", "target": 0.05, "targets": {"bonds": 0.03}}, keys) == [0.05, 0.03]
    with pytest.raises(ValueError):
        scenario_targets({"key": "x", "target": 0.05}, keys)


def _joint(m, n=2001, steps=120, seed=4, targets=(0.05, 0.04, 0.02)):
    lr = m.price_lr.values
    return simulate_assets(lr, [100.0, 50.0, 20.0], list(targets), n, steps, 12,
                           np.random.default_rng(seed), mean_se=mean_standard_error(lr),
                           mean_corr=np.corrcoef(lr, rowvar=False), div_lr=m.div_lr.values)


def test_3d_output_and_per_asset_exact_median(synth):
    _, assets = synth
    m = load_market(cfg_for(assets, ".")["assets"], "fallback")
    res = _joint(m)
    assert res.price.shape == (2001, 121, 3) and res.total.shape == res.price.shape
    assert np.isfinite(res.price).all()
    assert (res.price[:, 0, :] == [100.0, 50.0, 20.0]).all()
    for j, (p0, g) in enumerate(zip([100.0, 50.0, 20.0], [0.05, 0.04, 0.02])):
        assert np.median(res.price[:, -1, j]) == pytest.approx(p0 * (1 + g) ** 10, rel=1e-12)
    # assets without dividends: total == price
    assert np.allclose(res.total[:, :, 1:], res.price[:, :, 1:])


def test_simulated_correlation_matches_history(synth):
    _, assets = synth
    m = load_market(cfg_for(assets, ".")["assets"], "fallback")
    res = _joint(m, n=3001)
    c = correlation_check(m.price_lr, res.price)
    assert len(c) == 3
    assert (c.difference.abs() < 0.05).all(), c
    # and history itself is close to the SYNTHETIC design (monthly ~ daily correlation)
    design = {("a", "b"): 0.6, ("a", "c"): -0.2, ("b", "c"): 0.1}
    for r in c.itertuples():
        assert r.historical_corr == pytest.approx(design[(r.asset_1, r.asset_2)], abs=0.15)


def test_portfolio_arithmetic():
    lv = np.array([[[1.0, 1.0], [2.0, 1.0], [2.0, 2.0]]])  # one path, 2 steps, 2 assets
    w = [0.5, 0.5]
    # monthly: 1 -> 1*(0.5*2+0.5*1)=1.5 -> rebalanced 1.5*(0.5*1+0.5*2)=2.25
    assert np.allclose(portfolio_paths(lv, w, 1), [[1.0, 1.5, 2.25]])
    # buy and hold: 0.5*level_a + 0.5*level_b
    assert np.allclose(portfolio_paths(lv, w, 0), [[1.0, 1.5, 2.0]])
    # 100% in one asset == that asset, whatever the rebalancing
    for every in (0, 1, 12):
        assert np.allclose(portfolio_paths(lv, [1.0, 0.0], every, 7.0), 7.0 * lv[:, :, 0])
    with pytest.raises(ValueError):
        portfolio_paths(lv, [0.7, 0.7], 1)


def test_end_to_end_multi_asset(synth, tmp_path):
    _, assets = synth
    cfg = cfg_for(assets, tmp_path)
    cfg["portfolio"] = {"weights": {"a": 0.6, "b": 0.1, "c": 0.3}, "rebalance": "annual",
                        "start_value": 100.0}
    r = run(cfg, make_plots=False, calibrate=False, verbose=False)
    for f in ["sample_info.csv", "correlation_check.csv", "portfolio_percentiles.csv",
              "portfolio_future_values.csv", "a_future_prices.csv", "a_future_totalreturn.csv",
              "b_future_prices.csv", "c_future_prices.csv", "projection_percentiles.csv"]:
        assert (tmp_path / f).exists(), f
    assert not (tmp_path / "b_future_totalreturn.csv").exists()
    tab = r["table"]
    assert set(tab.asset) == {"a", "b", "c"}
    q = tab[[f"level_p{p}" for p in (5, 25, 50, 75, 95)]].values
    assert (np.diff(q, axis=1) >= 0).all()
    pt = r["portfolio"]["table"]
    assert (pt.portfolio_weights == "a 60%, b 10%, c 30%").all()
    assert (pt.asset_return_basis == "a:total, b:price, c:price").all()
    assert (r["portfolio"]["sims"]["base"][:, 0] == 100.0).all()
    sample = pd.read_csv(tmp_path / "sample_info.csv")
    assert (sample.common_start == "2005-04-30").all()


def test_single_asset_regression_against_baseline(tmp_path):
    """The real S&P run through the generalised code reproduces the pre-change baseline values."""
    base = PROJ / "baseline" / "projection_percentiles.csv"
    if not base.exists():
        pytest.skip("baseline outputs not present")
    cfg = load_config(out_dir=str(tmp_path))
    cfg["assets"][0]["csv"] = str(ROOT / "data" / "S&P_500_Historical_Data.csv")
    cfg["mean_block"] = 12
    cfg["scenarios"] = [  # the original illustrative values, pinned for this regression test
        {"key": "low", "label": "Low drift", "target": 0.035},
        {"key": "base", "label": "Base drift", "target": 0.055},
        {"key": "historical", "label": "Historical drift", "target": None}]
    r = run(cfg, make_plots=False, calibrate=False, verbose=False)
    old = pd.read_csv(base)
    new = pd.read_csv(tmp_path / "projection_percentiles.csv")
    new = new[new.horizon_years.isin(old.horizon_years)].reset_index(drop=True)
    pd.testing.assert_frame_equal(old, new[old.columns])
    assert r["meta"]["target_basis"] == "price"
