"""Standalone reference comparison for client P001's VFIAX-to-FNCMX switch."""

import json
from datetime import date, datetime, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from core.transition import Position, evaluate

START = date(2016, 1, 1)
END = date(2025, 12, 31)
STARTING_VALUE = 50_000
ADVISORY_FEE = 0.0025


def adjusted_prices(ticker):
    parameters = urlencode({
        "period1": int(datetime(START.year, START.month, START.day, tzinfo=timezone.utc).timestamp()),
        "period2": int(datetime(END.year, END.month, END.day, tzinfo=timezone.utc).timestamp()) + 86400,
        "interval": "1d",
        "events": "history",
    })
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?{parameters}"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=30) as response:
        payload = json.load(response)

    if payload["chart"]["error"]:
        raise ValueError(f"{ticker}: {payload['chart']['error']}")
    result = payload["chart"]["result"][0]
    timestamps = result["timestamp"]
    closes = result["indicators"]["adjclose"][0]["adjclose"]
    prices = {}
    for timestamp, close in zip(timestamps, closes):
        day = datetime.fromtimestamp(timestamp, timezone.utc).date()
        if START <= day <= END and close is not None:
            prices[day] = close
    if len(prices) < 2:
        raise ValueError(f"{ticker}: fewer than two adjusted prices in the chosen period")
    return prices


def max_drawdown(values):
    peak = values[0]
    worst = 0.0
    for value in values:
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    return worst


def main():
    vfiax = adjusted_prices("VFIAX")
    fncmx = adjusted_prices("FNCMX")
    dates = sorted(vfiax.keys() & fncmx.keys())
    if len(dates) < 2:
        raise ValueError("VFIAX and FNCMX have fewer than two shared price dates")

    sale = Position(
        "VFIAX", before=STARTING_VALUE, after=0,
        cost_basis=42_000, sell_charge_pct=0.01,
    )
    costs = evaluate([sale], gain_tax_rate=0.15)["total_cost"]
    keep = []
    switch = []
    for day in dates:
        years = (day - dates[0]).days / 365.25
        keep.append(STARTING_VALUE * vfiax[day] / vfiax[dates[0]])
        switch.append(
            (STARTING_VALUE - costs)
            * fncmx[day] / fncmx[dates[0]]
            * (1 - ADVISORY_FEE) ** years
        )

    print(f"Period: {dates[0]} to {dates[-1]} ({len(dates)} shared dates)")
    print(f"Upfront switching costs: ${costs:,.2f}")
    print(f"Keep VFIAX: ends at ${keep[-1]:,.2f}, max drawdown {max_drawdown(keep):.2%}")
    print(f"Switch to FNCMX: ends at ${switch[-1]:,.2f}, max drawdown {max_drawdown(switch):.2%}")
    break_even = next((day for day, old, new in zip(dates, keep, switch) if new >= old), None)
    print(f"First break-even date: {break_even or 'not reached'}")


if __name__ == "__main__":
    main()
