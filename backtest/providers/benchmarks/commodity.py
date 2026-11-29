"""Observed World Bank Pink Sheet monthly average commodity prices."""

import csv
from datetime import date
from math import isfinite
from pathlib import Path

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end
from backtest.sources.french import shift_month_end


DATA_FILE = "commodities/monthly_prices.csv"
SOURCE = "World Bank Pink Sheet · monthly average commodity prices"


class CommodityPrices:
    def __init__(self, path: Path):
        self.levels: dict[str, dict[date, float]] = {}
        self.units: dict[str, str] = {}
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                code, unit = row["Commodity"], row["Unit"]
                day, price = date.fromisoformat(row["Date"]), float(row["Price"])
                levels = self.levels.setdefault(code, {})
                if (day != month_end(day) or day in levels or not isfinite(price)
                        or self.units.setdefault(code, unit) != unit):
                    raise ValueError(f"Invalid or duplicate observation for {code} on {day}.")
                # Percentage price returns require positive levels. Leave an explicit gap at any other observation.
                levels[day] = price
        if not self.levels:
            raise ValueError("No commodity observations found.")

    def history_end(self):
        return max(max(levels) for levels in self.levels.values())

    def _lookup(self, request):
        code = request.identifier.strip().upper()
        if code not in self.levels:
            raise HistoryUnavailable("unknown_commodity", f"Choose a supported commodity benchmark ({code or 'no selection'}).")
        return code, self.levels[code]

    def monthly_return_dates(self, request, end):
        _, levels = self._lookup(request)
        return (day for day, price in levels.items()
                if day <= end and price > 0 and levels.get(shift_month_end(day, -1), 0) > 0)

    def history(self, request: AssetRequest, start: date, end: date,
                frequency: str | None = None) -> HistoricalSeries:
        if frequency not in (None, "monthly"):
            raise HistoryUnavailable("unsupported_frequency", "Commodity benchmarks use monthly average prices.")
        code, levels = self._lookup(request)
        first = month_end(start)
        last = month_end(end) if end == month_end(end) else shift_month_end(end, -1)
        if last <= first:
            raise HistoryUnavailable("insufficient_history", "Commodity history requires two completed months.")
        if first < min(levels) or last > max(levels):
            raise HistoryUnavailable("partial_coverage", f"{code} data covers {min(levels)} through {max(levels)}.")
        points = tuple(sorted((day, price) for day, price in levels.items() if first <= day <= last and price > 0))
        if not points or points[0][0] != first or points[-1][0] != last:
            raise HistoryUnavailable("history_gap", f"{code} has a missing or nonpositive price at a requested boundary.")
        return HistoricalSeries(request, "monthly", "price_return", f"{SOURCE} ({code})", points,
                                mapping={"commodity": code, "unit": self.units[code], "observation": "monthly_average"})


def build(data_dir: Path, dependencies: dict) -> CommodityPrices:
    return CommodityPrices(data_dir / DATA_FILE)
