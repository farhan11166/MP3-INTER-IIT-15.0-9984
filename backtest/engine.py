"""Compare current, proposed, and selectively transitioned portfolios."""

from __future__ import annotations

import calendar
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from math import expm1, isfinite, log1p, sqrt
from statistics import mean, stdev
from typing import Callable, Sequence

from core.inflation import CPI_FILE, load_monthly_cpi
from core.transition import Position, evaluate, realised_gain

from .contracts import AssetRequest, HistoricalSeries, HistoryUnavailable, month_end
from .registry import DATA_DIR, Registry
from .sources.french import shift_month_end

HORIZONS = (1, 3, 5, 10)
ROLLING_MAX_WINDOWS = 240  # more windows than this are thinned evenly: each one is a full CI / PI / RI evaluation
TAXABLE = "TAXABLE_BROKERAGE"
RETAIN = "RET_AS_IS"
RISK_FREE_RATE = 0.035
DEFAULT_PLANNING_AGE = 90  # a switch must pay back its cost before this age (the planning horizon)
MARKET_DATE_TOLERANCE = timedelta(days=7)


# Index asset classes and the identifier each uses when the form gives no ticker.
INDEX_IDENTIFIERS = {"SP500_INDEX": "SP500", "DJIA_INDEX": "DJIA", "NASDAQ_INDEX": "NASDAQ",
                     "RUSSELL2000_INDEX": "RUSSELL2000"}

# Indexes whose files have no dividends. They are allowed beside total-return holdings (the results say they are
# understated by the dividend yield) instead of blocking the whole portfolio.
PRICE_ONLY_ALLOWED = ("DJIA_INDEX", "NASDAQ_INDEX", "RUSSELL2000_INDEX")


@dataclass(frozen=True)
class Holding:
    asset_class: str
    value: float
    ticker: str | None = None
    wrapper: str = TAXABLE
    cost_basis: float | None = None
    expense_ratio: float = 0.0
    advisory_fee: float = 0.0
    turnover_tax: float = 0.0
    contract_fee: float | None = None
    exit_charge: float = 0.0
    fixed_rate: float | None = None
    guaranteed: bool = False
    lockup_years: float = 0.0
    payout_rate: float | None = None
    expense_in_price: bool = False
    industry: str | None = None
    mode: str = "observed"
    confirmed_us_common_stock: bool = False
    gain_term: str | None = None
    purchase_date: str | None = None
    distribution_tax_by_year: tuple[tuple[int, float], ...] = ()
    annuity_index: str | None = None  # indexed annuity: the index it credits (SP500, DJIA, NASDAQ, RUSSELL2000)
    cap: float | None = None  # indexed annuity: highest credited rate per contract year
    floor: float | None = None  # indexed annuity: lowest credited rate per contract year
    participation: float | None = None  # indexed annuity: share of the index return credited
    commodity_tax_treatment: str | None = None
    commodity_product: str | None = None

    @property
    def asset(self) -> AssetRequest:
        if self.asset_class in ("INDIVIDUAL_STOCK", "LISTED_EQUITY"):
            if self.industry:
                return AssetRequest("FF49_INDUSTRY", self.industry)
            mode = "industry_proxy" if self.mode == "observed" else self.mode
            return AssetRequest("LISTED_EQUITY", self.ticker or "", mode, self.confirmed_us_common_stock)
        if self.asset_class == "REIT":  # a listed REIT, or no ticker: the Nareit index (a REIT fund is routed as a fund)
            return AssetRequest("REIT_INDEX", "NAREIT")
        if self.asset_class == "INDEXED_ANNUITY":  # the terms come from the contract; there are no defaults
            return AssetRequest("INDEXED_ANNUITY", f"{self.annuity_index}:{self.cap}:{self.floor}:{self.participation}")
        if self.asset_class == "FIXED_ANNUITY":
            return AssetRequest("FIXED_ANNUITY", f"FIXED:{self.fixed_rate}")
        identifier = self.ticker or INDEX_IDENTIFIERS.get(self.asset_class, "")
        return AssetRequest(self.asset_class, identifier, self.mode, self.confirmed_us_common_stock)

    @property
    def annual_drag(self) -> float:
        """Apply supplied costs and taxable turnover drag."""
        tax = self.turnover_tax if self.wrapper == TAXABLE else 0.0
        fee = self.contract_fee or 0.0
        fee_embedded = self.expense_in_price or self.asset_class in ('MUTUAL_FUND', 'ETF')
        expense = 0.0 if fee_embedded else self.expense_ratio
        return expense + self.advisory_fee + fee + tax

    @property
    def guaranteed_rate(self) -> float:
        if self.payout_rate is not None:
            return self.payout_rate
        if self.fixed_rate is not None:
            return self.fixed_rate
        return 0.0

    @property
    def liquid(self) -> bool:
        return self.lockup_years == 0 and not self.guaranteed


@dataclass(frozen=True)
class Sleeve:
    sleeve_id: str
    current: Holding
    proposed: Holding
    action: str = RETAIN
    tx_flat_fee: float = 0.0
    tx_slippage_bps: float = 0.0
    early_penalty_rate: float = 0.0
    retained_advisory_fee: float | None = None   # a kept holding under the proposal's adviser: its yearly advisory rate
    moved_from_ira: float = 0.0   # a new holding outside the traditional IRA bought with money taken out of it


@dataclass(frozen=True)
class Friction:
    capital_gains: float = 0.0
    conversion_tax: float = 0.0
    early_penalty: float = 0.0
    exit_cost: float = 0.0
    transaction_cost: float = 0.0
    unpriced_costs: tuple[str, ...] = ()

    @property
    def total(self) -> float:
        return self.capital_gains + self.conversion_tax + self.early_penalty + self.exit_cost + self.transaction_cost

    def __add__(self, other: Friction) -> Friction:
        return Friction(
            self.capital_gains + other.capital_gains,
            self.conversion_tax + other.conversion_tax,
            self.early_penalty + other.early_penalty,
            self.exit_cost + other.exit_cost,
            self.transaction_cost + other.transaction_cost,
            self.unpriced_costs + other.unpriced_costs,
        )


