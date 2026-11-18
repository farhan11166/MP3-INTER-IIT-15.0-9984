"""S&P 500 on a total-return basis, for portfolios that also hold dividend- or interest-paying assets.

The S&P 500 file is a price index: it leaves out dividends, about 2% a year. Funds, industries and T-bills are
total return, and the engine will not add the two kinds together. This provider adds the dividends back:

    month return = price return of the month (month-end closes, the same file as SP500_INDEX)
                   + the dividend yield of the previous month / 12                 (data/sp500-dividend-yield.csv)

So the shape of the series (volatility, crashes, drawdowns) is the S&P 500's own. The dividend part is an
approximation: dividends arrive in quarterly lumps and the yield is trailing, so dividing by 12 smooths them; it
matches the long-run level, not the exact month. Coverage follows the S&P 500 price file (1990 onward).
The engine uses it only when an S&P 500 holding sits beside total-return holdings (engine.load_histories).
"""

from __future__ import annotations

import csv
from datetime import date, datetime
from math import isfinite
from pathlib import Path

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end

SOURCE = ("S&P 500 total return: price index (data/S&P_500_Historical_Data.csv) plus monthly dividend yield / 12 "
          "(data/sp500-dividend-yield.csv)")


class SP500TotalReturn:
    def __init__(self, index, yield_path: Path):
        self._index = index  # the SP500_INDEX provider
        self._yield: dict[date, float] = {}
        with yield_path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                value = float(row["dividend_yield"]) / 100.0
                if not isfinite(value) or value < 0:
                    raise ValueError(f"Invalid dividend yield for {row['date']}")
                self._yield[month_end(datetime.strptime(row["date"], "%Y-%m-%d").date())] = value
        if not self._yield:
            raise ValueError("The dividend yield file is empty")

    def history_end(self) -> date:
        return self._index.history_end()

    def monthly_return_dates(self, request: AssetRequest, end: date):
        return self._index.monthly_return_dates(request, end)

    def history(self, request: AssetRequest, start: date, end: date,
                frequency: str | None = None) -> HistoricalSeries:
        if request.identifier.strip().upper() != "SP500":
            raise HistoryUnavailable("unknown_index", "Use SP500 for the S&P 500.")
        if frequency not in (None, "monthly"):
            raise HistoryUnavailable("unsupported_frequency", "The S&P 500 total return is monthly.")
        price = self._index.history(AssetRequest("SP500_INDEX", "SP500"), start, end, "monthly")
        level, points = 1.0, [(price.points[0][0], 1.0)]
        for (before, p0), (after, p1) in zip(price.points, price.points[1:]):
            dividend = self._yield.get(before)  # the previous month's yield, known at the start of the month
            if dividend is None:
                raise HistoryUnavailable("partial_coverage", f"The dividend yield file has no value for {before:%Y-%m}.")
            level *= p1 / p0 + dividend / 12
            points.append((after, level))
        return HistoricalSeries(request, "monthly", "total_return", SOURCE, tuple(points),
                                mapping={"price": "S&P 500 price index, month-end closes",
                                         "dividends": "previous month's dividend yield / 12, added to each month (approximation)"})


def build(data_dir: Path, dependencies: dict) -> SP500TotalReturn:
    return SP500TotalReturn(dependencies["SP500_INDEX"], data_dir / "sp500-dividend-yield.csv")
