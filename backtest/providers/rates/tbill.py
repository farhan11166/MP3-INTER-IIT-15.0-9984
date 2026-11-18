"""Monthly total-return history of holding 1-year T-bill paper, from data/TBill.csv (FRED DGS1, yearly, in %).

Each year's yield compounds smoothly over that year's twelve months, so the level at December 31 equals the product
of (1 + yield) over the years, and the months in between follow the same year's rate. Used for the TREASURY and
MONEY_MARKET kinds. The yield is interest only, so the basis is total return and it can be replayed beside funds
and industries (not beside the S&P 500 price index, which the engine keeps on a separate basis).
The same file and rate model drive the forecast in core/tbill.py.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end
from backtest.sources.french import shift_month_end
from core.tbill import model

SOURCE = "FRED DGS1 / data/TBill.csv / yearly 1-year Treasury yield, compounded monthly"
IDENTIFIERS = ("", "TBILL", "1Y", "DGS1")


class TBillProvider:
    def __init__(self, path: Path):
        years, rates, *_ = model(path)
        level = 1.0
        self._levels: dict[date, float] = {date(years[0] - 1, 12, 31): level}
        for year, rate in zip(years, (float(r) for r in rates)):
            start = level
            for month in range(1, 13):
                self._levels[month_end(date(year, month, 1))] = start * (1 + rate) ** (month / 12)
            level = start * (1 + rate)
        last = shift_month_end(date.today().replace(day=1), -1)  # the last completed month: later ones would be invented
        self._levels = {day: value for day, value in self._levels.items() if day <= last}

    def history_end(self) -> date:
        return max(self._levels)

    def monthly_return_dates(self, request: AssetRequest, end: date):
        return (day for day in self._levels if shift_month_end(day, -1) in self._levels)

    def history(self, request: AssetRequest, start: date, end: date,
                frequency: str | None = None) -> HistoricalSeries:
        if request.identifier.strip().upper() not in IDENTIFIERS:
            raise HistoryUnavailable("unknown_identifier", f"{request.kind} follows the 1-year T-bill yield and takes "
                                     "no ticker. To use a named fund, choose Mutual fund or ETF.")
        if frequency not in (None, "monthly"):
            raise HistoryUnavailable("unsupported_frequency", "The T-bill history is monthly.")
        base, last = month_end(start), month_end(end)
        if last > end:
            last = shift_month_end(last, -1)
        if last <= base:
            raise HistoryUnavailable("insufficient_history", "The period must contain two completed month ends")
        if base < min(self._levels) or last > max(self._levels):
            raise HistoryUnavailable("partial_coverage", f"T-bill data covers {min(self._levels)} through {max(self._levels)}.")
        points = tuple((day, level) for day, level in self._levels.items() if base <= day <= last)
        return HistoricalSeries(request, "monthly", "total_return", SOURCE, points,
                                mapping={"series": "DGS1", "method": "each year's yield compounds over its months"})


def build(data_dir: Path, dependencies: dict) -> TBillProvider:
    return TBillProvider(data_dir / "TBill.csv")
