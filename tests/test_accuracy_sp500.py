"""Out-of-sample accuracy of the S&P 500 projection (projections/S&P500/sp_projection).

Fit on daily data up to 2025-12-31, project the 12 months of 2026 with the real simulator, then compare each
projected month-end level with the actual S&P 500 close in data/S&P_500_Historical_Data.csv.

  python -m pytest tests/test_accuracy_sp500.py -q -s      (the report is printed with -s)
  python tests/test_accuracy_sp500.py                      (report only)
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "projections" / "S&P500"))

from sp_projection.config import load_config, scenarios  # noqa: E402
from sp_projection.marketdata import load_price_csv, month_end_last  # noqa: E402
from sp_projection.multiasset import load_market, scenario_targets  # noqa: E402
from sp_projection.trading_calendar import drop_incomplete_last_month  # noqa: E402
from sp_projection.simulation import mean_standard_error, simulate_assets  # noqa: E402

CSV = ROOT / "data" / "S&P_500_Historical_Data.csv"
CUTOFF = "2025-12-31"
N_PATHS, SEED = 5000, 7


def _run() -> dict:
    full = load_price_csv(CSV)
    train = full[full.index <= CUTOFF]
    actual_daily = full[full.index > CUTOFF]
    # Only months that are complete in the data can be scored (the last month may be partial).
    me, _ = drop_incomplete_last_month(full, month_end_last(full), "auto")
    me = me[me.index > pd.Timestamp(CUTOFF)]
    actual = me[me.index.year == 2026]
    n = len(actual)
    assert n >= 6, f"need at least 6 complete 2026 months to score, found {n}"

    with tempfile.TemporaryDirectory() as tmp:  # same CSV layout, 2025-and-before only
        path = Path(tmp) / "train.csv"
        pd.DataFrame({"Date": train.index.strftime("%m/%d/%Y"),
                      "Price": [f"{p:,.2f}" for p in train.values]}).to_csv(path, index=False)
        cfg = load_config(None, assets=[{**load_config()["assets"][0], "csv": str(path)}])
        mkt = load_market(cfg["assets"], cfg["calendar_backend"])
    k0 = mkt.keys[0]
    assert mkt.price_lr.index[-1] <= pd.Timestamp(CUTOFF), "training data leaked past 2025"
    start = mkt.start_levels
    mean_se = mean_standard_error(mkt.price_lr.values)
    out = {"actual": actual, "start": float(start[0]), "last_train": mkt.last_date, "scen": {}}
    for s in scenarios(cfg):
        tg = scenario_targets({"key": s.key, "target": s.target}, mkt.keys)
        res = simulate_assets(mkt.price_lr.values, start, tg, N_PATHS, 12, 12, np.random.default_rng(SEED),
                              exact_median=True, mean_se=mean_se, target_basis="price")
        out["scen"][s.key] = res.price[:, 1:n + 1, 0]  # paths for months 1..n of 2026
    return out


@pytest.fixture(scope="module")
def result():
    return _run()


def _metrics(paths: np.ndarray, actual: np.ndarray, start: float) -> dict:
    med = np.median(paths, axis=0)
    lo5, hi95 = np.percentile(paths, [5, 95], axis=0)
    lo10, hi90 = np.percentile(paths, [10, 90], axis=0)
    pit = (paths < actual).mean(axis=0)
    return {"mape_median_%": float(np.mean(np.abs(med / actual - 1)) * 100),
            "final_err_%": float((med[-1] / actual[-1] - 1) * 100),
            "in_5_95": float(np.mean((actual >= lo5) & (actual <= hi95))),
            "in_10_90": float(np.mean((actual >= lo10) & (actual <= hi90))),
            "pit_final": float(pit[-1]), "actual_ret_%": float((actual[-1] / start - 1) * 100),
            "median_ret_%": float((med[-1] / start - 1) * 100)}


def report(result: dict) -> pd.DataFrame:
    actual = result["actual"].to_numpy()
    rows = {k: _metrics(p, actual, result["start"]) for k, p in result["scen"].items()}
    df = pd.DataFrame(rows).T.round(3)
    print(f"\nS&P 500: trained to {result['last_train']} (level {result['start']:,.2f}), "
          f"scored on {len(actual)} month-ends of 2026")
    cmp = pd.DataFrame({"actual": actual}, index=result["actual"].index.strftime("%Y-%m"))
    for k, p in result["scen"].items():
        cmp[f"{k}_p50"] = np.median(p, axis=0)
    print(cmp.round(1).to_string())
    print(df.to_string())
    return df


def test_training_stops_at_2025(result):
    assert pd.Timestamp(result["last_train"]) <= pd.Timestamp(CUTOFF)


def test_median_tracks_actual_within_15_percent(result):
    actual = result["actual"].to_numpy()
    for key, paths in result["scen"].items():
        assert _metrics(paths, actual, result["start"])["mape_median_%"] < 15, key


def test_actual_inside_90_percent_band(result):
    actual = result["actual"].to_numpy()
    for key, paths in result["scen"].items():
        assert _metrics(paths, actual, result["start"])["in_5_95"] >= 0.75, key


def test_final_level_not_in_extreme_tail(result):
    actual = result["actual"].to_numpy()
    for key, paths in result["scen"].items():
        pit = _metrics(paths, actual, result["start"])["pit_final"]
        assert 0.02 < pit < 0.98, f"{key}: actual year-end sits at percentile {pit:.0%} of the projection"


if __name__ == "__main__":
    report(_run())
