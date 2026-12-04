"""CI -> PI switch backtest on real history, for every asset that has a history source.

This is the engine behind the three scripts and the server's /api/switch_backtest:
  backtest/mutual funds & ETF/backtest.py   assets="funds"    mutual funds and ETFs on SEC returns
  backtest/TBills/Tbill_backtest.py         assets="tbills"   + T-bill holdings on the 1-year T-bill yield
  backtest/Annuities/Annuity_backtest.py    assets="indexes"  + S&P 500 / Dow / Nasdaq / Russell 2000 price levels
  /api/switch_backtest                      assets="all"      all of the above in one portfolio

The CI and PI come from a projection input (client, current_portfolio, proposed_portfolio, scenarios) or the
intake form (current_holdings, proposed_options). The switch is made with the projection's own day-1 code
(projections/new: build_portfolio and run), so exit fees, surrender charges, purchase fees and day-1 taxes match
the projection; day-1 tax is paid from the portfolio, taxable money first. After the switch every holding grows
with its real history where it has one, and at the projection's scenario rate otherwise.

run_switch() returns plain data (dates as date objects); the scripts print it with report().
  yearly        A: switch on the start date, value at every year end
  later_switch  B: the same switch made at a later year end, valued on the end date
  monthly       C: switch on the later of start and 2019-12-31 (N-PORT returns begin), every month end
  tbill_model   D: the T-bill projection model fitted on the yields known at the start, against what followed
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_PROJECTION = str(ROOT / "projections" / "new")
if _PROJECTION not in sys.path:  # projections/new modules import each other by bare name
    sys.path.insert(0, _PROJECTION)

import numpy as np  # noqa: E402

from assets import Position, grow, scenario_rate  # noqa: E402
from backtest.advisory import equivalent_rate  # noqa: E402
from backtest.contracts import AssetRequest, HistoryUnavailable, month_end  # noqa: E402
from backtest.engine import INDEX_IDENTIFIERS, cagr, max_drawdown  # noqa: E402
from backtest.providers.funds.provider import FundProvider  # noqa: E402
from backtest.providers.rates.tbill import TBillProvider  # noqa: E402
from backtest.providers.benchmarks.reit_index import fund_kind  # noqa: E402
from backtest.registry import DATA_DIR, Registry, sec_data_dir  # noqa: E402
from projection import build_portfolio, run as project  # noqa: E402

SEC_DATA = sec_data_dir(DATA_DIR)
SAMPLE = ROOT / "projections" / "new" / "sample_input.json"
# sample_input.json names its funds but gives no tickers; these are the closest share classes in the archive.
SAMPLE_TICKERS = {"h1": "VFIAX", "h3": "VOO", "p1": "RYOCX", "p3": "VOO"}
FUNDS = ("MUTUAL_FUND", "ETF")
NOT_FUNDS = {"SP500"}  # intake index proxies that are not share classes
TBILL_CSV = ROOT / "data" / "TBill.csv"
TBILL_TYPES = {"TREASURY_BOND", "MONEY_MARKET"}
INDEX_KINDS = {"SP500": "SP500_INDEX", "DJIA": "DJIA_INDEX", "NASDAQ": "NASDAQ_INDEX",
               "RUSSELL2000": "RUSSELL2000_INDEX", "NAREIT": "REIT_INDEX"}
INDEX_NAMES = {"SP500": "S&P 500 price index", "DJIA": "Dow Jones price index", "NASDAQ": "Nasdaq Composite price index",
               "RUSSELL2000": "Russell 2000 price index", "NAREIT": "FTSE Nareit REIT total return index"}
CRYPTO = "CRYPTO"  # the projection type of a crypto holding; its ticker is the coin symbol (BTC, ETH, ...)
REIT = "REAL_ESTATE"  # the projection type of a REIT holding (server/compare_intake.ASSET_MAP)
METAL = "GOLD"  # the projection type of every precious-metal product row (server/compare_intake._type)
METALS = ("GOLD", "SILVER", "PLATINUM")  # the metals with a benchmark price history (backtest/providers/commodities)
DEFAULT_START, DEFAULT_END = date(2015, 12, 31), date(2025, 12, 31)
MONTHLY_FROM = date(2019, 12, 31)  # N-PORT monthly returns start in late 2019


class MissingTicker(ValueError):
    """A mutual fund or ETF holding has no share-class ticker to replay."""

    def __init__(self, holding_id: str, message: str):
        super().__init__(message)
        self.holding_id = holding_id


@lru_cache(maxsize=None)
def fund_provider(sec_data: Path) -> FundProvider:
    provider = FundProvider(ROOT / "data")
    provider.root = sec_data  # the SEC archive may live outside the repo
    provider.blocks.folder = sec_data / "block_returns"
    provider.exposures.root = sec_data
    return provider


@lru_cache(maxsize=None)
def _tbills() -> TBillProvider:
    return TBillProvider(TBILL_CSV)


@lru_cache(maxsize=None)
def _registry() -> Registry:
    return Registry()


def load(data: dict, overrides: dict | None = None, defaults: dict | None = None, indexes: bool = False):
    """(client, CI holdings, {option name: PI holdings}, scenarios, {holding id: ticker}).

    overrides beat everything (the --ticker flag); defaults are used unless the input names a ticker. With
    indexes=True an intake row with an index asset class and no ticker gets the index name (SP500, DJIA, ...)."""
    overrides = dict(overrides or {})
    tickers = dict(defaults or {})

    def ticker(row):
        if row.get("asset_class") == "COMMODITY":  # a metal product follows its metal's benchmark price
            return str(row.get("commodity") or "").strip().upper() or None
        return str(row.get("ticker") or "").strip() or (INDEX_IDENTIFIERS.get(row.get("asset_class")) if indexes else None)

    if "current_holdings" in data:  # intake form -> projection input, exactly as /api/compare_intake does
        from server.compare_intake import DEFAULT_SCENARIOS, convert
        client, current, options = convert(data)
        scenarios = DEFAULT_SCENARIOS
        for n, row in enumerate(data["current_holdings"], 1):
            tickers[row.get("holding_id") or f"h{n}"] = ticker(row)
        for name, option in zip(options, data.get("proposed_options") or []):
            for n, row in enumerate(option.get("holdings") or [], 1):
                tickers[f"{name[:12]}-new{n}"] = ticker(row)
    else:
        client, scenarios = data["client"], data["scenarios"]
        for row in data["current_portfolio"] + data["proposed_portfolio"]:
            if row.get("ticker"):
                tickers[row["id"]] = row["ticker"]
        strip = lambda rows: [{k: v for k, v in r.items() if k != "ticker"} for r in rows]  # noqa: E731
        current, options = strip(data["current_portfolio"]), {"PI": strip(data["proposed_portfolio"])}
    tickers.update(overrides)
    for plan in options.values():  # a kept holding keeps its fund or index
        for row in plan:
            if row.get("keep") and row["id"] not in overrides:
                tickers[row["id"]] = tickers.get(row["keep"])
    return client, current, options, scenarios, tickers


def pay(positions, amount):
    """Take day-1 tax from the portfolio: taxable liquid holdings first, then all liquid holdings, pro rata."""
    for group in ([p for p in positions if p.liquid and p.pool == "TAXABLE"], [p for p in positions if p.liquid]):
        total = sum(p.value for p in group)
        paid = min(amount, total)
        for p in group:
            p.basis *= 1 - paid / total if total else 1
            p.value *= 1 - paid / total if total else 1
        amount -= paid


class Rates:
    """Growth factor of each holding for each period: mutual funds and ETFs on their SEC returns, every other
    holding at the projection's scenario rate. Subclasses add a history source and call super() otherwise."""

    def __init__(self, provider, tickers, scenario):
        self.provider, self.tickers, self.scenario, self.cache = provider, tickers, scenario, {}

    def fund(self, ticker, kind, start, end, frequency):
        key = (ticker, start, end, frequency)
        if key not in self.cache:
            for k in (kind, "ETF" if kind == "MUTUAL_FUND" else "MUTUAL_FUND"):  # trust the archive's fund type
                try:
                    pts = self.provider.history(AssetRequest(k, ticker), start, end, frequency).points
                    break
                except HistoryUnavailable as error:
                    if error.code != "wrong_fund_type":
                        raise
            self.cache[key] = {d: v / pts[i - 1][1] for i, (d, v) in enumerate(pts) if i}
        return self.cache[key]

    def source(self, p):
        """What the holding grows with: a fund ticker or a history label, None for the scenario rate."""
        ticker = self.tickers.get(p.spec["id"])
        if p.kind == REIT and fund_kind(ticker):  # a REIT fund replays its own SEC returns
            return ticker.upper()
        if p.kind in FUNDS or own_fund(p):
            if not ticker or ticker.upper() in NOT_FUNDS:
                raise MissingTicker(p.spec["id"], f"{p.spec['id']} ({p.spec.get('name') or p.kind}) needs a fund "
                                                  f"ticker to replay its history")
            return ticker.upper()
        return None

    def factors(self, p, start, end, frequency):
        ticker = self.source(p)
        if ticker:
            fee = (p.spec["advisory_fee"] + _plan_rate(p)) / (1 if frequency == "annual" else 12)  # fund expenses are in the NAV
            kind = p.kind if p.kind in FUNDS else own_fund(p) or fund_kind(ticker)
            return {d: f * (1 - fee) for d, f in self.fund(ticker, kind, start, end, frequency).items()}
        unit = Position(dict(p.spec), 1.0, 1.0, p.contract_year)
        grow(unit, scenario_rate(p.spec, self.scenario), gross=False)  # the projection's own yearly formula
        unit.value *= 1 - _plan_rate(p)   # grow() knows the holding's own fees; the portfolio's advisory fee is added here
        return defaultdict(lambda: unit.value if frequency == "annual" else unit.value ** (1 / 12))

    def after_tax(self, p, value, income_tax, gain_tax):
        """Value if cashed out: Traditional IRA fully taxed, taxable and contract gains taxed, Roth tax-free."""
        if not p.liquid:
            return 0.0
        if p.pool == "TRAD_IRA":
            return value * (1 - income_tax)
        if p.pool == "ROTH_IRA":
            return value
        return value - max(0.0, value - p.basis) * (gain_tax if p.pool == "TAXABLE" else income_tax)