@dataclass(frozen=True)
class Metrics:
    cagr: dict[int, float | None]
    max_drawdown_10yr: float
    volatility_10yr: float
    sortino_ratio_10yr: float | None
    observed_cagr: float | None
    # Length in years of the window behind observed_cagr and the *_10yr risk figures:
    # the last 10 years, or the whole shared history when that is shorter.
    window_years: float = 0.0
    # Growth of the money actually invested (from the value after day-1 costs). The CAGRs above are measured from the
    # capital before those costs, so they are net of them; break-even uses this one and charges the cost separately.
    invested_cagr: float | None = None


@dataclass(frozen=True)
class Portfolio:
    values: list[float]
    metrics: Metrics
    friction: Friction
    annual_drag: float
    projection_cagr: float
    guaranteed_income: float
    before_drag_values: list[float]
    guaranteed_only: bool
    gross_values: list[float]
    starting_liquidity: float


@dataclass(frozen=True)
class SleeveDecision:
    sleeve_id: str
    action: str
    approve_sleeve: bool
    reason: str
    current_source: str
    proposed_source: str
    keep_metrics: Metrics
    switch_metrics: Metrics
    friction: Friction
    breakeven_years: float
    analytical_breakeven_years: float | None
    first_breakeven_date: date | None
    sustained_breakeven_date: date | None
    first_breakeven_years: float | None
    sustained_breakeven_years: float | None


@dataclass(frozen=True)
class Backtest:
    dates: list[date]
    portfolios: dict[str, Portfolio]
    decisions: list[SleeveDecision]
    periods_per_year: int
    return_basis: str
    real: dict
    windows: dict[int, Backtest | str] = field(default_factory=dict)
    rolling: dict | str | None = None  # the sliding-window summary when rolling_years was asked for (see _rolling)


class IncompleteHistory(ValueError):
    def __init__(self, issues: list[dict]):
        super().__init__("; ".join(issue["message"] for issue in issues))
        self.issues = issues


def _shared_monthly_range(assets, coverage, start: date, end: date) -> tuple[date, date]:
    start_month = month_end(start)
    dates = None
    issues = []
    for asset in assets:
        try:
            available = coverage(asset, end)
        except HistoryUnavailable as error:
            issues.append({"asset": asset, "code": error.code, "message": str(error)})
            continue
        if available is None:
            continue
        in_range = {day for day in available if start_month < day <= end}
        if not in_range:
            issues.append({"asset": asset, "code": "no_history_in_range",
                           "message": f"No reported monthly returns between {start} and {end}."})
        dates = in_range if dates is None else dates & in_range
    if issues:
        raise IncompleteHistory(issues)
    if dates is None:
        return start, end
    if not dates:
        raise IncompleteHistory([{"asset": asset, "code": "no_shared_history",
                                  "message": "The selected holdings have no shared monthly returns in this date range."}
                                 for asset in assets])
    runs: list[list[date]] = []
    for day in sorted(dates):
        if not runs or shift_month_end(runs[-1][-1], 1) != day:
            runs.append([])
        runs[-1].append(day)
    longest = max(runs, key=lambda run: (len(run), run[-1]))
    return shift_month_end(longest[0], -1), longest[-1]


def load_histories(holdings: Sequence[Holding], market: Registry, start: date, end: date,
                   ) -> tuple[dict[AssetRequest, HistoricalSeries], str]:
    assets = dict.fromkeys(holding.asset for holding in holdings if holding.value > 0)
    if not assets:
        raise ValueError("Provide at least one holding with a positive allocation")
    frequency = "monthly" if any(market.default_frequency(asset.kind) == "monthly" for asset in assets) else "daily"
    identity_date = end
    coverage = getattr(market, "monthly_return_dates", None)
    if frequency == "monthly" and coverage is not None:
        start, end = _shared_monthly_range(assets, coverage, start, end)
    found = {}
    issues = []
    for asset in assets:
        try:
            if end != identity_date and asset.kind in ("MUTUAL_FUND", "ETF"):
                found[asset] = market.history(asset, start, end, frequency, identity_date=identity_date)
            else:
                found[asset] = market.history(asset, start, end, frequency)
        except HistoryUnavailable as error:
            issues.append({"asset": asset, "code": error.code, "message": str(error)})
    if not issues and len({series.return_basis for series in found.values()}) > 1:
        for asset in [a for a in found if a.kind == "SP500_INDEX"]:  # price index beside total-return holdings
            try:
                found[asset] = market.history(replace(asset, kind="SP500_TR"), start, end, frequency)
            except HistoryUnavailable:
                pass  # no total-return substitute: the check below reports the mismatch
    strict = [series.return_basis for asset, series in found.items()
              if asset.kind not in (*PRICE_ONLY_ALLOWED, "COMMODITY", "LISTED_EQUITY")]   # a stock's own prices are price only
    if not issues and len(set(strict)) > 1:
        issues.extend({"asset": asset, "code": "different_return_basis",
                       "message": "Portfolio analysis needs a shared return basis. "
                       "Price and total return series can be replayed side by side."} for asset in found)
    if issues:
        raise IncompleteHistory(issues)
    return found, frequency


def cagr(dates: Sequence[date], values: Sequence[float]) -> float | None:
    """Annualize growth over the actual elapsed calendar time."""
    if len(values) < 2 or dates[-1] <= dates[0] or values[0] <= 0:
        return None
    years = (dates[-1] - dates[0]).days / 365.25
    return (values[-1] / values[0]) ** (1 / years) - 1


def max_drawdown(values: Sequence[float]) -> float:
    """Return the largest peak-to-trough loss as a positive decimal."""
    peak = worst = 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, 1 - value / peak)
    return worst


def window_performance(
    dates: Sequence[date], values: Sequence[float], periods_per_year: int, *,
    starting_capital: float | None = None,
) -> dict:
    """Measure investor return and periodic risk at the original valuation frequency."""
    capital = values[0] if starting_capital is None else starting_capital
    returns = [after / before - 1 for before, after in zip(values, values[1:]) if before > 0]
    return {
        "ending_value": values[-1],
        "total_return": values[-1] / capital - 1 if capital > 0 else None,
        "cagr": cagr(dates, [capital, *values[1:]]),
        "volatility": stdev(returns) * sqrt(periods_per_year) if len(returns) >= 2 else None,
        "max_drawdown": max_drawdown(values),
    }


