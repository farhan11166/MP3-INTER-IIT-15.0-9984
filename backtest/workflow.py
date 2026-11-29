"""Offline historical replay, shared by the command line and local API."""

from dataclasses import asdict
from datetime import date
from math import isfinite, sqrt
from statistics import stdev

from core.inflation import CPI_FILE, load_monthly_cpi

from .contracts import AssetRequest, HistoricalSeries, HistoryUnavailable
from .engine import cagr, max_drawdown, real_backtest
from .registry import DATA_DIR, Registry


def asset_from_data(data: dict) -> AssetRequest:
    if not isinstance(data, dict):
        raise ValueError("asset must be an object")
    kind, identifier = data.get("kind"), data.get("identifier")
    mode = data.get("mode", "observed")
    confirmed = data.get("confirmed_us_common_stock", False)
    if not all(isinstance(value, str) and value.strip() for value in (kind, identifier, mode)):
        raise ValueError("asset needs a kind, identifier, and valid mode")
    if not isinstance(confirmed, bool):
        raise ValueError("confirmed_us_common_stock must be a boolean")
    return AssetRequest(kind.strip().upper(), identifier.strip(), mode.strip().lower(), confirmed)


def positive_amount(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
        raise ValueError("amount must be a finite number greater than zero")
    return float(value)


def unavailable(asset: AssetRequest, error: HistoryUnavailable) -> dict:
    return {"status": "unavailable", "asset": asdict(asset), "code": error.code, "message": str(error)}


def _replay(series: HistoricalSeries, amount: float, cpi: dict[date, float]) -> dict:
    dates, levels = zip(*series.points)
    values = [amount * (level / levels[0]) for level in levels]
    if not all(isfinite(value) for value in values):
        raise ValueError("amount is too large for the requested return path")
    returns = [after / before - 1 for before, after in zip(levels, levels[1:])]
    return {
        "status": "ok", "asset": asdict(series.request), "source": series.source, "mapping": series.mapping,
        "frequency": series.frequency, "return_basis": series.return_basis, "return_units": "decimal",
        "start": dates[0], "end": dates[-1], "observations": len(dates),
        "real": real_backtest(dates, {"holding": values}, cpi, periods_per_year=series.periods_per_year),
        "metrics": {"ending_value": values[-1], "total_return": levels[-1] / levels[0] - 1,
                    "cagr": cagr(dates, values), "max_drawdown": max_drawdown(values),
                    "volatility": stdev(returns) * sqrt(series.periods_per_year) if len(returns) > 1 else None},
        "path": [{"date": day, "value": value, "period_return": change,
                  **({"evidence": series.evidence[day]} if series.evidence and day in series.evidence else {})}
                 for day, value, change in zip(dates, values, [None, *returns], strict=True)],
    }


def historical_replay(market: Registry, asset: AssetRequest, start: date | None = None, end: date | None = None, amount: float = 10_000,
                      frequency: str | None = None, comparison: AssetRequest | None = None) -> dict:
    amount = positive_amount(amount)
    longest = start is None and end is None
    if (start is None) != (end is None):
        raise ValueError("Supply both dates or choose the longest available range.")
    if longest and comparison is not None:
        raise ValueError("Enter a common start and end date to compare two assets.")
    assets = (asset, comparison) if comparison is not None else (asset,)
    if frequency is None and any(market.default_frequency(item.kind) == "monthly" for item in assets):
        frequency = "monthly"
    results = []
    cpi = load_monthly_cpi(getattr(market, "data_dir", DATA_DIR) / CPI_FILE)
    for item in assets:
        try:
            series = (market.longest_history(item, frequency) if longest
                      else market.history(item, start, end, frequency))
            results.append(_replay(series, amount, cpi))
        except HistoryUnavailable as error:
            results.append(unavailable(item, error))
    ok = all(row["status"] == "ok" for row in results)
    notes = []
    if any((row.get("mapping") or {}).get("proxy_months", 0) for row in results):
        notes.append("Modeled months use exposure estimates.")
    if any(point.get("evidence", {}).get("method") == "retrospective_first_holdings"
           for row in results for point in row.get("path", [])):
        notes.append("The retrospective backcast uses later-disclosed holdings for earlier months. Published annual returns provide an observed year-end comparison when available.")
    if any(row.get("frequency") == "monthly" and row["asset"]["kind"] != "COMMODITY" for row in results):
        notes.append("Monthly risk measures use month-end observations and can miss declines within a month.")
    if any(row.get("frequency") == "annual" for row in results):
        notes.append("Annual replay uses published calendar-year returns. Risk measures use year-end balances and can miss declines within the year.")
    if any(row.get("return_basis") == "price_return" and row["asset"]["kind"] == "SP500_INDEX" for row in results):
        notes.append("The S&P 500 price index excludes dividends.")
    if any(row["status"] == "ok" and row["asset"]["kind"] == "COMMODITY" for row in results):
        notes.append("Commodity observations are monthly averages. Risk metrics cannot capture intramonth moves.")
    if any(row["status"] == "ok" and row["asset"]["mode"] == "industry_proxy" for row in results):
        notes.append("The ticker path uses the observed industry portfolio as a proxy for the stock.")
    comparison_status, spread = None, None
    if comparison is not None:
        if not ok:
            comparison_status = "unavailable"
        elif results[0]["return_basis"] != results[1]["return_basis"]:
            comparison_status = "different_return_basis"
            notes.append("A performance spread requires the same return basis.")
        elif [row["date"] for row in results[0]["path"]] != [row["date"] for row in results[1]["path"]]:
            comparison_status = "different_valuation_dates"
            notes.append("A performance spread requires the same valuation dates.")
        else:
            comparison_status = "comparable"
            spread = results[0]["metrics"]["ending_value"] - results[1]["metrics"]["ending_value"]
    return {"status": "ok" if ok else "incomplete", "results": results, "comparison_status": comparison_status,
            "ending_value_difference": spread, "requested_start": start, "requested_end": end, "notes": notes}
