"""Task 1: partial-month check uses the NYSE calendar; first month of history is kept."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

PROJ = Path(__file__).resolve().parents[1]
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJ))

from sp_projection.marketdata import load_price_csv, month_end_last, monthly_log_returns  # noqa: E402
from sp_projection.trading_calendar import (drop_incomplete_last_month,  # noqa: E402
                                            last_month_is_complete, nyse_sessions)

SP_CSV = ROOT / "data" / "S&P_500_Historical_Data.csv"

BACKENDS = ["fallback"] + [b for b in ("exchange_calendars", "pandas_market_calendars")
                           if importlib.util.find_spec(b) is not None]

CASES = [  # (last data date, keep the last month?)
    ("2026-10-30", True),   # Fri; 31 Oct is a Saturday
    ("2026-11-11", False),  # Wed, mid-month
    ("2026-11-27", False),  # Fri; Mon 30 Nov is a trading day
    ("2027-05-28", True),   # Fri; Mon 31 May is Memorial Day
    ("2018-03-29", True),   # Thu; Fri 30 Mar was Good Friday, 31 Mar a Saturday
    ("2026-12-31", True),   # Thu; calendar month-end
]


def _daily(last: str, months: int = 4) -> pd.Series:
    """Synthetic business-day series ending exactly on ``last`` (prices are arbitrary)."""
    idx = pd.bdate_range(end=last, periods=21 * months)
    return pd.Series(np.linspace(100, 110, len(idx)), index=idx)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("last,keep", CASES)
def test_last_month_rule(last, keep, backend):
    complete, source = last_month_is_complete(last, backend=backend)
    assert complete is keep, source
    px = _daily(last)
    monthly, info = drop_incomplete_last_month(px, month_end_last(px), backend=backend)
    last_label = monthly.index[-1]
    expected = pd.Timestamp(last) + pd.offsets.MonthEnd(0)
    if keep:
        assert last_label == expected
    else:
        assert last_label == expected - pd.offsets.MonthEnd(1)
    assert info["last_month_complete"] is keep


def test_old_rule_dropped_a_complete_month():
    """Documents the bug: the original rule dropped October when data ended Fri 30 Oct 2026."""
    px = _daily("2026-10-30")
    monthly = month_end_last(px)
    old_drops = px.index[-1].is_month_end is False and px.index[-1] != monthly.index[-1]
    assert old_drops  # the old rule would drop October...
    assert last_month_is_complete("2026-10-30")[0]  # ...which is complete


@pytest.mark.skipif("exchange_calendars" not in BACKENDS, reason="exchange_calendars not installed")
def test_fallback_differs_from_xnys_only_on_one_off_closures():
    """1990-2027: the fallback misses exactly the known one-off closures and nothing else."""
    a, _ = nyse_sessions("1990-01-01", "2027-12-31", "exchange_calendars")
    b, _ = nyse_sessions("1990-01-01", "2027-12-31", "fallback")
    one_off = pd.DatetimeIndex(["1994-04-27", "2001-09-11", "2001-09-12", "2001-09-13",
                                "2001-09-14", "2004-06-11", "2007-01-02", "2012-10-29",
                                "2012-10-30", "2018-12-05", "2025-01-09"])
    assert a.difference(b).empty
    assert b.difference(a).equals(one_off)


@pytest.mark.skipif("exchange_calendars" not in BACKENDS, reason="exchange_calendars not installed")
def test_every_csv_date_is_an_nyse_session():
    px = load_price_csv(SP_CSV)
    s, _ = nyse_sessions(px.index[0], px.index[-1], "exchange_calendars")
    assert px.index.difference(s).empty


@pytest.mark.skipif("exchange_calendars" not in BACKENDS, reason="exchange_calendars not installed")
def test_exchange_calendars_includes_one_off_closures():
    s, _ = nyse_sessions("2001-09-10", "2001-09-18", "exchange_calendars")
    assert pd.Timestamp("2001-09-11") not in s and pd.Timestamp("2001-09-17") in s


def test_first_month_measured_from_first_daily_close():
    px = load_price_csv(SP_CSV)
    monthly, _ = drop_incomplete_last_month(px, month_end_last(px))
    lr = monthly_log_returns(px, monthly)
    assert px.index[0] == pd.Timestamp("1990-01-02")
    assert lr.index[0] == pd.Timestamp("1990-01-31")
    jan_close = px[px.index <= "1990-01-31"].iloc[-1]
    assert lr.iloc[0] == pytest.approx(np.log(jan_close / px.iloc[0]), abs=1e-15)
    # all months present, none NaN, strictly increasing
    assert lr.notna().all() and lr.index.is_monotonic_increasing and lr.index.is_unique
    assert len(lr) == len(monthly)
    # sum of monthly log returns == log(last kept month-end / first daily close)
    assert lr.sum() == pytest.approx(np.log(monthly.iloc[-1] / px.iloc[0]), rel=1e-12)


def test_real_data_drops_partial_november_2026():
    px = load_price_csv(SP_CSV)
    monthly, info = drop_incomplete_last_month(px, month_end_last(px))
    assert px.index[-1] == pd.Timestamp("2026-11-11")
    assert not info["last_month_complete"]
    assert monthly.index[-1] == pd.Timestamp("2026-10-31")
