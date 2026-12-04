"""Run the backtest from the VS Code terminal with Python 3.10+."""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Sequence

from core.inflation import DEFAULT_INFLATION

from .engine import (
    DEFAULT_PLANNING_AGE, HORIZONS, RETAIN, RISK_FREE_RATE, TAXABLE, Backtest, Holding, IncompleteHistory, Portfolio, Sleeve, StockTaxRates,
    breakeven_years, cagr, covers_window, empirical_breakeven, max_drawdown, run_backtest,
    sortino_ratio, window_performance, years_ago,
)
from .units import check_rate_units
from .advisory import equivalent_rate, plan_fees
from .providers.benchmarks.reit_index import fund_kind
from .annuity_terms import ANNUITY_REQUIRED, PAYOUTS_PER_YEAR, missing_annuity_terms  # noqa: F401  (re-exported)
from .registry import BACKTEST_DIR, Registry
from .projection import DEFAULT_EVAL_AGES, Projection, project_retirement

RESULT_FIELDS = (
    "persona_id", "strategy_type", "day1_cap_gains_tax", "day1_conversion_income_tax",
    "day1_early_penalty_tax", "day1_exit_surrender_cost", "day1_tx_cost", "total_day1_friction",
    "net_invested_principal_day1", "annual_fee_drag_bps", "breakeven_years",
    "backtest_1yr_net_cagr", "backtest_3yr_net_cagr", "backtest_5yr_net_cagr",
    "backtest_10yr_net_cagr", "max_drawdown_10yr", "sortino_ratio_10yr",
    "backtest_window_years", "backtest_window_net_cagr", "backtest_window_max_drawdown",
    *(f"net_wealth_age_{age}_nominal" for age in DEFAULT_EVAL_AGES),
    *(f"net_wealth_age_{age}_real" for age in DEFAULT_EVAL_AGES),
    *(f"implied_withdrawal_rate_age_{age}" for age in DEFAULT_EVAL_AGES),
    "survival_prob_age_90", "composite_utility_score", "recommendation_verdict",
    "real_ending_value", "real_cagr", "real_max_drawdown", "real_start", "real_end", "real_note",
)
DECISION_FIELDS = (
    "persona_id", "option_id", "option_name", "ci_results_row", "pi_results_row", "ri_results_row",
    "sleeve_id", "transition_action", "approve_sleeve", "reason", "current_price_source",
    "proposed_price_source", "start_date", "end_date", "observations", "upfront_friction",
    "breakeven_years", "analytical_breakeven_years", "first_breakeven_date", "first_breakeven_years",
    "sustained_breakeven_date", "sustained_breakeven_years",
    "ci_observed_net_cagr", "pi_observed_net_cagr", "observed_window_years",
    "ci_wealth_by_eval_age", "pi_wealth_by_eval_age", "ri_wealth_by_eval_age",
    *(f"{side}_cagr_{years}y" for side in ("ci", "pi") for years in (1, 3, 5, 10)),
    *(f"{side}_{metric}" for side in ("ci", "pi") for metric in (
        "max_drawdown_10yr", "volatility_10yr", "sortino_ratio_10yr",
    )),
    *(f"{side}_{metric}" for side in ("ci", "pi") for metric in (
        "observed_max_drawdown", "observed_volatility", "observed_sortino_ratio",
    )),
)
WINDOW_FIELDS = (
    "persona_id", "option_id", "strategy_type", "window", "requested_start", "requested_end",
    "actual_start", "actual_end", "observations", "coverage", "market_basis",
    "opening_wealth", "ending_wealth", "ending_wealth_vs_ci", "gross_opening_wealth", "gross_ending_wealth",
    "before_account_drag_return", "net_return", "before_account_drag_cagr", "net_cagr",
    "max_drawdown", "sortino_ratio", "first_breakeven_date", "sustained_breakeven_date",
)
STRESS_WINDOWS = {
    "covid_crash_2020": (date(2020, 2, 19), date(2020, 3, 23)),
    "calendar_2022": (date(2021, 12, 31), date(2022, 12, 31)),
}
PERFORMANCE_NOTE = (
    "Historical backtests and hypothetical projections are illustrative. "
    "Past performance does not guarantee future results."
)

Record = dict[str, Any]
RISK_WORDS = {"CONSERVATIVE": 3, "MODERATE": 5, "AGGRESSIVE": 8}


@dataclass(frozen=True)
class Proposal:
    option_id: str
    name: str
    sleeves: list[Sleeve]


@dataclass(frozen=True)
class Client:
    persona_id: str
    current_age: int
    retirement_age: int
    eval_ages: tuple[int, ...]
    risk: float
    income_need: float
    other_income: float
    inflation: float
    liquidity: float
    proposals: list[Proposal]
    max_drawdown_increase: float | None = None
    planning_age: int | None = None  # this client's planning horizon; None uses the request's (default 90)
    tax_profile: Record | None = None


def _text(row: Record, key: str, default: str = "") -> str:
    raw = row.get(key)
    return default if raw is None else str(raw).strip() or default


def _number(row: Record, key: str, default: float = 0.0) -> float:
    value = float(_text(row, key, str(default)).replace(",", ""))
    if not math.isfinite(value):
        raise ValueError(f"{key} must be finite")
    return value


def _optional_number(row: Record, key: str) -> float | None:
    return _number(row, key) if _text(row, key) else None


