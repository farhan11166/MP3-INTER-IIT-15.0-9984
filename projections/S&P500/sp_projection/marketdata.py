"""Loading daily prices and building month-end series / monthly log returns."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .trading_calendar import drop_incomplete_last_month, first_month_is_complete


def load_price_csv(path: str | Path, date_col: str = "Date", price_col: str = "Price",
                   date_format: str = "%m/%d/%Y", thousands: str | None = ",") -> pd.Series:
    """Daily close series, sorted by date. Raises on duplicates or unparseable prices."""
    df = pd.read_csv(path)
    missing = {date_col, price_col} - set(df.columns)
    if missing:
        raise ValueError(f"{path}: missing column(s) {sorted(missing)}; found {list(df.columns)}")
    dates = pd.to_datetime(df[date_col], format=date_format)
    raw = df[price_col].astype(str)
    if thousands:
        raw = raw.str.replace(thousands, "", regex=False)
    px = pd.Series(raw.astype(float).values, index=pd.DatetimeIndex(dates, name="Date"),
                   name=price_col).sort_index()
    if px.index.has_duplicates:
        raise ValueError(f"{path}: duplicate dates")
    if not np.isfinite(px.values).all() or (px.values <= 0).any():
        raise ValueError(f"{path}: prices must be finite and positive")
    return px


def month_end_last(series: pd.Series) -> pd.Series:
    """Last observation in each calendar month, labelled with the calendar month-end."""
    return series.resample("ME").last()


def year_end_last(series: pd.Series) -> pd.Series:
    return series.resample("YE").last()


def monthly_log_returns(px: pd.Series, monthly: pd.Series) -> pd.Series:
    """Month-end log returns. The first month is measured from the first daily close, so the
    first month of history is kept rather than dropped by .diff()."""
    lr = np.log(monthly).diff()
    lr.iloc[0] = np.log(monthly.iloc[0] / px.iloc[0])
    return lr.dropna()


def monthly_series(px: pd.Series, backend: str = "auto") -> tuple[pd.Series, pd.Series, dict]:
    """Complete-month log returns of a daily series.

    The last month is dropped if incomplete (NYSE calendar). The first month is measured from the
    first daily close and is dropped if the series starts after that month's first session.
    Returns (log returns, month-end levels used, info).
    """
    monthly, info = drop_incomplete_last_month(px, month_end_last(px), backend)
    lr = monthly_log_returns(px, monthly)
    first_ok, _ = first_month_is_complete(px.index[0], backend)
    info["first_date"] = px.index[0].date()
    info["first_month_complete"] = first_ok
    if not first_ok:
        lr = lr.iloc[1:]
    return lr, monthly, info


def align_monthly(series: dict[str, pd.Series]) -> tuple[pd.DataFrame, dict]:
    """Inner-join monthly return series on their month labels. Shorter histories truncate the
    sample for every series; the info dict reports each series' own start and the common window."""
    df = pd.concat(series, axis=1, join="inner").dropna()
    if df.empty:
        raise ValueError("the series have no month in common")
    info = {"common_start": df.index[0].date(), "common_end": df.index[-1].date(),
            "n_months": len(df),
            "own_start": {k: s.index[0].date() for k, s in series.items()},
            "own_months": {k: len(s) for k, s in series.items()}}
    return df, info