def own_fund(p) -> str | None:
    """ETF or MUTUAL_FUND when the holding is a fund the projection classes by what it holds (a bond fund, a money
    market fund, a gold trust: server/compare_intake). Its replay is the fund's own SEC returns, as for any fund, not
    the T-bill yield or a metal benchmark that its projection type would otherwise pick."""
    return p.spec.get("fund") if p.spec.get("fund") in FUNDS else None


def _plan_rate(p) -> float:
    """The portfolio's advisory fee as a yearly rate on this holding: the AUM rate plus the retainer as a share of the
    portfolio's value on day one (set by _with_plan_rate), the same rate the common-window backtest charges."""
    plan = p.spec.get("plan_advisory") or {}
    return plan.get("replay_rate", plan.get("aum_rate", 0.0))


def _with_plan_rate(positions: list) -> list:
    total = sum(p.value for p in positions if p.liquid)
    for p in positions:
        plan = p.spec.get("plan_advisory")
        if plan:
            p.spec = {**p.spec, "plan_advisory": {**plan, "replay_rate": equivalent_rate(plan, total)}}
    return positions


def _level_factors(levels: dict, p, frequency):
    """Period growth from observed levels, less the holding's expense ratio and advisory fee."""
    if frequency == "annual":
        levels = {d: v for d, v in levels.items() if (d.month, d.day) == (12, 31)}
    days = sorted(levels)
    fee = (p.spec["expense_ratio"] + p.spec["advisory_fee"] + _plan_rate(p)) / (1 if frequency == "annual" else 12)
    return {b: levels[b] / levels[a] * (1 - fee) for a, b in zip(days, days[1:])}