def _flag(row: Record, key: str, default: bool = False) -> bool:
    return _text(row, key, str(default)).lower() in {"true", "1", "yes"}


def _client(row: Record, proposals: list[Proposal]) -> Client:
    persona = _text(row, "persona_id")
    if not persona:
        raise ValueError("persona_id is required")
    age = int(_number(row, "current_age"))
    retirement = int(_number(row, "retirement_age", max(age, 65)))
    raw_ages = row.get("eval_ages")
    if isinstance(raw_ages, str):
        raw_ages = re.split(r"[|,; ]+", raw_ages.strip())
    ages = tuple(sorted({int(a) for a in raw_ages or () if str(a).strip()})) or DEFAULT_EVAL_AGES
    risk = _text(row, "risk_tolerance", "5").upper()
    risk_score = RISK_WORDS[risk] if risk in RISK_WORDS else float(risk)
    if not 1 <= risk_score <= 10:
        raise ValueError(f"{persona}: risk tolerance must be between 1 and 10")
    return Client(persona, age, retirement, ages, risk_score, _number(row, "annual_income_need"),
                  _number(row, "other_retire_income"), _number(row, "inflation_assumption", DEFAULT_INFLATION),
                  _number(row, "min_liquidity_buffer"), proposals, _optional_number(row, "max_drawdown_increase"),
                  None if _optional_number(row, "planning_age") is None else int(_number(row, "planning_age")),
                  {**row, "current_age": age, "retirement_age": retirement})


def wrapper_code(text: str | None, default: str = TAXABLE) -> str:
    """The backtest's account code for what a file or the page sends: TAXABLE / TAXABLE_BROKERAGE / blank -> TAXABLE
    (the engine's taxable constant), anything Roth -> ROTH_IRA, any other IRA or workplace plan -> TRAD_IRA."""
    code = str(text or "").strip().upper().replace(" ", "_").replace("-", "_")
    if not code:
        return default
    if code in ("TAXABLE", "TAXABLE_BROKERAGE", "BROKERAGE"):
        return TAXABLE
    if "ROTH" in code:
        return "ROTH_IRA"
    if any(k in code for k in ("IRA", "401", "403", "457", "SEP", "SIMPLE", "PRE_TAX")) or code == "QUALIFIED":
        return "TRAD_IRA"
    return code


def _annuity_wrapper(row: Record, asset_class: str, base: Holding) -> str:
    """A qualified annuity sits in a traditional IRA (qualified_roth: a Roth IRA); a non-qualified one keeps the
    holding's own account."""
    if asset_class in ANNUITY_REQUIRED:
        from .annuity_terms import annuity_account
        account = annuity_account(_text(row, "annuity_wrapper"))
        if account in ("TRAD_IRA", "ROTH_IRA"):
            return account
    return wrapper_code(_text(row, "account_tax_wrapper", base.wrapper))


