from datetime import date
from random import Random

import pytest

from backtest.models.ff3 import Factors, fit_ff3, shift_month_end, walk_forward
from backtest.models.forecast import build_scenarios, forecast


def model_data(months=36):
    rng = Random(6)
    factors = {}
    returns = {}
    for i in range(months):
        month = shift_month_end(date(2019, 1, 31), i)
        m, s, h = (rng.uniform(-0.08, 0.08) for _ in range(3))
        factors[month] = Factors(m, s, h, 0.002)
        returns[month] = 0.002 + 0.001 + 1.2 * m - 0.4 * s + 0.5 * h
    return returns, factors


def test_fit_recovers_known_coefficients_with_as_of_lag():
    returns, factors = model_data()
    fit = fit_ff3(returns, factors, as_of=date(2020, 8, 15), minimum_months=8, availability_lag_months=1)

    assert fit.training_start == date(2019, 1, 31)
    assert fit.training_end == date(2020, 6, 30)
    assert fit.observations == 18
    assert (fit.alpha, fit.beta_market, fit.beta_smb, fit.beta_hml) == pytest.approx((0.001, 1.2, -0.4, 0.5))
    assert fit.r_squared == pytest.approx(1.0)
    assert fit.residual_monthly_std == pytest.approx(0.0)
    assert fit.predict(Factors(0, 0, 0, 0.002)) == pytest.approx(0.002)


def test_walk_forward_excludes_holdout_and_unreleased_factors():
    returns, factors = model_data()
    target = date(2020, 1, 31)
    options = dict(evaluation_start=target, evaluation_end=target, minimum_months=8)
    baseline = walk_forward(returns, factors, **options).observations[0]
    changed_factors = {**factors, date(2019, 12, 31): Factors(9, 9, 9, 9), target: Factors(9, 9, 9, 9)}
    changed_returns = {**returns, date(2019, 12, 31): 0.6, target: 0.7}
    evaluation = walk_forward(changed_returns, changed_factors, **options)
    changed = evaluation.observations[0]

    assert changed.forecast_as_of == date(2019, 12, 31)
    assert changed.training_end == date(2019, 11, 30)
    assert baseline.forecast_return == changed.forecast_return
    assert changed.actual_balance == pytest.approx(17_000.0)
    assert evaluation.mean_absolute_error == pytest.approx(abs(changed.forecast_return - 0.7))


def test_benchmark_taper_resamples_paired_shocks_and_keeps_stock_concentration():
    returns, factors = model_data()
    as_of = max(returns)
    fit = fit_ff3(returns, factors, as_of=as_of, minimum_months=8)
    benchmark = {month: v.market_excess for month, v in factors.items()}
    calibration_start = date(2020, 1, 31)
    kwargs = dict(as_of=as_of, months=64, paths=3, calibration_start=calibration_start,
                  benchmark_returns=benchmark, benchmark_basis="price-only")
    scenarios = build_scenarios(factors, **kwargs)
    assert scenarios == build_scenarios(factors, **kwargs)
    assert scenarios.calibration_start == calibration_start
    assert scenarios.calibration_months == 24
    assert scenarios.benchmark_growth_paths is not None
    assert scenarios.benchmark_sample_mean_growth is not None
    with pytest.raises(ValueError, match="Horizons beyond 60 months"):
        forecast(fit, scenarios)
    options = dict(benchmark_annual_return=0.06, benchmark_basis="price-only", taper_months=2)
    industry = forecast(fit, scenarios, **options)
    stock = forecast(fit, scenarios, **options, concentration_annual_volatility=0.3, concentration_key="MSFT")
    same_stock = forecast(fit, scenarios, **options, concentration_annual_volatility=0.3, concentration_key="msft")

    assert industry.monthly_returns[0][59] == pytest.approx(fit.predict(scenarios.factor_paths[0][59]))
    for month_index in (60, 61):
        factor = scenarios.factor_paths[0][month_index]
        benchmark_growth = ((1.06 ** (1 / 12)) * (1 + factor.market_excess)
                            / scenarios.benchmark_sample_mean_growth)
        weight = (month_index - 59) / 2
        blended_return = (1 - weight) * fit.predict(factor) + weight * (benchmark_growth - 1)
        assert industry.monthly_returns[0][month_index] == pytest.approx(blended_return)
    assert stock.monthly_returns == same_stock.monthly_returns
    assert stock.monthly_returns[0][61] != industry.monthly_returns[0][61]
    assert len(stock.balances(10_000)[0]) == 65


def test_negative_linear_gross_return_is_floored_and_reported():
    returns, factors = model_data()
    fit = fit_ff3(returns, factors, minimum_months=8)
    stress = {month: Factors(-1.5, 0, 0, 0) for month in factors}
    result = forecast(fit, build_scenarios(stress, as_of=fit.as_of, months=3, paths=2))

    assert result.returns_floored_to_total_loss == 6
    assert result.monthly_returns == ((-1, -1, -1), (-1, -1, -1))
    assert result.balances(10_000)[0] == (10_000, 0, 0, 0)
