"""Data and model integration for industry fits and equity scenarios."""

from dataclasses import asdict, fields
from datetime import date
from math import isfinite

from .contracts import AssetRequest, HistoryUnavailable
from .models.ff3 import Factors, fit_ff3, shift_month_end, walk_forward
from .models.forecast import EXPLICIT_MONTHS, build_scenarios, forecast
from .registry import Registry
from .workflow import asset_from_data, positive_amount, unavailable


def _number(data: dict, key: str, default=None):
    value = data.get(key, default)
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value)):
        raise ValueError(f"{key} must be a finite number")
    return value


def _integer(data: dict, key: str, default: int | None, low: int, high: int) -> int | None:
    value = data.get(key, default)
    if value is not None and (type(value) is not int or not low <= value <= high):
        raise ValueError(f"{key} must be an integer between {low} and {high}")
    return value


def _inputs(market: Registry, asset: AssetRequest):
    if asset.kind == "LISTED_EQUITY" and asset.mode == "industry_proxy":
        mapping = market.provider(asset.kind).resolve(asset)
    elif asset.kind == "FF49_INDUSTRY" and asset.mode == "observed":
        mapping = None
    else:
        raise HistoryUnavailable("model_unsupported", "The FF3 model needs an FF49 industry or an explicit listed-stock proxy.")
    provider = market.provider("FF49_INDUSTRY")
    identifier = mapping["industry"] if mapping else asset.identifier
    try:
        returns = {month: value for month, value in provider.returns(identifier).items() if value is not None}
        factors = {month: Factors(*values) for month, values in provider.factors().items()}
    except FileNotFoundError as error:
        raise HistoryUnavailable("data_missing", "FF3 needs the local F-F_Research_Data_Factors.csv snapshot.") from error
    return mapping, returns, factors


def _fit_request(data: dict, market: Registry, asset: AssetRequest):
    as_of = date.fromisoformat(data["as_of"]) if data.get("as_of") else date.today()
    minimum = _integer(data, "minimum_months", 120, 12, 1200)
    lag = _integer(data, "availability_lag_months", 1, 0, 12)
    if minimum is None or lag is None:
        raise ValueError("minimum_months and availability_lag_months cannot be null")
    mapping, returns, factors = _inputs(market, asset)
    fit = fit_ff3(returns, factors, as_of=as_of, minimum_months=minimum, availability_lag_months=lag)
    return mapping, fit, returns, factors, minimum


def model_report(data: dict, market: Registry) -> dict:
    asset = asset_from_data(data.get("asset"))
    try:
        mapping, fit, returns, factors, minimum = _fit_request(data, market, asset)
    except HistoryUnavailable as error:
        return unavailable(asset, error)
    end = min(shift_month_end(fit.as_of, -int(fit.as_of != shift_month_end(fit.as_of))), max(returns))
    start = date.fromisoformat(data["evaluation_start"]) if data.get("evaluation_start") else shift_month_end(end, -119)
    evaluation = walk_forward(returns, factors, evaluation_start=start, evaluation_end=end,
                              minimum_months=minimum, availability_lag_months=fit.availability_lag_months)
    summary = {field.name: getattr(evaluation, field.name) for field in fields(evaluation) if field.name != "observations"}
    return {"status": "ok", "asset": asdict(asset), "mapping": mapping, "fit": asdict(fit),
            "evaluation": {**summary, "observations": len(evaluation.observations),
                           "path": [asdict(observation) for observation in evaluation.observations]},
            "return_units": "decimal"}