def real_backtest(dates: Sequence[date], values: dict[str, Sequence[float]],
                  cpi: dict[date, float], *, periods_per_year: int = 252,
                  starting_capital: float | None = None) -> dict:
    """Measure all paths over the same uninterrupted CPI-covered observations."""
    levels = [cpi.get(month_end(day)) for day in dates]
    spans = []
    start = 0
    for i, level in enumerate([*levels, None]):
        if level is None:
            if i - start >= 2:
                spans.append((start, i))
            start = i + 1
    if not spans:
        return {"dates": [], "values": {}, "metrics": {},
                "note": "Real results unavailable. CPI covers fewer than two consecutive valuations."}
    first, stop = max(spans, key=lambda span: (dates[span[1] - 1] - dates[span[0]], span[1]))
    covered = dates[first:stop]
    factors = [levels[first] / level for level in levels[first:stop]]
    real_values = {key: [value * factor for value, factor in zip(path[first:stop], factors, strict=True)]
                   for key, path in values.items()}
    return {
        "dates": covered, "values": real_values,
        "metrics": {
            key: window_performance(covered, path, periods_per_year,
                                    starting_capital=starting_capital if first == 0 else None)
            for key, path in real_values.items()
        },
        "note": (f"Real results cover {covered[0]} to {covered[-1]}. CPI coverage limits the continuous window."
                 if first != 0 or stop != len(dates) else ""),
    }


def sortino_ratio(
    returns: Sequence[float], rf_annual: float = RISK_FREE_RATE, *, guaranteed: bool = False,
    periods_per_year: int = 252,
) -> float | None:
    """Annualize mean excess return and downside deviation at the source frequency."""
    if not returns:
        return None
    hurdle = expm1(log1p(rf_annual) / periods_per_year)
    downside = sqrt(mean(min(0.0, value - hurdle) ** 2 for value in returns) * periods_per_year)
    if downside == 0:
        return 5.0 if guaranteed else None
    return mean(value - hurdle for value in returns) * periods_per_year / downside


