"""Observed monthly total returns for Fama–French industry portfolios."""

from __future__ import annotations

from datetime import date
from functools import cached_property
from pathlib import Path

from backtest.contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end
from backtest.sources.french import (
    FACTOR_FILE,
    INDUSTRY_FILE,
    SIC_FILE,
    read_factors,
    read_industry_returns,
    read_sic_definitions,
    shift_month_end,
)

SOURCE_NAME = f"Kenneth R. French Data Library / {INDUSTRY_FILE} / Monthly value-weighted returns"


class IndustryProvider:
    def __init__(self, data_dir: Path):
        self._data_dir = data_dir / "equity"

    @cached_property
    def _definitions(self) -> tuple[dict[str, str], dict[str, str]]:
        return read_sic_definitions(self._data_dir / SIC_FILE)

    @cached_property
    def _industry_returns(self) -> dict[date, tuple[float | None, ...]]:
        return read_industry_returns(self._data_dir / INDUSTRY_FILE, tuple(self._definitions[0]))

    @cached_property
    def _factor_returns(self) -> dict[date, tuple[float, float, float, float]]:
        return read_factors(self._data_dir / FACTOR_FILE)

    def industries(self) -> dict[str, str]:
        return dict(self._definitions[0])

    def classify_sic(self, sic: str) -> str | None:
        return self._definitions[1].get(sic)

    def resolve_industry(self, identifier: str) -> str:
        normalized = identifier.strip().casefold()
        for industry in self._definitions[0]:
            if industry.casefold() == normalized:
                return industry
        raise HistoryUnavailable("unknown_industry", f"Unknown Fama–French industry code {identifier!r}")

    def returns(self, identifier: str) -> dict[date, float | None]:
        industry = self.resolve_industry(identifier)
        column = tuple(self._definitions[0]).index(industry)
        return {day: row[column] for day, row in self._industry_returns.items()}

    def factors(self) -> dict[date, tuple[float, float, float, float]]:
        return dict(self._factor_returns)

    def history_end(self) -> date:
        return next(reversed(self._industry_returns))

    def monthly_return_dates(self, request: AssetRequest, end: date):
        return (day for day, value in self.returns(request.identifier).items() if value is not None)

    def history(
        self, request: AssetRequest, start: date, end: date, frequency: str | None = None
    ) -> HistoricalSeries:
        if request.mode != "observed":
            raise HistoryUnavailable("unsupported_mode", "Industry replay requires observed mode")
        if frequency not in (None, "monthly"):
            raise HistoryUnavailable("unsupported_frequency", "The FF49 industry snapshot is monthly")
        if end < start:
            raise HistoryUnavailable("invalid_date_range", "The end date must follow the start date")

        industry = self.resolve_industry(request.identifier)
        returns = self.returns(industry)
        base = month_end(start)
        last = month_end(end)
        if last > end:
            last = shift_month_end(last, -1)
        if last <= base:
            raise HistoryUnavailable("insufficient_history", "The period must contain two completed month ends")
        if base < shift_month_end(next(iter(returns)), -1) or last > next(reversed(returns)):
            raise HistoryUnavailable(
                "partial_coverage", f"The FF49 snapshot lacks monthly returns for the requested {base} to {last} span"
            )

        wealth = 1.0
        points = [(base, wealth)]
        observation = shift_month_end(base, 1)
        while observation <= last:
            monthly_return = returns.get(observation)
            if monthly_return is None:
                raise HistoryUnavailable(
                    "history_gap", f"{industry} has no reported return for {observation:%Y-%m}"
                )
            wealth *= 1 + monthly_return
            points.append((observation, wealth))
            observation = shift_month_end(observation, 1)
        return HistoricalSeries(
            request=request,
            frequency="monthly",
            return_basis="total_return",
            source=SOURCE_NAME,
            points=tuple(points),
            mapping={"industry": industry, "industry_name": self._definitions[0][industry]},
        )


def build(data_dir: Path, dependencies: dict) -> IndustryProvider:
    return IndustryProvider(data_dir)