class TBillRates(Rates):
    """T-bill holdings (TREASURY_BOND, MONEY_MARKET) grow with the 1-year T-bill yield (FRED DGS1)."""

    def tbill(self, p):
        return p.kind in TBILL_TYPES and not own_fund(p)

    def source(self, p):
        return "T-bill yield (DGS1)" if self.tbill(p) else super().source(p)

    def factors(self, p, start, end, frequency):
        if not self.tbill(p):
            return super().factors(p, start, end, frequency)
        return _level_factors(dict(_tbills().history(AssetRequest("TREASURY", "TBILL"), start, end).points),
                              p, frequency)

    def after_tax(self, p, value, income_tax, gain_tax):
        """T-bill interest is ordinary income (federal), not a capital gain."""
        if self.tbill(p) and p.pool == "TAXABLE":
            return value - max(0.0, value - p.basis) * income_tax
        return super().after_tax(p, value, income_tax, gain_tax)


class IndexRates(Rates):
    """A holding whose ticker is SP500, DJIA, NASDAQ or RUSSELL2000 grows with that index's month-end PRICE
    levels (no dividends, so the return is understated by the index's yield). A REIT that is not a fund (a listed
    REIT, or no ticker) grows with the FTSE Nareit All Equity REITs TOTAL return index."""

    def index(self, p):
        ticker = (self.tickers.get(p.spec["id"]) or "").upper()
        if ticker in INDEX_KINDS:
            return ticker
        return "NAREIT" if p.kind == REIT and not fund_kind(ticker) else None

    def source(self, p):
        name = self.index(p)
        return INDEX_NAMES[name] if name else super().source(p)

    def factors(self, p, start, end, frequency):
        name = self.index(p)
        if name is None:
            return super().factors(p, start, end, frequency)
        series = _registry().history(AssetRequest(INDEX_KINDS[name], name), start, end, "monthly")
        return _level_factors(dict(series.points), p, frequency)


