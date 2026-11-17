"""Summary tables and future-price CSVs."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .simulation import max_drawdown_paths

PCTS = (5, 25, 50, 75, 95)


def reporting_horizons(horizon_years: int, step: int = 5) -> list[int]:
    """Every ``step`` years up to the horizon, always including the horizon itself."""
    hs = list(range(step, horizon_years + 1, step))
    if not hs or hs[-1] != horizon_years:
        hs.append(horizon_years)
    return hs


def future_dates(last_date: pd.Timestamp, n_steps: int) -> pd.DatetimeIndex:
    """Monthly dates from the last data date (inclusive), n_steps months ahead."""
    return pd.date_range(last_date, periods=n_steps + 1, freq=pd.DateOffset(months=1))


def stamp(df: pd.DataFrame, **cols) -> pd.DataFrame:
    """Prepend constant columns (e.g. target_basis) so every output file states its basis."""
    out = df.copy()
    for i, (k, v) in enumerate(cols.items()):
        out.insert(i, k, v)
    return out


def percentile_table(sims: dict[str, np.ndarray], names: dict[str, str], start: float,
                     dates: pd.DatetimeIndex, horizons: list[int]) -> pd.DataFrame:
    rows = []
    for key, P in sims.items():
        for h in horizons:
            lvl = P[:, h * 12]
            cg = (lvl / start) ** (1 / h) - 1
            mdd = max_drawdown_paths(P[:, :h * 12 + 1])
            row = {
                "scenario": names[key],
                "horizon_years": h,
                "end_date": dates[h * 12].date(),
                "prob_below_start": (lvl < start).mean(),
                "mean_level": lvl.mean(),
                "median_max_dd": np.median(mdd),
                "p95_worst_dd": np.percentile(mdd, 5),
            }
            for q in PCTS:
                row[f"level_p{q}"] = np.percentile(lvl, q)
            for q in (5, 50, 95):
                row[f"cagr_p{q}"] = np.percentile(cg, q)
            rows.append(row)
    return pd.DataFrame(rows)


def write_future_prices(sims: dict[str, np.ndarray], slugs: dict[str, str], dates: pd.DatetimeIndex,
                        out: Path, prefix: str, save_paths_for: str | None, n_saved_paths: int,
                        part: str = "prices", meta: dict | None = None
                        ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Long, wide and median-wide percentile CSVs plus individual paths for one scenario.

    Files: {prefix}_future_{part}.csv, _wide.csv, _median_wide.csv and
    {prefix}_future_{paths|<part>_paths}_{slug}.csv. ``meta`` columns are prepended to each file.
    """
    meta = meta or {}
    n_steps = len(dates) - 1
    long_frames = []
    wide = pd.DataFrame({"date": dates.date, "months_ahead": range(n_steps + 1)})
    wide["years_ahead"] = (wide["months_ahead"] / 12).round(4)
    paths_name = "paths" if part == "prices" else f"{part}_paths"
    for key, P in sims.items():
        slug = slugs[key]
        q = np.percentile(P, PCTS, axis=0)
        mean_path = P.mean(axis=0)
        long_frames.append(pd.DataFrame({
            "date": dates.date, "scenario": slug,
            **{f"p{p}": q[i] for i, p in enumerate(PCTS)}, "mean": mean_path}))
        for i, p in enumerate(PCTS):
            wide[f"{slug}_p{p}"] = q[i]
        wide[f"{slug}_mean"] = mean_path
        if key == save_paths_for:
            paths = pd.DataFrame(P[:n_saved_paths].T, index=dates.date,
                                 columns=[f"path_{i + 1}" for i in range(min(n_saved_paths, len(P)))])
            paths.index.name = "date"
            stamp(paths.round(2).reset_index(), **meta).to_csv(
                out / f"{prefix}_future_{paths_name}_{slug}.csv", index=False)
    future = pd.concat(long_frames, ignore_index=True)
    num_cols = [f"p{p}" for p in PCTS] + ["mean"]
    future[num_cols] = future[num_cols].round(2)
    stamp(future, **meta).to_csv(out / f"{prefix}_future_{part}.csv", index=False)
    stamp(wide, **meta).to_csv(out / f"{prefix}_future_{part}_wide.csv", index=False,
                               float_format="%.2f")
    med = (future.pivot(index="date", columns="scenario", values="p50")
                 .reindex(columns=[slugs[k] for k in sims]).reset_index())
    med.columns.name = None
    stamp(med, **meta).to_csv(out / f"{prefix}_future_{part}_median_wide.csv", index=False)
    return future, wide
