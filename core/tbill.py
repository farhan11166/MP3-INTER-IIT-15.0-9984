"""T-bill rate model for cash-like assets (US Treasury / T-bill, money market).

The yearly 1-year Treasury yield (data/TBill.csv, FRED DGS1, in %) follows a mean-reverting AR(1):

    r[t+1] = mu + phi (r[t] - mu) + e,   e ~ N(0, sigma)         fitted by OLS on the history

The path starts at the latest yield. Year y of the forecast earns r[y] (nominal), spread evenly over its
months. With no shocks the path drifts smoothly toward mu; with shocks it is a random path (floored at 0).
This is the same model as projections/TBill/simulation.py, which also converts to real growth. The app is
nominal and converts to real itself, using each client's own inflation, so only the nominal part is here.

Used by:
  core.asset_projection.project           projected paths for TREASURY and MONEY_MARKET
  backtest.providers.rates.tbill          the monthly history of those types in the backtest
"""
from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path

import numpy as np

TBILL_CSV = Path(__file__).resolve().parent.parent / "data" / "TBill.csv"
LONG_RUN_MEAN: float | None = None  # decimal; None uses the fitted mean (about 5.0%, which includes the 1970s-80s)
BASIS = "T-bill rate model (AR(1) fitted to yearly 1-year yields)"
SOURCE = "tbill:1Y yield (FRED DGS1)"


@lru_cache(maxsize=2)
def _fit(stamp: float, path: str, long_run_mean: float | None):
    with open(path, newline="", encoding="utf-8-sig") as stream:
        rows = sorted((r["observation_date"][:4], float(r["DGS1"])) for r in csv.DictReader(stream) if r["DGS1"].strip())
    if len(rows) < 10:
        raise ValueError(f"{Path(path).name}: at least 10 yearly yields are needed")
    years = [int(y) for y, _ in rows]
    if years != list(range(years[0], years[-1] + 1)):
        raise ValueError(f"{Path(path).name}: years must be consecutive")
    rates = np.array([v for _, v in rows]) / 100.0
    x, y = rates[:-1], rates[1:]
    phi, c = np.polyfit(x, y, 1)
    phi = min(phi, 0.999)  # keep it stationary
    mu = c / (1 - phi)
    sigma = float(np.std(y - (c + phi * x), ddof=2))
    return years, rates, float(long_run_mean if long_run_mean is not None else mu), float(phi), sigma


def model(path: Path | str = TBILL_CSV):
    """(years, yearly rates, mu, phi, sigma). Raises ValueError if the file is missing or unusable."""
    path = Path(path)
    if not path.exists():
        raise ValueError(f"{path.name} not found")
    return _fit(path.stat().st_mtime, str(path), LONG_RUN_MEAN)  # the mean is part of the cache key


def rate_paths(n_years: int, n_paths: int = 1, rng: np.random.Generator | None = None) -> np.ndarray:
    """Yearly nominal rates, shape (n_paths, n_years). Year 0 is the latest observed yield; no rng = no shocks."""
    _, rates, mu, phi, sigma = model()
    out = np.empty((n_paths, n_years))
    out[:, 0] = rates[-1]
    for t in range(1, n_years):
        shock = rng.normal(0.0, sigma, n_paths) if rng is not None else 0.0
        out[:, t] = np.maximum(mu + phi * (out[:, t - 1] - mu) + shock, 0.0)
    return out


def step_log_growth(weights: np.ndarray, n_paths: int, rng: np.random.Generator | None) -> np.ndarray:
    """Log growth of each step, shape (n_paths if shocked else 1, steps): the step earns its year's rate."""
    year = ((np.cumsum(weights) - weights / 2) // 12).astype(int)  # the year each step's midpoint falls in
    rates = rate_paths(int(year.max()) + 1, n_paths if rng is not None else 1, rng)
    return weights * np.log1p(rates[:, year]) / 12