class CryptoRates(Rates):
    """A crypto holding with a coin symbol grows with that coin's month-end closes (data/crypto/<SYMBOL>.csv, read
    through backtest/providers/crypto). A coin pays no income, so the price change is its whole return."""

    def coin(self, p):
        return (self.tickers.get(p.spec["id"]) or "").strip().upper() if p.kind == CRYPTO else ""

    def source(self, p):
        coin = self.coin(p)
        return f"{coin} month-end closes" if coin else super().source(p)

    def factors(self, p, start, end, frequency):
        coin = self.coin(p)
        if not coin:
            return super().factors(p, start, end, frequency)
        series = _registry().history(AssetRequest(CRYPTO, coin), start, end, "monthly")
        return _level_factors(dict(series.points), p, frequency)

    def first_month(self, specs) -> tuple[date | None, str]:
        """The latest first month-end among the coins in these holdings (and which coin), so the replay can start
        where every coin has prices. Coins without saved prices are left for the replay to report."""
        latest, which = None, ""
        provider = _registry().provider(CRYPTO)
        for spec in specs:
            coin = (self.tickers.get(spec["id"]) or "").strip().upper() if spec.get("asset_type") == CRYPTO else ""
            if not coin:
                continue
            try:
                levels = provider.levels(AssetRequest(CRYPTO, coin))
            except HistoryUnavailable:
                continue
            if levels and (latest is None or min(levels) > latest):
                latest, which = min(levels), coin
        return latest, which


class MetalRates(Rates):
    """A gold, silver or platinum product grows with its metal's monthly average benchmark prices (World Bank Pink Sheet,
    read through backtest/providers/commodities: the history the commodity backtest uses), less the product's own
    expense ratio and advisory fee. A metal pays no income, so the price change is its whole return."""

    def metal(self, p):
        code = (self.tickers.get(p.spec["id"]) or "").strip().upper() if p.kind == METAL else ""
        return code if code in METALS else ""

    def source(self, p):
        metal = self.metal(p)
        return f"{metal.title()} benchmark monthly average prices" if metal else super().source(p)

    def factors(self, p, start, end, frequency):
        metal = self.metal(p)
        if not metal:
            return super().factors(p, start, end, frequency)
        series = _registry().history(AssetRequest("COMMODITY", metal), start, end, "monthly")
        return _level_factors(dict(series.points), p, frequency)


