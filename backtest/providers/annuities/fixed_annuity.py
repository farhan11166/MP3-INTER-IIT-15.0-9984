"""Fixed annuity: the contract value compounding at its guaranteed rate, with no market data.

The request's identifier carries the rate, written FIXED:RATE (for example FIXED:0.04). The value grows by
(1 + rate)^(1/12) every month from the first date of the replay (the contract start). Fees (contract fee,
advisory fee) are charged by the backtest engine, not here. The rate is the guaranteed rate for the term; a replay
longer than the term assumes the contract is renewed at the same rate.
"""
from __future__ import annotations

from datetime import date, timedelta

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end


def parse_rate(identifier: str) -> float:
    try:
        label, text = (identifier or "").split(":")
        rate = float(text)
        if label.strip().upper() != "FIXED" or not -0.5 < rate < 1.0:
            raise ValueError
    except ValueError:
        raise HistoryUnavailable("invalid_terms", "A fixed annuity needs its guaranteed rate, written FIXED:RATE, "
                                 "for example FIXED:0.04.") from None
    return rate


def _month_ends(first: date, last: date):
    day = month_end(first)
    while day <= last:
        yield day
        day = month_end(date(day.year + day.month // 12, day.month % 12 + 1, 1))


class FixedAnnuity:
    def history_end(self) -> date:
        return date.max  # no data file: it never limits the shared range

    def monthly_return_dates(self, request: AssetRequest, end: date):
        parse_rate(request.identifier)
        return _month_ends(date(1900, 1, 31), end)

    def history(self, request: AssetRequest, start: date, end: date, frequency: str | None = None) -> HistoricalSeries:
        rate = parse_rate(request.identifier)
        if frequency not in (None, "monthly"):
            raise HistoryUnavailable("unsupported_frequency", "A fixed annuity is replayed month by month.")
        last = end if end == month_end(end) else end.replace(day=1) - timedelta(days=1)  # finished months only
        value, points, step = 100.0, [], (1 + rate) ** (1 / 12)
        for i, day in enumerate(_month_ends(start, last)):
            points.append((day, value if i == 0 else value * step))
            value = points[-1][1]
        return HistoricalSeries(request, "monthly", "total_return",
                                f"contract: guaranteed {rate:.2%} a year, compounded monthly", tuple(points))


def build(data_dir, dependencies: dict) -> FixedAnnuity:
    return FixedAnnuity()
