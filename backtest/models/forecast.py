"""Simulate equity forecasts from shared, dated monthly market scenarios."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import exp, expm1, fsum, isfinite, log1p, sqrt
from random import Random
from typing import Mapping

from .ff3 import SNAPSHOT_VINTAGE, Factors, Fit, available_through, checked_factor_rows, shift_month_end

EXPLICIT_MONTHS = 60


@dataclass(frozen=True)
class ScenarioSet:
    as_of: date
    availability_lag_months: int
    calibration_start: date
    calibration_end: date
    calibration_months: int
    months: int
    block_months: int
    seed: int
    factor_paths: tuple[tuple[Factors, ...], ...]
    benchmark_basis: str | None
    benchmark_growth_paths: tuple[tuple[float, ...], ...] | None
    benchmark_sample_mean_growth: float | None


@dataclass(frozen=True)
class Forecast:
    as_of: date
    month_ends: tuple[date, ...]
    monthly_returns: tuple[tuple[float, ...], ...]
    calibration_start: date
    calibration_end: date
    calibration_months: int
    availability_lag_months: int
    block_months: int
    explicit_months: int
    taper_months: int | None
    benchmark_annual_return: float | None
    benchmark_basis: str | None
    benchmark_simulation: str | None
    concentration_annual_volatility: float
    concentration_key: str | None
    returns_floored_to_total_loss: int
    seed: int
    projected_alpha: float = 0.0
    residual_simulation: str = "Industry regression residual is measured in the fit and is excluded from simulation."
    information_vintage: str = SNAPSHOT_VINTAGE

    def balances(self, initial_balance: float) -> tuple[tuple[float, ...], ...]:
        """Compound each path and include its opening balance as the first value."""
        if not isfinite(initial_balance) or initial_balance < 0:
            raise ValueError("Initial balance must be finite and nonnegative")
        paths = []
        for returns in self.monthly_returns:
            values = [initial_balance]
            for monthly_return in returns:
                values.append(values[-1] * (1 + monthly_return))
            paths.append(tuple(values))
        return tuple(paths)


def build_scenarios(
    factors: Mapping[date, Factors], *, as_of: date, months: int, paths: int,
    seed: int = 7, block_months: int = 12, availability_lag_months: int = 0,
    calibration_start: date | None = None,
    benchmark_returns: Mapping[date, float] | None = None, benchmark_basis: str | None = None,
) -> ScenarioSet:
    """Circular fixed-length block bootstrap of joint factor observations.

    Optional benchmark shocks are sampled from exactly the same rows and therefore
    use the overlap of the benchmark and factor histories. Each CI and PI holding
    should be given the same ScenarioSet for a common market path.
    Use the shared training start when comparing fitted holdings.
    """
    for name, value in (("months", months), ("paths", paths), ("block months", block_months)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ValueError(f"Number of {name} must be a positive integer")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("Scenario seed must be an integer")
    cutoff = available_through(as_of, availability_lag_months)
    rows = checked_factor_rows(factors, cutoff)
    if calibration_start is not None:
        rows = [(month, values) for month, values in rows if month >= calibration_start]
    benchmark_growth: list[float] | None = None
    if benchmark_returns is not None:
        if not benchmark_basis or not benchmark_basis.strip():
            raise ValueError("Benchmark history needs an explicit return basis")
        benchmark_basis = benchmark_basis.strip()
        for month, value in benchmark_returns.items():
            if month <= cutoff and (month != shift_month_end(month) or not isfinite(value) or value < -1):
                raise ValueError(f"Invalid monthly benchmark decimal return at {month}")
        rows = [(month, observed) for month, observed in rows if month in benchmark_returns]
        benchmark_growth = [1 + benchmark_returns[month] for month, _ in rows]
        if benchmark_growth and not any(benchmark_growth):
            raise ValueError("Benchmark history must contain a positive growth factor")
    elif benchmark_basis is not None:
        raise ValueError("A sampled benchmark basis requires dated benchmark returns")
    if len(rows) < block_months:
        raise ValueError(f"A {block_months}-month block needs at least {block_months} observations, found {len(rows)}")
    for (prior, _), (current, _) in zip(rows, rows[1:]):
        if current != shift_month_end(prior, 1):
            raise ValueError(f"Scenario calibration series has a missing month before {current}")
    rng = Random(seed)
    factor_paths: list[tuple[Factors, ...]] = []
    benchmark_paths: list[tuple[float, ...]] = []
    for _ in range(paths):
        indices = []
        for block_start in range(0, months, block_months):
            sample_start = rng.randrange(len(rows))
            block_length = min(block_months, months - block_start)
            indices.extend((sample_start + step) % len(rows) for step in range(block_length))
        factor_paths.append(tuple(rows[i][1] for i in indices))
        if benchmark_growth is not None:
            benchmark_paths.append(tuple(benchmark_growth[i] for i in indices))
    return ScenarioSet(
        as_of, availability_lag_months, rows[0][0], rows[-1][0], len(rows), months, block_months, seed,
        tuple(factor_paths), benchmark_basis,
        tuple(benchmark_paths) if benchmark_growth is not None else None,
        fsum(benchmark_growth) / len(benchmark_growth) if benchmark_growth is not None else None,
    )


def forecast(
    fit: Fit, scenarios: ScenarioSet, *, benchmark_annual_return: float | None = None,
    benchmark_basis: str | None = None, taper_months: int | None = None,
    concentration_annual_volatility: float = 0.0, concentration_key: str | None = None,
) -> Forecast:
    """Forecast with zero alpha, an optional benchmark taper and stock concentration.

    Months 1–60 use fitted factor exposures. Starting at month 61, the benchmark
    weight rises by 1/taper_months per month. Its geometric annual return assumption
    implies a monthly target gross return. When paired benchmark history is supplied,
    the sampled benchmark gross returns are scaled to that target's monthly mean.
    Otherwise the agreed benchmark rate is used as a deterministic monthly return.

    The optional concentration input is annualized log volatility. Independent
    normal shocks for the same key are shared across CI and PI paths. Multiplying gross
    returns by exp(sigma*z - sigma²/2) keeps the conditional expected gross return
    unchanged. A linear return below −100% is recorded and floored at a total loss.
    """
    if (fit.as_of, fit.availability_lag_months) != (scenarios.as_of, scenarios.availability_lag_months):
        raise ValueError("The factor fit and scenarios must share the same cutoff and publication lag")
    if not isfinite(concentration_annual_volatility) or concentration_annual_volatility < 0:
        raise ValueError("Stock concentration volatility must be finite and nonnegative")
    concentration_key = concentration_key.strip().upper() if concentration_key is not None else None
    if concentration_annual_volatility and not concentration_key:
        raise ValueError("Positive concentration volatility requires a stock-specific key")
    if scenarios.months > EXPLICIT_MONTHS and (
        benchmark_annual_return is None or not benchmark_basis or taper_months is None
    ):
        raise ValueError("Horizons beyond 60 months require a benchmark annual return, return basis and taper length")
    if benchmark_basis is not None:
        benchmark_basis = benchmark_basis.strip()
        if not benchmark_basis:
            raise ValueError("Benchmark basis cannot be blank")
    if benchmark_annual_return is not None and (
        not isfinite(benchmark_annual_return) or benchmark_annual_return <= -1
    ):
        raise ValueError("Benchmark annual return must be finite and greater than -100%")
    if taper_months is not None and (not isinstance(taper_months, int) or isinstance(taper_months, bool) or taper_months < 1):
        raise ValueError("Taper length must be a positive integer number of months")
    if scenarios.months > EXPLICIT_MONTHS and scenarios.benchmark_basis is not None and benchmark_basis != scenarios.benchmark_basis:
        raise ValueError("Benchmark return basis must match the sampled benchmark series")
    benchmark_target = 1 + expm1(log1p(benchmark_annual_return) / 12) if benchmark_annual_return is not None else None
    sigma_monthly = concentration_annual_volatility / sqrt(12)
    stock_rng = Random(f"{scenarios.seed}:{concentration_key}") if sigma_monthly and concentration_key else None
    paths = []
    floored = 0
    for path_index, factor_path in enumerate(scenarios.factor_paths):
        returns = []
        for month_index, vector in enumerate(factor_path, start=1):
            gross = 1 + fit.predict(vector)
            if month_index > EXPLICIT_MONTHS:
                # The input checks above guarantee a complete taper configuration here.
                assert taper_months is not None and benchmark_target is not None
                weight = min(1, (month_index - EXPLICIT_MONTHS) / taper_months)
                benchmark_gross = benchmark_target
                if scenarios.benchmark_growth_paths is not None and scenarios.benchmark_sample_mean_growth is not None:
                    sampled = scenarios.benchmark_growth_paths[path_index][month_index - 1]
                    benchmark_gross *= sampled / scenarios.benchmark_sample_mean_growth
                gross = (1 - weight) * gross + weight * benchmark_gross
            if gross < 0:
                floored += 1
                gross = 0.0
            if stock_rng is not None:
                shock = stock_rng.gauss(0.0, 1.0)
                gross *= exp(sigma_monthly * (shock - 0.5 * sigma_monthly))
            returns.append(gross - 1)
        paths.append(tuple(returns))
    benchmark_simulation = None
    if scenarios.months > EXPLICIT_MONTHS:
        benchmark_simulation = "paired history rescaled to target" if scenarios.benchmark_growth_paths is not None else "constant rate"
    return Forecast(
        scenarios.as_of, tuple(shift_month_end(scenarios.as_of, month) for month in range(1, scenarios.months + 1)),
        tuple(paths), scenarios.calibration_start, scenarios.calibration_end, scenarios.calibration_months,
        scenarios.availability_lag_months, scenarios.block_months, min(EXPLICIT_MONTHS, scenarios.months),
        taper_months, benchmark_annual_return, benchmark_basis, benchmark_simulation,
        concentration_annual_volatility, concentration_key, floored, scenarios.seed,
    )
