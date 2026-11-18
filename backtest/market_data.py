"""Load adjusted closes, with explicit provenance for offline substitutes."""

from __future__ import annotations

import csv
import json
import math
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Sequence
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BACKTEST_DIR = Path(__file__).resolve().parent
DATA_DIR = BACKTEST_DIR.parent / "data"
CACHE_DIR = BACKTEST_DIR / "market_cache"
Prices = dict[date, float]


@dataclass(frozen=True)
class Proxy:
    ticker: str | None
    fallback_rate: float
    alternate: str | None = None
    fee: float = 0.0
    use_sp500: bool = False


# Fallback rates are scenario assumptions, not estimates of historical returns.
ASSET_CLASS_PROXIES: dict[str, Proxy] = {
    "EQUITY_MUTUAL_FUND": Proxy("VFIAX", 0.07, "SPY", use_sp500=True),
    "EQUITY_ETF": Proxy("VTI", 0.07, "SPY", use_sp500=True),
    "INDIVIDUAL_STOCK": Proxy("AAPL", 0.07, use_sp500=True),
    "TARGET_DATE_FUND": Proxy("VT", 0.06),
    "BOND_FUND": Proxy("BND", 0.035),
    "TREASURY": Proxy("GOVT", 0.035, "IEF"),
    "CORPORATE_BOND": Proxy("LQD", 0.045),
    "MUNICIPAL_BOND": Proxy("MUB", 0.03),
    "REAL_ESTATE": Proxy("VNQ", 0.055),
    "GOLD_COMMODITIES": Proxy("GLD", 0.03),
    "CRYPTO": Proxy("BTC-USD", 0.0),
    "MONEY_MARKET": Proxy("SHY", 0.04),
    "CD": Proxy(None, 0.042),
    "FIXED_ANNUITY": Proxy(None, 0.0325),
    "INDEXED_ANNUITY": Proxy(None, 0.042),
    "VARIABLE_ANNUITY": Proxy("SPY", 0.07, fee=0.0225, use_sp500=True),
    "OTHER": Proxy("SPY", 0.07, use_sp500=True),
}


@dataclass(frozen=True)
class PriceSeries:
    prices: Prices
    source: str
    smooth: bool = False


def load_local_sp500_csv(path: str | Path = DATA_DIR / "S&P_500_Historical_Data.csv") -> Prices:
    """Parse the repo's daily S&P 500 price index, which excludes dividends."""
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return {
            datetime.strptime(row["Date"], "%m/%d/%Y").date():
            float(row["Price"].replace(",", ""))
            for row in csv.DictReader(stream)
        }


def fixed_rate_series(dates: Sequence[date], annual_rate: float) -> Prices:
    """Generate a smooth growth index with a starting value of 1."""
    if not math.isfinite(annual_rate) or annual_rate <= -1:
        raise ValueError("Annual rate must be finite and greater than -100%")
    if not dates:
        return {}
    return {day: (1 + annual_rate) ** ((day - dates[0]).days / 365.25) for day in dates}


def _weekdays(start: date, end: date) -> list[date]:
    days = (start + timedelta(days=i) for i in range((end - start).days + 1))
    return [day for day in days if day.weekday() < 5]


def _read_cache(path: Path) -> Prices:
    try:
        with path.open(encoding="utf-8") as stream:
            values = json.load(stream)
        if not isinstance(values, dict):
            return {}
        prices = {date.fromisoformat(key): float(value) for key, value in values.items()}
        return {day: price for day, price in prices.items() if math.isfinite(price) and price > 0}
    except (OSError, ValueError, TypeError):
        return {}


def _write_cache(path: Path, prices: Prices) -> None:
    temporary: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({day.isoformat(): price for day, price in sorted(prices.items())}, stream)
        os.replace(temporary, path)
    except OSError:
        # A read-only or busy cache does not invalidate a successful download.
        return
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _download(ticker: str, start: date, end: date) -> Prices:
    parameters = urlencode({
        "period1": int(datetime.combine(start, time.min, timezone.utc).timestamp()),
        "period2": int(datetime.combine(end + timedelta(days=1), time.min, timezone.utc).timestamp()),
        "interval": "1d",
        "includeAdjustedClose": "true",
    })
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?{parameters}"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=8) as response:
        chart = json.load(response)["chart"]
    if chart.get("error") or not chart.get("result"):
        return {}
    result = chart["result"][0]
    closes = result["indicators"]["adjclose"][0]["adjclose"]
    return {
        datetime.fromtimestamp(timestamp, timezone.utc).date(): float(close)
        for timestamp, close in zip(result["timestamp"], closes, strict=True)
        if close is not None and math.isfinite(close) and close > 0
    }


