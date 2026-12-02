"""Project a coin from the same saved month-end prices the backtest replays (data/crypto/<SYMBOL>.csv).

The coin is bootstrapped together with the S&P 500 on the months they share, so a portfolio keeps their historical
co-movement. Its own months set the shape; the median level follows CRYPTO_SCENARIOS (see core/asset_projection).
A coin with less than MIN_MONTHS of consecutive history is projected on Bitcoin's history instead, and says so.
"""

from dataclasses import replace
from pathlib import Path

import numpy as np

from backtest.contracts import HistoryUnavailable
from backtest.registry import Registry
from .asset_projection import (SCENARIOS, ProjectionSet, build_panel_market, build_replay_market, crypto_key,
                               load_sp500_monthly, project)
from .commodity_projection import monthly_history
from .history import MIN_MONTHS, build_panel
from .inflation import CPI_FILE, DEFAULT_INFLATION, load_monthly_cpi

PROXY = "BTC"  # the longest coin history, used for coins too new to project on their own


def coin_history(market: Registry, symbol: str, until: str | None = None) -> tuple[str, list[str], np.ndarray, str]:
    """(coin whose history is used, months, monthly log returns, note). When the coin is too new or its prices are not
    saved, Bitcoin stands in for it: the first item is then PROXY and the note says why. `until` ("YYYY-MM", the last
    S&P 500 month) makes the coin also need MIN_MONTHS of history up to that month, since it is simulated together
    with the S&P 500 on their shared months."""
    code = crypto_key(symbol).split(":", 1)[1]
    try:
        months, returns = monthly_history(market, code, "CRYPTO")
        shared = sum(month <= until for month in months) if until else len(months)
        if shared < MIN_MONTHS:
            raise ValueError(f"{code} has only {shared} months of prices shared with the S&P 500 file and a "
                             f"projection needs {MIN_MONTHS}.")
        return code, months, returns, ""
    except (HistoryUnavailable, ValueError) as error:
        if code == PROXY:
            raise ValueError(f"{code}: {error}") from error
        try:
            months, returns = monthly_history(market, PROXY, "CRYPTO")
        except (HistoryUnavailable, ValueError):
            raise ValueError(f"{code}: {error}") from error
        return PROXY, months, returns, f"{code}: {error} Bitcoin's month-end history is used as its proxy."


def project_crypto(market: Registry, symbol: str | None, amount: float, years: int, *,
                   sp500: tuple[list[str], np.ndarray] | None = None, n_paths: int = 1000,
                   inflation: float = DEFAULT_INFLATION, expense_ratio: float = 0.0, advisory_fee: float = 0.0,
                   exit_charge: float = 0.0, cpi_path: Path | None = None) -> tuple[ProjectionSet, str]:
    sp_months, sp_returns = sp500 if sp500 is not None else load_sp500_monthly()
    code, months, returns, note = coin_history(market, crypto_key(symbol).split(":", 1)[1], until=sp_months[-1])
    key = crypto_key(code)  # the coin actually projected: the holding's own, or Bitcoin as its proxy
    panel = build_panel({"SP500": (sp_months, sp_returns), key: (months, returns)})
    terms = dict(ticker=code, inflation=inflation, expense_ratio=expense_ratio,
                 advisory_fee=advisory_fee, exit_charge=exit_charge)
    results, skipped = {}, {}
    for scenario in SCENARIOS:
        bootstrap = build_panel_market(panel, years, scenario=scenario, n_paths=n_paths)
        results[bootstrap.method] = project(bootstrap, "CRYPTO", amount, **terms)
    if len(months) >= years * 12:
        cpi = load_monthly_cpi(cpi_path or market.data_dir / CPI_FILE)
        replay = build_replay_market(returns, months, years, cpi=cpi)
        replay = replace(replay, asset_log={key: replay.equity_log})
        results[replay.method] = project(replay, "CRYPTO", amount, **terms)
    else:
        skipped["replay_history"] = (f"{code} has {len(months)} consecutive months and a {years}-year replay "
                                     f"needs {years * 12}.")
    base = results["bootstrap_base"]
    return ProjectionSet("CRYPTO", amount, results, skipped, base.basis, panel.info), note
