"""Which months are finished, and how much of the current month is left (weekday-based, holidays ignored)."""
from __future__ import annotations

from datetime import date, timedelta


def month_is_complete(last_day: date) -> bool:
    """True when no weekday remains after `last_day` in its calendar month.

    Deliberately simple: market holidays are ignored. When a month's last weekday is a holiday
    (Memorial Day or Good Friday in some years) a finished month is dropped, which costs one
    return out of about 440. It never keeps an unfinished month.
    """
    day = last_day + timedelta(days=1)
    while day.month == last_day.month:
        if day.weekday() < 5:
            return False
        day += timedelta(days=1)
    return True


def stub_fraction(last_day: date) -> float:
    """Share of `last_day`'s month still to come: weekdays after it / weekdays in the month.

    0 when the month is finished (the same test as month_is_complete). Holidays are ignored.
    """
    total = remaining = 0
    day = date(last_day.year, last_day.month, 1)
    while day.month == last_day.month:
        if day.weekday() < 5:
            total += 1
            remaining += day > last_day
        day += timedelta(days=1)
    return remaining / total if total else 0.0