def _holding(row: Record, value: float, *, default: Holding | None = None) -> Holding:
    where = str(row.get('holding_id') or row.get('replaces') or '').strip()
    check_rate_units(row, f"{where}: " if where else "")  # a percent typed as a decimal is refused here
    asset_class = _text(row, "asset_class", default.asset_class if default else "UNSPECIFIED").upper()
    ticker = (_text(row, "ticker") or _text(row, "ticker_proxy")).upper() or None
    if asset_class == "REIT":  # a REIT fund (VNQ, VGSLX) is replayed as the fund it is; a listed REIT on the index
        asset_class = fund_kind(ticker) or "REIT"
    if asset_class == "COMMODITY":
        ticker = _text(row, "commodity").upper() or None
    industry = _text(row, "industry") or None
    if default and asset_class == default.asset_class and (ticker is None or ticker == default.ticker):
        base = default
    else:
        base = Holding(asset_class, value, ticker=ticker, wrapper=default.wrapper if default else TAXABLE)
    if any(_text(row, key) for key in ("me_fee", "rider_fee")):
        contract_fee = _number(row, "me_fee") + _number(row, "rider_fee")
    else:
        contract_fee = _optional_number(row, "contract_fee")
        if contract_fee is None:
            contract_fee = base.contract_fee
    if asset_class in ANNUITY_REQUIRED and value > 0 and not (default and asset_class == default.asset_class and not row.get("asset_class")):
        missing = missing_annuity_terms({**row, "asset_class": asset_class})
        if missing:
            raise ValueError(f"{asset_class.replace('_', ' ').title()} {row.get('holding_id') or row.get('replaces') or ''} "
                             f"needs {', '.join(missing)}. Enter the contract's terms; there are no defaults.".replace("  ", " "))
    basis = _optional_number(row, "cost_basis")
    commodity_treatment = base.commodity_tax_treatment
    commodity_product = base.commodity_product
    if asset_class == "COMMODITY":
        commodity_treatment = _text(row, "commodity_tax_treatment", commodity_treatment or "").lower() or None
        commodity_product = _text(row, "commodity_product", commodity_product or "").upper() or None
        if commodity_treatment not in {None, "collectibles", "standard_capital", "section_1256"}:
            raise ValueError("Unsupported commodity tax treatment.")
        if _annuity_wrapper(row, asset_class, base) not in {TAXABLE, "TRAD_IRA", "TRADITIONAL_IRA", "ROTH_IRA"}:
            raise ValueError("Choose a supported account for the commodity holding.")
    rate = _optional_number(row, "fixed_rate")
    guaranteed = _flag(row, "is_lifetime_guaranteed", base.guaranteed)
    fixed_rate = base.fixed_rate if rate is None else rate
    payout = _optional_number(row, "payout_rate")
    frequency = _text(row, "payout_frequency", "annual").lower()
    if frequency not in PAYOUTS_PER_YEAR:
        raise ValueError(f"payout_frequency must be one of {sorted(PAYOUTS_PER_YEAR)}")
    amount = _optional_number(row, "payout_amount")
    if payout is None and amount is not None and value > 0:
        payout = amount / value  # a payout given in dollars becomes a rate on the contract value
    if payout is not None:
        payout *= PAYOUTS_PER_YEAR[frequency]  # a rate per payout becomes a rate per year
    term = _optional_number(row, "annuity_term_years")
    yearly_tax = base.distribution_tax_by_year
    if row.get("distribution_tax_by_year") is not None:
        entries = row["distribution_tax_by_year"]
        if not isinstance(entries, dict) or asset_class not in ("MUTUAL_FUND", "ETF"):
            raise ValueError("distribution_tax_by_year needs a fund and a year-to-rate object")
        yearly_tax = tuple(sorted((int(y), float(rate)) for y,rate in entries.items()))
        if any(not 0 <= rate < 1 for _,rate in yearly_tax):
            raise ValueError("Annual distribution tax drag must be a decimal below one")
    turnover = _number(row, "tax_drag_turnover_pct", base.turnover_tax)
    if turnover and yearly_tax:
        raise ValueError("Select one method for distribution taxes to avoid charging them twice")
    return replace(
        base, value=value, wrapper=_annuity_wrapper(row, asset_class, base),
        cost_basis=base.cost_basis if basis is None else basis,
        commodity_tax_treatment=commodity_treatment, commodity_product=commodity_product,
        expense_ratio=_number(row, "expense_ratio", base.expense_ratio),
        advisory_fee=_number(row, "advisory_fee", base.advisory_fee),
        turnover_tax=turnover, distribution_tax_by_year=yearly_tax,
        exit_charge=_number(row, "commodity_exit_fee", _number(row, "exit_surrender_pct", base.exit_charge))
        if asset_class == "COMMODITY" else _number(row, "exit_surrender_pct", base.exit_charge),
        lockup_years=term if term is not None else _number(row, "liquidity_lockup_yrs", base.lockup_years),
        fixed_rate=fixed_rate, guaranteed=guaranteed, contract_fee=contract_fee,
        payout_rate=base.payout_rate if payout is None else payout,
        expense_in_price=_flag(row, "expense_in_price", base.expense_in_price),
        annuity_index=(_text(row, "annuity_index", base.annuity_index or "").upper() or None),
        cap=_optional_number(row, "cap_rate") if _optional_number(row, "cap_rate") is not None else base.cap,
        floor=_optional_number(row, "floor_rate") if _optional_number(row, "floor_rate") is not None else base.floor,
        participation=(_optional_number(row, "participation_rate") if _optional_number(row, "participation_rate") is not None
                       else base.participation),
        mode=_text(row, "mode", base.mode).lower(),
        confirmed_us_common_stock=_flag(row, "confirmed_us_common_stock", base.confirmed_us_common_stock),
        gain_term=_text(row, "gain_term", base.gain_term or "").lower() or None,
        purchase_date=_text(row, "purchase_date", base.purchase_date or "") or None,
        industry=industry or base.industry,
    )


def _csv_holding(row: Record, side: str, value: float, wrapper: str) -> Holding:
    symbol = _text(row, f"{side}_ticker_proxy").upper()
    asset_class = _text(row, f"{side}_asset_class").upper()
    asset_class = asset_class or ("SP500_INDEX" if symbol == "SP500" else "UNSPECIFIED")
    rate_field = "ci_fixed_income_rate" if side == "ci" else "pi_fixed_return_rate"
    fields: Record = {
        "asset_class": asset_class, "ticker": symbol, "mode": row.get(f"{side}_mode"),
        "commodity": row.get(f"{side}_commodity"),
        "commodity_product": row.get(f"{side}_commodity_product"),
        "commodity_tax_treatment": row.get(f"{side}_commodity_tax_treatment"),
        "commodity_exit_fee": row.get(f"{side}_commodity_exit_fee"),
        "confirmed_us_common_stock": row.get(f"{side}_confirmed_us_common_stock"),
        "gain_term": row.get(f"{side}_gain_term"),
        "purchase_date": row.get(f"{side}_purchase_date"),
        "account_tax_wrapper": wrapper, "expense_ratio": row.get(f"{side}_expense_ratio"),
        "expense_in_price": row.get(f"{side}_expense_in_price"),
        "advisory_fee": row.get("ci_advisory_fee" if side == "ci" else "pi_advisory_wrap_fee"),
        "tax_drag_turnover_pct": row.get(f"{side}_tax_drag_turnover_pct") or row.get("tax_drag_turnover_pct"),
        "is_lifetime_guaranteed": row.get(f"{side}_is_lifetime_guaranteed"),
        "fixed_rate": row.get(rate_field),
        "payout_rate": row.get("ci_fixed_income_rate" if side == "ci" else "pi_fixed_income_rate"),
        "me_fee": row.get(f"{side}_me_fee"), "rider_fee": row.get(f"{side}_rider_fee"),
        "liquidity_lockup_yrs": row.get("ci_liquidity_lockup_yrs" if side == "ci" else "liquidity_lockup_yrs"),
    }
    if side == "ci":
        fields.update(cost_basis=row.get("cost_basis"), exit_surrender_pct=row.get("ci_exit_surrender_pct"))
    return _holding(fields, value)


