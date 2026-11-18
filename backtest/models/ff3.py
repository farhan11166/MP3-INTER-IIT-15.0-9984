"""Fama–French three-factor calibration and expanding-window evaluation."""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from math import fsum, isfinite, sqrt
from typing import Mapping

SNAPSHOT_VINTAGE = "Supplied snapshot with a configured publication lag; original releases are unavailable."


@dataclass(frozen=True)
class Factors:
    """One month's excess market, size, value and risk-free returns in decimals."""

    market_excess: float
    smb: float
    hml: float
    risk_free: float

    @property
    def exposures(self) -> tuple[float, float, float]:
        return self.market_excess, self.smb, self.hml


@dataclass(frozen=True)
class Fit:
    as_of: date
    training_start: date
    training_end: date
    availability_lag_months: int
    observations: int
    alpha: float
    beta_market: float
    beta_smb: float
    beta_hml: float
    r_squared: float | None
    residual_monthly_std: float
    training_factor_means: Factors
    information_vintage: str = SNAPSHOT_VINTAGE

    def predict(self, factors: Factors) -> float:
        """Predict a monthly simple return with alpha set to zero."""
        return fsum((factors.risk_free, self.beta_market * factors.market_excess,
                     self.beta_smb * factors.smb, self.beta_hml * factors.hml))


@dataclass(frozen=True)
class EvaluationMonth:
    month_end: date
    forecast_as_of: date
    training_end: date
    training_months: int
    forecast_return: float
    actual_return: float
    forecast_balance: float
    actual_balance: float


@dataclass(frozen=True)
class Evaluation:
    observations: tuple[EvaluationMonth, ...]
    availability_lag_months: int
    minimum_months: int
    initial_balance: float
    mean_error: float
    mean_absolute_error: float
    root_mean_squared_error: float
    ending_balance_error: float
    ending_relative_error: float | None
    forecast_max_drawdown: float
    actual_max_drawdown: float
    returns_floored_to_total_loss: int
    information_vintage: str = SNAPSHOT_VINTAGE


def shift_month_end(day: date, months: int = 0) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, monthrange(year, month + 1)[1])


def available_through(as_of: date, lag: int) -> date:
    """Last completed month allowed by a lag measured in calendar months."""
    if not isinstance(lag, int) or isinstance(lag, bool) or lag < 0:
        raise ValueError("Publication lag must be a nonnegative integer number of months")
    completed = shift_month_end(as_of, -1) if as_of < shift_month_end(as_of) else as_of
    return shift_month_end(completed, -lag)


def checked_factor_rows(
    factors: Mapping[date, Factors], cutoff: date,
) -> list[tuple[date, Factors]]:
    rows = []
    for month, values in sorted(factors.items()):
        if month > cutoff:
            break
        if month != shift_month_end(month):
            raise ValueError(f"Factor month must be a calendar month-end: {month}")
        if not all(isfinite(value) for value in (*values.exposures, values.risk_free)):
            raise ValueError(f"Non-finite factor at {month}")
        rows.append((month, values))
    return rows


def _check_return(month: date, value: float) -> None:
    if month != shift_month_end(month):
        raise ValueError(f"Return month must be a calendar month-end: {month}")
    if not isfinite(value) or value < -1:
        raise ValueError(f"Invalid decimal simple return at {month}")


def _check_minimum(minimum_months: int) -> None:
    if not isinstance(minimum_months, int) or minimum_months < 5:
        raise ValueError("A three-factor fit with an intercept needs at least five months")


def _dot(first: list[float], second: list[float]) -> float:
    return fsum(a * b for a, b in zip(first, second))


def _centered_least_squares(columns: tuple[list[float], ...], target: list[float]) -> tuple[float, ...]:
    # QR factorization avoids squaring the condition number with normal equations.
    orthogonal: list[list[float]] = []
    upper = [[0.0] * len(columns) for _ in columns]
    scale = max(sqrt(_dot(col, col)) for col in columns)
    for j, col in enumerate(columns):
        remainder = col[:]
        for i, basis in enumerate(orthogonal):
            upper[i][j] = _dot(basis, remainder)
            remainder = [value - upper[i][j] * direction for value, direction in zip(remainder, basis)]
        upper[j][j] = sqrt(_dot(remainder, remainder))
        if upper[j][j] <= 1e-12 * scale:
            raise ValueError("Factor observations do not span three independent exposures")
        orthogonal.append([value / upper[j][j] for value in remainder])
    coefficients = [_dot(basis, target) for basis in orthogonal]
    for i in reversed(range(len(columns))):
        remaining = fsum(upper[i][j] * coefficients[j] for j in range(i + 1, len(columns)))
        coefficients[i] = (coefficients[i] - remaining) / upper[i][i]
    return tuple(coefficients)


def _fit(
    rows: list[tuple[date, Factors, float]], as_of: date, lag: int, minimum_months: int,
) -> Fit:
    n = len(rows)
    if n < minimum_months:
        raise ValueError(f"Need {minimum_months} aligned training months, found {n}")
    market, smb, hml, rf, excess = zip(*(
        (*values.exposures, values.risk_free, value - values.risk_free) for _, values, value in rows
    ))
    means = Factors(fsum(market) / n, fsum(smb) / n, fsum(hml) / n, fsum(rf) / n)
    target_mean = fsum(excess) / n
    columns = ([v - means.market_excess for v in market], [v - means.smb for v in smb],
               [v - means.hml for v in hml])
    centered_target = [v - target_mean for v in excess]
    beta_market, beta_smb, beta_hml = _centered_least_squares(columns, centered_target)
    alpha = target_mean - fsum((beta_market * means.market_excess, beta_smb * means.smb,
                               beta_hml * means.hml))
    squared_error = fsum((y - fsum((beta_market * m, beta_smb * s, beta_hml * h))) ** 2
                         for y, m, s, h in zip(centered_target, *columns))
    total_squares = _dot(centered_target, centered_target)
    r_squared = 1 - squared_error / total_squares if total_squares else None
    return Fit(as_of, rows[0][0], rows[-1][0], lag, n, alpha, beta_market, beta_smb, beta_hml,
               r_squared, sqrt(squared_error / (n - 4)), means)


