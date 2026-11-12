"""Compare current, proposed, and selectively transitioned portfolios."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from math import isfinite, log1p, sqrt
from statistics import mean, stdev
from typing import Sequence

from core.transition import Position, evaluate

from .market_data import ASSET_CLASS_PROXIES, MarketData, PriceSeries

HORIZONS = (1, 3, 5, 10)
TAXABLE = "TAXABLE_BROKERAGE"
RETAIN = "RET_AS_IS"
RISK_FREE_RATE = 0.035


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

    @property
    def annual_drag(self) -> float:
        """Apply turnover tax to taxable accounts and the specified Roth adjustment."""
        tax = self.turnover_tax if self.wrapper == TAXABLE else 0.0
        roth_bonus = 0.0045 if self.wrapper == "ROTH_IRA" else 0.0
        fee = ASSET_CLASS_PROXIES[self.asset_class].fee if self.contract_fee is None else self.contract_fee
        return self.expense_ratio + self.advisory_fee + fee + tax - roth_bonus

    @property
    def guaranteed_rate(self) -> float:
        if self.payout_rate is not None:
            return self.payout_rate
        if self.fixed_rate is not None:
            return self.fixed_rate
        proxy = ASSET_CLASS_PROXIES[self.asset_class]
        return proxy.fallback_rate if proxy.ticker is None else 0.0

    @property
    def liquid(self) -> bool:
        return self.lockup_years == 0 and not self.guaranteed and self.asset_class not in {
            "FIXED_ANNUITY", "INDEXED_ANNUITY", "VARIABLE_ANNUITY",
        }


@dataclass(frozen=True)
class Sleeve:
    sleeve_id: str
    current: Holding
    proposed: Holding
    action: str = RETAIN
    tx_flat_fee: float = 0.0
    tx_slippage_bps: float = 0.0
    early_penalty_rate: float = 0.0


@dataclass(frozen=True)
class Friction:
    capital_gains: float = 0.0
    conversion_tax: float = 0.0
    early_penalty: float = 0.0
    exit_cost: float = 0.0
    transaction_cost: float = 0.0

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
        )


@dataclass(frozen=True)
class Metrics:
    cagr: dict[int, float | None]
    max_drawdown_10yr: float
    volatility_10yr: float
    sortino_ratio_10yr: float | None


@dataclass(frozen=True)
class Portfolio:
    values: list[float]
    metrics: Metrics
    friction: Friction
    annual_drag: float
    projection_cagr: float
    guaranteed_income: float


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
    first_breakeven_date: date | None
    sustained_breakeven_date: date | None
    first_breakeven_years: float | None
    sustained_breakeven_years: float | None


@dataclass(frozen=True)
class Backtest:
    dates: list[date]
    portfolios: dict[str, Portfolio]
    decisions: list[SleeveDecision]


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


def sortino_ratio(
    daily_returns: Sequence[float], rf_annual: float = RISK_FREE_RATE, *, guaranteed: bool = False,
) -> float | None:
    """Annualize mean excess return and downside deviation on a 252-day basis."""
    if not daily_returns:
        return None
    rf_daily = rf_annual / 252
    downside = sqrt(mean(min(0.0, value - rf_daily) ** 2 for value in daily_returns) * 252)
    if downside == 0:
        return 5.0 if guaranteed else None
    return (mean(daily_returns) * 252 - rf_annual) / downside


def _years_ago(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # February 29 in a non-leap year
        return day.replace(year=day.year - years, day=28)


def metrics(dates: Sequence[date], values: Sequence[float], *, guaranteed: bool = False) -> Metrics:
    """Use trailing calendar windows and annualize the observed portion of each."""
    if len(dates) != len(values) or not dates:
        raise ValueError("Metrics need a nonempty value for each date")
    windows = {
        years: next(i for i, day in enumerate(dates) if day >= _years_ago(dates[-1], years))
        for years in HORIZONS
    }
    annualized = {years: cagr(dates[i:], values[i:]) for years, i in windows.items()}
    trailing = values[windows[10]:]
    daily = [after / before - 1 for before, after in zip(trailing, trailing[1:]) if before > 0]
    volatility = stdev(daily) * sqrt(252) if len(daily) >= 2 else 0.0
    return Metrics(annualized, max_drawdown(trailing), volatility, sortino_ratio(daily, guaranteed=guaranteed))


def breakeven_years(
    current_cagr: float | None, proposed_cagr: float | None, principal: float, friction: float,
) -> float:
    """Solve when net proposed capital catches current capital, or return 99."""
    if (current_cagr is None or proposed_cagr is None or proposed_cagr <= current_cagr
            or principal <= 0 or friction >= principal):
        return 99.0
    if friction <= 0:
        return 0.0
    if current_cagr <= -1:
        return 99.0
    years = -log1p(-friction / principal) / (log1p(proposed_cagr) - log1p(current_cagr))
    return min(99.0, round(years, 1))


def empirical_breakeven(
    dates: Sequence[date], keep: Sequence[float], switch: Sequence[float],
) -> tuple[date | None, date | None]:
    """Return the first catch-up and the start of the final unbroken lead."""
    first = sustained = None
    for day, old, new in zip(dates[1:], keep[1:], switch[1:], strict=True):
        if new >= old:
            first = first or day
            sustained = sustained or day
        else:
            sustained = None
    return first, sustained


def _friction(sleeve: Sleeve, gain_tax_rate: float, conversion_tax_rate: float) -> Friction:
    if sleeve.action == RETAIN:
        return Friction()
    old, new = sleeve.current, sleeve.proposed
    same_investment = (
        (old.asset_class, old.ticker, old.wrapper, old.fixed_rate)
        == (new.asset_class, new.ticker, new.wrapper, new.fixed_rate)
    )
    full_trade = not same_investment or sleeve.action in {
        "LIQUIDATE_AND_REBUY", "ROTH_CONVERSION", "SEC_1035_EXCHANGE",
    }
    slip_rate = sleeve.tx_slippage_bps / 10_000
    sale = Position("sale", old.value, 0 if full_trade else new.value,
                    old.cost_basis, old.exit_charge, slip_rate,
                    old.wrapper == TAXABLE and sleeve.action not in {"SEC_1035_EXCHANGE", "ROTH_CONVERSION"})
    positions = [sale, Position("purchase", 0, new.value, buy_charge_pct=slip_rate)] if full_trade else [sale]
    costs = evaluate(positions, gain_tax_rate)
    taxable_conversion = max(0.0, costs["total_sold"] - (old.cost_basis or 0.0))
    return Friction(
        capital_gains=costs["total_capital_gains_tax"],
        conversion_tax=taxable_conversion * conversion_tax_rate if sleeve.action == "ROTH_CONVERSION" else 0.0,
        early_penalty=costs["total_sold"] * sleeve.early_penalty_rate,
        exit_cost=costs["total_surrender_charges"],
        transaction_cost=costs["total_buy_charges"] + sleeve.tx_flat_fee,
    )


def _growth(holding: Holding, series: PriceSeries, dates: list[date]) -> list[float]:
    drag = holding.annual_drag
    if not isfinite(drag) or drag >= 1:
        raise ValueError("Combined annual drag must be finite and below 100%")
    start = dates[0]
    if series.smooth:
        first, last = min(series.prices), max(series.prices)
        growth = series.prices[last] / series.prices[first]
        days = (last - first).days
        return [
            growth ** ((day - start).days / days)
            * (1 - drag) ** ((day - start).days / 365.25)
            for day in dates
        ]
    initial = series.prices[start]
    return [series.prices[day] / initial * (1 - drag) ** ((day - start).days / 365.25) for day in dates]


def _load(holding: Holding, market: MarketData, start: date, end: date) -> PriceSeries:
    if not holding.value:
        return market.series("CD", start, end, fixed_rate=0.0)
    return market.series(holding.asset_class, start, end, ticker=holding.ticker, fixed_rate=holding.fixed_rate)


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
    holdings: list[Holding], growths: list[list[float]], costs: list[Friction],
    budget: float, dates: list[date], changed: set[int],
) -> Portfolio:
    principal, cash = _fund(holdings, costs, budget, changed)
    values = [cash + sum(amount * growth for amount, growth in zip(principal, step, strict=True))
              for step in zip(*growths, strict=True)]
    weighted_drag = sum(amount * holding.annual_drag for amount, holding in zip(principal, holdings, strict=True))
    cutoff = next(i for i, day in enumerate(dates) if day >= _years_ago(dates[-1], 10))
    weighted_cagr = sum(amount * (cagr(dates[cutoff:], path[cutoff:]) or 0.0)
                        for amount, path in zip(principal, growths, strict=True))
    income = sum(amount * holding.guaranteed_rate for amount, holding in zip(principal, holdings, strict=True)
                 if holding.guaranteed)
    only_guaranteed = cash == 0 and all(holding.guaranteed for amount, holding in
                                       zip(principal, holdings, strict=True) if amount > 0)
    net = values[0]
    return Portfolio(values, metrics(dates, values, guaranteed=only_guaranteed),
                     sum(costs, Friction()), weighted_drag / net if net else 0.0,
                     weighted_cagr / net if net else 0.0, income)


def run_backtest(
    sleeves: Sequence[Sleeve], market: MarketData, start: date, end: date, *,
    current_age: int, retirement_age: int, min_liquidity_buffer: float = 0.0,
    gain_tax_rate: float = 0.15, conversion_tax_rate: float = 0.24,
    funding_budget: float | None = None,
    comparison_holdings: Sequence[Holding] = (),
) -> Backtest:
    """Build CI, full PI, and the RI that applies only approved and funded changes."""
    if not sleeves or len({s.sleeve_id for s in sleeves}) != len(sleeves):
        raise ValueError("Provide at least one sleeve and use distinct sleeve IDs")
    if not all(0 <= rate <= 1 for rate in (gain_tax_rate, conversion_tax_rate)):
        raise ValueError("Tax rates must be between 0 and 1")
    current = [s.current for s in sleeves]
    proposed = [s.current if s.action == RETAIN else s.proposed for s in sleeves]
    for holding in current + proposed:
        if not isfinite(holding.value) or holding.value < 0:
            raise ValueError("Holding values must be finite and nonnegative")
        if holding.asset_class not in ASSET_CLASS_PROXIES:
            raise ValueError(f"Unknown asset class: {holding.asset_class}")
        amounts = (holding.cost_basis, holding.expense_ratio, holding.advisory_fee, holding.turnover_tax,
                   holding.contract_fee, holding.exit_charge, holding.lockup_years, holding.payout_rate)
        if any(x is not None and (not isfinite(x) or x < 0) for x in amounts):
            raise ValueError("Basis, fees, taxes, lockups, and payouts must be finite and nonnegative")
    if any(not isfinite(x) or x < 0 for s in sleeves
           for x in (s.tx_flat_fee, s.tx_slippage_bps, s.early_penalty_rate)):
        raise ValueError("Transaction fees and penalties must be finite and nonnegative")
    if not isfinite(min_liquidity_buffer) or min_liquidity_buffer < 0:
        raise ValueError("Liquidity buffer must be finite and nonnegative")
    gross = max(sum(h.value for h in current), sum(h.value for h in proposed))
    budget = gross if funding_budget is None else funding_budget
    if not isfinite(budget) or budget < gross:
        raise ValueError("Funding budget cannot be below the current or proposed allocation")

    ci_series = [_load(h, market, start, end) for h in current]
    pi_series = [old if s.action == RETAIN else _load(h, market, start, end)
                 for s, old, h in zip(sleeves, ci_series, proposed, strict=True)]
    observed = [set(series.prices) for h, series in zip(current + proposed, ci_series + pi_series, strict=True)
                if h.value > 0 and not series.smooth]
    for holding in comparison_holdings:
        series = _load(holding, market, start, end)
        if holding.value > 0 and not series.smooth:
            observed.append(set(series.prices))
    all_dates = observed or [set(ci_series[0].prices)]
    dates = sorted(set.intersection(*all_dates))
    if len(dates) < 2:
        raise ValueError("The selected assets need at least two shared market dates")
    ci_growth = [_growth(h, series, dates) if h.value else [1.0] * len(dates)
                 for h, series in zip(current, ci_series, strict=True)]
    pi_growth = [_growth(h, series, dates) if h.value else [1.0] * len(dates)
                 for h, series in zip(proposed, pi_series, strict=True)]
    costs = [_friction(s, gain_tax_rate, conversion_tax_rate) for s in sleeves]
    no_costs = [Friction() for _ in sleeves]
    keep = _portfolio(current, ci_growth, no_costs, budget, dates, set())
    switch = _portfolio(proposed, pi_growth, costs, budget, dates,
                        {i for i, s in enumerate(sleeves) if s.action != RETAIN})
    decisions = []
    for s, old, new, keep_growth, switch_growth, cost in zip(
        sleeves, ci_series, pi_series, ci_growth, pi_growth, costs, strict=True,
    ):
        principal = s.current.value or s.proposed.value
        keep_values = [principal * growth for growth in keep_growth]
        switch_values = [max(0.0, principal - cost.total) * growth for growth in switch_growth]
        keep_metrics = metrics(dates, keep_values, guaranteed=s.current.guaranteed)
        switch_metrics = metrics(dates, switch_values, guaranteed=s.proposed.guaranteed)
        analytical = breakeven_years(keep_metrics.cagr[10], switch_metrics.cagr[10], principal, cost.total)
        first, sustained = empirical_breakeven(dates, keep_values, switch_values)
        reason = "approved"
        if s.action == RETAIN:
            reason = "retain_as_is"
        elif s.current.guaranteed and not (s.proposed.guaranteed and s.proposed.value > 0):
            reason = "lifetime_guarantee_lost"
        elif analytical == 99 or analytical > max(5, retirement_age - current_age):
            reason = "break_even_exceeds_limit"
        decisions.append(SleeveDecision(
            s.sleeve_id, s.action, reason == "approved", reason, old.source, new.source,
            keep_metrics, switch_metrics, cost, analytical, first, sustained,
            (first - dates[0]).days / 365.25 if first else None,
            (sustained - dates[0]).days / 365.25 if sustained else None,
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
        [costs[i] if i in selected else Friction() for i in range(len(sleeves))],
        budget, dates, selected,
    )
    return Backtest(dates, {"CI": keep, "PI": switch, "RI": recommended}, decisions)