def _sleeve(sleeve_id: str, old: Holding, new: Holding, row: Record) -> Sleeve:
    if old.wrapper == "TRAD_IRA" and new.wrapper == "ROTH_IRA":
        inferred = "ROTH_CONVERSION"
    else:
        inferred = RETAIN if old == new else "REBALANCE"
    return Sleeve(sleeve_id, old, new, _text(row, "transition_action", inferred).upper(),
                  _number(row, "tx_flat_fee"), _number(row, "tx_slippage_bps"), _number(row, "early_penalty_rate"))


def _load_csv(path: Path) -> list[Client]:
    groups: dict[str, list[Record]] = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            groups[_text(row, "persona_id")].append(row)
    clients = []
    for rows in groups.values():
        sleeves = []
        for index, row in enumerate(rows, 1):
            value = _number(row, "current_market_value")
            wrapper = wrapper_code(_text(row, "account_tax_wrapper", TAXABLE))
            old = _csv_holding(row, "ci", value, wrapper)
            new = _csv_holding(row, "pi", _number(row, "proposed_value", value),
                               wrapper_code(_text(row, "pi_target_wrapper", wrapper)))
            sleeves.append(_sleeve(_text(row, "sleeve_id", f"sleeve_{index}"), old, new, row))
        clients.append(_client(rows[0], [Proposal("pi1", "Proposed portfolio", sleeves)]))
    return clients


def _with_advisory(sleeves: list[Sleeve], fee_now: dict | None, fee_new: dict | None) -> list[Sleeve]:
    """Add the portfolio's advisory fee to every sleeve as a yearly rate: the AUM rate, and a retainer as its share
    of the portfolio's value today (backtest/advisory.equivalent_rate). The performance fee is not replayed here.
    The sleeve's action is left as it was: a holding that only pays a different adviser is not traded."""
    if fee_now is None and fee_new is None:
        return sleeves
    old_rate = equivalent_rate(fee_now, sum(s.current.value for s in sleeves))
    new_rate = equivalent_rate(fee_new, sum(s.proposed.value for s in sleeves))
    # a kept holding stays as it is but pays the proposal's adviser from day one (the engine replays its current
    # holding for PI, so the new rate is passed beside it)
    return [replace(s, current=replace(s.current, advisory_fee=s.current.advisory_fee + old_rate),
                    proposed=replace(s.proposed, advisory_fee=s.proposed.advisory_fee + new_rate),
                    retained_advisory_fee=s.current.advisory_fee + new_rate) for s in sleeves]


def _json_client(item: Record) -> Client:
    current: dict[str, Holding] = {}
    for index, row in enumerate(item.get("current_holdings") or [], 1):
        holding_id = _text(row, "holding_id", f"h{index}")
        if holding_id in current:
            raise ValueError(f"Duplicate holding_id: {holding_id}")
        current[holding_id] = _holding(row, _number(row, "current_market_value"))
    options = item.get("proposed_options") or []
    if not options and item.get("proposed_holdings"):
        options = [{"holdings": item["proposed_holdings"]}]
    fee_now, fee_options = plan_fees({**item, "proposed_options": options})
    proposals = []
    for index, option in enumerate(options, 1):
        changes: dict[str, Sleeve] = {}
        new_sleeves = []
        for i, row in enumerate(option.get("holdings") or [], 1):
            holding_id = _text(row, "replaces")
            if holding_id:
                if holding_id not in current or holding_id in changes:
                    raise ValueError(f"Unknown or repeated replaces reference: {holding_id}")
                old = current[holding_id]
                new = _holding(row, _number(row, "proposed_value", old.value), default=old)
                changes[holding_id] = _sleeve(holding_id, old, new, row)
            else:
                new = _holding(row, _number(row, "proposed_value"))
                sleeve_id = f"new_{i}"
                while sleeve_id in current:
                    sleeve_id = "_" + sleeve_id
                bought = _sleeve(sleeve_id, Holding("OTHER", 0), new, row)
                if _text(row, "funded_from").upper() == "TRAD_IRA" and new.wrapper != "TRAD_IRA":
                    bought = replace(bought, moved_from_ira=new.value)   # taxed as money leaving the traditional IRA
                new_sleeves.append(bought)
        sleeves = [changes.get(key, Sleeve(key, holding, holding)) for key, holding in current.items()]
        proposals.append(Proposal(_text(option, "option_id", f"pi{index}"),
                                  _text(option, "option_name", f"Proposal {index}"),
                                  _with_advisory(sleeves + new_sleeves, fee_now, fee_options[index - 1])))
    if not proposals:
        proposals.append(Proposal("", "", _with_advisory([Sleeve(key, holding, holding) for key, holding in current.items()],
                                                         fee_now, fee_now)))
    return _client(item["client"], proposals)


def load_clients(path: Path) -> list[Client]:
    """Read the row-per-sleeve CSV or the browser's versioned JSON export."""
    return [client for client, _ in _load_client_requests(path)]


