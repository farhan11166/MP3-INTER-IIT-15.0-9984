"""Walk-forward PIT calibration (Diebold, Gunther & Tay 1998).

At each year-end origin with enough history, bootstrap the next H years from the history known at
the origin and record where the realised H-year log return falls in that distribution (its PIT).
Raw historical drift is compared with Bayes-Stein shrinkage (Jorion 1986) toward a prior drift.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .simulation import mean_standard_error, stationary_bootstrap


def walk_forward_pit(lr: pd.Series, horizon_years: int, mean_block: float, prior_cagr: float,
                     shrink_weight: float, n_paths: int, min_history_months: int,
                     rng: np.random.Generator) -> pd.DataFrame:
    H = horizon_years
    prior_monthly = np.log1p(prior_cagr) / 12.0
    tag = f"{prior_cagr * 100:g}pct"
    rows = []
    for yr in range(lr.index[0].year, lr.index[-1].year + 1):
        origin = pd.Timestamp(f"{yr}-12-31")
        past = lr[lr.index <= origin]
        fut = lr[(lr.index > origin) & (lr.index <= origin + pd.DateOffset(years=H))]
        if len(past) < min_history_months or len(fut) < H * 12:
            continue
        raw_vals = past.values
        shrunk_mean = (1 - shrink_weight) * raw_vals.mean() + shrink_weight * prior_monthly
        shrunk_vals = raw_vals - raw_vals.mean() + shrunk_mean
        S_raw = stationary_bootstrap(raw_vals, n_paths, H * 12, mean_block, rng).sum(axis=1)
        S_shrunk = stationary_bootstrap(shrunk_vals, n_paths, H * 12, mean_block, rng).sum(axis=1)
        # Same bootstraps plus a per-path mean offset, using only data available at the origin.
        offset = rng.normal(0.0, mean_standard_error(raw_vals) * H * 12, size=S_raw.shape)
        real = fut.values[:H * 12].sum()
        rows.append({
            "origin": yr,
            "history_months": len(past),
            f"realised_{H}y_logret": real,
            "pit_raw_history": (S_raw < real).mean(),
            f"pit_shrunk_{tag}": (S_shrunk < real).mean(),
            "pit_raw_history_unc": (S_raw + offset < real).mean(),
            f"pit_shrunk_{tag}_unc": (S_shrunk + offset < real).mean(),
        })
    return pd.DataFrame(rows)


def coverage(pit: pd.Series, lo: float, hi: float) -> float:
    return float(((pit >= lo) & (pit <= hi)).mean())