def equity_forecast(data: dict, market: Registry) -> dict:
    asset = asset_from_data(data.get("asset"))
    comparison = asset_from_data(data["comparison"]) if data.get("comparison") is not None else None
    amount = positive_amount(data.get("amount", 10_000))
    years = _integer(data, "years", 5, 1, 72)
    paths = _integer(data, "paths", 250, 2, 1500)
    seed = _integer(data, "seed", 7, 0, 2**32 - 1)
    taper = _integer(data, "taper_months", None, 1, 600)
    rate = _number(data, "benchmark_annual_return")
    basis = data.get("benchmark_basis")
    concentration = _number(data, "concentration_annual_volatility", 0.0)
    comparison_concentration = _number(data, "comparison_concentration_annual_volatility", 0.0)
    current_age = _integer(data, "current_age", None, 18, 100)
    if any(value is None for value in (years, paths, seed, concentration, comparison_concentration)):
        raise ValueError("years, paths, seed and concentration cannot be null")
    if basis not in (None, "price_return", "total_return"):
        raise ValueError("benchmark_basis must be price_return or total_return")
    if years * 12 > EXPLICIT_MONTHS and any(value is None for value in (rate, basis, taper)):
        raise ValueError("Forecasts beyond five years need an annual S&P 500 return assumption, return basis, and taper length")
    if concentration and asset.kind != "LISTED_EQUITY":
        raise ValueError("Single-stock concentration applies to a listed stock proxy")
    if comparison_concentration and (comparison is None or comparison.kind != "LISTED_EQUITY"):
        raise ValueError("Comparison concentration needs a listed stock proxy")
    benchmark = None
    requested_asset = asset
    try:
        mapping, fit, _, factors, _ = _fit_request(data, market, asset)
        common_start = fit.training_start
        comparison_fit = None
        if comparison is not None:
            requested_asset = comparison
            comparison_mapping, comparison_fit, _, _, _ = _fit_request(data, market, comparison)
            common_start = max(common_start, comparison_fit.training_start)
        requested_asset = asset
        if years * 12 > EXPLICIT_MONTHS and basis == "price_return":
            benchmark_asset = AssetRequest("SP500_INDEX", "SP500")
            # This snapshot begins in January 1990; use the overlap with the training window.
            start = max(shift_month_end(common_start, -1), date(1990, 1, 31))
            series = market.history(benchmark_asset, start, fit.training_end, "monthly")
            benchmark = {after_date: after / before - 1
                         for (_, before), (after_date, after) in zip(series.points, series.points[1:])}
    except HistoryUnavailable as error:
        return unavailable(requested_asset, error)
    scenarios = build_scenarios(factors, as_of=fit.as_of, months=years * 12, paths=paths, seed=seed,
                                availability_lag_months=fit.availability_lag_months,
                                calibration_start=common_start, benchmark_returns=benchmark,
                                benchmark_basis=basis if benchmark else None)
    def simulate(target: AssetRequest, calibration, classification, volatility: float) -> dict:
        result = forecast(calibration, scenarios, benchmark_annual_return=rate, benchmark_basis=basis,
                          taper_months=taper, concentration_annual_volatility=volatility,
                          concentration_key=classification["ticker"] if volatility and classification else None)
        return _valuation(target, classification, result, amount, paths, current_age)

    primary = simulate(asset, fit, mapping, concentration)
    if comparison_fit is not None:
        primary["comparison"] = simulate(comparison, comparison_fit, comparison_mapping, comparison_concentration)
        primary["shared_factor_scenarios"] = True
    return primary


def _valuation(asset: AssetRequest, mapping: dict | None, result, amount: float,
               paths: int, current_age: int | None) -> dict:
    assumptions = {field.name: getattr(result, field.name) for field in fields(result)
                   if field.name not in {"month_ends", "monthly_returns"}}
    assumptions.update(paths=paths, source="FF49 monthly returns and Fama–French three-factor snapshot",
                       concentration_source="user assumption" if result.concentration_annual_volatility else "none",
                       initial_return_basis="total_return")
    path = []
    for month, values in zip((result.as_of, *result.month_ends), zip(*result.balances(amount)), strict=True):
        values = sorted(values)
        if not isfinite(values[-1]):
            raise ValueError("Forecast wealth exceeded the numeric range; check the amount and assumptions")
        percentiles = {}
        for percentile in (10, 50, 90):
            offset = (len(values) - 1) * percentile / 100
            index = int(offset)
            percentiles[f"p{percentile}"] = values[index] + (offset - index) * (values[index + 1] - values[index])
        path.append({"month": month, **percentiles})
    at_ages = {}
    if current_age is not None:
        for age in (70, 80, 90):
            elapsed = 12 * (age - current_age)
            if 0 <= elapsed < len(path):
                at_ages[str(age)] = path[elapsed]
    return {"status": "ok", "asset": asdict(asset), "mapping": mapping, "amount": amount,
            "assumptions": assumptions, "path": path, "wealth_at_ages": at_ages}