def _load_client_requests(path: Path) -> list[tuple[Client, Record]]:
    if path.suffix.lower() == ".csv":
        return [(client, {}) for client in _load_csv(path)]
    if path.suffix.lower() != ".json":
        raise ValueError("Input must be a .csv or .json file")
    with path.open(encoding="utf-8-sig") as stream:
        data = json.load(stream)
    requests = []
    for item in data if isinstance(data, list) else [data]:
        if not isinstance(item, dict):
            raise ValueError("Each intake entry must be a JSON object")
        options = item.get("options")
        if options is not None and not isinstance(options, dict):
            raise ValueError("options must be an object")
        requests.append((_json_client(item), options or {}))
    return requests


def clients_from_data(data: Record | list[Record]) -> list[Client]:
    """Build clients from already-parsed browser JSON (one intake object or a list of them)."""
    items = data if isinstance(data, list) else [data]
    if not all(isinstance(item, dict) for item in items):
        raise ValueError("Each intake entry must be a JSON object")
    return [_json_client(item) for item in items]


def _project(client: Client, portfolio: Portfolio) -> Projection:
    return project_retirement(
        portfolio.values[0], portfolio.projection_cagr, current_age=client.current_age,
        retirement_age=client.retirement_age, eval_ages=client.eval_ages, annual_income_need=client.income_need,
        other_retire_income=client.other_income, inflation_assumption=client.inflation,
        guaranteed_annuity_income=portfolio.guaranteed_income,
    )


def _withdrawal_rate(projection: Projection, age: int) -> float | None:
    """Planned nominal withdrawal divided by the opening balance, or blank if undefined."""
    wealth = projection.snapshots.get(age)
    return projection.withdrawals[age] / wealth if wealth else None


def _result(client: Client, strategy: str, portfolio: Portfolio, baseline: Portfolio,
            projection: Projection | None, real: dict) -> Record:
    risk = portfolio.metrics
    cost = portfolio.friction
    principal = portfolio.values[0]
    horizon = (0.0 if portfolio.values == baseline.values else breakeven_years(
        baseline.metrics.invested_cagr, risk.invested_cagr, baseline.values[0], cost.total))
    # Use the client's risk score to trade off growth against historical loss.
    weight = (client.risk - 1) / 9
    utility = 100 * ((projection.survival_prob_age_90 if projection else 0) + weight * (risk.observed_cagr or 0)
                     - (1 - weight) * risk.max_drawdown_10yr)
    real_metrics = real["metrics"].get(strategy, {})
    real_dates = real["dates"]
    return {
        "persona_id": client.persona_id, "strategy_type": strategy,
        "day1_cap_gains_tax": cost.capital_gains, "day1_conversion_income_tax": cost.conversion_tax,
        "day1_early_penalty_tax": cost.early_penalty, "day1_exit_surrender_cost": cost.exit_cost,
        "day1_tx_cost": cost.transaction_cost, "total_day1_friction": cost.total,
        "net_invested_principal_day1": principal, "annual_fee_drag_bps": portfolio.annual_drag * 10_000,
        "breakeven_years": horizon,
        **{f"backtest_{year}yr_net_cagr": value for year, value in risk.cagr.items()},
        "max_drawdown_10yr": risk.max_drawdown_10yr if risk.cagr[10] is not None else None,
        "sortino_ratio_10yr": risk.sortino_ratio_10yr if risk.cagr[10] is not None else None,
        # The last 10 years when the shared history is that long, otherwise all of it.
        "backtest_window_years": risk.window_years,
        "backtest_window_net_cagr": risk.observed_cagr,
        "backtest_window_max_drawdown": risk.max_drawdown_10yr,
        **{f"net_wealth_age_{age}_nominal": projection.snapshots.get(age) if projection else None
           for age in DEFAULT_EVAL_AGES},
        **{f"net_wealth_age_{age}_real": projection.real_snapshots.get(age) if projection else None
           for age in DEFAULT_EVAL_AGES},
        **{f"implied_withdrawal_rate_age_{age}": _withdrawal_rate(projection, age) if projection else None
           for age in DEFAULT_EVAL_AGES},
        "survival_prob_age_90": projection.survival_prob_age_90 if projection else None,
        # the age during which a withdrawal could not be paid in full (wealth is 0 from the next age on), or blank
        "money_runs_out_age": projection.first_unfunded_age if projection else None,
        "composite_utility_score": utility, "recommendation_verdict": "NOT_SELECTED",
        "unpriced_costs": " ".join(dict.fromkeys(cost.unpriced_costs)),
        "real_ending_value": real_metrics.get("ending_value"),
        "real_cagr": real_metrics.get("cagr"),
        "real_max_drawdown": real_metrics.get("max_drawdown"),
        "real_start": real_dates[0] if real_dates else None, "real_end": real_dates[-1] if real_dates else None,
        "real_note": real["note"],
    }


def _market_basis(test: Backtest, strategy: str) -> str:
    sources = [
        d.proposed_source if strategy == "PI" or (strategy == "RI" and d.approve_sleeve)
        else d.current_source
        for d in test.decisions
    ]
    return "|".join(sorted(set(sources)))


