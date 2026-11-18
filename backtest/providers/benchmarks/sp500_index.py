"""Observed daily and completed monthly levels for the S&P 500 price index."""

import csv
from datetime import date, datetime, timedelta
from math import isfinite
from pathlib import Path

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end
from backtest.sources.french import shift_month_end


class SP500Index:
    def __init__(self, path: Path):
        closes: dict[date, float] = {}
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                day = datetime.strptime(row["Date"], "%m/%d/%Y").date()
                level = float(row["Price"].replace(",", ""))
                if day in closes or not isfinite(level) or level <= 0:
                    raise ValueError(f"Invalid or duplicate S&P 500 close for {day}")
                closes[day] = level
        if len(closes) < 2:
            raise ValueError("The S&P 500 source must contain at least two trading closes")
        self.daily = dict(sorted(closes.items()))
        self.monthly: dict[date, float] = {}
        for day, level in self.daily.items():
            self.monthly[month_end(day)] = level
        first, last = min(self.daily), max(self.daily)
        if (first - first.replace(day=1)).days > 7:
            self.monthly.pop(month_end(first), None)
        # An unfinished source month may end early due to a truncated download.
        if (month_end(last) - last).days > 3:
            self.monthly.pop(month_end(last), None)

    def history_end(self) -> date:
        return max(self.daily)

    def monthly_return_dates(self, request: AssetRequest, end: date):
        return (day for day in self.monthly if shift_month_end(day, -1) in self.monthly)

    def history(self, request: AssetRequest, start: date, end: date,
                frequency: str | None = None) -> HistoricalSeries:
        if request.identifier.strip().upper() != "SP500":
            raise HistoryUnavailable("unknown_index", "Use SP500 for the S&P 500 price index.")
        frequency = frequency or "daily"
        levels = self.monthly if frequency == "monthly" else self.daily
        first_expected = month_end(start) if frequency == "monthly" else start
        last_expected = end
        tolerance = timedelta(days=7)
        if frequency == "monthly" and end != month_end(end):
            last_expected = end.replace(day=1) - timedelta(days=1)
        if not levels or first_expected < min(levels) - tolerance or last_expected > max(levels) + tolerance:
            coverage = f"{min(levels)} through {max(levels)}" if levels else "no observations"
            raise HistoryUnavailable("partial_coverage", f"S&P 500 {frequency} data covers {coverage}.")
        points = tuple((day, value) for day, value in levels.items() if start <= day <= end)
        if frequency == "monthly" and points and (points[0][0], points[-1][0]) != (first_expected, last_expected):
            raise HistoryUnavailable("partial_coverage", "S&P 500 does not cover both requested month ends.")
        if frequency == "daily" and any((after - before) > tolerance
            for (before, _), (after, _) in zip(points, points[1:])):
            raise HistoryUnavailable("history_gap", "S&P 500 daily levels have a gap longer than a week.")
        return HistoricalSeries(request, frequency, "price_return", "data/S&P_500_Historical_Data.csv", points)


def build(data_dir: Path, dependencies: dict) -> SP500Index:
    return SP500Index(data_dir / "S&P_500_Historical_Data.csv")
