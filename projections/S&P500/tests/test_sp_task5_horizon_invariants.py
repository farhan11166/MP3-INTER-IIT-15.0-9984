"""Task 5 (horizon as a variable) and the general invariants, on the real S&P 500 CSV."""
import re

import numpy as np
import pandas as pd
import pytest

from sp_synthetic import PROJ, ROOT

from sp_projection.cli import main, run  # noqa: E402
from sp_projection.config import load_config  # noqa: E402
from sp_projection.reporting import reporting_horizons  # noqa: E402

SP_CSV = str(ROOT / "data" / "S&P_500_Historical_Data.csv")
N = 2001  # odd -> the median is a single path, so the exact-median check is exact
MEDIAN_CAGR_TOL = 1e-9  # stated tolerance for |median CAGR - target| at the final horizon (odd N)


@pytest.mark.parametrize("h,expected", [(3, [3]), (5, [5]), (7, [5, 7]), (10, [5, 10]),
                                        (20, [5, 10, 15, 20]), (30, [5, 10, 15, 20, 25, 30])])
def test_reporting_horizons(h, expected):
    assert reporting_horizons(h, 5) == expected


def _run(tmp_path, horizon, seed=7, plots=False):
    cfg = load_config(out_dir=str(tmp_path), n_paths=N, horizon_years=horizon, seed=seed)
    cfg["assets"][0]["csv"] = SP_CSV
    return run(cfg, make_plots=plots, calibrate=False, verbose=False)


@pytest.mark.parametrize("horizon", [5, 10, 20, 30])
def test_horizon_invariants(tmp_path, horizon):
    r = _run(tmp_path, horizon, plots=(horizon == 30))
    n_rows = horizon * 12 + 1
    start, dates = r["start"], r["dates"]
    last = r["px"].index[-1]
    # dates: strictly increasing, start at the last data date, end = last date + horizon
    assert len(dates) == n_rows and dates.is_monotonic_increasing and dates.is_unique
    assert dates[0] == last and dates[-1] == last + pd.DateOffset(years=horizon)
    for key, P in r["sims"].items():
        assert P.shape == (N, n_rows)
        assert np.isfinite(P).all() and (P > 0).all()
        assert (P[:, 0] == start).all()
    # reporting horizons chosen automatically and in every table
    tab = r["table"]
    assert sorted(tab.horizon_years.unique()) == reporting_horizons(horizon, 5)
    q = tab[[f"level_p{p}" for p in (5, 25, 50, 75, 95)]].values
    assert np.isfinite(tab.select_dtypes("number").values).all()
    assert (np.diff(q, axis=1) >= 0).all()
    # median at the final horizon == P0 * (1+g)^years (hand calculation)
    for s in r["scenarios"]:
        if s.target is None:
            continue
        hand = start * (1 + s.target) ** horizon
        assert np.median(r["sims"][s.key][:, -1]) == pytest.approx(hand, rel=1e-12)
        row = tab[(tab.horizon_years == horizon) & (tab.scenario == s.name("price"))].iloc[0]
        assert abs(row.cagr_p50 - s.target) < MEDIAN_CAGR_TOL
    # files: row counts match the horizon, dates increasing, no year in any file name
    long = pd.read_csv(tmp_path / "sp500_future_prices.csv")
    assert len(long) == n_rows * len(r["scenarios"])
    wide = pd.read_csv(tmp_path / "sp500_future_prices_wide.csv")
    assert len(wide) == n_rows and pd.to_datetime(wide.date).is_monotonic_increasing
    assert wide.months_ahead.iloc[-1] == horizon * 12
    paths = pd.read_csv(tmp_path / "sp500_future_paths_base_5.5pct.csv")
    assert len(paths) == n_rows and (paths.filter(like="path_").iloc[0] == round(start, 2)).all()
    for f in tmp_path.iterdir():
        assert not re.search(r"(19|20)\d\d", f.name), f.name


def test_same_seed_identical_and_different_seed_differs(tmp_path):
    a = _run(tmp_path / "a", 10, seed=3)
    b = _run(tmp_path / "b", 10, seed=3)
    c = _run(tmp_path / "c", 10, seed=4)
    for k in a["sims"]:
        assert np.array_equal(a["sims"][k], b["sims"][k])
        assert not np.array_equal(a["sims"][k], c["sims"][k])
    for f in ["projection_percentiles.csv", "sp500_future_prices.csv"]:
        assert (tmp_path / "a" / f).read_bytes() == (tmp_path / "b" / f).read_bytes()


def test_cli_horizon_argument(tmp_path):
    r = main(["--csv", SP_CSV, "--out-dir", str(tmp_path), "--horizon-years", "7",
              "--n-paths", "201", "--no-plots", "--no-calibration"])
    assert r["sims"]["base"].shape[1] == 7 * 12 + 1
    assert sorted(r["table"].horizon_years.unique()) == [5, 7]


def test_missing_csv_is_an_error():
    with pytest.raises(SystemExit):
        run(load_config(), make_plots=False, calibrate=False, verbose=False)
