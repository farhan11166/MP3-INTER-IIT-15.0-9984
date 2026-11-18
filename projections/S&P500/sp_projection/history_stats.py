"""Task 6 (1): distribution of historical rolling CAGRs, to put the scenario targets in context."""
from __future__ import annotations

import numpy as np
import pandas as pd


def rolling_cagr_distribution(lr: pd.Series, windows: list[int], basis: str) -> pd.DataFrame:
    """Rolling ``y``-year CAGRs from complete-month log returns (overlapping monthly windows),
    plus the full-sample CAGR. ``independent_windows`` = months / window length: overlapping
    windows share data, so the effective number of observations is small."""
    rows = []
    n = len(lr)
    full = float(np.expm1(lr.mean() * 12))
    rows.append({"basis": basis, "window_years": "full sample", "first_month": lr.index[0].date(),
                 "last_month": lr.index[-1].date(), "n_windows": 1, "independent_windows": 1.0,
                 "min": full, "p5": full, "p25": full, "median": full, "p75": full, "p95": full,
                 "max": full, "share_below_3.5pct": float(full < 0.035),
                 "share_below_5.5pct": float(full < 0.055)})
    for y in windows:
        m = 12 * y
        if n < m:
            continue
        roll = np.expm1(lr.rolling(m).sum().dropna() * 12 / m)
        q = np.percentile(roll, [5, 25, 50, 75, 95])
        rows.append({"basis": basis, "window_years": y, "first_month": lr.index[0].date(),
                     "last_month": lr.index[-1].date(), "n_windows": len(roll),
                     "independent_windows": round(n / m, 2), "min": roll.min(), "p5": q[0],
                     "p25": q[1], "median": q[2], "p75": q[3], "p95": q[4], "max": roll.max(),
                     "share_below_3.5pct": float((roll < 0.035).mean()),
                     "share_below_5.5pct": float((roll < 0.055).mean())})
    return pd.DataFrame(rows)
