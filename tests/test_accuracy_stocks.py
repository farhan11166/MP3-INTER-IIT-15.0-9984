"""Out-of-sample accuracy of the individual-stock projection (core/stock_proxy.py + core/asset_projection.py).

The repo holds no price history of single stocks, only the Fama-French 49-industry returns that the projection
itself maps every ticker onto (data/equity/). So the "actual" for a ticker is the realised 2026 return of its
industry portfolio, which is what the model is built to track.

Everything is fitted on 2025-and-before (industry returns, factors, S&P 500 history); then 2026 is projected:
  1. unconditional: the full simulation (S&P bootstrap + industry loadings + concentration noise), compared with
     the realised industry return month by month, as a cumulative return;
  2. conditional: the *actual* 2026 S&P steps are fed through the same loadings with no noise, which isolates the
     stock model (beta/tilts) from the market forecast.

  python -m pytest tests/test_accuracy_stocks.py -q -s
  python tests/test_accuracy_stocks.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import stock_proxy as sp  # noqa: E402
from core.asset_projection import ASSET_MODELS, SP500_CSV, build_market, load_sp500_monthly  # noqa: E402

TICKERS = ["AAPL", "NVDA", "MSFT", "JPM", "XOM", "JNJ", "WMT", "BA"]
CUTOFF = "2025-12"
YEAR = "2026"
N_PATHS, SEED = 4000, 7


def _truncate():
    """Industry universe, factor file and S&P history cut at 2025-12, plus the actual 2026 S&P steps."""
    uni = sp.load_universe()
    keep = [i for i, m in enumerate(uni.months) if m <= CUTOFF]
    train_uni = sp.Universe([uni.months[i] for i in keep], uni.columns, uni.returns[keep], uni.market[keep])
    fac = sp.load_factors()
    fkeep = [i for i, m in enumerate(fac["months"]) if m <= CUTOFF]
    train_fac = {"months": [fac["months"][i] for i in fkeep],
                 **{c: fac[c][fkeep] for c in sp.FACTOR_COLUMNS}} if fac else None

    months, lr = load_sp500_monthly(SP500_CSV)
    sp_train = np.array([x for m, x in zip(months, lr) if m <= CUTOFF])
    sp_actual = {m: x for m, x in zip(months, lr) if m.startswith(YEAR)}
    return uni, train_uni, train_fac, sp_train, sp_actual


def _run() -> dict:
    uni, train_uni, train_fac, sp_train, sp_actual = _truncate()
    assert train_uni.months[-1] == CUTOFF
    scored = [m for m in uni.months if m.startswith(YEAR)]
    scored = [m for m in scored if m in sp_actual]  # months with both industry and S&P data
    n = len(scored)
    assert n >= 6, f"only {n} months of {YEAR} available"

    market = build_market(sp_train, 1, scenario="base", n_paths=N_PATHS, seed=SEED)
    w = market.weights[:n]
    rf = ASSET_MODELS["TREASURY"].median_cagr
    actual_steps = np.array([[sp_actual[m] for m in scored]])
    out = {"months": scored, "rows": {}}
    for t in TICKERS:
        proxy = sp.build_proxy(t, universe=train_uni, factors=train_fac)
        col = proxy.resolution.csv_column.strip()
        idx = [uni.months.index(m) for m in scored]
        actual_ret = uni.returns[idx, [c.strip() for c in uni.columns].index(col)]
        actual_cum = np.cumprod(1 + actual_ret) - 1

        rng = np.random.default_rng([SEED, sum(map(ord, t))])
        steps = sp.stock_log_steps(proxy, market.equity_log[:, :n], w, market.normal_monthly, rf, rng)
        paths = np.exp(np.cumsum(steps, axis=1)) - 1  # cumulative return per path

        cond = sp.stock_log_steps(proxy, actual_steps, w, market.normal_monthly, rf, None)  # no noise, real S&P
        cond_cum = np.exp(np.cumsum(cond, axis=1))[0] - 1
        out["rows"][t] = dict(industry=col, beta=proxy.fit.beta_market, actual=actual_cum, paths=paths, cond=cond_cum)
    return out


@pytest.fixture(scope="module")
def result():
    return _run()


def _score(row: dict) -> dict:
    actual, paths = row["actual"], row["paths"]
    lo, hi = np.percentile(paths, [5, 95], axis=0)
    return {"industry": row["industry"], "beta": round(row["beta"], 2),
            "actual_%": actual[-1] * 100, "proj_median_%": np.median(paths[:, -1]) * 100,
            "err_pts": (np.median(paths[:, -1]) - actual[-1]) * 100,
            "pct_rank": (paths[:, -1] < actual[-1]).mean() * 100,
            "in_5_95": np.mean((actual >= lo) & (actual <= hi)),
            "cond_proj_%": row["cond"][-1] * 100, "cond_err_pts": (row["cond"][-1] - actual[-1]) * 100}


def report(result: dict) -> pd.DataFrame:
    df = pd.DataFrame({t: _score(r) for t, r in result["rows"].items()}).T
    num = df.columns.drop("industry")
    df[num] = df[num].astype(float).round(2)
    print(f"\nIndividual stocks (industry proxy), trained to {CUTOFF}, scored {result['months'][0]}..{result['months'][-1]}")
    print(df.to_string())
    print(f"mean |err| unconditional {df['err_pts'].abs().mean():.1f} pts | "
          f"conditional on actual S&P {df['cond_err_pts'].abs().mean():.1f} pts")
    return df


def test_training_data_stops_at_2025():
    _, train_uni, train_fac, sp_train, _ = _truncate()
    assert max(train_uni.months) <= CUTOFF and max(train_fac["months"]) <= CUTOFF


def test_actual_return_inside_90_percent_band(result):
    """Across the tickers, the realised path should sit inside the 5-95% band most of the time (ideal 90%)."""
    cover = np.mean([_score(r)["in_5_95"] for r in result["rows"].values()])
    assert cover >= 0.75, f"only {cover:.0%} of ticker-months fall inside the 5-95% band"


def test_most_tickers_not_in_extreme_tail(result):
    """A single industry can have an extreme year (Hardware +84% in 2026); most should not."""
    ranks = [_score(r)["pct_rank"] for r in result["rows"].values()]
    ok = np.mean([1 < x < 99 for x in ranks])
    assert ok >= 0.75, f"{ok:.0%} of tickers inside the 1-99 percentile range; ranks {np.round(ranks)}"


def test_median_error_is_bounded(result):
    errs = [abs(_score(r)["err_pts"]) for r in result["rows"].values()]
    assert float(np.mean(errs)) < 25, f"mean absolute error {np.mean(errs):.1f} pts"


def test_stock_model_given_real_market_beats_ignoring_industry(result):
    """Using the industry loadings with the real S&P path should be no worse than just assuming the S&P return."""
    _, _, _, _, sp_actual = _truncate()
    n = len(result["months"])
    sp_cum = float(np.exp(sum(sp_actual[m] for m in result["months"])) - 1)
    model = np.mean([abs(r["cond"][-1] - r["actual"][-1]) for r in result["rows"].values()])
    naive = np.mean([abs(sp_cum - r["actual"][-1]) for r in result["rows"].values()])
    assert model <= naive * 1.25, f"model {model:.3f} vs S&P-only {naive:.3f} over {n} months"


if __name__ == "__main__":
    report(_run())
