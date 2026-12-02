"""Monte Carlo paths drawn from real return history, so each asset follows its own mean, variance and distribution.

What was a single made-up rule (a one-in-6.6 chance of a 10-21% loss, applied to equities only) is replaced by blocks of
real calendar years. Years are drawn in blocks of a few years (so runs of bad years such as 1973-74, 2000-02 and 2008
stay together) and the same years are used for every asset, so crashes hit stocks, funds, REITs and bonds together as
they did. The years drawn are the ones every class has (1972 on, set by the REIT history: see shared_window), the same
for every request; each asset's mean and spread still use all of its own years. Skew, fat tails and the way assets move
together come from the data of the drawn years.

Data (all in data/):
  EQUITY       shiller-monthly.csv      monthly total return of US stocks, 1871-2026 (funds, ETFs, index funds)
  BOND         mf_etf_data/block_returns/DGS10.csv or data/DGS10.csv   10-year Treasury yield; the price return of a
               6-year-duration bond is -6 x the change in the yield (the coupon is the holding's own income yield)
  CASH         TBill.csv                1-year T-bill rate, used as the cash rate
  REAL_ESTATE  history/REAL_ESTATE.csv  FTSE Nareit all equity REITs total return, 1971-2026
  GOLD         commodities/monthly_prices.csv   gold price, 1960-2026
  STOCK:<T>    stocks/<T>.csv           the stock's own saved prices (price only)
  CRYPTO:<C>   crypto/<C>.csv           the coin's own saved prices
Anything without a file keeps its class's path (a stock with no saved prices moves like the equity class).

Mean: the historical mean, weighted by how precisely the history measures it (a precision-weighted average with the
scenario's rate as the prior, prior spread PRIOR_SPREAD a year). 154 years of stock returns measure their mean to about
1.4% a year, so it is followed almost exactly; 13 years of bitcoin measure it to about 30% a year, so its mean stays near
the scenario's crypto rate instead of compounding its 13-year average for 40 years. Bear and Bull move the mean by how far
their rate is from Base. Variance, skew, tails and co-movement are always the data's own."""
from __future__ import annotations

import csv
import functools
import math
import zlib
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np

DATA = Path(__file__).resolve().parent.parent / "data"
ASSUMED_YIELD = {"EQUITY": 0.013, "REAL_ESTATE": 0.038}   # the income yield the form assumes (compare_intake ASSET_MAP); paths are price changes
BOND_DURATION = 6.0
PRIOR_SPREAD = 0.05        # how far (log, a year) the true mean may plausibly be from the scenario's rate
MIN_OWN_YEARS = 8          # a stock or coin needs this many full years of its own prices
BLOCK_YEARS = 3.0          # mean block length of the bootstrap
BAD_YEAR = -0.10           # a year this bad or worse in the equity class counts as a bad year
# A short history's spread is as unreliable as its mean: 13 years of bitcoin include a +5,286% year, which replayed for
# 40 years gives absurd tails. The yearly log-volatility is shrunk toward a class prior with the same weight as the mean
# (long histories keep their own spread; see HistoryModel._spread). Priors are yearly log-volatilities.
PRIOR_VOL = {"EQUITY": 0.17, "BOND": 0.07, "CASH": 0.03, "REAL_ESTATE": 0.17, "GOLD": 0.20, "CRYPTO": 0.60, "STOCK": 0.30}
MAX_DEVIATION_SDS = 3.0    # a single year is capped at this many (used) log-volatilities from the mean; 1931 and 1933 fit inside


def _year_end(points: list[tuple[date, float]]) -> dict[int, float]:
    last = {}
    for day, value in sorted(points):
        last[day.year] = value
    return last


def _returns_from_levels(levels: dict[int, float]) -> dict[int, float]:
    """Calendar-year returns from year-end levels; the current, unfinished year is left out."""
    return {y: levels[y] / levels[y - 1] - 1 for y in levels
            if y - 1 in levels and levels[y - 1] > 0 and y < date.today().year}


