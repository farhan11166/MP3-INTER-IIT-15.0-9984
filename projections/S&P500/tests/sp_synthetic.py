"""SYNTHETIC test data for the sp_projection tests. Not market data: generated from a fixed seed,
used only to check the code. Every file written here has 'SYNTHETIC' in its name."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROJ = Path(__file__).resolve().parents[1]
ROOT = Path(__file__).resolve().parents[3]
if str(PROJ) not in sys.path:
    sys.path.insert(0, str(PROJ))

from sp_projection.trading_calendar import nyse_sessions  # noqa: E402


def sessions(start: str, end: str) -> pd.DatetimeIndex:
    return nyse_sessions(start, end, "fallback")[0]


def correlated_daily(start: str, end: str, vols, corr, drifts, seed: int = 0,
                     p0=100.0) -> pd.DataFrame:
    """SYNTHETIC daily prices for several assets with a given daily return correlation."""
    days = sessions(start, end)
    vols, drifts = np.asarray(vols, float), np.asarray(drifts, float)
    L = np.linalg.cholesky(np.asarray(corr, float))
    z = np.random.default_rng(seed).standard_normal((len(days), len(vols))) @ L.T
    lr = drifts / 252 + z * vols / np.sqrt(252)
    lr[0] = 0.0
    return pd.DataFrame(np.asarray(p0, float) * np.exp(np.cumsum(lr, axis=0)), index=days)


def write_csv(series: pd.Series, path: Path, date_col="Date", price_col="Price",
              date_format="%m/%d/%Y", thousands=True) -> Path:
    """Investing.com-like layout (newest first, '1,234.56' prices)."""
    assert "SYNTHETIC" in path.name
    vals = [f"{v:,.4f}" if thousands else f"{v:.4f}" for v in series.values]
    df = pd.DataFrame({date_col: series.index.strftime(date_format), price_col: vals})
    df.iloc[::-1].to_csv(path, index=False)
    return path


def with_dividends(price: pd.Series, annual_yield: float) -> pd.Series:
    """SYNTHETIC total-return index: price plus a constant daily dividend yield, reinvested."""
    return price * np.exp(np.arange(len(price)) * np.log1p(annual_yield) / 252)
