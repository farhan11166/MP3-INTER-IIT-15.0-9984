"""Interface between historical data providers and the shared engine."""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Protocol


def month_end(day: date) -> date:
    return day.replace(day=monthrange(day.year, day.month)[1])


@dataclass(frozen=True)
class AssetRequest:
    kind: str
    identifier: str
    mode: str = "observed"
    confirmed_us_common_stock: bool = False


class HistoryUnavailable(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class HistoricalSeries:
    request: AssetRequest
    frequency: str
    return_basis: str
    source: str
    points: tuple[tuple[date, float], ...]
    mapping: dict | None = None
    evidence: dict[date, dict] | None = None

    def __post_init__(self) -> None:
        if self.frequency not in {"daily", "monthly", "annual"} or self.return_basis not in {"price_return", "total_return"}:
            raise ValueError("Unsupported observation frequency or return basis")
        if len(self.points) < 2:
            raise HistoryUnavailable("insufficient_history", "At least two valuation dates are needed.")
        if any(not isfinite(value) or value <= 0 for _, value in self.points):
            raise ValueError("Historical levels must be finite and positive")
        for (before, _), (after, _) in zip(self.points, self.points[1:]):
            if before >= after:
                raise ValueError("Historical dates must increase strictly")
            if self.frequency == "monthly" and (
                before != month_end(before) or after != month_end(after)
                or (after.year - before.year) * 12 + after.month - before.month != 1
            ):
                raise HistoryUnavailable("history_gap", "Monthly history needs consecutive calendar month ends.")
            if self.frequency == "annual" and (
                (before.month, before.day) != (12, 31) or (after.month, after.day) != (12, 31)
                or after.year != before.year + 1
            ):
                raise HistoryUnavailable("history_gap", "Annual history needs consecutive calendar year ends.")

    @property
    def periods_per_year(self) -> int:
        return {"daily": 252, "monthly": 12, "annual": 1}[self.frequency]


class Provider(Protocol):
    def history(self, request: AssetRequest, start: date, end: date,
                frequency: str | None = None) -> HistoricalSeries: ...