class StockRates(Rates):
    """An individual stock with a ticker grows with its own month-end closes (data/stocks/<TICKER>.csv, price only:
    dividends are not included) when they cover the replay; otherwise at the scenario rate, as before."""

    def stock(self, p, start=None, end=None):
        ticker = (self.tickers.get(p.spec["id"]) or "").strip().upper() if p.kind == "STOCK" else ""
        if not ticker:
            return "", None
        try:
            provider = _registry().provider("LISTED_EQUITY")
            levels = provider.own_levels(ticker)
        except (HistoryUnavailable, ValueError):
            return "", None
        if levels is None or (start is not None and (month_end(start) < min(levels) or end > max(levels))):
            return "", None
        return ticker, levels

    def source(self, p):
        ticker, _ = self.stock(p)
        return f"{ticker} own month-end closes (price only)" if ticker else super().source(p)

    def factors(self, p, start, end, frequency):
        ticker, levels = self.stock(p, start, end)
        if not ticker:
            return super().factors(p, start, end, frequency)
        return _level_factors({d: v for d, v in levels.items() if month_end(start) <= d <= end}, p, frequency)


class AllRates(StockRates, MetalRates, CryptoRates, IndexRates, TBillRates):
    """Stocks, metals and coins on their own prices, then indexes, then T-bills, then mutual funds and ETFs, then the
    scenario rate."""


RATES = {"funds": Rates, "tbills": TBillRates, "indexes": IndexRates, "all": AllRates}


