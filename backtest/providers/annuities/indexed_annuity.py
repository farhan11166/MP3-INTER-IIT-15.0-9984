"""Indexed annuity: the contract value, credited once a year on an index with a cap, floor and participation rate.

The request's identifier carries the terms, written INDEX:CAP:FLOOR:PARTICIPATION (for example
SP500:0.06:0:1), where INDEX is SP500, DJIA, NASDAQ or RUSSELL2000. The replay's first date is the contract's
anniversary date. Fees (contract fee, advisory fee) are charged by the backtest engine, not here.
"""
from __future__ import annotations

from datetime import date

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable
from backtest.engine import INDEX_IDENTIFIERS

from .crediting import credited_levels

KIND_OF = {name: kind for kind, name in INDEX_IDENTIFIERS.items()}
DEFAULT_TERMS = {"index": "SP500", "cap": 0.06, "floor": 0.0, "participation": 1.0}


def terms_text(index: str = "SP500", cap: float = 0.06, floor: float = 0.0, participation: float = 1.0) -> str:
    return f"{index}:{cap}:{floor}:{participation}"


def parse_terms(identifier: str) -> dict:
    parts = (identifier or "").split(":")
    try:
        index, cap, floor, participation = parts[0].strip().upper(), *(float(p) for p in parts[1:4])
        if len(parts) != 4 or index not in KIND_OF or cap < floor or participation < 0:
            raise ValueError
    except ValueError:
        raise HistoryUnavailable("invalid_terms", "Indexed annuity terms must be INDEX:CAP:FLOOR:PARTICIPATION, "
                                 "for example SP500:0.06:0:1 (INDEX is SP500, DJIA, NASDAQ or RUSSELL2000; the cap "
                                 "must be at least the floor).") from None
    return {"index": index, "cap": cap, "floor": floor, "participation": participation}


class IndexedAnnuity:
    def __init__(self, indexes: dict):
        self.indexes = indexes  # index kind -> its provider

    def _underlying(self, terms: dict):
        return self.indexes[KIND_OF[terms["index"]]], AssetRequest(KIND_OF[terms["index"]], terms["index"])

    def history_end(self) -> date:
        return min(provider.history_end() for provider in self.indexes.values())

    def monthly_return_dates(self, request: AssetRequest, end: date):
        provider, underlying = self._underlying(parse_terms(request.identifier))
        return provider.monthly_return_dates(underlying, end)

    def history(self, request: AssetRequest, start: date, end: date, frequency: str | None = None) -> HistoricalSeries:
        terms = parse_terms(request.identifier)
        if frequency not in (None, "monthly"):
            raise HistoryUnavailable("unsupported_frequency", "An indexed annuity is replayed month by month.")
        provider, underlying = self._underlying(terms)
        index = provider.history(underlying, start, end, "monthly")
        points = tuple(credited_levels(list(index.points), terms["cap"], terms["floor"], terms["participation"]))
        source = (f"{index.source}, credited yearly: cap {terms['cap']:.2%}, floor {terms['floor']:.2%}, "
                  f"participation {terms['participation']:.0%}")
        return HistoricalSeries(request, "monthly", "total_return", source, points)


def build(data_dir, dependencies: dict) -> IndexedAnnuity:
    return IndexedAnnuity(dependencies)