def _window_rows(
    client: Client, proposal: Proposal, test: Backtest, strategies: Sequence[str], risk_free_rate: float,
) -> list[Record]:
    rows: list[Record] = []
    end = test.dates[-1]
    windows = {"observed": (test.dates[0], end),
               **{f"{year}yr": (years_ago(end, year), end) for year in HORIZONS},
               **STRESS_WINDOWS}
    for name, (start, finish) in windows.items():
        indices = [i for i, day in enumerate(test.dates) if start <= day <= finish]
        dates = [test.dates[i] for i in indices]
        complete = covers_window(dates, start, finish)
        coverage = "complete" if complete else "partial" if dates else "unavailable"
        for strategy in strategies:
            portfolio = test.portfolios[strategy]
            row: Record = {
                "persona_id": client.persona_id, "option_id": proposal.option_id,
                "strategy_type": strategy, "window": name, "requested_start": start,
                "requested_end": finish, "actual_start": dates[0] if dates else None,
                "actual_end": dates[-1] if dates else None, "observations": len(dates),
                "coverage": coverage, "market_basis": _market_basis(test, strategy),
            }
            if complete:
                net = [portfolio.values[i] for i in indices]
                before_drag = [portfolio.before_drag_values[i] for i in indices]
                returns = [b / a - 1 for a, b in zip(net, net[1:]) if a > 0]
                ci_end = test.portfolios["CI"].values[indices[-1]]
                row.update(
                    opening_wealth=net[0], ending_wealth=net[-1],
                    gross_opening_wealth=portfolio.gross_values[indices[0]],
                    gross_ending_wealth=portfolio.gross_values[indices[-1]],
                    ending_wealth_vs_ci=net[-1] / ci_end - 1 if ci_end else None,
                    before_account_drag_return=before_drag[-1] / before_drag[0] - 1 if before_drag[0] else None,
                    net_return=net[-1] / net[0] - 1 if net[0] else None,
                    before_account_drag_cagr=cagr(dates, before_drag) if name not in STRESS_WINDOWS else None,
                    net_cagr=cagr(dates, net) if name not in STRESS_WINDOWS else None,
                    max_drawdown=max_drawdown(net),
                    sortino_ratio=sortino_ratio(returns, rf_annual=risk_free_rate,
                                               guaranteed=portfolio.guaranteed_only,
                                               periods_per_year=test.periods_per_year),
                )
            if name == "observed" and strategy != "CI":
                first, sustained = empirical_breakeven(test.dates, test.portfolios["CI"].values, portfolio.values)
                row.update(first_breakeven_date=first, sustained_breakeven_date=sustained)
            rows.append(row)
    return rows


def _backtest_series(test: Backtest, strategies: Sequence[str]) -> Record:
    starting_capital = test.portfolios["CI"].values[0]
    return {
        "dates": test.dates, "return_basis": test.return_basis,
        "frequency": "monthly" if test.periods_per_year == 12 else "daily",
        "real": test.real,
        "starting_liquidity": {strategy: test.portfolios[strategy].starting_liquidity for strategy in strategies},
        "window_metrics": {
            strategy: window_performance(test.dates, test.portfolios[strategy].values,
                                         test.periods_per_year, starting_capital=starting_capital)
            for strategy in strategies
        },
        "unpriced_costs": {
            strategy: list(dict.fromkeys(test.portfolios[strategy].friction.unpriced_costs))
            for strategy in strategies if test.portfolios[strategy].friction.unpriced_costs
        },
        "gross_values": {strategy: test.portfolios[strategy].gross_values for strategy in strategies},
        **{strategy: test.portfolios[strategy].values for strategy in strategies},
    }