def replay(positions, rates, start, end, frequency, taxes):
    """[(day, market value, after-tax value)] at the start and at every common period end."""
    facs = [rates.factors(p, start, end, frequency) for p in positions]
    fund_days = [set(f) for f in facs if not isinstance(f, defaultdict)]
    if fund_days:
        days = sorted(set.intersection(*fund_days))
    elif frequency == "annual":
        days = [d for d in (date(y, 12, 31) for y in range(start.year + 1, end.year + 1)) if d <= end]
    else:
        days, d = [], start
        while (d := month_end(date(d.year + d.month // 12, d.month % 12 + 1, 1))) <= end:
            days.append(d)
    values = [p.value for p in positions]
    rows = []
    for day in [start, *days]:
        if day != start:
            values = [v * f[day] for v, f in zip(values, facs)]
        rows.append((day, sum(v for p, v in zip(positions, values) if p.liquid),
                     sum(rates.after_tax(p, v, *taxes) for p, v in zip(positions, values))))
    return rows


def _stats(rows):
    days, vals = [r[0] for r in rows], [r[1] for r in rows]
    steps = [b / a - 1 for a, b in zip(vals, vals[1:]) if a]   # none when the window holds no whole period
    return {"value": vals[-1], "after_tax": rows[-1][2], "cagr": cagr(days, vals) if len(vals) > 1 else None,
            "max_drawdown": max_drawdown(vals), "worst_period": min(steps) if steps else None}


def _section(ci, pi):
    """Rows and summary of one replay of CI and PI over the same dates."""
    return {"rows": [{"date": d, "ci": cv, "pi": pv, "ci_after_tax": ct, "pi_after_tax": pt}
                     for (d, cv, ct), (_, pv, pt) in zip(ci, pi)],
            "summary": {"CI": _stats(ci), "PI": _stats(pi),
                        "pi_ahead": sum(p[2] > c[2] for c, p in zip(ci[1:], pi[1:])), "periods": len(ci) - 1}}


def _holdings(positions, rates):
    return [{"id": p.spec["id"], "name": p.spec.get("name") or p.kind, "kind": p.kind, "account": p.pool,
             "value": p.value, "source": rates.source(p) or "projection rate"}
            for p in positions if p.value > 0.5]


def tbill_model_check(client, current, scenario, start, end):
    """The T-bill projection model (core/tbill.py, AR(1) on yearly yields), fitted only on the yields known at
    the switch date, against the yields that followed; and the fixed rate projections/new gives each T-bill."""
    from core.tbill import model
    years, yields, *_ = model(TBILL_CSV)
    known = np.array([r for y, r in zip(years, yields) if y <= start.year])
    actual = {int(y): float(r) for y, r in zip(years, yields) if start.year < y <= end.year}
    if len(known) < 3 or not actual:
        return {"unavailable": f"T-bill yields cover {int(years[0])}-{int(years[-1])}; the model needs years "
                               f"before and after {start.year}."}
    phi, c = np.polyfit(known[:-1], known[1:], 1)
    phi = min(float(phi), 0.999)
    mu = float(c) / (1 - phi)
    path, r = [], float(known[-1])  # as in core/tbill.py: the first year earns the latest known yield
    for _ in actual:
        path.append(r)
        r = mu + phi * (r - mu)
    ci, _ = build_portfolio(current, None, int(client["current_age"]), gross=False)
    fixed = {}
    for p in ci:
        if p.kind in TBILL_TYPES and not own_fund(p):
            unit = Position(dict(p.spec), 1.0, 1.0)
            grow(unit, scenario_rate(p.spec, scenario), gross=False)
            fixed[p.spec["id"]] = unit.value - 1
    n = len(actual)
    columns = [("actual", list(actual.values())), ("AR(1) model", path)]
    columns += [(f"fixed {k} ({scenario.get('name')})", [v] * n) for k, v in fixed.items()]
    growth = [{"name": name, "growth": g, "annual": g ** (1 / n) - 1}
              for name, g in ((name, float(np.prod([1 + x for x in rs]))) for name, rs in columns)]
    err = np.array(path) - np.array(list(actual.values()))
    return {"fitted_from": int(years[0]), "fitted_to": start.year, "long_run_mean": mu, "persistence": phi,
            "years": [{"year": y, "actual": a, "model": m, "fixed": dict(fixed)} for (y, a), m in zip(actual.items(), path)],
            "growth": growth, "error": {"mean": float(err.mean()), "mean_absolute": float(np.abs(err).mean())}}


def run_switch(data: dict, *, assets: str = "all", start: date = DEFAULT_START, end: date = DEFAULT_END,
               scenario: str = "Base", income_tax: float = 0.24, gain_tax: float = 0.15,
               tickers: dict | None = None, default_tickers: dict | None = None,
               sec_data: Path | str = SEC_DATA) -> dict:
    """The CI -> PI switch replayed on history for every proposed option (see the module docstring)."""
    if assets not in RATES:
        raise ValueError(f"assets must be one of {', '.join(RATES)}")
    if start >= end:
        raise ValueError("start must be before end")
    # the yearly replay runs from one 31 December to another: a date inside a year is moved to the year end it was
    # really using (the start's own year end, the last year end on or before the end), and the result says so
    asked = (start, end)
    if (start.month, start.day) != (12, 31):
        start = date(start.year, 12, 31)
    if (end.month, end.day) != (12, 31):
        end = date(end.year - 1, 12, 31)
    if start >= end:
        raise ValueError("the replay needs at least one whole calendar year between start and end")
    refused = {}
    if "current_holdings" in data:   # a proposal the projection refuses is left out and reported; the others replay
        from server.compare_intake import refused_message, screen_payload
        data, refused = screen_payload(data)
        if refused and not data.get("proposed_options"):
            raise ValueError(refused_message(refused))
    client, current, options, scenarios, ids = load(data, tickers, default_tickers, indexes=assets in ("all", "indexes"))
    chosen = next((s for s in scenarios if s.get("name") == scenario), scenarios[0])
    rates = RATES[assets](fund_provider(Path(sec_data)), ids, chosen)
    taxes, age = (income_tax, gain_tax), int(client["current_age"])
    m_start = max(start, MONTHLY_FROM)
    start_note = ""
    if (start, end) != asked:
        start_note = (f"The replay runs on whole calendar years, {start} to {end} "
                      f"(asked for {asked[0]} to {asked[1]}).")
    if isinstance(rates, CryptoRates):  # a coin younger than the window: start where every coin has prices
        first, coin = rates.first_month([*current, *(row for plan in options.values() for row in plan)])
        if first is not None and first > start:
            yearly_start = max(start, date(first.year, 12, 31))
            if yearly_start < end:
                start_note = (start_note + " " if start_note else "") + (f"{coin} prices begin {first}, so the yearly replay starts {yearly_start} instead of "
                              f"{start}" + (f" and the monthly replay starts {max(m_start, first)}"
                                            if first > m_start else "") + ".")
                start, m_start = yearly_start, max(m_start, first)
    out = {"assets": assets, "start": start, "end": end, "monthly_start": m_start, "scenario": chosen.get("name"),
           "income_tax": income_tax, "gain_tax": gain_tax, "options": [], "start_note": start_note}

    for name, plan in options.items():
        ci, _ = build_portfolio(current, None, age, gross=False)
        pi, day1 = build_portfolio(current, plan, age, gross=False, client=client)
        charges = project(client, current, plan, [chosen])["scenarios"][0]["strategies"]["PI"]["day1_charges"]
        pay(pi, charges.get("tax_total", 0.0))
        _with_plan_rate(ci), _with_plan_rate(pi)
        option = {"name": name, "current": _holdings(ci, rates), "proposed": _holdings(pi, rates),
                  "day1_costs": {"exit_and_surrender": charges["exit_and_surrender"],
                                 "purchase_fees": charges["purchase_fees"], "tax": charges.get("tax_total", 0.0)},
                  "notes": list(day1.notes)}
        out["options"].append(option)
        try:
            ci_y = replay(ci, rates, start, end, "annual", taxes)
            pi_y = replay(pi, rates, start, end, "annual", taxes)
        except HistoryUnavailable as error:
            option["yearly"] = {"unavailable": str(error)}
            continue
        option["yearly"] = _section(ci_y, pi_y)
        option["later_switch"] = []
        for d, *_ in ci_y[:-1]:
            c = replay(ci, rates, d, end, "annual", taxes)[-1][2]
            p = replay(pi, rates, d, end, "annual", taxes)[-1][2]
            option["later_switch"].append({"switch_on": d, "ci_after_tax": c, "pi_after_tax": p})
        try:
            option["monthly"] = _section(replay(ci, rates, m_start, end, None, taxes),
                                         replay(pi, rates, m_start, end, None, taxes))
        except HistoryUnavailable as error:
            option["monthly"] = {"unavailable": str(error)}

    has_tbills = any(spec.get("asset_type") in TBILL_TYPES and not spec.get("fund") for spec in current)
    if assets == "tbills" or (assets == "all" and has_tbills):
        out["tbill_model"] = tbill_model_check(client, current, chosen, start, end)
    out["refused"] = refused   # {proposal name: why the projection refused it}; it is not replayed
    return out


# ----------------------------------------- printing, for the scripts -----------------------------------------

def _print_summary(section, unit):
    s = section["summary"]
    for name in ("CI", "PI"):
        x = s[name]
        print(f"  {name}: value {x['value']:,.0f}  after tax {x['after_tax']:,.0f}  CAGR {x['cagr']:.2%}  "
              f"max drawdown {x['max_drawdown']:.2%}  worst {unit} {x['worst_period']:.2%}")
    print(f"  PI ahead of CI after tax at {s['pi_ahead']} of {s['periods']} {unit} ends")


def _print_holdings(label, rows):
    print(f"  {label}:")
    for h in rows:
        print(f"    {h['id']:<16}{h['name'][:34]:<36}{h['account']:<10}{h['value']:>12,.0f}   {h['source']}")


def report(out: dict, input_path) -> None:
    """Print run_switch's result as the scripts' tables A, B, C (and D when present)."""
    print(f"Input {input_path}  |  switch {out['start']}  |  non-fund holdings: {out['scenario']} scenario rate  |  "
          f"cash-out tax: income {out['income_tax']:.0%}, gains {out['gain_tax']:.0%}")
    for option in out["options"]:
        print(f"\n=== {option['name']} ===")
        _print_holdings("CI", option["current"])
        _print_holdings("PI after day 1", option["proposed"])
        c = option["day1_costs"]
        print(f"  Day-1 costs (projection): exit/surrender {c['exit_and_surrender']:,.0f}, purchase fees "
              f"{c['purchase_fees']:,.0f}, tax {c['tax']:,.0f}")
        for note in option["notes"]:
            print(f"  Note: {note}")
        if "unavailable" in option["yearly"]:
            print(f"  Yearly backtest unavailable: {option['yearly']['unavailable']}")
            continue
        print(f"\n  A. Switch on {out['start']}, value at each year end")
        print(f"  {'date':<12}{'CI':>12}{'PI':>12}{'PI - CI':>11}{'CI after tax':>15}{'PI after tax':>15}{'PI - CI':>11}")
        for r in option["yearly"]["rows"]:
            cv, pv, ct, pt = r["ci"], r["pi"], r["ci_after_tax"], r["pi_after_tax"]
            print(f"  {r['date'].isoformat():<12}{cv:>12,.0f}{pv:>12,.0f}{pv - cv:>+11,.0f}{ct:>15,.0f}{pt:>15,.0f}"
                  f"{pt - ct:>+11,.0f}")
        _print_summary(option["yearly"], "year")
        print(f"\n  B. Switch made at a later year end, value on {out['end']} after tax")
        print(f"  {'switch on':<12}{'CI':>12}{'PI':>12}{'PI - CI':>11}")
        for r in option["later_switch"]:
            c, p = r["ci_after_tax"], r["pi_after_tax"]
            print(f"  {r['switch_on'].isoformat():<12}{c:>12,.0f}{p:>12,.0f}{p - c:>+11,.0f}")
        print(f"\n  C. Switch on {out['monthly_start']}, every month end (monthly returns)")
        if "unavailable" in option["monthly"]:
            print(f"  Monthly backtest unavailable: {option['monthly']['unavailable']}")
        else:
            _print_summary(option["monthly"], "month")
    if "tbill_model" in out:
        _print_tbill_model(out["tbill_model"])


def _print_tbill_model(m):
    if "unavailable" in m:
        print(f"\nD. T-bill projection model check unavailable: {m['unavailable']}")
        return
    print(f"\nD. T-bill projection model check: fitted on {m['fitted_from']}-{m['fitted_to']} "
          f"(long-run mean {m['long_run_mean']:.2%}, persistence {m['persistence']:.2f}), then compared with the "
          f"yields that followed")
    fixed = m["years"][0]["fixed"]
    head = "".join(f"{'fixed ' + k:>12}" for k in fixed)
    print(f"  {'year':<6}{'actual':>9}{'AR(1) model':>13}{head}")
    for row in m["years"]:
        print(f"  {row['year']:<6}{row['actual']:>9.2%}{row['model']:>13.2%}"
              + "".join(f"{v:>12.2%}" for v in row["fixed"].values()))
    for g in m["growth"]:
        print(f"  {g['name']:<24} $1 -> ${g['growth']:.3f}  ({g['annual']:.2%} a year)")
    print(f"  AR(1) model error: mean {m['error']['mean']:+.2%}, mean absolute {m['error']['mean_absolute']:.2%} a year")


def cli(doc: str, assets: str, default_input: Path) -> None:
    """The command line shared by the three scripts."""
    import json
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=Path, default=default_input, help="projection input or intake form JSON")
    ap.add_argument("--ticker", action="append", default=[], metavar="ID=TICKER",
                    help="fund (or index) for a holding id (repeatable); overrides the JSON")
    ap.add_argument("--scenario", default="Base", help="projection scenario for holdings without history")
    ap.add_argument("--start", type=date.fromisoformat, default=DEFAULT_START, help="switch date (Dec 31)")
    ap.add_argument("--end", type=date.fromisoformat, default=DEFAULT_END, help="last date (Dec 31)")
    ap.add_argument("--income-tax", type=float, default=0.24, help="rate on Traditional IRA / annuity gains cashed out")
    ap.add_argument("--gain-tax", type=float, default=0.15, help="rate on taxable gains cashed out")
    ap.add_argument("--data", type=Path, default=SEC_DATA, help="SEC mutual fund / ETF data folder")
    a = ap.parse_args()
    data = json.loads(a.input.read_text(encoding="utf-8"))
    defaults = SAMPLE_TICKERS if a.input.resolve() == SAMPLE.resolve() else None
    try:
        out = run_switch(data, assets=assets, start=a.start, end=a.end, scenario=a.scenario,
                         income_tax=a.income_tax, gain_tax=a.gain_tax,
                         tickers=dict(t.split("=", 1) for t in a.ticker), default_tickers=defaults, sec_data=a.data)
    except MissingTicker as error:
        raise SystemExit(f"{error}: --ticker {error.holding_id}=TICKER") from None
    report(out, a.input)