def years_ago(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # February 29 in a non-leap year
        return day.replace(year=day.year - years, day=28)


def covers_window(dates: Sequence[date], start: date, end: date) -> bool:
    """Allow a few days at either boundary for weekends and exchange holidays."""
    return (len(dates) >= 2 and dates[0] <= start + MARKET_DATE_TOLERANCE
            and dates[-1] >= end - MARKET_DATE_TOLERANCE)


def metrics(
    dates: Sequence[date], values: Sequence[float], *, guaranteed: bool = False,
    risk_free_rate: float = RISK_FREE_RATE, periods_per_year: int = 252,
    starting_capital: float | None = None,
) -> Metrics:
    """Measure complete horizons and keep the available-period estimate separately.

    `starting_capital` is the money on hand before the day-1 costs (values[0] is what is left after them). Every
    window is measured as if the switch were made at that window's start: its first value is scaled back up by the
    share the day-1 costs took, so each CAGR and the drawdown are net of tax, transaction and exit costs whether or
    not the replay happens to begin on the window's first day (the default replay is a year longer than 10 years).
    `invested_cagr` alone is the growth of the invested money, which the break-even formula needs."""
    if len(dates) != len(values) or not dates:
        raise ValueError("Metrics need a nonempty value for each date")
    capital = values[0] if starting_capital is None else starting_capital
    kept = values[0] / capital if capital > 0 and values[0] > 0 else 1.0   # the share left after the day-1 costs
    net = lambda i: [values[i] / kept, *values[i + 1:]]  # i == 0: [capital, ...]
    windows = {
        years: next(i for i, day in enumerate(dates) if day >= years_ago(dates[-1], years))
        for years in HORIZONS
    }
    annualized = {
        years: cagr(dates[i:], net(i))
        if covers_window(dates[i:], years_ago(dates[-1], years), dates[-1]) else None
        for years, i in windows.items()
    }
    trailing = values[windows[10]:]
    returns = [after / before - 1 for before, after in zip(trailing, trailing[1:]) if before > 0]
    volatility = stdev(returns) * sqrt(periods_per_year) if len(returns) >= 2 else 0.0
    start = windows[10]
    drawdown_path = [trailing[0] / kept, *trailing] if capital > values[0] else trailing  # the cost is the first fall
    return Metrics(
        annualized, max_drawdown(drawdown_path), volatility,
        sortino_ratio(returns, rf_annual=risk_free_rate, guaranteed=guaranteed, periods_per_year=periods_per_year),
        cagr(dates[start:], net(start)),
        (dates[-1] - dates[start]).days / 365.25,
        cagr(dates[start:], trailing),
    )


def break_even_horizon(
    current_cagr: float | None, proposed_cagr: float | None, principal: float, friction: float,
) -> float | None:
    """Solve for catch-up under constant net growth rates, without rounding."""
    if (current_cagr is None or proposed_cagr is None or proposed_cagr < current_cagr
            or principal <= 0 or friction >= principal):
        return None
    if friction <= 0:
        return 0.0
    if proposed_cagr == current_cagr or current_cagr <= -1:
        return None
    return -log1p(-friction / principal) / (log1p(proposed_cagr) - log1p(current_cagr))


def breakeven_years(
    current_cagr: float | None, proposed_cagr: float | None, principal: float, friction: float,
) -> float:
    """Return the submission format's rounded estimate or its 99 sentinel."""
    years = break_even_horizon(current_cagr, proposed_cagr, principal, friction)
    return 99.0 if years is None else min(99.0, round(years, 1))


def empirical_breakeven(
    dates: Sequence[date], keep: Sequence[float], switch: Sequence[float],
) -> tuple[date | None, date | None]:
    """Return the first catch-up and the start of the final unbroken lead."""
    first = sustained = None
    for day, old, new in zip(dates, keep, switch, strict=True):
        if new >= old:
            first = first or day
            sustained = sustained or day
        else:
            sustained = None
    return first, sustained


ANNUITY_CLASSES = {"FIXED_ANNUITY", "INDEXED_ANNUITY"}
# The 10% tax on an early distribution of a non-qualified annuity's gain. The same numbers as projections/new/taxes.py
# (EARLY_PENALTY, PENALTY_FREE_AGE: 59 1/2 rounded up); tests/test_tax_consistency.py checks they stay equal.
EARLY_PENALTY, PENALTY_FREE_AGE = 0.10, 60


@dataclass(frozen=True)
class StockTaxRates:
    short_term: float | None = None
    long_term: float | None = None
    effective_niit: float | None = None
    ordinary_gain: float | None = None  # rate on a gain taxed as ordinary income, i.e. an annuity's (None: the gain rate)
    commodity_sale_tax: Callable[[float, str, str | None], float] | None = None

    def __post_init__(self) -> None:
        if any(rate is not None and not 0 <= rate <= 1
               for rate in (self.short_term, self.long_term, self.effective_niit, self.ordinary_gain)):
            raise ValueError("Stock tax inputs must be decimal rates between 0 and 1")


# A stock sale is taxed by its holding term (short or long) plus NIIT. The page sends INDIVIDUAL_STOCK, the CLI and
# CSV LISTED_EQUITY: both take this path, and so does a listed REIT.
# Crypto is property for US tax: a sale is a capital gain, short or long term by holding period, like a stock's.
STOCK_CLASSES = ("LISTED_EQUITY", "INDIVIDUAL_STOCK", "REIT", "CRYPTO")  # a listed REIT's shares are taxed like a stock's


def _commodity_tax(holding: Holding, sale: Position, decision_date: date,
                   calculate: Callable[[float, str, str | None], float] | None) -> float:
    if sale.cost_basis is None:
        raise ValueError("Enter the adjusted cost basis for the commodity sale.")
    gain = realised_gain(sale)
    if gain == 0:
        return 0.0
    treatment = holding.commodity_tax_treatment
    if not treatment:
        raise ValueError("Select the actual product's tax treatment.")
    term = holding.gain_term
    if treatment != "section_1256":
        if holding.purchase_date:
            purchase = date.fromisoformat(holding.purchase_date)
            if purchase > decision_date:
                raise ValueError("The purchase date is after the date of the switch.")
            term = "long" if purchase < years_ago(decision_date, 1) else "short"
        if term not in {"short", "long"}:
            raise ValueError("Enter a purchase date or short/long holding term.")
    if calculate is None:
        raise ValueError("Client tax details are unavailable for this run.")
    return calculate(gain, treatment, term)


def _friction(sleeve: Sleeve, gain_tax_rate: float, conversion_tax_rate: float,
              stock_rates: StockTaxRates, market=None, day=None, histories=None, decision_date=None,
              current_age: int | None = None) -> Friction:
    """The day-one cost of a switch. `day` is the first date of the replay (history, and the fees in force then);
    `decision_date` is the date of the real switch (today), which is when a holding's age decides short or long term
    and the CDSC step, so a holding bought after the replay's start date is not an error."""
    if sleeve.action == RETAIN:
        return Friction()
    decision_date = decision_date or date.today()
    old, new = sleeve.current, sleeve.proposed
    unpriced = []
    def identifier(holding):
        history = (histories or {}).get(holding.asset)
        return (history.mapping or {}).get("class_id", holding.ticker) if history else holding.ticker
    same_investment = (
        (old.asset_class, identifier(old), old.wrapper, old.fixed_rate, old.commodity_product)
        == (new.asset_class, identifier(new), new.wrapper, new.fixed_rate, new.commodity_product)
    )
    full_trade = not same_investment or sleeve.action in {
        "LIQUIDATE_AND_REBUY", "ROTH_CONVERSION", "SEC_1035_EXCHANGE",
    }
    slip_rate = sleeve.tx_slippage_bps / 10_000
    sale = Position("sale", old.value, 0 if full_trade else new.value,
                    old.cost_basis, old.exit_charge, slip_rate,
                    old.wrapper == TAXABLE and sleeve.action not in {"SEC_1035_EXCHANGE", "ROTH_CONVERSION"})
    commodity_tax = 0.0
    if old.asset_class == "COMMODITY" and sale.taxable and sale.before > sale.after:
        try:
            commodity_tax = _commodity_tax(old, sale, decision_date, stock_rates.commodity_sale_tax)
        except ValueError as error:
            unpriced.append(f"{old.ticker} sale tax is unpriced. {error}")
        sale = replace(sale, taxable=False)
    if old.asset_class in (*STOCK_CLASSES, "MUTUAL_FUND", "ETF") and sale.taxable and sale.before > sale.after:
        missing_tax = None
        if old.cost_basis is None:
            missing_tax = "A taxable sale needs a cost basis, including an explicit zero if applicable."
        elif old.cost_basis < old.value:
            term = old.gain_term
            if old.purchase_date and not term:
                purchase = date.fromisoformat(old.purchase_date)
                if purchase > decision_date:
                    missing_tax = f"The purchase date {purchase} is after the date of the switch ({decision_date})."
                else:  # held more than a year on the day of the real switch is long term
                    term = "long" if purchase < years_ago(decision_date, 1) else "short"
            rate = {"short": stock_rates.short_term, "long": stock_rates.long_term}.get(term)
            if missing_tax is None:
                if rate is None or stock_rates.effective_niit is None:
                    missing_tax = "A taxable gain needs a short or long holding term and explicit tax and effective NIIT rates."
                else:
                    gain_tax_rate = rate + stock_rates.effective_niit
        if missing_tax:
            if old.asset_class in STOCK_CLASSES:
                raise IncompleteHistory([{"asset": old.asset, "code": "stock_tax_inputs_required",
                                          "message": f"{old.ticker or 'Stock'}: {missing_tax}"}])
            unpriced.append(f"{old.ticker} capital gains tax is unavailable. {missing_tax}")
            sale = replace(sale, taxable=False)
    positions = [sale, Position("purchase", 0, new.value, buy_charge_pct=slip_rate)] if full_trade else [sale]
    if old.asset_class in ANNUITY_CLASSES and stock_rates.ordinary_gain is not None:
        gain_tax_rate = stock_rates.ordinary_gain  # an annuity's gain comes out as ordinary income, not as a capital gain
    costs = evaluate(positions, gain_tax_rate)
    # a non-qualified annuity's gain taken out before 59 1/2 also pays the 10% penalty (unless the sleeve gives its own rate)
    annuity_penalty = (EARLY_PENALTY * costs["lines"][0]["realised_gain"]
                       if old.asset_class in ANNUITY_CLASSES and sale.taxable and current_age is not None
                       and current_age < PENALTY_FREE_AGE else 0.0)
    entry, exit_cost = 0.0, 0.0
    for holding, buying, amount in ((old, False, costs["total_sold"]), (new, True, costs["total_bought"])):
        # a CDSC typed on the form is already charged above (sale.sell_charge_pct); charging the prospectus CDSC
        # on the same sale would count it twice, so the form's figure wins (an ETF's spread is a separate cost)
        typed_cdsc = not buying and holding.asset_class == "MUTUAL_FUND" and holding.exit_charge > 0
        if holding.asset_class in ("MUTUAL_FUND", "ETF") and amount and not typed_cdsc:
            try:
                identified = replace(holding, ticker=identifier(holding))
                history = (histories or {}).get(holding.asset)
                charge = market.provider(holding.asset_class).trade_charge(
                    identified, amount, buying, day, profile=history.mapping if history else None, unpriced=unpriced,
                    held_on=decision_date,
                )
            except HistoryUnavailable as error:
                raise IncompleteHistory([{"asset": holding.asset, "code": error.code, "message": str(error)}]) from error
            if buying:
                entry = charge
            else:
                exit_cost = charge
    # money leaving a traditional IRA is ordinary income in full (a pre-tax balance has no basis), whether it goes to a
    # Roth (a conversion) or to a taxable account (a distribution, which also pays the 10% penalty before 59 1/2)
    ira_out = old.wrapper == "TRAD_IRA" and new.wrapper != "TRAD_IRA" and costs["total_sold"] > 0
    # whatever the row calls the action: the tax follows the accounts the money moves between. A new row funded from
    # the traditional IRA (sleeve.moved_from_ira) is the same move written on two rows.
    ira_amount = (costs["total_sold"] if ira_out else 0.0) + (sleeve.moved_from_ira if new.wrapper != "TRAD_IRA" else 0.0)
    distribution = ira_amount > 0 and new.wrapper != "ROTH_IRA"
    ira_tax = ira_amount * conversion_tax_rate
    distribution_penalty = (EARLY_PENALTY * ira_amount
                            if distribution and current_age is not None and current_age < PENALTY_FREE_AGE else 0.0)
    return Friction(
        capital_gains=costs["total_capital_gains_tax"] + commodity_tax,
        conversion_tax=ira_tax,
        early_penalty=(costs["total_sold"] * sleeve.early_penalty_rate if sleeve.early_penalty_rate
                       else annuity_penalty + distribution_penalty),
        exit_cost=costs["total_surrender_charges"] + exit_cost,
        transaction_cost=costs["total_buy_charges"] + sleeve.tx_flat_fee + entry,
        unpriced_costs=tuple(unpriced),
    )


def _growth(levels: dict[date, float] | None, dates: list[date], drag: float = 0.0) -> list[float]:
    if levels is None:
        return [1.0] * len(dates)
    if not isfinite(drag) or drag >= 1:
        raise ValueError("Combined annual drag must be finite and below 100%")
    start = dates[0]
    initial = levels[start]
    return [levels[day] / initial * (1 - drag) ** ((day - start).days / 365.25) for day in dates]


def _net_growth(holding, levels, dates):
    values = _growth(levels.get(holding.asset) if holding.value else None, dates, holding.annual_drag)
    if holding.wrapper == TAXABLE and holding.distribution_tax_by_year:
        rates = dict(holding.distribution_tax_by_year)
        factor = 1.0
        for i, day in enumerate(dates[1:], 1):
            if day.month == 12 and day.day == 31:
                factor *= 1 - rates.get(day.year, 0.0)
            values[i] *= factor
    return values


def backtest_holding(holding: Holding, market: Registry, start: date, end: date) -> dict:
    """Replay one allocation over its available history, before transition costs."""
    histories, _ = load_histories((holding,), market, start, end)
    series = histories[holding.asset]
    dates = [day for day, _ in series.points]
    levels = {holding.asset: dict(series.points)}
    values = [holding.value * growth for growth in _net_growth(holding, levels, dates)]
    performance = window_performance(dates, values, series.periods_per_year)
    chart = [(day, round(values[i], 2)) for i, day in enumerate(dates)
             if i in (0, len(dates) - 1) or dates[i + 1].month != day.month]
    real = real_backtest(dates, {"holding": values}, load_monthly_cpi(market.data_dir / CPI_FILE),
                         periods_per_year=series.periods_per_year)
    result = {
        "start": dates[0], "end": dates[-1], "frequency": series.frequency,
        "source": series.source, "return_basis": series.return_basis,
        "chart": chart,
        "starting_value": holding.value, "ending_value": performance["ending_value"],
        "total_return": performance["total_return"], "annualized_return": performance["cagr"],
        "volatility": performance["volatility"], "max_drawdown": performance["max_drawdown"],
        "real": {"start": real["dates"][0] if real["dates"] else None,
                 "end": real["dates"][-1] if real["dates"] else None,
                 "metrics": real["metrics"].get("holding"), "note": real["note"]},
    }
    if holding.asset_class in ("COMMODITY", "CRYPTO"):  # full history: show the standard windows inside it
        windows = {}
        for years in HORIZONS:
            first = shift_month_end(dates[-1], -12 * years)
            offset = bisect_left(dates, first)
            if dates[offset] != first:
                windows[f"{years}yr"] = {"unavailable": f"Less than {years}Y of available history."}
                continue
            path = [holding.value * growth for growth in _net_growth(holding, levels, dates[offset:])]
            windows[f"{years}yr"] = {"start": first, "end": dates[-1],
                                     **window_performance(dates[offset:], path, series.periods_per_year)}
        result["windows"] = windows
    return result


def _fund(
    holdings: list[Holding], costs: list[Friction], budget: float, changed: set[int],
) -> tuple[list[float], float]:
    cash = budget - sum(holding.value for holding in holdings)
    if cash < -1e-7:
        raise ValueError("Proposal exceeds available capital")
    principal = [max(0.0, holding.value - cost.total) for holding, cost in zip(holdings, costs, strict=True)]
    cash -= sum(max(0.0, cost.total - holding.value) for holding, cost in zip(holdings, costs, strict=True))
    if cash < 0:
        # If all sale proceeds were allocated, fund residual costs from purchases.
        purchases = sorted(changed)
        funded = sum(principal[i] for i in purchases)
        if -cash > funded + 1e-7:
            raise ValueError("Transition costs exceed available capital")
        if funded:
            for i in purchases:
                principal[i] *= max(0.0, 1 + cash / funded)
        cash = 0.0
    return principal, cash


def _portfolio(
    holdings: list[Holding], growths: list[list[float]], before_drag: list[list[float]],
    costs: list[Friction], budget: float, dates: list[date], changed: set[int], risk_free_rate: float,
    periods_per_year: int,
) -> Portfolio:
    principal, cash = _fund(holdings, costs, budget, changed)
    def path(paths: list[list[float]], amounts: list[float], reserve: float) -> list[float]:
        return [reserve + sum(amount * growth for amount, growth in zip(amounts, step, strict=True))
                for step in zip(*paths, strict=True)]

    values = path(growths, principal, cash)
    weighted_drag = sum(amount * holding.annual_drag for amount, holding in zip(principal, holdings, strict=True))
    cutoff = next(i for i, day in enumerate(dates) if day >= years_ago(dates[-1], 10))
    weighted_cagr = sum(amount * (cagr(dates[cutoff:], path[cutoff:]) or 0.0)
                        for amount, path in zip(principal, growths, strict=True))
    income = sum(amount * holding.guaranteed_rate for amount, holding in zip(principal, holdings, strict=True)
                 if holding.guaranteed)
    only_guaranteed = cash == 0 and all(holding.guaranteed for amount, holding in
                                       zip(principal, holdings, strict=True) if amount > 0)
    net = values[0]
    liquid = cash + sum(amount for amount, holding in zip(principal, holdings, strict=True) if holding.liquid)
    return Portfolio(values, metrics(dates, values, guaranteed=only_guaranteed, risk_free_rate=risk_free_rate,
                                     periods_per_year=periods_per_year, starting_capital=budget),
                     sum(costs, Friction()), weighted_drag / net if net else 0.0,
                     weighted_cagr / net if net else 0.0, income, path(before_drag, principal, cash), only_guaranteed,
                     path(before_drag, [holding.value for holding in holdings], budget - sum(h.value for h in holdings)),
                     liquid)


def _add_months(day: date, months: int) -> date:
    """The same day `months` later; a day that does not exist (31 Feb) becomes the last day of that month."""
    year, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + year, month + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _all_windows(dates: Sequence[date], years: int, step_months: int) -> list[list[date]]:
    found, k = [], 0
    while True:
        start = _add_months(dates[0], k * step_months)
        end = _add_months(start, 12 * years)
        if end > dates[-1] + MARKET_DATE_TOLERANCE:
            break
        first = bisect_left(dates, start)
        last = min(bisect_left(dates, end), len(dates) - 1)
        window = list(dates[first:last + 1])
        if covers_window(window, start, end):
            found.append(window)
        k += 1
    return found


def _thin(windows: list, cap: int) -> list:
    if len(windows) <= cap:
        return windows
    return [windows[round(i * (len(windows) - 1) / (cap - 1))] for i in range(cap)] if cap > 1 else windows[:1]


def rolling_windows(dates: Sequence[date], years: int, step_months: int, max_windows: int | None = None) -> list[list[date]]:
    """Every `years`-year window of `dates`: the first starts on the first date, each next one `step_months` later,
    and a window is kept only while the history covers all of its years. More than `max_windows` are thinned evenly."""
    return _thin(_all_windows(dates, years, step_months), ROLLING_MAX_WINDOWS if max_windows is None else max_windows)


def _summary(values: Sequence[float | None]) -> dict | None:
    """Mean, median, worst and best of the windows' values (windows without a value are left out)."""
    kept = sorted(v for v in values if v is not None)
    if not kept:
        return None
    middle = len(kept) // 2
    median = kept[middle] if len(kept) % 2 else (kept[middle - 1] + kept[middle]) / 2
    return {"mean": mean(kept), "median": median, "min": kept[0], "max": kept[-1]}


def run_backtest(
    sleeves: Sequence[Sleeve], market: Registry, start: date, end: date, *,
    current_age: int, retirement_age: int, min_liquidity_buffer: float = 0.0,
    gain_tax_rate: float = 0.15, conversion_tax_rate: float = 0.24,
    funding_budget: float | None = None,
    comparison_holdings: Sequence[Holding] = (),
    max_drawdown_increase: float = 0.0,
    risk_free_rate: float = RISK_FREE_RATE,
    stock_rates: StockTaxRates = StockTaxRates(),
    include_windows: bool = False,
    planning_age: int = DEFAULT_PLANNING_AGE,
    decision_date: date | None = None,
    rolling_years: int | None = None,
    rolling_step_months: int = 12,
) -> Backtest:
    """Build CI, full PI, and the RI that applies only approved and funded changes.

    `rolling_years` (a whole number of years) also slides a window of that length across all the shared history, one start
    every `rolling_step_months`, runs the whole comparison in each window (the switch and its day-1 costs at the window's
    start) and summarises them in `Backtest.rolling`: the mean, median, worst and best, and how often PI beat CI.

    A change is approved only if its cost is paid back before `planning_age` (default 90): the planning horizon, not the
    retirement age, so a client who is already retired can still approve a switch that pays for itself.

    `decision_date` (default today) is the date of the real switch. The replay starts years earlier, but a holding's
    purchase date is judged against the decision date: it sets short or long term and the CDSC step."""
    if not sleeves or len({s.sleeve_id for s in sleeves}) != len(sleeves):
        raise ValueError("Provide at least one sleeve and use distinct sleeve IDs")
    if not all(0 <= rate <= 1 for rate in (gain_tax_rate, conversion_tax_rate)):
        raise ValueError("Tax rates must be between 0 and 1")
    current = [s.current for s in sleeves]
    proposed = [(s.current if s.retained_advisory_fee is None else replace(s.current, advisory_fee=s.retained_advisory_fee))
                if s.action == RETAIN else s.proposed for s in sleeves]
    for holding in current + proposed:
        if not isfinite(holding.value) or holding.value < 0:
            raise ValueError("Holding values must be finite and nonnegative")
        amounts = (holding.cost_basis, holding.expense_ratio, holding.advisory_fee, holding.turnover_tax,
                   holding.contract_fee, holding.exit_charge, holding.lockup_years, holding.payout_rate)
        if any(x is not None and (not isfinite(x) or x < 0) for x in amounts):
            raise ValueError("Basis, fees, taxes, lockups, and payouts must be finite and nonnegative")
    if any(not isfinite(x) or x < 0 for s in sleeves
           for x in (s.tx_flat_fee, s.tx_slippage_bps, s.early_penalty_rate)):
        raise ValueError("Transaction fees and penalties must be finite and nonnegative")
    if not isfinite(min_liquidity_buffer) or min_liquidity_buffer < 0:
        raise ValueError("Liquidity buffer must be finite and nonnegative")
    if not 0 <= max_drawdown_increase <= 1 or not isfinite(risk_free_rate) or risk_free_rate <= -1:
        raise ValueError("Drawdown allowance must be between 0 and 1 and the risk-free rate above -100%")
    if isinstance(planning_age, bool) or not isinstance(planning_age, int) or not 0 < planning_age <= 120:
        raise ValueError("planning_age must be a whole age between 1 and 120")
    if rolling_years is not None and (isinstance(rolling_years, bool) or not isinstance(rolling_years, int)
                                      or not 1 <= rolling_years <= 50):
        raise ValueError("rolling_years must be a whole number of years from 1 to 50")
    if isinstance(rolling_step_months, bool) or not isinstance(rolling_step_months, int) or not 1 <= rolling_step_months <= 60:
        raise ValueError("rolling_step_months must be a whole number of months from 1 to 60")
    gross = max(sum(h.value for h in current), sum(h.value for h in proposed))
    budget = gross if funding_budget is None else funding_budget
    if not isfinite(budget) or budget < gross:
        raise ValueError("Funding budget cannot be below the current or proposed allocation")

    histories, frequency = load_histories([*current, *proposed, *comparison_holdings], market, start, end)
    levels = {asset: dict(history.points) for asset, history in histories.items()}
    dates = sorted(set.intersection(*(set(prices) for prices in levels.values())))
    if len(dates) < 2:
        raise ValueError("The selected assets need at least two shared market dates")
    periods_per_year = 12 if frequency == "monthly" else 252
    cpi = load_monthly_cpi(getattr(market, "data_dir", DATA_DIR) / CPI_FILE)

    def evaluate_window(window_dates):
        return _run_backtest_window(
            sleeves, market, current, proposed, histories, levels, window_dates, cpi,
            budget=budget, periods_per_year=periods_per_year, current_age=current_age,
            retirement_age=retirement_age, min_liquidity_buffer=min_liquidity_buffer,
            gain_tax_rate=gain_tax_rate, conversion_tax_rate=conversion_tax_rate,
            max_drawdown_increase=max_drawdown_increase, risk_free_rate=risk_free_rate, stock_rates=stock_rates,
            planning_age=planning_age, decision_date=decision_date,
        )

    result = evaluate_window(dates)
    if rolling_years is not None:
        result = replace(result, rolling=_rolling(dates, rolling_years, rolling_step_months, evaluate_window, periods_per_year))
    if not include_windows:
        return result
    windows = {}
    for years in HORIZONS:
        requested_start = years_ago(dates[-1], years)
        window_dates = dates[bisect_left(dates, requested_start):]
        if not covers_window(window_dates, requested_start, dates[-1]):
            windows[years] = f"Less than {years} year{'s' if years != 1 else ''} of shared history."
            continue
        try:
            windows[years] = result if window_dates == dates else evaluate_window(window_dates)
        except ValueError as error:
            windows[years] = str(error)
    return replace(result, windows=windows)


def _rolling(dates: Sequence[date], years: int, step_months: int, evaluate_window, periods_per_year: int) -> dict | str:
    """CI, PI and RI in every `years`-year window of the shared history, with the average over the windows."""
    span = (dates[-1] - dates[0]).days / 365.25
    every = _all_windows(dates, years, step_months)
    windows = _thin(every, ROLLING_MAX_WINDOWS)
    if not windows:
        return (f"Only {span:.1f} years of shared history, so no {years}-year window fits. Choose a shorter period "
                f"or give the backtest an earlier start date.")
    rows, skipped = [], 0
    for window in windows:
        try:
            test = evaluate_window(window)
        except ValueError:
            skipped += 1
            continue
        capital = test.portfolios["CI"].values[0]
        row = {"start": window[0].isoformat(), "end": window[-1].isoformat(),
               "approved": sum(d.approve_sleeve for d in test.decisions), "sleeves": len(test.decisions)}
        for strategy, portfolio in test.portfolios.items():
            row[strategy] = window_performance(window, portfolio.values, periods_per_year, starting_capital=capital)
        rows.append(row)
    if not rows:
        return f"No {years}-year window could be evaluated."
    summaries = {s: {metric: _summary([r[s][metric] for r in rows])
                     for metric in ("ending_value", "total_return", "cagr", "volatility", "max_drawdown")}
                 for s in ("CI", "PI", "RI")}
    gap = lambda strategy, metric: [  # noqa: E731
        None if r[strategy][metric] is None or r["CI"][metric] is None else r[strategy][metric] - r["CI"][metric]
        for r in rows]
    share = lambda strategy: sum(r[strategy]["ending_value"] > r["CI"]["ending_value"] for r in rows) / len(rows)  # noqa: E731
    return {
        "years": years, "step_months": step_months, "count": len(rows), "skipped": skipped,
        "thinned": len(every) > len(windows),
        "independent": max(1, int((span + MARKET_DATE_TOLERANCE.days / 365.25) // years)), "history_years": span,
        "first_start": rows[0]["start"], "last_end": rows[-1]["end"],
        "strategies": summaries,
        "pi_minus_ci": {m: _summary(gap("PI", m)) for m in ("ending_value", "cagr")},
        "ri_minus_ci": {m: _summary(gap("RI", m)) for m in ("ending_value", "cagr")},
        "pi_beats_ci_share": share("PI"), "ri_beats_ci_share": share("RI"),
        "approved_share": sum(r["approved"] / r["sleeves"] for r in rows if r["sleeves"]) / len(rows),
        "windows": rows,
    }


def _run_backtest_window(
    sleeves, market, current, proposed, histories, levels, dates, cpi, *,
    budget, periods_per_year, current_age, retirement_age, min_liquidity_buffer,
    gain_tax_rate, conversion_tax_rate, max_drawdown_increase, risk_free_rate, stock_rates, planning_age,
    decision_date=None,
) -> Backtest:
    ci_raw = [_growth(levels.get(h.asset) if h.value else None, dates) for h in current]
    pi_raw = [_growth(levels.get(h.asset) if h.value else None, dates) for h in proposed]
    ci_growth = [_net_growth(h, levels, dates) for h in current]
    pi_growth = [_net_growth(h, levels, dates) for h in proposed]
    costs = [_friction(s, gain_tax_rate, conversion_tax_rate, stock_rates, market, dates[0], histories, decision_date,
                       current_age)
             for s in sleeves]
    no_costs = [Friction() for _ in sleeves]
    keep = _portfolio(current, ci_growth, ci_raw, no_costs, budget, dates, set(), risk_free_rate, periods_per_year)
    switch = _portfolio(proposed, pi_growth, pi_raw, costs, budget, dates,
                        {i for i, s in enumerate(sleeves) if s.action != RETAIN}, risk_free_rate, periods_per_year)
    decisions = []
    for s, old, new, keep_growth, switch_growth, cost in zip(
        sleeves, current, proposed, ci_growth, pi_growth, costs, strict=True,
    ):
        proposed_value = s.current.value if s.action == RETAIN else s.proposed.value
        principal = max(s.current.value, proposed_value)
        keep_values = [principal - s.current.value + s.current.value * growth for growth in keep_growth]
        net_investment = max(0.0, proposed_value - cost.total)
        cash = max(0.0, principal - proposed_value - max(0.0, cost.total - proposed_value))
        switch_values = [cash + net_investment * growth for growth in switch_growth]
        keep_metrics = metrics(dates, keep_values, guaranteed=old.guaranteed, risk_free_rate=risk_free_rate,
                               periods_per_year=periods_per_year)
        switch_metrics = metrics(dates, switch_values, guaranteed=new.guaranteed, risk_free_rate=risk_free_rate,
                                 periods_per_year=periods_per_year, starting_capital=principal)
        # break-even charges the cost itself, so it compares the growth of the money invested
        horizon = break_even_horizon(keep_metrics.invested_cagr, switch_metrics.invested_cagr,
                                     principal, cost.total)
        analytical = 99.0 if horizon is None else min(99.0, round(horizon, 1))
        if s.action == RETAIN:
            analytical = 0.0   # nothing is sold or bought, so there is no cost to pay back (also for a $0 row)
        first, sustained = empirical_breakeven(dates, keep_values, switch_values)
        deadline = max(0, planning_age - current_age)  # years left to pay the cost back: to the planning age
        sustained_years = (sustained - dates[0]).days / 365.25 if sustained else None
        reason = "approved"
        if s.action == RETAIN:
            reason = "retain_as_is"
        elif any(h.value and h.asset_class == "COMMODITY" for h in (old, new)):
            reason = "commodity_benchmark_history"
        elif cost.unpriced_costs:
            reason = "unpriced_transition_costs"
        elif s.current.guaranteed and not (s.proposed.guaranteed and s.proposed.value > 0):
            reason = "lifetime_guarantee_lost"
        elif any(h.value and (h.asset.mode == "industry_proxy"
                              or (h.asset_class in ("INDIVIDUAL_STOCK", "LISTED_EQUITY") and h.industry))
                 and (histories[h.asset].mapping or {}).get("history") != "own_prices"   # replayed on the stock itself
                 for h in (old, new)):
            reason = "industry_proxy_history"
        elif any(h.value and _contains_fund_proxy(histories[h.asset], dates) for h in (old, new)):
            reason = "fund_proxy_history"
        elif keep_metrics.cagr[1] is None or switch_metrics.cagr[1] is None:
            reason = "insufficient_shared_history"
        elif horizon is None:
            reason = "no_analytical_break_even"
        elif horizon > deadline:
            reason = "break_even_exceeds_limit"
        elif sustained_years is None or sustained_years > deadline:
            reason = "no_sustained_break_even_within_horizon"
        elif switch_metrics.max_drawdown_10yr > keep_metrics.max_drawdown_10yr + max_drawdown_increase + 1e-9:
            reason = "drawdown_limit"
        elif (switch_metrics.sortino_ratio_10yr is not None
              and (keep_metrics.sortino_ratio_10yr is None
                   or switch_metrics.sortino_ratio_10yr < keep_metrics.sortino_ratio_10yr - 1e-9)):
            reason = "sortino_below_current"
        old_source = histories[old.asset].source if old.value else "unallocated_cash"
        new_source = histories[new.asset].source if new.value else "unallocated_cash"
        decisions.append(SleeveDecision(
            s.sleeve_id, s.action, reason == "approved", reason, old_source, new_source,
            keep_metrics, switch_metrics, cost, analytical, horizon, first, sustained,
            (first - dates[0]).days / 365.25 if first else None,
            sustained_years,
        ))

    # Apply releases before purchases, then check the effect on total day-one liquidity.
    selected: set[int] = set()
    for i in sorted(range(len(sleeves)), key=lambda i: proposed[i].value - current[i].value):
        if not decisions[i].approve_sleeve:
            continue
        trial = selected | {i}
        allocation = [proposed[j] if j in trial else current[j] for j in range(len(sleeves))]
        trial_costs = [cost if j in trial else Friction() for j, cost in enumerate(costs)]
        try:
            principal, cash = _fund(allocation, trial_costs, budget, trial)
        except ValueError:
            decisions[i] = replace(decisions[i], approve_sleeve=False, reason="insufficient_funding")
            continue
        liquid = cash + sum(amount for amount, holding in zip(principal, allocation, strict=True) if holding.liquid)
        if liquid + 1e-7 < min_liquidity_buffer:
            decisions[i] = replace(decisions[i], approve_sleeve=False, reason="liquidity_buffer")
            continue
        selected = trial
    recommended = _portfolio(
        [proposed[i] if i in selected else current[i] for i in range(len(sleeves))],
        [pi_growth[i] if i in selected else ci_growth[i] for i in range(len(sleeves))],
        [pi_raw[i] if i in selected else ci_raw[i] for i in range(len(sleeves))],
        [costs[i] if i in selected else Friction() for i in range(len(sleeves))],
        budget, dates, selected, risk_free_rate, periods_per_year,
    )
    portfolios = {"CI": keep, "PI": switch, "RI": recommended}
    real = real_backtest(dates, {key: portfolio.values for key, portfolio in portfolios.items()}, cpi,
                         periods_per_year=periods_per_year,
                         starting_capital=keep.values[0])
    basis = next(iter(histories.values())).return_basis
    if len({s.return_basis for s in histories.values()}) > 1:   # some holdings include dividends and some do not
        basis = "mixed_price_and_total_return"
    return Backtest(dates, portfolios, decisions, periods_per_year, basis, real)


def _contains_fund_proxy(history: HistoricalSeries, dates: Sequence[date]) -> bool:
    if not (history.mapping or {}).get("proxy_months"):
        return False
    return not history.evidence or any(
        dates[0] < day <= dates[-1] and trace.get("method") not in ("reported_class_return", "issuer_market_close")
        for day, trace in history.evidence.items()
    )