def _equity() -> dict[int, float]:
    months = defaultdict(list)
    with (DATA / "shiller-monthly.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            months[int(row["year"])].append(float(row["nominalReturn"]))
    return {y: math.prod(1 + r for r in rs) - 1 for y, rs in months.items() if len(rs) == 12 and y < date.today().year}


def _bond() -> dict[int, float]:
    path = next((p for p in (DATA / "DGS10.csv", DATA / "mf_etf_data" / "block_returns" / "DGS10.csv") if p.is_file()), None)
    if path is None:
        raise FileNotFoundError("DGS10.csv")
    points = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                points.append((date.fromisoformat(row["observation_date"]), float(row["DGS10"]) / 100))
            except (ValueError, KeyError):
                continue
    ends = _year_end(points)
    return {y: -BOND_DURATION * (ends[y] - ends[y - 1]) for y in ends if y - 1 in ends and y < date.today().year}


def _cash() -> dict[int, float]:
    out = {}
    with (DATA / "TBill.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                year = date.fromisoformat(row["observation_date"]).year
                if year < date.today().year:
                    out[year] = float(row["DGS1"]) / 100
            except (ValueError, KeyError):
                continue
    return out


def _reit() -> dict[int, float]:
    points = []
    with (DATA / "history" / "REAL_ESTATE.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            m, d, y = row["Date"].split("/")
            points.append((date(int(y), int(m), int(d)), float(row["Price"].replace(",", ""))))
    return _returns_from_levels(_year_end(points))


def _gold() -> dict[int, float]:
    points = []
    with (DATA / "commodities" / "monthly_prices.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row["Commodity"] == "GOLD":
                points.append((date.fromisoformat(row["Date"]), float(row["Price"])))
    return _returns_from_levels(_year_end(points))


def _own(kind: str, name: str) -> dict[int, float]:
    from investing_data.local import closes
    series = closes(name, kind=kind, online=False)
    points = [(ts.date(), float(v)) for ts, v in series.items() if v and v > 0]
    # year-end levels; the first return is for the year after the data starts, and the unfinished year is left out
    return _returns_from_levels(_year_end(points))


LOADERS = {"EQUITY": (_equity, "total", "US stock market total return (Shiller, monthly, 1871-)"),
           "BOND": (_bond, "price", "10-year Treasury yield: price change = -6 x change in yield (FRED DGS10)"),
           "CASH": (_cash, "rate", "1-year T-bill rate (FRED DGS1)"),
           "REAL_ESTATE": (_reit, "total", "FTSE Nareit all equity REITs total return"),
           "GOLD": (_gold, "price", "gold price (World Bank Pink Sheet), year-end to year-end"),
           "CRYPTO": (lambda: _own("crypto", "BTC"), "price", "bitcoin saved prices, for any coin without its own file")}
CLASS_KEYS = tuple(LOADERS)


@functools.lru_cache(maxsize=64)
def _cached(key: str, day: date):
    return _load(key)


def load(key: str) -> dict | None:
    """The history for a key (read once a day)."""
    return _cached(key, date.today())


def shared_window() -> list[int]:
    """The calendar years every class has (1972 on, set by the REIT history). It is the same for every request, so the
    same portfolio gets the same draws whichever other holdings are in the request; each mean still uses all its years."""
    years = None
    for key in LOADERS:
        if key == "CRYPTO":
            continue
        data = load(key)
        if data is not None:
            years = set(data["years"]) if years is None else years & set(data["years"])
    return sorted(years or [])


def _load(key: str) -> dict | None:
    """{"years", "returns", "kind", "source"} for a key, or None when there is no usable history."""
    try:
        if key in LOADERS:
            fn, kind, source = LOADERS[key]
            data = fn()
        elif key.startswith(("STOCK:", "CRYPTO:")):
            label, name = key.split(":", 1)
            data = _own("stock" if label == "STOCK" else "crypto", name)
            kind, source = "price", f"{name} saved prices (price only)"
            if len(data) < MIN_OWN_YEARS:
                return None
        else:
            return None
    except (OSError, ValueError, KeyError, FileNotFoundError, ImportError, Exception):
        return None
    if not data:
        return None
    years = sorted(data)
    return {"years": years, "returns": np.array([data[y] for y in years]), "kind": kind, "source": source}


# --- which history each holding follows
ENGINE_CLASS = {"STOCK": "EQUITY", "MUTUAL_FUND": "EQUITY", "ETF": "EQUITY", "VARIABLE_ANNUITY": "EQUITY",
                "CHECKING": "CASH", "SAVINGS": "CASH", "MONEY_MARKET": "CASH",
                "TREASURY_BOND": "BOND", "CORPORATE_BOND": "BOND", "MUNICIPAL_BOND": "BOND", "BOND_FUND": "BOND",
                "REAL_ESTATE": "REAL_ESTATE", "GOLD": "GOLD", "CRYPTO": "CRYPTO"}


def keys_for(holdings: list[dict]) -> set[str]:
    """The history keys a set of projection holdings needs (contracts such as CDs and annuities keep their own rate)."""
    keys = set()
    for h in holdings:
        kind = str(h.get("asset_type") or "").upper()
        if kind not in ENGINE_CLASS:
            continue
        keys.add(ENGINE_CLASS[kind])
        name = str(h.get("name") or "").strip().upper()
        if kind in ("STOCK", "CRYPTO") and name:
            keys.add(f"{kind}:{name}")
    return keys


def _log_target(rate: float, kind: str, key: str) -> float:
    """The scenario's rate as a log total (or price, or cash-rate) return, comparable with the history."""
    total = rate + (ASSUMED_YIELD.get(key, 0.0) if kind == "total" else 0.0)
    return math.log1p(max(total, -0.99))


class HistoryModel:
    """Draws whole years of history for every key at once (see the module docstring)."""

    def __init__(self, keys, base_rates: dict):
        self.base_rates = dict(base_rates or {})
        self.series = {}
        for key in sorted(keys):
            data = load(key)
            if data is not None:
                self.series[key] = data
        self.window = shared_window()

    def _class_of(self, key: str) -> str:
        return key.split(":", 1)[0].replace("STOCK", "EQUITY") if ":" in key else key

    def _mean(self, key: str, rates: dict) -> tuple[float, dict]:
        data = self.series[key]
        x = np.log1p(np.maximum(data["returns"], -0.99))
        cls = self._class_of(key)
        base = self.base_rates.get(cls, rates.get(cls, 0.0)) or 0.0
        prior = _log_target(base, data["kind"], cls if data["kind"] == "total" else key)
        hist, n = float(x.mean()), len(x)
        se2 = float(x.var(ddof=1)) / n if n > 1 else 1.0
        weight = (1 / se2) / (1 / se2 + 1 / PRIOR_SPREAD ** 2)
        shift = math.log1p(rates.get(cls, base) or 0.0) - math.log1p(base)  # Bear / Bull against Base
        used = weight * hist + (1 - weight) * prior + shift
        return used, {"history_mean": math.expm1(hist), "standard_error": math.sqrt(se2), "weight_on_history": weight,
                      "mean_used": math.expm1(used)}

    def _spread(self, key: str) -> tuple[float, dict]:
        """(factor the deviations are scaled by, details). The log-volatility used is the precision-weighted mix of the
        history's own and the class prior, so the factor is 1 for a long history and well under 1 for a short one."""
        data = self.series[key]
        x = np.log1p(np.maximum(data["returns"], -0.99))
        n = len(x)
        own = float(x.std(ddof=1)) if n > 1 else 0.0
        prior = PRIOR_VOL["STOCK" if key.startswith("STOCK:") else self._class_of(key)]
        se2 = float(x.var(ddof=1)) / n if n > 1 else 1.0
        weight = (1 / se2) / (1 / se2 + 1 / PRIOR_SPREAD ** 2)
        used = math.sqrt(weight * own ** 2 + (1 - weight) * prior ** 2)
        return (used / own if own > 0 else 1.0), {"volatility_used": math.expm1(used) if used < 1 else used, "log_volatility_own": own,
                                                 "log_volatility_used": used}

    def describe(self, scenario: dict | None = None) -> dict:
        rates = (scenario or {}).get("rates") or self.base_rates
        out = {}
        for key, data in self.series.items():
            r = data["returns"]
            sd = float(r.std(ddof=1)) if len(r) > 1 else 0.0
            skew = float(((r - r.mean()) ** 3).mean() / sd ** 3) if sd > 0 else 0.0
            drawn = [i for i, y in enumerate(data["years"]) if y in set(self.window)] or list(range(len(r)))
            out[key] = {"source": data["source"], "years": len(r), "from": data["years"][0], "to": data["years"][-1],
                        "volatility": sd, "skew": skew, "worst_year": float(r.min()), "best_year": float(r.max()),
                        "years_down_10pct": int((r <= BAD_YEAR).sum()),
                        # the years that can actually be drawn (the shared window), and their own worst year
                        "drawn_from": data["years"][drawn[0]], "drawn_to": data["years"][drawn[-1]], "drawn_years": len(drawn),
                        "drawn_worst_year": float(r[drawn].min()),
                        "drawn_with_the_others": set(data["years"]) >= set(self.window),
                        **self._mean(key, rates)[1], **self._spread(key)[1]}
        return {"window": [self.window[0], self.window[-1]] if self.window else None, "block_years": BLOCK_YEARS,
                "assets": out}

    def sampler(self, scenario: dict):
        """A function (random.Random, years) -> ({key: [engine rate for year 0, 1, ...]}, number of bad years)."""
        rates = scenario.get("rates") or {}
        prepared = {}
        for key, data in self.series.items():
            x = np.log1p(np.maximum(data["returns"], -0.99))
            used, _ = self._mean(key, rates)
            # centre on the mean of the years that can actually be drawn (the shared window, or its own years), so the
            # paths grow at the mean used and not at the window's own average
            drawable = [i for i, y in enumerate(data["years"]) if y in set(self.window)] or list(range(len(x)))
            scale, spread = self._spread(key)   # a short history's deviations are shrunk toward the class prior
            cap = MAX_DEVIATION_SDS * spread["log_volatility_used"]
            dev = np.clip(scale * (x - x[drawable].mean()), -cap, cap)
            dev = dev - dev[drawable].mean()      # re-centred after the cap, so the paths still grow at the mean used
            lookup = dict(zip(data["years"], dev + used))
            raw = dict(zip(data["years"], data["returns"]))
            prepared[key] = (data, lookup, raw)
        window = self.window

        def draw(rng, years: int):
            seed = rng.getrandbits(63)
            g = np.random.default_rng(seed)

            def block_indices(gen, n: int) -> list[int]:
                """Blocks of consecutive years, about BLOCK_YEARS long. A block that passes the last year continues from
                the first (the circular block bootstrap), which keeps every year equally likely to be drawn."""
                out, i = [], int(gen.integers(n))
                for _ in range(years):
                    out.append(i)
                    i = int(gen.integers(n)) if gen.random() < 1 / BLOCK_YEARS else (i + 1) % n
                return out
            shared = [window[i] for i in block_indices(g, len(window))] if window else []
            paths, bad = {}, 0
            for key, (data, lookup, raw) in prepared.items():
                own = data["years"]
                gk = np.random.default_rng([seed, zlib.crc32(key.encode())])   # this key's own fill-in years
                if shared:  # the same calendar year as everything else; a year before its data starts: one of its own
                    drawn = [y if y in lookup else own[int(gk.integers(len(own)))] for y in shared]
                else:
                    drawn = [own[i] for i in block_indices(gk, len(own))]
                logs = [lookup[y] for y in drawn]
                simple = np.expm1(np.array(logs))
                if data["kind"] == "total":
                    simple = simple - ASSUMED_YIELD.get(self._class_of(key), 0.0)
                paths[key] = [float(v) for v in simple]
                if key == "EQUITY":
                    bad = sum(raw[y] <= BAD_YEAR for y in drawn)   # real years the market fell 10% or more
            return paths, bad
        return draw
