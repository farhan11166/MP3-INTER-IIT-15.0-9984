"""NYSE trading sessions and the "is the last month complete?" rule.

A month is complete when no NYSE session remains after the last data date up to and including
the calendar month-end. Backends, in order of preference:

1. ``exchange_calendars`` (XNYS), if installed: full NYSE history including one-off closures.
2. ``pandas_market_calendars`` (XNYS), if installed.
3. Fallback: weekdays minus the regular NYSE holiday rules below (pandas holiday calendar).
   Limitations: one-off closures are NOT included (e.g. 11-14 Sep 2001, Hurricane Sandy
   29-30 Oct 2012, national days of mourning such as 9 Jan 2025), nor pre-1998 rule changes
   other than the MLK and Juneteenth start dates. A one-off closure on the last trading day(s) of
   a month could therefore make the fallback drop a month that is in fact complete.
"""
from __future__ import annotations

import warnings

import pandas as pd
from pandas.tseries.holiday import (MO, AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay,
                                    USMemorialDay, USPresidentsDay, USThanksgivingDay,
                                    nearest_workday, sunday_to_monday)
from pandas.tseries.offsets import MonthEnd


class NYSERegularHolidays(AbstractHolidayCalendar):
    """Regular NYSE full-day holidays (fallback only; see module docstring)."""
    rules = [
        # NYSE rule: a Saturday New Year's Day is NOT moved to Friday 31 Dec.
        Holiday("New Year's Day", month=1, day=1, observance=sunday_to_monday),
        Holiday("Martin Luther King Jr. Day", month=1, day=1, offset=pd.DateOffset(weekday=MO(3)),
                start_date="1998-01-01"),
        USPresidentsDay,
        GoodFriday,
        USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, observance=nearest_workday, start_date="2022-01-01"),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay,
        USThanksgivingDay,
        Holiday("Christmas Day", month=12, day=25, observance=nearest_workday),
    ]


def _fallback_sessions(start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    hol = NYSERegularHolidays().holidays(start, end)
    days = pd.bdate_range(start, end)
    return days[~days.isin(hol)]


def nyse_sessions(start, end, backend: str = "auto") -> tuple[pd.DatetimeIndex, str]:
    """NYSE sessions in [start, end] (tz-naive, midnight) and the name of the backend used.

    backend: "auto" (best available), "exchange_calendars", "pandas_market_calendars", "fallback".
    """
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    if end < start:
        return pd.DatetimeIndex([]), "empty range"
    if backend in ("auto", "exchange_calendars"):
        try:
            import exchange_calendars as xcals
            with warnings.catch_warnings():   # the library itself trips a pandas deprecation notice while building
                warnings.filterwarnings("ignore", message="Series.values returning an ndarray")   # its calendar
                cal = xcals.get_calendar("XNYS", start=start - pd.Timedelta(days=7),
                                         end=end + pd.Timedelta(days=7))
                s = cal.sessions_in_range(start, end)
            return pd.DatetimeIndex(s.tz_localize(None) if s.tz is not None else s), "exchange_calendars XNYS"
        except ImportError:
            if backend != "auto":
                raise
        except Exception as e:  # e.g. date outside the calendar's supported range
            if backend != "auto":
                raise
            warnings.warn(f"exchange_calendars failed ({e}); trying the next backend", stacklevel=2)
    if backend in ("auto", "pandas_market_calendars"):
        try:
            import pandas_market_calendars as mcal
            s = mcal.get_calendar("XNYS").valid_days(start, end)
            return pd.DatetimeIndex(s.tz_localize(None) if s.tz is not None else s), "pandas_market_calendars XNYS"
        except ImportError:
            if backend != "auto":
                raise
        except Exception as e:
            if backend != "auto":
                raise
            warnings.warn(f"pandas_market_calendars failed ({e}); using the fallback", stacklevel=2)
    if backend not in ("auto", "fallback"):
        raise ValueError(f"unknown calendar backend {backend!r}")
    return _fallback_sessions(start, end), "fallback: weekdays minus regular NYSE holidays"


def last_month_is_complete(last_date, backend: str = "auto") -> tuple[bool, str]:
    """True if no NYSE session falls after ``last_date`` within the same calendar month."""
    last_date = pd.Timestamp(last_date).normalize()
    month_end = last_date + MonthEnd(0)
    if last_date == month_end:
        return True, "last date is the calendar month-end"
    remaining, source = nyse_sessions(last_date + pd.Timedelta(days=1), month_end, backend)
    return len(remaining) == 0, source


def first_month_is_complete(first_date, backend: str = "auto") -> tuple[bool, str]:
    """True if no NYSE session falls before ``first_date`` within the same calendar month (the
    series starts on the month's first session, e.g. 2 Jan 1990 after the New Year holiday)."""
    first_date = pd.Timestamp(first_date).normalize()
    month_start = first_date.replace(day=1)
    if first_date == month_start:
        return True, "first date is the 1st of the month"
    before, source = nyse_sessions(month_start, first_date - pd.Timedelta(days=1), backend)
    return len(before) == 0, source


def drop_incomplete_last_month(px: pd.Series, monthly: pd.Series,
                               backend: str = "auto") -> tuple[pd.Series, dict]:
    """Drop the last month-end observation only if that month is genuinely incomplete."""
    complete, source = last_month_is_complete(px.index[-1], backend)
    info = {"last_date": px.index[-1].date(), "last_month_complete": complete, "calendar": source}
    return (monthly if complete else monthly.iloc[:-1]), info