def fit_ff3(
    industry_returns: Mapping[date, float], factors: Mapping[date, Factors], *,
    as_of: date | None = None, minimum_months: int = 120, availability_lag_months: int = 0,
) -> Fit:
    """Fit excess industry returns on matching factors, using their decimal monthly values.

    With no cutoff, the latest matched observation supplies the retrospective as-of date.
    The residual standard deviation uses n−4 degrees of freedom for the four fitted terms.
    """
    _check_minimum(minimum_months)
    if as_of is None:
        as_of = max(industry_returns.keys() & factors.keys(), default=None)
        if as_of is None:
            raise ValueError("Industry and factors have no aligned training months")
    cutoff = available_through(as_of, availability_lag_months)
    aligned = []
    for month, values in checked_factor_rows(factors, cutoff):
        if month in industry_returns:
            realized = industry_returns[month]
            _check_return(month, realized)
            aligned.append((month, values, realized))
    return _fit(aligned, as_of, availability_lag_months, minimum_months)


def walk_forward(
    industry_returns: Mapping[date, float], factors: Mapping[date, Factors], *,
    evaluation_start: date | None = None, evaluation_end: date | None = None,
    initial_balance: float = 10_000.0, minimum_months: int = 120,
    availability_lag_months: int = 1,
) -> Evaluation:
    """At each month-end, forecast next month's return using an expanding sample.

    Coefficients and expected factor returns are recalculated from eligible training
    observations. The default lag excludes the latest completed month at each cutoff.
    The supplied snapshot may contain source revisions that original releases lacked.
    """
    _check_minimum(minimum_months)
    if not isfinite(initial_balance) or initial_balance <= 0:
        raise ValueError("Initial balance must be finite and positive")
    if not industry_returns:
        raise ValueError("No industry observations available for walk-forward evaluation")
    end = evaluation_end or max(industry_returns)
    latest_cutoff = available_through(shift_month_end(end, -1), availability_lag_months)
    factor_rows = iter(checked_factor_rows(factors, latest_cutoff))
    next_factor = next(factor_rows, None)
    aligned: list[tuple[date, Factors, float]] = []
    forecasts: list[EvaluationMonth] = []
    actual_balance = forecast_balance = actual_peak = forecast_peak = initial_balance
    actual_drawdown = forecast_drawdown = 0.0
    floored = 0
    for month, actual in sorted(industry_returns.items()):
        if month > end:
            break
        _check_return(month, actual)
        if evaluation_start is not None and month < evaluation_start:
            continue
        as_of = shift_month_end(month, -1)
        cutoff = available_through(as_of, availability_lag_months)
        while next_factor is not None and next_factor[0] <= cutoff:
            training_month, values = next_factor
            if training_month in industry_returns:
                training_return = industry_returns[training_month]
                _check_return(training_month, training_return)
                aligned.append((training_month, values, training_return))
            next_factor = next(factor_rows, None)
        if len(aligned) < minimum_months:
            if evaluation_start is not None:
                raise ValueError(f"Only {len(aligned)} training months available for {month}, need {minimum_months}")
            continue
        if forecasts and month != shift_month_end(forecasts[-1].month_end, 1):
            raise ValueError(f"Walk-forward wealth path has missing observations before {month}")
        fit = _fit(aligned, as_of, availability_lag_months, minimum_months)
        predicted = fit.predict(fit.training_factor_means)
        if predicted < -1:
            floored += 1
            predicted = -1.0
        actual_balance *= 1 + actual
        forecast_balance *= 1 + predicted
        actual_peak = max(actual_peak, actual_balance)
        forecast_peak = max(forecast_peak, forecast_balance)
        actual_drawdown = max(actual_drawdown, 1 - actual_balance / actual_peak)
        forecast_drawdown = max(forecast_drawdown, 1 - forecast_balance / forecast_peak)
        forecasts.append(EvaluationMonth(month, as_of, fit.training_end, fit.observations, predicted, actual,
                                         forecast_balance, actual_balance))
    if not forecasts:
        raise ValueError("No eligible holdout months after applying the cutoff and training minimum")
    first = shift_month_end(evaluation_start) if evaluation_start is not None else forecasts[0].month_end
    last = available_through(end, 0)
    if first != forecasts[0].month_end or last != forecasts[-1].month_end:
        raise ValueError("Walk-forward results do not cover the requested evaluation dates")
    errors = [item.forecast_return - item.actual_return for item in forecasts]
    n = len(errors)
    error = forecast_balance - actual_balance
    return Evaluation(tuple(forecasts), availability_lag_months, minimum_months, initial_balance,
                      fsum(errors) / n, fsum(abs(v) for v in errors) / n,
                      sqrt(fsum(v * v for v in errors) / n), error,
                      error / actual_balance if actual_balance else None,
                      forecast_drawdown, actual_drawdown, floored)