def evaluate_client(
    client: Client, market: Registry, start: date, end: date, *,
    gain_tax_rate: float = 0.15, conversion_tax_rate: float = 0.24, row_offset: int = 0,
    max_drawdown_increase: float = 0.0, risk_free_rate: float = RISK_FREE_RATE,
    window_rows: list[Record] | None = None, series: list[Record] | None = None,
    stock_rates: StockTaxRates = StockTaxRates(), planning_age: int = DEFAULT_PLANNING_AGE,
    decision_date: date | None = None, rolling_years: int | None = None, rolling_step_months: int = 12,
    rates_for=None,
) -> tuple[list[Record], list[Record]]:
    """Evaluate all proposals on a common date window and starting budget.

    `rates_for(proposal)` may return (gain rate, ordinary rate, StockTaxRates) measured on what that proposal really
    sells; None (or no answer) keeps the flat rates given above."""
    budget = max(
        max(sum(s.current.value for s in p.sleeves),
            sum((s.current if s.action == RETAIN else s.proposed).value for s in p.sleeves))
        for p in client.proposals
    )
    all_proposed = [s.proposed for p in client.proposals for s in p.sleeves if s.action != RETAIN]
    drawdown_limit = client.max_drawdown_increase
    if drawdown_limit is None:
        drawdown_limit = max_drawdown_increase
    results: list[Record] = []
    decisions: list[Record] = []
    winner = evaluated = reviewed = 0
    if client.tax_profile is not None and any(s.current.asset_class == "COMMODITY"
                                              for p in client.proposals for s in p.sleeves):
        from functools import partial
        from server.tax_rates import commodity_sale_tax

        price_commodity = partial(commodity_sale_tax, client.tax_profile)
    else:
        price_commodity = None
    for proposal in client.proposals:
        gain_now, ordinary_now, stock_now = (rates_for(proposal) if rates_for else None) or (
            gain_tax_rate, conversion_tax_rate, stock_rates)
        stock_now = replace(stock_now, commodity_sale_tax=price_commodity)
        test = run_backtest(
            proposal.sleeves, market, start, end, current_age=client.current_age,
            retirement_age=client.retirement_age, min_liquidity_buffer=client.liquidity,
            gain_tax_rate=gain_now, conversion_tax_rate=ordinary_now,
            funding_budget=budget, comparison_holdings=all_proposed,
            max_drawdown_increase=drawdown_limit, risk_free_rate=risk_free_rate, stock_rates=stock_now,
            include_windows=series is not None, planning_age=client.planning_age or planning_age,
            decision_date=decision_date, rolling_years=rolling_years, rolling_step_months=rolling_step_months,
        )
        baseline = test.portfolios["CI"]
        strategies = ("CI", "PI", "RI") if proposal.option_id else ("CI",)
        if window_rows is not None:
            window_rows.extend(_window_rows(client, proposal, test, strategies, risk_free_rate))
        if series is not None:  # daily net portfolio values, for charts
            commodity_costs = {}
            if proposal.option_id and any(h.asset_class == "COMMODITY" for sleeve in proposal.sleeves
                                          for h in (sleeve.current, sleeve.proposed)):
                cost = test.portfolios["PI"].friction
                commodity_costs["commodity_day1_charges"] = {
                    "tax_capital_gains_tax": None if cost.unpriced_costs and not cost.capital_gains else cost.capital_gains,
                    "tax_roth_conversion_tax": cost.conversion_tax, "tax_early_withdrawal_penalty": cost.early_penalty,
                    "exit_and_surrender": cost.exit_cost, "purchase_fees": cost.transaction_cost, "total": cost.total,
                }
            series.append({"persona_id": client.persona_id, "option_id": proposal.option_id,
                           "option_name": proposal.name, **commodity_costs, **_backtest_series(test, strategies),
                           **({"rolling": {"unavailable": test.rolling} if isinstance(test.rolling, str) else test.rolling}
                              if test.rolling is not None and proposal.option_id else {}),
                           "windows": {f"{years}yr": {"unavailable": window} if isinstance(window, str)
                                       else _backtest_series(window, strategies)
                                       for years, window in test.windows.items()}})
        projections = {strategy: _project(client, test.portfolios[strategy]) for strategy in strategies}
        wealth_by_age = {
            f"{strategy.lower()}_wealth_by_eval_age": json.dumps(
                {age: round(wealth, 2) for age, wealth in projection.snapshots.items()}, separators=(",", ":"),
            ) for strategy, projection in projections.items() if projection is not None
        }
        if not results:
            results.append(_result(client, "CI", baseline, baseline, projections["CI"], test.real))
        pi_row = None
        if proposal.option_id:
            pi_row = row_offset + len(results) + 2
            results.extend(_result(client, strategy, test.portfolios[strategy], baseline, projections[strategy], test.real)
                           for strategy in ("PI", "RI"))
            evaluated += 1
            if any(d.reason in {"industry_proxy_history", "fund_proxy_history"} for d in test.decisions):
                results[-2]["recommendation_verdict"] = "HISTORY_REVIEW"
            if (results[-2]["recommendation_verdict"] == "HISTORY_REVIEW"
                    or any(row["unpriced_costs"] for row in results[-2:])):
                reviewed += 1
            if (any(d.approve_sleeve for d in test.decisions)
                    and results[-1]["composite_utility_score"] > results[winner]["composite_utility_score"]):
                winner = len(results) - 1
        for decision in test.decisions:
            row = {
                "persona_id": client.persona_id, "option_id": proposal.option_id, "option_name": proposal.name,
                "ci_results_row": row_offset + 2, "pi_results_row": pi_row,
                "ri_results_row": pi_row + 1 if pi_row is not None else None,
                "sleeve_id": decision.sleeve_id, "transition_action": decision.action,
                "approve_sleeve": decision.approve_sleeve, "reason": decision.reason,
                "current_price_source": decision.current_source, "proposed_price_source": decision.proposed_source,
                "start_date": test.dates[0], "end_date": test.dates[-1], "observations": len(test.dates),
                "upfront_friction": decision.friction.total, "breakeven_years": decision.breakeven_years,
                "analytical_breakeven_years": decision.analytical_breakeven_years,
                "first_breakeven_date": decision.first_breakeven_date,
                "first_breakeven_years": decision.first_breakeven_years,
                "sustained_breakeven_date": decision.sustained_breakeven_date,
                "sustained_breakeven_years": decision.sustained_breakeven_years,
                "ci_observed_net_cagr": decision.keep_metrics.observed_cagr,
                "pi_observed_net_cagr": decision.switch_metrics.observed_cagr,
                "observed_window_years": decision.keep_metrics.window_years,
                **wealth_by_age,
            }
            for side, metrics in (("ci", decision.keep_metrics), ("pi", decision.switch_metrics)):
                row.update({f"{side}_cagr_{year}y": cagr for year, cagr in metrics.cagr.items()})
                for name in ("max_drawdown_10yr", "volatility_10yr", "sortino_ratio_10yr"):
                    row[f"{side}_{name}"] = getattr(metrics, name) if metrics.cagr[10] is not None else None
                    row[f"{side}_observed_{name.removesuffix('_10yr')}"] = getattr(metrics, name)
            decisions.append(row)
    for row in results:
        if row["unpriced_costs"]:
            row["recommendation_verdict"] = "COST_REVIEW"
    if winner:
        results[winner]["recommendation_verdict"] = "RECOMMENDED"
    elif reviewed < evaluated or not evaluated:
        # Keeping the current portfolio is a verdict only if some proposal was fully evaluated against it.
        results[0]["recommendation_verdict"] = "RETAIN_CURRENT"
    return results, decisions


