"""Observed price-index levels (daily and/or completed month-ends) for the benchmark indexes.

One class serves the Dow Jones, Nasdaq Composite and Russell 2000 providers; each module in this folder only
reads its own file and passes the levels in. Like the S&P 500 provider these are PRICE indexes: dividends are not
in the returns, so the series is labelled price_return.
"""
from __future__ import annotations

from datetime import date, timedelta

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end
from backtest.sources.french import shift_month_end


def monthly_from_daily(daily: dict[date, float]) -> dict[date, float]:
    """Last close of each month; a first month that starts late and an unfinished last month are dropped."""
    monthly: dict[date, float] = {}
    for day, level in daily.items():
        monthly[month_end(day)] = level
    first, last = min(daily), max(daily)
    if (first - first.replace(day=1)).days > 7:
        monthly.pop(month_end(first), None)
    if (month_end(last) - last).days > 3:  # an unfinished source month may be a truncated download
        monthly.pop(month_end(last), None)
    return monthly


class PriceIndex:
    def __init__(self, label: str, identifiers: tuple[str, ...], source: str,
                 monthly: dict[date, float], daily: dict[date, float] | None = None, basis: str = "price_return"):
        if len(monthly) < 2:
            raise ValueError(f"The {label} source must contain at least two month-end levels")
        if any(level <= 0 for level in monthly.values()) or (daily and any(v <= 0 for v in daily.values())):
            raise ValueError(f"The {label} source has a level that is not positive")
        self.label, self.identifiers, self.source = label, identifiers, source
        self.basis = basis  # price_return, or total_return for an index with its dividends reinvested (Nareit)
        self.monthly = dict(sorted(monthly.items()))
        self.daily = dict(sorted(daily.items())) if daily else None

    def history_end(self) -> date:
        return max(self.daily) if self.daily else max(self.monthly)

    def monthly_return_dates(self, request: AssetRequest, end: date):
        return (day for day in self.monthly if shift_month_end(day, -1) in self.monthly)

    def history(self, request: AssetRequest, start: date, end: date,
                frequency: str | None = None) -> HistoricalSeries:
        name = self.identifiers[0]
        if request.identifier.strip().upper() not in self.identifiers:
            raise HistoryUnavailable("unknown_index", f"Use {name} for the {self.label}.")
        frequency = frequency or ("daily" if self.daily else "monthly")
        if frequency == "daily" and not self.daily:
            raise HistoryUnavailable("unsupported_frequency", f"{self.label} is available month by month only.")
        levels = self.monthly if frequency == "monthly" else self.daily
        first_expected = month_end(start) if frequency == "monthly" else start
        last_expected = end
        tolerance = timedelta(days=7)
        if frequency == "monthly" and end != month_end(end):
            last_expected = end.replace(day=1) - timedelta(days=1)
        if first_expected < min(levels) - tolerance or last_expected > max(levels) + tolerance:
            raise HistoryUnavailable("partial_coverage", f"{self.label} {frequency} data covers "
                                     f"{min(levels)} through {max(levels)}.")
        points = tuple((day, value) for day, value in levels.items() if start <= day <= end)
        if frequency == "monthly" and points and (points[0][0], points[-1][0]) != (first_expected, last_expected):
            raise HistoryUnavailable("partial_coverage", f"{self.label} does not cover both requested month ends.")
        if frequency == "daily" and any((after - before) > tolerance
                                        for (before, _), (after, _) in zip(points, points[1:])):
            raise HistoryUnavailable("history_gap", f"{self.label} daily levels have a gap longer than a week.")
        return HistoricalSeries(request, frequency, self.basis, self.source, points)
