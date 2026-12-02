"""Build projection inputs from the same observed commodity prices used by backtesting."""

from dataclasses import replace
from datetime import date

import numpy as np

from backtest.contracts import AssetRequest
from backtest.registry import Registry
from backtest.sources.french import shift_month_end
from .asset_projection import ProjectionSet, build_panel_market, build_replay_market, commodity_key, project
from .history import MIN_MONTHS, build_panel
from .inflation import CPI_FILE, DEFAULT_INFLATION, load_monthly_cpi


def monthly_history(market: Registry, code: str, kind: str = "COMMODITY") -> tuple[list[str], np.ndarray]:
    """The latest run of at least MIN_MONTHS consecutive monthly log returns of one benchmark or coin."""
    request = AssetRequest(kind, code)
    dates = sorted(market.monthly_return_dates(request, date.today()))
    start = 0
    latest = []
    for end in range(1, len(dates) + 1):
        if end == len(dates) or shift_month_end(dates[end - 1], 1) != dates[end]:
            if end - start >= MIN_MONTHS:
                latest = dates[start:end]
            start = end
    if not latest:
        raise ValueError(f"{code} needs at least {MIN_MONTHS} consecutive months of price returns for a projection.")
    observed = market.history(request, shift_month_end(latest[0], -1), latest[-1], "monthly")
    prices = np.array([price for _, price in observed.points])
    return [day.strftime("%Y-%m") for day in latest], np.diff(np.log(prices))


def project_commodity(market: Registry, commodity: str | None, amount: float, years: int, *,
                      n_paths: int = 1000, inflation: float = DEFAULT_INFLATION, expense_ratio: float = 0.0,
                      advisory_fee: float = 0.0, exit_charge: float = 0.0) -> ProjectionSet:
    key = commodity_key(commodity)
    code = key.split(":", 1)[1]
    months, returns = monthly_history(market, code)
    panel = build_panel({key: (months, returns)})
    bootstrap = build_panel_market(panel, years, n_paths=n_paths)
    terms = dict(commodity=code, inflation=inflation, expense_ratio=expense_ratio,
                 advisory_fee=advisory_fee, exit_charge=exit_charge)
    base = project(bootstrap, "COMMODITY", amount, **terms)
    results, skipped = {base.method: base}, {}
    if len(months) >= years * 12:
        replay = build_replay_market(returns, months, years, cpi=load_monthly_cpi(market.data_dir / CPI_FILE))
        replay = replace(replay, asset_log={key: replay.equity_log})
        results[replay.method] = project(replay, "COMMODITY", amount, **terms)
    else:
        skipped["replay_history"] = f"{code} has {len(months)} consecutive months and a {years}-year replay needs {years * 12}."
    return ProjectionSet("COMMODITY", amount, results, skipped, base.basis, panel.info)