def _write_csv(path: Path, fields: Sequence[str], rows: list[Record]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: round(value, 10) if isinstance(value, float) else value
                             for key, value in row.items()})


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Run `python -m backtest history --help`, `python -m backtest model --help`, or "
        "`python -m backtest forecast --help` for individual equity workflows."))
    parser.add_argument("input", type=Path, help="Intake JSON or row-per-sleeve CSV")
    parser.add_argument("--start", type=date.fromisoformat, help="First market date (YYYY-MM-DD)")
    parser.add_argument("--end", type=date.fromisoformat, help="Last valuation date, defaults to the latest common observation")
    parser.add_argument("--output-dir", type=Path, default=BACKTEST_DIR / "outputs")
    parser.add_argument("--config", type=Path, help="Provider configuration JSON")
    parser.add_argument("--data-dir", type=Path, help="Path containing the local datasets")
    parser.add_argument("--offline", action="store_true", help="Historical mode always reads local data")
    parser.add_argument("--gain-tax-rate", type=float, help="Default: 0.15")
    parser.add_argument("--conversion-tax-rate", type=float, help="Default: 0.24")
    parser.add_argument("--stock-short-term-rate", type=float)
    parser.add_argument("--stock-long-term-rate", type=float)
    parser.add_argument("--stock-effective-niit", type=float)
    parser.add_argument("--max-drawdown-increase", type=float, default=0.0,
                        help="Allowed increase in sleeve drawdown as a decimal (default: 0)")
    parser.add_argument("--risk-free-rate", type=float, default=RISK_FREE_RATE,
                        help="Annual Sortino hurdle as a decimal (default: 0.035)")
    args = parser.parse_args(argv)
    try:
        requests = _load_client_requests(args.input)
        if not requests:
            raise ValueError("Input contains no clients")
        market = Registry(args.config, args.data_dir)
        unavailable_rows = []
        results: list[Record] = []
        decisions: list[Record] = []
        windows: list[Record] = []
        for client, options in requests:
            def rate(key, default=None):
                override = getattr(args, key)
                value = override if override is not None else options.get(key)
                if value is None:
                    return default
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                    raise ValueError(f"{key} must be a decimal between 0 and 1")
                return float(value)

            kinds = (holding.asset.kind for proposal in client.proposals for sleeve in proposal.sleeves
                     for holding in (sleeve.current, sleeve.proposed) if holding.value > 0)
            end = args.end or (date.fromisoformat(options["end"]) if options.get("end")
                               else market.latest_date(kinds, date.today() - timedelta(days=1)))
            start = args.start or (date.fromisoformat(options["start"]) if options.get("start") else years_ago(end, 10))
            if start >= end:
                raise ValueError(f"{client.persona_id}: start must be before end")
            stock_rates = StockTaxRates(rate("stock_short_term_rate"), rate("stock_long_term_rate"), rate("stock_effective_niit"))
            client_windows: list[Record] = []
            try:
                client_results, client_decisions = evaluate_client(
                    client, market, start, end, gain_tax_rate=rate("gain_tax_rate", 0.15),
                    conversion_tax_rate=rate("conversion_tax_rate", 0.24), row_offset=len(results),
                    max_drawdown_increase=args.max_drawdown_increase, risk_free_rate=args.risk_free_rate,
                    window_rows=client_windows, stock_rates=stock_rates,
                )
            except IncompleteHistory as error:
                unavailable_rows.extend({"persona_id": client.persona_id, **issue, "asset": asdict(issue["asset"])}
                                        for issue in error.issues)
                continue
            except ValueError as error:
                raise ValueError(f"{client.persona_id}: {error}") from error
            results.extend(client_results)
            decisions.extend(client_decisions)
            windows.extend(client_windows)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        _write_csv(args.output_dir / "results.csv", RESULT_FIELDS,
                   # page-only keys (unpriced_costs, money_runs_out_age) stay out of the fixed CSV layout
                   [{key: value for key, value in row.items() if key in RESULT_FIELDS} for row in results])
        _write_csv(args.output_dir / "sleeve_decisions.csv", DECISION_FIELDS, decisions)
        _write_csv(args.output_dir / "backtest_windows.csv", WINDOW_FIELDS, windows)
        cost_notes = dict.fromkeys(f'{row["persona_id"]} — {row["unpriced_costs"]}'
                                   for row in results if row["unpriced_costs"])
        (args.output_dir / "performance_disclosure.txt").write_text(
            "\n".join((PERFORMANCE_NOTE, *cost_notes)) + "\n", encoding="utf-8")
        (args.output_dir / "unavailable_holdings.json").write_text(
            json.dumps(unavailable_rows, indent=2) + "\n", encoding="utf-8")
        for issue in unavailable_rows:
            print(f'{issue["persona_id"]}: {issue["message"]}', file=sys.stderr)
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f"Backtest failed: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {len(results)} strategy rows and {len(decisions)} sleeve rows to {args.output_dir.resolve()}")
    return 2 if unavailable_rows else 0