def _slice(prices: Prices, start: date, end: date) -> Prices:
    return {day: prices[day] for day in sorted(prices) if start <= day <= end}


class MarketData:
    """Fetch market prices once per run and fall back to local data or scenarios."""

    def __init__(
        self,
        cache_dir: str | Path = CACHE_DIR,
        sp500_path: str | Path = DATA_DIR / "S&P_500_Historical_Data.csv",
        *,
        offline: bool = False,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.sp500_path = Path(sp500_path)
        self.offline = offline
        self._market: dict[tuple[str, date, date], PriceSeries] = {}
        self._local: Prices | None = None

    def _ticker(self, ticker: str, start: date, end: date) -> PriceSeries:
        key = ticker, start, end
        if key in self._market:
            return self._market[key]
        if not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^=_-]*", ticker):
            raise ValueError(f"Invalid ticker: {ticker!r}")
        path = self.cache_dir / f"{ticker}.json"
        cached = _read_cache(path)
        prices = _slice(cached, start, end)
        # Allow for a weekend or market holiday at either boundary.
        covers = (len(prices) >= 2 and (min(prices) - start).days <= 3
                  and (end - max(prices)).days <= 3)
        source = f"cache:{ticker}"
        if not self.offline and not covers:
            try:
                # Refresh a single adjusted-close snapshot; old prices may have
                # been rescaled by a subsequent split or distribution.
                fetched = _download(ticker, min(start, min(cached, default=start)),
                                    max(end, max(cached, default=end)))
            except (URLError, OSError, ValueError, KeyError, IndexError, TypeError):
                fetched = {}
            if fetched:
                prices = _slice(fetched, start, end)
                _write_cache(path, fetched)
                source = f"yahoo:{ticker}"
        series = PriceSeries(prices, source)
        self._market[key] = series
        return series

    def series(
        self,
        asset_class: str,
        start: date,
        end: date,
        *,
        ticker: str | None = None,
        fixed_rate: float | None = None,
        industry: str | None = None,
    ) -> PriceSeries:
        """Resolve an asset to adjusted prices, a price proxy, or modeled growth."""
        if start >= end:
            raise ValueError("Start date must precede end date")
        proxy = ASSET_CLASS_PROXIES[asset_class]
        if asset_class == "INDIVIDUAL_STOCK" and (ticker or industry) and fixed_rate is None:
            try:  # a mapped stock follows its Fama-French industry; otherwise the usual lookup runs
                from core.stock_proxy import industry_prices
                found = industry_prices(ticker, start, end, industry)
            except (ImportError, ValueError):
                found = None
            if found:
                return PriceSeries(found[0], f"industry:{found[1]} (Fama-French 49)")
        if proxy.ticker is None or fixed_rate is not None:
            rate = proxy.fallback_rate if fixed_rate is None else fixed_rate
            return PriceSeries(fixed_rate_series(_weekdays(start, end), rate), f"fixed:{rate:g}", True)
        symbols = (ticker.upper(),) if ticker else (proxy.ticker, proxy.alternate)
        for symbol in symbols:
            if symbol:
                series = self._ticker(symbol, start, end)
                if len(series.prices) >= 2:
                    return series
        if proxy.use_sp500:
            if self._local is None:
                try:
                    self._local = load_local_sp500_csv(self.sp500_path)
                except (OSError, ValueError, KeyError):
                    self._local = {}
            prices = _slice(self._local, start, end)
            if len(prices) >= 2:
                return PriceSeries(prices, "local:S&P_500_price_index")
        rate = proxy.fallback_rate
        return PriceSeries(fixed_rate_series(_weekdays(start, end), rate),
                           f"synthetic:{asset_class}:{rate:g}", True)


@lru_cache(maxsize=1)
def _default_market() -> MarketData:
    return MarketData()


def adjusted_prices(ticker: str, start: date, end: date) -> Prices:
    """Return dated adjusted prices for an equity ticker using the default cache."""
    return dict(_default_market().series("EQUITY_ETF", start, end, ticker=ticker).prices)
