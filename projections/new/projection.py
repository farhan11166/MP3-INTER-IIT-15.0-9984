"""CI vs PI retirement projection: deterministic, one fixed formula per asset, no market data needed.

For every market scenario: does PI beat CI at 60, 70, 80 and 90 after fees, costs and taxes, how long the money
lasts, and the gross projection next to the net one.

    from projection import run
    result = run(client, current_portfolio, proposed_portfolio, scenarios)

Inputs are described in README.md; sample_input.json is an example. Running this file runs that example and
writes results.json and results.csv next to it.
"""
from __future__ import annotations
import json
from dataclasses import dataclass, field
from pathlib import Path
from assets import (ASSET_TYPES, GROWTH_CLASSES, HOLDING_DEFAULTS, POOLS, Position, gain_income, grow, new_position, normalise,
                    pool_of, scenario_rate, surrender_rate, take, withdrawal_order)
from taxes import (EARLY_PENALTY, FED_BRACKETS, PENALTY_FREE_AGE, RMD_DIVISOR, TAX_YEAR, Income, TaxContext,
                   bracket_top, state_tax_table, tax_breakdown, total_tax)

HERE = Path(__file__).resolve().parent
CLIENT_DEFAULTS = {
    "filing_status": "SINGLE", "state": "", "earned_income": 0.0, "inflation": 0.025,
    "social_security": 0.0, "social_security_start_age": 67, "pension": 0.0, "pension_start_age": 65,
    "pension_cola": 0.0, "eval_ages": [60, 70, 80, 90],
    "risk_tolerance": 5,  # 1 cautious .. 10 aggressive; tilts the stock/bond target the withdrawal order rebalances toward
    # How money is drawn (assets.withdrawal_order): "conventional" = taxable, then tax-deferred, then Roth;
    # "bracket_fill" = first from the traditional IRA up to the top of `withdrawal_bracket` (no more than the year's
    # cash need, from the penalty-free age), then the conventional order.
    "withdrawal_strategy": "conventional", "withdrawal_bracket": 0.12,
    # "fixed": spending is the need raised by inflation. "guardrails": when the draw from the portfolio drifts
    # GUARDRAIL_BAND above the first retirement year's rate, real spending is cut by GUARDRAIL_CUT (not inside the
    # last GUARDRAIL_LAST_YEARS); it is restored (never above the plan) when the rate drifts the same way below.
    "spending_rule": "fixed",
    "liquidity_buffer": 0.0,  # today's $ of cash kept back in years the stock side did not fall (0 = spend cash first)
    # Set only by the spending searches (server/withdrawal.py), which ask "what if every dollar amount were k times as
    # large": the year's IRA contribution limit is scaled with the proposal, so a contribution that is within the limit
    # as entered is not refused in the scaled copy.
    "contribution_scale": 1.0,
}
GUARDRAIL_BAND, GUARDRAIL_CUT = 0.20, 0.10
GUARDRAIL_LAST_YEARS = 15   # no cut inside the last 15 years of the projection (Guyton and Klinger's own limit)
CLIENT_REQUIRED = ("current_age", "retirement_age", "annual_income_need")
TIE_DOLLARS = 1.0
ASSUMPTIONS = [
    "Deterministic: every holding grows at its scenario rate every year (no volatility yet).",
    "A Roth conversion plan on a kept traditional IRA holding moves money each year to a Roth twin of the holding, "
    "after that year's RMD: up to the top of the chosen federal bracket given the year's other income, or the whole "
    "holding in equal parts. The amount is ordinary income that year; the tax is paid like any other tax, from cash "
    "flow and then taxable holdings first. The Roth five-year rule is not modelled.",
    "Gross = no fees, no taxes, no transition costs; net = after all of them.",
    "After-tax wealth = net wealth minus surrender charges still in force and minus the tax still owed on "
    "Traditional IRA balances and on annuity, insurance and taxable gains, as if taken out evenly from that "
    "age to the last age, on top of a yearly taxable income equal to the spending need (Social Security and "
    "pension included); no early-withdrawal penalty.",
    "PI beats CI at an age when its after-tax wealth is higher; if both have run out, the one that lasted "
    "longer wins.",
    "Federal tax: 2026 brackets, standard deduction (+65 extras, 2025-2028 senior deduction), 0/15/20% on "
    "long-term gains and qualified dividends, 28% cap on gold, 3.8% NIIT, 10% penalty before age 60 "
    "(59 1/2 rounded up). Brackets and deductions rise with inflation; NIIT thresholds do not.",
    "State tax: 2026 brackets, standard deduction and personal exemption from the Tax Foundation workbook "
    "(credits, local taxes and retirement-income exclusions ignored; Washington taxes capital gains only).",
    "Social Security: the taxable part follows the IRS provisional-income formula (0%, up to 50%, up to 85% of the "
    "benefit); only CO, CT, MN, MT, NM, RI, UT, VT tax it at state level.",
    "A sale below its cost basis is a capital loss: it cancels the year's gains, then offsets up to $3,000 of "
    "ordinary income a year, and the rest is carried forward. Wash sales are not modelled.",
    "Withdrawals: required minimum distributions first (age 73, or 75 if born 1960+), then taxable "
    "accounts (cash, CDs, bonds, equity, other, real estate), annuities, traditional IRA, Roth IRA, "
    "life-insurance cash value last. Withdrawals are grossed up to pay their own tax.",
    "Before retirement, salary pays living costs and its own tax; the portfolio pays the tax it causes.",
    "Day-1 tax is paid from the portfolio in year 0, following the same withdrawal order.",
    "Income annuities and term life have no cash value; they add income / death benefit only.",
    "Death benefits are reported separately and never added to wealth.",
]
# Moves between pools allowed on day 1. Taxable money into an IRA is a contribution, allowed within the IRS limits
# below (CONTRIBUTION_MOVES); anything else into an IRA (an annuity's money, Roth back to traditional) is refused.
ALLOWED_MOVES = {("TRAD_IRA", "ROTH_IRA"), ("TRAD_IRA", "TAXABLE"), ("TRAD_IRA", "CONTRACT"), ("ROTH_IRA", "TAXABLE"),
                 ("ROTH_IRA", "CONTRACT"), ("CONTRACT", "TAXABLE"), ("TAXABLE", "CONTRACT")}
CONTRIBUTION_MOVES = {("TAXABLE", "TRAD_IRA"), ("TAXABLE", "ROTH_IRA")}
# IRA contribution rules for one tax year (all of day 1 is one year): the total put into traditional and Roth IRAs
# together, by age; and no Roth contribution at or above this gross income, by filing status (head of household
# follows the single limit, as the IRS does).
CONTRIBUTION_LIMIT, CONTRIBUTION_LIMIT_50 = 7500.0, 8600.0
ROTH_INCOME_LIMIT = {"SINGLE": 168000.0, "HOH": 168000.0, "MFJ": 252000.0, "MFS": 10000.0}


def contribution_rules(client: dict | None, age: int) -> dict:
    """The day-1 contribution limit and whether a Roth contribution is allowed, for this client."""
    limit = CONTRIBUTION_LIMIT_50 if age >= 50 else CONTRIBUTION_LIMIT
    if client is None:   # no income to test: only the dollar limit applies
        return {"limit": limit, "roth_allowed": True, "income": None, "status": None, "income_limit": None}
    status = str(client.get("filing_status") or "SINGLE").upper()
    retired = client.get("retirement_age") is not None and age >= int(client["retirement_age"])
    # a contribution cannot be more than the year's pay; a pension is not pay, so a retired client has none
    limit = min(limit, 0.0 if retired else max(0.0, float(client.get("earned_income") or 0.0)))
    limit *= float(client.get("contribution_scale") or 1.0)   # 1 except in a scaled copy (CLIENT_DEFAULTS)
    income = float(client.get("pension") or 0.0) if retired else float(client.get("earned_income") or 0.0)
    income_limit = ROTH_INCOME_LIMIT.get(status, ROTH_INCOME_LIMIT["SINGLE"])
    return {"limit": limit, "roth_allowed": income < income_limit, "income": income, "status": status,
            "income_limit": income_limit}

# ---------- Day 1: moving from CI to PI ----------

@dataclass
class DayOne:
    exit_and_surrender: float = 0.0
    purchase_fees: float = 0.0
    taxable_items: Income = field(default_factory=Income)
    conversion_income: float = 0.0
    taxes: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    items: list = field(default_factory=list)  # one line per sale, purchase and account move (see day1_items)
    contributed: float = 0.0   # taxable money put into IRAs on day 1 (one tax year, see contribution_rules)

    @property
    def total_charges(self) -> float:
        return self.exit_and_surrender + self.purchase_fees

def build_portfolio(current: list[dict], proposed: list[dict] | None, age: int, gross: bool,
                    client: dict | None = None) -> tuple[list[Position], DayOne]:
    """Positions after day 1. proposed=None keeps the current portfolio unchanged. `client` (its filing status and
    income) sets whether a Roth contribution is allowed; without it only the dollar limit is checked."""
    day1 = DayOne()
    rules = contribution_rules(client, age)
    specs = [normalise(h) for h in current]
    ids = [s["id"] for s in specs]
    if len(set(ids)) != len(ids):
        raise ValueError("Current holding ids must be unique")
    held = {s["id"]: Position(s, float(s["value"]), float(s["value"] if s["cost_basis"] is None else s["cost_basis"]),
                              int(s["contract_year"]), 0, int(s["premium_years"]), int(s["term_years"]),
                              float(s["death_benefit"]), year_start_value=float(s["value"]))  # day 1: the free
            for s in specs}                                                                 # withdrawal is of today's value
    for s in specs:
        can_gain = ASSET_TYPES[s["asset_type"]] not in ("CASH", "CD", "BOND", "INCOME_ANNUITY", "TERM_LIFE")
        if s["cost_basis"] is None and pool_of(s) in ("TAXABLE", "CONTRACT") and s["value"] and can_gain and not gross:
            day1.notes.append(f"{s['id']}: no cost basis given, assumed equal to value (no taxable gain)")
        if pool_of(s) == "TRAD_IRA":
            held[s["id"]].basis = 0.0 if s["cost_basis"] is None else float(s["cost_basis"])
    if proposed is None:
        return list(held.values()), day1
    plan, supplied = [], {}
    for h in proposed:
        s = normalise(h, proposed=True)
        plan.append(s)
        supplied[s["id"]] = set(h)   # the keys the proposal gave: a kept holding's overrides, even when equal to a default (fee 0)
    if len({s["id"] for s in plan}) != len(plan):
        raise ValueError("Proposed holding ids must be unique")
    positions: list[Position] = []
    purchases: list[tuple[dict, float]] = []
    kept: set[str] = set()
    # Kept holdings carry their basis and contract year; any extra amount is a purchase.
    for s in plan:
        if s["keep"] is None:
            purchases.append((s, float(s["value"])))
            continue
        old = held.get(s["keep"])
        if old is None or s["keep"] in kept:
            raise ValueError(f"{s['id']}: keep refers to an unknown or already kept holding {s['keep']!r}")
        kept.add(s["keep"])
        overrides = {k: v for k, v in s.items() if k in supplied[s["id"]] and k not in ("id", "keep", "value")}
        spec = normalise({k: v for k, v in {**old.spec, **overrides, "id": s["id"]}.items()
                          if k != "keep" and v is not None and k in HOLDING_DEFAULTS})
        if pool_of(spec) != old.pool:
            raise ValueError(f"{s['id']}: a kept holding cannot change account; propose a new holding instead")
        amount = old.value if s["value"] is None else min(float(s["value"]), old.value)
        share = (amount / old.value) if old.value else 1.0   # a policy has no cash value: kept means kept whole
        # the part that leaves takes its basis by the account's own ordering rule, as a withdrawal later would
        # (assets.take): gains first out of a non-qualified annuity, contributions first out of a Roth, otherwise pro rata
        leaving = old.value - amount
        if old.pool == "CONTRACT" and old.kind != "WHOLE_LIFE":
            basis_out = max(0.0, leaving - max(0.0, old.value - old.basis))
        elif old.pool == "ROTH_IRA" or old.kind == "WHOLE_LIFE":
            basis_out = min(leaving, old.basis)
        else:
            basis_out = old.basis * (1 - share)
        positions.append(Position(spec, amount, old.basis - basis_out, old.contract_year, 0, old.premiums_left,
                                  old.term_left, old.death_benefit * share))
        old.value -= amount
        old.basis = basis_out
        old.death_benefit -= old.death_benefit * share
        if s["value"] is not None and float(s["value"]) > amount:
            purchases.append((spec, float(s["value"]) - amount))
    # Sell everything that is not kept. Money stays in its pool until a purchase moves it.
    cash = {pool: 0.0 for pool in POOLS}
    basis = {pool: 0.0 for pool in POOLS}
    life_cash = 0.0   # contract money that came from life insurance: its gain is income, without the annuity penalty
    for p in held.values():
        if p.kind == "TERM_LIFE":
            if p.spec["id"] not in kept:
                day1.notes.append(f"{p.spec['id']}: term life cover is dropped in the PI")
            continue
        if p.value <= 1e-9:
            continue
        if p.kind == "INCOME_ANNUITY":
            raise ValueError(f"{p.spec['id']}: an annuitized income annuity cannot be sold; keep it in the PI")
        pool, basis_before = p.pool, p.basis
        value_sold = p.value
        proceeds, taxable, charge = take(p, p.value, age, gross, inside_pool=True)
        day1.exit_and_surrender += charge
        day1.taxable_items += taxable
        if not gross:
            day1.items.append({"step": "sell", "holding": p.spec["id"], "name": p.spec["name"], "account": pool,
                               "amount": value_sold, "charge": charge,
                               "gain": taxable.ltcg + taxable.collectibles + taxable.ordinary,
                               "_cg": max(0.0, taxable.ltcg + taxable.collectibles + taxable.ordinary)})
        cash[pool] += proceeds
        basis[pool] += proceeds if pool == "TAXABLE" else basis_before
        if p.kind == "WHOLE_LIFE":
            life_cash += proceeds
    # Pay for the purchases, scaled down per pool if costs left less money than requested.
    wanted = {pool: 0.0 for pool in POOLS}
    for spec, amount in purchases:
        wanted[spec["funded_from"] or pool_of(spec)] += amount
    scale = {pool: min(1.0, cash[pool] / wanted[pool]) if wanted[pool] else 0.0 for pool in POOLS}
    for pool in POOLS:
        if wanted[pool] and scale[pool] < 1 - 1e-9:
            day1.notes.append(f"{pool}: sale proceeds after costs cover {scale[pool]:.1%} of the proposed purchases; "
                              "each purchase is scaled down")
    available = dict(cash)
    annuity_share = 1.0 - (life_cash / cash["CONTRACT"] if cash["CONTRACT"] > 0 else 0.0)
    for spec, amount in purchases:
        source, dest = spec["funded_from"] or pool_of(spec), pool_of(spec)
        paid = amount * scale[source]
        carried = basis[source] * paid / available[source] if available[source] else 0.0
        cash[source] -= paid
        new_basis = move(source, dest, paid, carried, age, gross, day1, spec["id"], rules, annuity_share)
        fee = 0.0 if gross else min(paid, paid * spec["purchase_fee_pct"] + spec["transaction_fee"])
        day1.purchase_fees += fee
        if not gross:
            day1.items.append({"step": "buy", "holding": spec["id"], "name": spec["name"], "account": dest,
                               "amount": paid, "charge": fee, "gain": 0.0})
        positions.append(new_position(spec, paid - fee, new_basis if dest != "TAXABLE" else paid))
    # Money left over stays in its account as cash; leftover contract money is surrendered to cash.
    for pool, left in cash.items():
        if left <= 1e-6:
            continue
        carried = basis[pool] * left / available[pool] if available[pool] else 0.0
        dest = "TAXABLE" if pool == "CONTRACT" else pool
        new_basis = move(pool, dest, left, carried, age, gross, day1, f"cash_{pool.lower()}", None, annuity_share)
        spec = normalise({**HOLDING_DEFAULTS, "id": f"cash_{pool.lower()}", "asset_type": "MONEY_MARKET",
                          "account": dest, "value": left, "name": "Unallocated cash"})
        positions.append(new_position(spec, left, left if dest == "TAXABLE" else new_basis))
        day1.notes.append(f"${left:,.0f} of {pool} money is not allocated by the PI and is held as cash")
    return positions, day1

def move(source: str, dest: str, amount: float, basis: float, age: int, gross: bool, day1: DayOne, label: str,
         rules: dict | None = None, annuity_share: float = 1.0) -> float:
    """Tax for moving money between pools on day 1. Returns the basis in the destination. `annuity_share` is the part
    of contract money that came from annuities: only that part of the gain pays the early-withdrawal penalty and
    counts as investment income (a life policy's surrender gain is plain ordinary income)."""
    if source == dest:
        return basis
    if (source, dest) in CONTRIBUTION_MOVES:
        return contribute(dest, amount, age, gross, day1, label, rules or contribution_rules(None, age))
    if (source, dest) not in ALLOWED_MOVES:
        raise ValueError(f"{label}: moving money from {source} to {dest} is a contribution (IRS limits apply), "
                         "which this projection does not model")
    if gross or amount <= 0:
        return amount
    early = age < PENALTY_FREE_AGE
    items = Income()
    if source == "TRAD_IRA":
        items.ordinary = amount
        if dest == "ROTH_IRA":
            day1.conversion_income += amount
        else:
            items.penalty_base = amount if early else 0.0
    elif source == "ROTH_IRA":
        earnings = max(0.0, amount - basis) if early else 0.0
        items.ordinary = items.penalty_base = earnings
    elif source == "CONTRACT":
        gain = max(0.0, amount - basis)
        items.ordinary = gain
        items.nii = gain * annuity_share
        items.penalty_base = gain * annuity_share if early else 0.0
    day1.taxable_items += items
    conversion = (source, dest) == ("TRAD_IRA", "ROTH_IRA")
    day1.items.append({"step": "roth_conversion" if conversion else "move", "holding": label, "name": "",
                       "account": f"{source} -> {dest}", "amount": amount, "charge": 0.0, "gain": items.ordinary,
                       "_conv": amount if conversion else 0.0, "_dist": 0.0 if conversion else items.ordinary})
    return amount

def contribute(dest: str, amount: float, age: int, gross: bool, day1: DayOne, label: str, rules: dict) -> float:
    """Taxable money put into a traditional or Roth IRA: an IRA contribution. Refused (ValueError) above the year's
    limit for the client's age (traditional and Roth together), or into a Roth at or above the income limit. The
    money was already taxed when the taxable holding was sold, so moving it adds no tax; no deduction is modelled
    for a traditional contribution. Returns the basis in the IRA (a Roth contribution can come back out tax-free)."""
    if amount <= 0:
        return 0.0
    account = "Roth IRA" if dest == "ROTH_IRA" else "traditional IRA"
    if dest == "ROTH_IRA" and not rules["roth_allowed"]:
        raise ValueError(f"{label}: a Roth IRA contribution of ${amount:,.0f} is not allowed: gross income of "
                         f"${rules['income']:,.0f} is at or above the ${rules['income_limit']:,.0f} limit for "
                         f"{rules['status']} filers. Use a traditional IRA or keep the money in the taxable account.")
    if day1.contributed + amount > rules["limit"] + 0.5:
        raise ValueError(f"{label}: ${day1.contributed + amount:,.0f} put into IRAs from the taxable account in one year is "
                         f"over the ${rules['limit']:,.0f} contribution limit at age {age} (traditional and Roth together; "
                         f"${CONTRIBUTION_LIMIT:,.0f} below 50, ${CONTRIBUTION_LIMIT_50:,.0f} from 50, and never more than "
                         f"the year's earned income). Reduce the {account} purchase or keep the rest in the taxable account.")
    day1.contributed += amount
    if not gross:
        day1.notes.append(f"{label}: ${amount:,.0f} contributed from the taxable account to a {account} "
                          f"(limit ${rules['limit']:,.0f} this year)")
    return amount

def day_one_taxes(income: Income, day1: DayOne, ctx: TaxContext) -> dict:
    """Split year-0 tax caused by the transition into capital gains, Roth conversion and early distributions."""
    items = day1.taxable_items
    without = income - items
    gains = Income(ltcg=items.ltcg, collectibles=items.collectibles, nii=items.ltcg + items.collectibles)
    conversion = Income(ordinary=day1.conversion_income)
    rest = items - gains - conversion
    step1 = total_tax(without + gains, ctx) - total_tax(without, ctx)
    step2 = total_tax(without + gains + conversion, ctx) - total_tax(without + gains, ctx)
    step3 = total_tax(income, ctx) - total_tax(without + gains + conversion, ctx)
    penalty = EARLY_PENALTY * rest.penalty_base
    return {"capital_gains_tax": step1, "roth_conversion_tax": step2, "distribution_tax": step3 - penalty,
            "early_withdrawal_penalty": penalty, "total": step1 + step2 + step3}

def day1_items(day1: DayOne) -> None:
    """Give each day-1 line its share of the day-1 tax and its total cost.

    Tax is worked out on the whole year, so it is split: capital gains tax over the sales by their positive gain,
    Roth conversion tax over the conversions by amount, distribution tax and penalty over the other account moves
    by their taxable income."""
    pots = {"_cg": day1.taxes.get("capital_gains_tax", 0.0), "_conv": day1.taxes.get("roth_conversion_tax", 0.0),
            "_dist": day1.taxes.get("distribution_tax", 0.0) + day1.taxes.get("early_withdrawal_penalty", 0.0)}
    weights = {k: sum(i.get(k, 0.0) for i in day1.items) for k in pots}
    for item in day1.items:
        item["tax"] = sum(pots[k] * item.get(k, 0.0) / weights[k] for k in pots if weights[k] > 0)
        item["total"] = item["charge"] + item["tax"]
        for k in pots:
            item.pop(k, None)
    # tax no line explains (for example a capital loss that cancels other income) goes on its own line
    left = day1.taxes.get("total", 0.0) - sum(i["tax"] for i in day1.items)
    if abs(left) > 0.005:
        day1.items.append({"step": "other_tax", "holding": "", "name": "Day-1 tax not tied to one holding",
                           "account": "", "amount": 0.0, "charge": 0.0, "gain": 0.0, "tax": left, "total": left})
    day1.items = [i for i in day1.items if i["step"] != "move" or i["total"] or i["gain"]] if day1.items else []

# ---------- Year by year ----------

def simulate(client: dict, positions: list[Position], day1: DayOne, scenario: dict, gross: bool,
             stop_at_shortfall: bool = False) -> dict:
    """Project one strategy in one scenario from the current age to the last evaluation age (at least 90)."""
    age0, retire = int(client["current_age"]), int(client["retirement_age"])
    end_age = max(90, *client["eval_ages"])
    inflation = float(client["inflation"] if scenario.get("inflation") is None else scenario["inflation"])
    status, state = client["filing_status"], client["state"]
    rmd_age = 75 if TAX_YEAR - age0 >= 1960 else 73
    first_short = None
    cum = {"need": 0.0, "funded": 0.0, "taxes": 0.0, "fees_and_charges": 0.0, "shortfall_years": 0,
           "roth_converted": 0.0, "roth_conversion_tax": 0.0, "advisory_fees": 0.0}
    # the portfolio's advisory fee: every holding of a plan carries the same one, so the first found is the plan's
    plan_fee = next((p.spec["plan_advisory"] for p in positions if p.spec.get("plan_advisory")), None)
    snapshots, yearly = {}, []
    returns_gross, returns_net = [], []

    def snapshot(age: int, guaranteed_now: float) -> dict:
        liquid = sum(p.value for p in positions if p.liquid)
        owed = 0.0 if gross else _tax_still_owed(client, positions, age, age0, retire, end_age, inflation)
        n = age - age0
        return {"age": age, "wealth": liquid, "after_tax_wealth": max(0.0, liquid - owed), "tax_owed_on_exit": owed,
                "annualised_return_before_costs": _annualise(returns_gross[:n]) if n else None,
                "annualised_return_after_costs": _annualise(returns_net[:n]) if n else None,
                "cumulative_income_need": cum["need"], "cumulative_income_funded": cum["funded"],
                "funded_ratio": cum["funded"] / cum["need"] if cum["need"] else None,
                "guaranteed_income_this_year": guaranteed_now, "cumulative_taxes": cum["taxes"],
                "cumulative_roth_converted": cum["roth_converted"], "cumulative_roth_conversion_tax": cum["roth_conversion_tax"],
                "roth_balance": sum(p.value for p in positions if p.pool == "ROTH_IRA"),
                "traditional_balance": sum(p.value for p in positions if p.pool == "TRAD_IRA" and p.liquid),
                "cumulative_fees_and_charges": cum["fees_and_charges"], "cumulative_advisory_fees": cum["advisory_fees"],
                "shortfall_years": cum["shortfall_years"],
                "money_lasts": first_short is None or first_short >= age, "first_shortfall_age": first_short,
                "death_benefit": sum(p.death_benefit for p in positions
                                     if p.kind == "WHOLE_LIFE" or (p.kind == "TERM_LIFE" and p.term_left > 0))}

    guaranteed_now = 0.0
    loss_carry = 0.0  # net capital loss not yet used, carried to the next year
    tolerance = client.get("risk_tolerance") or 5
    bracket_fill = client["withdrawal_strategy"] == "bracket_fill"
    guardrails = client["spending_rule"] == "guardrails"
    need_full = need_base = float(client["annual_income_need"])   # today's dollars; need_base falls and recovers under guardrails
    rate0 = None                                                   # the first retirement year's draw from the portfolio
    cuts = {"years_reduced": 0, "lowest_spending_today": need_full}
    for t, age in enumerate(range(age0, end_age)):
        if age in client["eval_ages"]:
            snapshots[age] = snapshot(age, guaranteed_now)
        index = (1 + inflation) ** t
        ctx = None if gross else TaxContext(status, state, age, TAX_YEAR + t, index)
        retired = age >= retire
        for p in positions:
            p.year_start_value, p.withdrawn_this_year = p.value, 0.0
        # Income that does not come from selling investments.
        earned = 0.0 if retired else float(client["earned_income"]) * index
        base = Income(ordinary=earned)
        if loss_carry > 0:  # a capital loss from an earlier year, set against this year's gains
            base.ltcg -= loss_carry
            base.nii -= loss_carry
        cash_in = 0.0
        if age >= client["social_security_start_age"]:
            ss = float(client["social_security"]) * index
            base.social_security += ss
            cash_in += ss
        if age >= client["pension_start_age"]:
            pension = float(client["pension"]) * (1 + client["pension_cola"]) ** (age - client["pension_start_age"])
            base.ordinary += pension
            cash_in += pension
        for p in positions:
            if p.kind == "INCOME_ANNUITY":
                cash_in += _annuity_payment(p, age, gross, base)
        guaranteed_now = cash_in
        if age in snapshots:   # the snapshot was taken before this year's income was known
            snapshots[age]["guaranteed_income_this_year"] = guaranteed_now
        if t == 0:
            base += day1.taxable_items
        # Growth: one formula per asset. Premiums come from salary before retirement, from cash flow after it.
        start_value = sum(p.value for p in positions if p.liquid)
        invest = Income()
        gross_gain = net_gain = 0.0
        stock_start = stock_gain = 0.0   # the stock side's year: a fall means the cash reserve is spent instead
        for p in positions:
            if p.kind in ("WHOLE_LIFE", "TERM_LIFE") and retired and p.premiums_left > 0:
                cash_in -= p.spec["annual_premium"]
            if p.kind == "TERM_LIFE":
                p.premiums_left -= 1
                p.term_left -= 1
            items, g, n = grow(p, scenario_rate(p.spec, scenario, t), gross)
            invest += items
            gross_gain += g
            net_gain += n
            if p.liquid and ASSET_TYPES[p.kind] in GROWTH_CLASSES:
                stock_start += p.year_start_value
                stock_gain += g
        if start_value > 0:
            returns_gross.append(gross_gain / start_value)
        advisory = 0.0 if gross else _advisory_fee(positions, plan_fee, start_value, net_gain, index)
        net_gain -= advisory
        cum["fees_and_charges"] += advisory
        cum["advisory_fees"] += advisory
        after_growth = sum(p.value for p in positions if p.liquid)  # every holding has grown, whether retired or not
        income = base + invest
        # Required minimum distributions from traditional accounts.
        if age >= rmd_age and not gross:
            for p in [p for p in positions if p.pool == "TRAD_IRA" and p.liquid]:   # an annuitised contract satisfies its own RMD
                got, items, charge = take(p, p.year_start_value / RMD_DIVISOR.get(age, 4.0), age, gross)
                cash_in += got
                income += items
                cum["fees_and_charges"] += charge
        # Roth conversions planned for this year (after the RMD, which cannot be converted).
        converted = conversion_tax = 0.0
        if ctx is not None:
            converted, twins = _roth_conversions(positions, income, ctx, t)
            if converted > 0:
                positions.extend(twins)
                conversion_tax = total_tax(income, ctx) - total_tax(income - Income(ordinary=converted), ctx)
                cum["roth_converted"] += converted
                cum["roth_conversion_tax"] += conversion_tax
        # Cash needed: spending in retirement plus the tax the portfolio causes. Each withdrawal adds tax, so repeat.
        need = need_base * index if retired else 0.0
        if retired and guardrails and start_value > 0:
            rate_now = max(0.0, need - guaranteed_now) / start_value
            if rate0 is None:
                rate0 = rate_now
            elif rate0 > 0 and rate_now > rate0 * (1 + GUARDRAIL_BAND) and end_age - age > GUARDRAIL_LAST_YEARS:
                need_base *= 1 - GUARDRAIL_CUT
            elif rate0 > 0 and rate_now < rate0 * (1 - GUARDRAIL_BAND) and need_base < need_full:
                need_base = min(need_full, need_base / (1 - GUARDRAIL_CUT))
            need = need_base * index
        if retired:
            cuts["years_reduced"] += need_base < need_full - 0.01
            cuts["lowest_spending_today"] = min(cuts["lowest_spending_today"], need_base)
        salary_tax = total_tax(Income(ordinary=earned), ctx) if not retired else 0.0
        if retired and bracket_fill and ctx is not None and age >= PENALTY_FREE_AGE:
            # tax-aware order: the traditional IRA first, up to the top of the chosen bracket and no more than the
            # year's cash need; the conventional order below covers the rest
            room = _bracket_room(income, ctx, bracket_top(status, client["withdrawal_bracket"], index))
            want = min(room, max(0.0, need + total_tax(income, ctx) - cash_in))
            key, _ = withdrawal_order(positions, age, tolerance=tolerance, capped=False)
            for p in sorted((p for p in positions if p.pool == "TRAD_IRA" and p.liquid and p.value > 1e-6), key=key):
                if want <= 0.5:
                    break
                received, items, charge = take(p, want, age, gross)
                cash_in += received
                income += items
                cum["fees_and_charges"] += charge
                want -= received + charge
        reserve = float(client["liquidity_buffer"]) * index if stock_start <= 0 or stock_gain >= 0 else 0.0
        shortfall, tax = 0.0, 0.0
        for _ in range(400):
            tax = total_tax(income, ctx) - salary_tax
            deficit = need + tax - cash_in
            if deficit <= 0.01:
                break
            got = 0.0
            for capped in (True, False):   # first with the cash reserve and surrender charges respected, then without
                key, cap = withdrawal_order(positions, age, tolerance=tolerance, reserve=reserve, capped=capped)
                for p in sorted((p for p in positions if p.liquid and p.value > 1e-6), key=key):
                    room = min(deficit - got, cap(p))
                    if room <= 1e-6:
                        continue
                    received, items, charge = take(p, room, age, gross)
                    got += received
                    income += items
                    cum["fees_and_charges"] += charge
                    if got >= deficit - 0.01:
                        break
                if got >= deficit - 0.01:
                    break
            if got <= 1e-6:
                shortfall = deficit
                break
            cash_in += got
        loss_carry = tax_breakdown(income, ctx)["loss_carryforward"] if ctx else 0.0
        surplus = cash_in - need - tax
        if surplus > 0.01:  # e.g. RMDs above spending: reinvested in taxable cash
            _reinvest(positions, surplus)
        if retired:
            cum["need"] += need
            cum["funded"] += need - min(need, shortfall)
        if shortfall > 0.01:
            cum["shortfall_years"] += 1
            first_short = age if first_short is None else first_short
            if stop_at_shortfall:   # the caller only asks when the money first ran short: later years cannot change it
                return {"snapshots": {}, "yearly": [], "first_shortfall_age": first_short, "spending_cuts": None}
        cum["taxes"] += tax  # negative in a year a capital loss saves tax
        if not gross:
            cum["fees_and_charges"] += sum(p.year_start_value * (p.spec["expense_ratio"] + p.spec["advisory_fee"]
                                                                 + p.spec["contract_fee"]) for p in positions
                                           if p.liquid and p.kind != "WHOLE_LIFE")   # a policy pays its cost of insurance instead
        tax_drag = total_tax(income, ctx) - total_tax(income - invest, ctx) if ctx else 0.0
        if start_value > 0:
            returns_net.append((net_gain - tax_drag) / start_value)
        if t == 0 and ctx is not None:
            day1.taxes = day_one_taxes(income, day1, ctx)
            day1_items(day1)
            if age in snapshots:   # today's snapshot was taken before the switch's tax was known: it is owed today
                owed_today = max(0.0, day1.taxes.get("total", 0.0))
                snapshots[age]["tax_owed_on_exit"] += owed_today
                snapshots[age]["after_tax_wealth"] = max(0.0, snapshots[age]["wealth"] - snapshots[age]["tax_owed_on_exit"])
            cum["fees_and_charges"] += day1.total_charges
        for p in positions:
            p.years_held += 1
            p.contract_year += 1
        wealth_end = sum(p.value for p in positions if p.liquid)
        reinvested = surplus if surplus > 0.01 else 0.0
        taken = after_growth + reinvested - wealth_end  # what left the portfolio this year: spending, tax and charges
        # growth: the year's growth after fees and before tax. taken_from_portfolio: money withdrawn after growth.
        # wealth_end = wealth_start + growth - taken_from_portfolio (+ premiums for whole life, which sit inside growth).
        yearly.append({"age": age, "wealth_start": start_value, "spending": need, "taxes": tax,
                       "guaranteed_income": guaranteed_now, "shortfall": shortfall, "wealth_end": wealth_end,
                       "growth": after_growth - start_value, "taken_from_portfolio": taken,
                       "return_after_fees": (after_growth - start_value) / start_value if start_value > 0 else None,
                       "withdrawal_rate": taken / start_value if start_value > 0 else None,
                       "roth_converted": converted, "roth_conversion_tax": conversion_tax})
    snapshots[end_age] = snapshot(end_age, guaranteed_now)
    return {"snapshots": snapshots, "yearly": yearly, "first_shortfall_age": first_short, "spending_cuts": cuts}

def _advisory_fee(positions: list[Position], plan: dict | None, start_value: float, net_gain: float, index: float) -> float:
    """Charge the year's portfolio advisory fee and return it. Taken from every liquid holding in proportion.

      AUM          aum_rate x the value at the start of the year (the rate is already the effective yearly one)
      retainer     the yearly dollars, raised by inflation
      performance  performance_rate x the return above the hurdle x the value at the start of the year; the return
                   is after fund expenses, the AUM fee and the retainer. No high-water mark: each year stands alone.
    """
    liquid = [p for p in positions if p.liquid and p.value > 0]
    total = sum(p.value for p in liquid)
    if not plan or total <= 0 or start_value <= 0:
        return 0.0
    fee = plan["aum_rate"] * start_value + plan["retainer"] * index
    excess = (net_gain - fee) / start_value - plan["hurdle_rate"]
    fee = min(total, fee + plan["performance_rate"] * max(0.0, excess) * start_value)
    for p in liquid:
        p.value *= 1 - fee / total
    return fee


def _bracket_room(income: Income, ctx: TaxContext, top: float) -> float:
    """Ordinary income that can be added this year before taxable income passes `top`."""
    start = tax_breakdown(income, ctx)["taxable_ordinary"]
    amount = max(0.0, top - start)
    before, got_before = 0.0, start
    # taxable income is floored at 0 (unused deduction) and more income can make more Social Security taxable, so a
    # dollar added is not a dollar of taxable income: step along the slope seen so far until it lands on the top
    for _ in range(12):
        got = tax_breakdown(income + Income(ordinary=amount), ctx)["taxable_ordinary"]
        if abs(got - top) <= 0.5:
            break
        slope = (got - got_before) / (amount - before) if abs(amount - before) > 1e-9 else 1.0
        before, got_before = amount, got
        amount = max(0.0, amount + (top - got) / (slope if slope > 0.05 else 1.0))
    return amount

def _roth_conversions(positions: list[Position], income: Income, ctx: TaxContext, t: int) -> tuple[float, list[Position]]:
    """Carry out this year's Roth conversions. Adds the converted amount to `income.ordinary` and moves the money
    to each holding's Roth twin (created on first use). Returns (amount converted, twins created this year)."""
    converted, created = 0.0, []
    for p in [p for p in positions if p.pool == "TRAD_IRA" and p.spec.get("roth_conversion") and p.value > 1e-6]:
        plan = p.spec["roth_conversion"]
        if t >= plan["years"]:
            continue
        if plan["bracket"] is None:
            amount = p.value / (plan["years"] - t)
        else:
            amount = min(_bracket_room(income, ctx, bracket_top(ctx.status, plan["bracket"], ctx.index)), p.value)
        if amount <= 0.5:
            continue
        twin_id = f"{p.spec['id']}_roth"
        twin = next((q for q in positions if q.spec["id"] == twin_id), None)
        if twin is None:
            spec = normalise({**p.spec, "id": twin_id, "account": "ROTH_IRA", "roth_conversion": None,
                              "name": f"{p.spec['name'] or p.kind} (Roth)", "value": 0.0, "cost_basis": None,
                              "keep": None, "funded_from": None})
            twin = new_position(spec, 0.0, 0.0)
            twin.contract_year, twin.years_held = p.contract_year, p.years_held
            created.append(twin)
        share = amount / p.value
        p.basis -= p.basis * share
        p.value -= amount
        twin.value += amount
        moved = p.year_start_value * share   # the free-withdrawal allowance and the year's fees follow the money
        p.year_start_value -= moved
        twin.year_start_value += moved
        twin.basis += amount  # converted money comes back tax-free; only earnings taken early are taxed
        income.ordinary += amount
        converted += amount
    return converted, created

def _tax_still_owed(client: dict, positions: list[Position], age: int, age0: int, retire: int, end_age: int,
                    inflation: float) -> float:
    """Untaxed amounts taken out evenly to end_age, on top of a yearly income equal to the spending need."""
    owed, pending = 0.0, Income()
    for p in positions:
        if not p.liquid or p.value <= 0:
            continue
        gain = max(0.0, p.value - p.basis)
        owed += p.value * surrender_rate(p)   # an annuity's surrender charge is owed whatever account holds it
        if p.pool == "TAXABLE":
            net = p.value - p.basis  # a holding worth less than its basis is a loss, set against the others' gains
            pending += gain_income(p.spec, p.kind, net, p.years_held)
        elif p.pool == "TRAD_IRA":
            pending += Income(ordinary=p.value)
        elif p.pool == "CONTRACT":
            pending += Income(ordinary=gain, nii=0.0 if p.kind == "WHOLE_LIFE" else gain)
    years = max(1, end_age - age)
    per_year = Income(**{k: v / years for k, v in vars(pending).items()})
    index = (1 + inflation) ** (age - age0)
    then = max(age, retire)   # the years the money would be cashed out over start at retirement
    ss = float(client["social_security"]) * index if then >= client["social_security_start_age"] else 0.0
    pension = (float(client["pension"]) * (1 + client["pension_cola"]) ** (then - client["pension_start_age"])
               if then >= client["pension_start_age"] else 0.0)
    spending = float(client["annual_income_need"]) * index
    other = Income(ordinary=max(0.0, spending - ss - pension) + pension, social_security=ss)
    ctx = TaxContext(client["filing_status"], client["state"], max(age, retire), TAX_YEAR + age - age0, index)
    return owed + years * (total_tax(other + per_year, ctx) - total_tax(other, ctx))

def _annuity_payment(p: Position, age: int, gross: bool, income: Income) -> float:
    s = p.spec
    start = s["payout_start_age"] if s["payout_start_age"] is not None else -1
    if age < start:
        return 0.0
    payment = p.value * s["payout_rate"] * (1 + s["cola"]) ** (age - start if start >= 0 else p.years_held)
    if gross:
        return payment
    if p.pool == "TRAD_IRA":
        income.ordinary += payment
    elif p.pool != "ROTH_IRA":  # the premium comes back tax-free over the exclusion period
        if p.excluded_per_year is None:   # fixed at the first payment: the premium paid, over the exclusion period
            p.excluded_per_year = p.basis / (s["exclusion_years"] or max(5, 85 - max(start, age)))
        excluded = min(payment, p.basis, p.excluded_per_year)
        p.basis -= excluded
        income.ordinary += payment - excluded
        income.nii += payment - excluded
    return payment

def _reinvest(positions: list[Position], amount: float) -> None:
    for p in positions:
        if p.spec["id"] == "cash_reinvested":
            p.value += amount
            p.basis += amount
            return
    spec = normalise({**HOLDING_DEFAULTS, "id": "cash_reinvested", "asset_type": "MONEY_MARKET", "account": "TAXABLE",
                      "value": 0, "name": "Reinvested surplus (RMDs above spending)"})
    positions.append(new_position(spec, amount, amount))

def _annualise(returns: list[float]) -> float | None:
    if not returns:
        return None
    growth = 1.0
    for r in returns:
        growth *= 1 + r
    return growth ** (1 / len(returns)) - 1 if growth > 0 else -1.0

# ---------- Comparison ----------

def check_client(client: dict) -> dict:
    missing = [k for k in CLIENT_REQUIRED if client.get(k) is None]
    if missing:
        raise ValueError(f"client is missing {missing}")
    unknown = set(client) - set(CLIENT_REQUIRED) - set(CLIENT_DEFAULTS)
    if unknown:
        raise ValueError(f"client has unknown keys {sorted(unknown)}")
    out = {**CLIENT_DEFAULTS, **{k: v for k, v in client.items() if v is not None}}
    out["filing_status"] = str(out["filing_status"]).upper()
    if out["filing_status"] not in FED_BRACKETS:
        raise ValueError(f"filing_status must be one of {sorted(FED_BRACKETS)}")
    out["state"] = str(out.get("state") or "").upper()
    if out["state"] and out["state"] not in state_tax_table():
        raise ValueError(f"Unknown state code {out['state']!r}")
    out["eval_ages"] = sorted({int(a) for a in out["eval_ages"]})
    if client.get("eval_ages") is None:   # the default ages: an older client simply has fewer of them left
        out["eval_ages"] = [a for a in out["eval_ages"] if a >= out["current_age"]] or [max(90, int(out["current_age"]))]
    if not 18 <= out["current_age"] <= 100 or not 18 <= out["retirement_age"] <= 100:
        raise ValueError("current_age and retirement_age must be between 18 and 100")
    if not 0 <= out["inflation"] < 0.5:
        raise ValueError("inflation must be a decimal, e.g. 0.025")
    if any(a < out["current_age"] for a in out["eval_ages"]):
        raise ValueError("eval_ages cannot be below the current age")
    if out["withdrawal_strategy"] not in ("conventional", "bracket_fill"):
        raise ValueError("withdrawal_strategy must be 'conventional' or 'bracket_fill'")
    if out["spending_rule"] not in ("fixed", "guardrails"):
        raise ValueError("spending_rule must be 'fixed' or 'guardrails'")
    out["withdrawal_bracket"] = float(out["withdrawal_bracket"])
    bracket_top(out["filing_status"], out["withdrawal_bracket"], 1.0)   # raises when it is not a federal bracket
    out["liquidity_buffer"] = float(out["liquidity_buffer"] or 0.0)
    if out["liquidity_buffer"] < 0:
        raise ValueError("liquidity_buffer cannot be negative")
    return out

def _strategy(client: dict, current_portfolio: list[dict], proposal: list[dict] | None, scenario: dict, age: int) -> dict:
    """One strategy (CI when `proposal` is None, otherwise a PI) in one scenario, net and gross."""
    net_positions, day1 = build_portfolio(current_portfolio, proposal, age, gross=False, client=client)
    gross_positions, _ = build_portfolio(current_portfolio, proposal, age, gross=True, client=client)
    net = simulate(client, net_positions, day1, scenario, gross=False)
    gross = simulate(client, gross_positions, DayOne(), scenario, gross=True)
    ages = {a: {**snap, "gross_wealth": gross["snapshots"][a]["wealth"],
                "gross_annualised_return": gross["snapshots"][a]["annualised_return_before_costs"]}
            for a, snap in net["snapshots"].items()}
    return {"day1_charges": {"exit_and_surrender": day1.exit_and_surrender, "purchase_fees": day1.purchase_fees,
                             **{f"tax_{k}" if k != "total" else "tax_total": v for k, v in day1.taxes.items()},
                             "total": day1.total_charges + day1.taxes.get("total", 0.0), "items": day1.items},
            "notes": day1.notes, "ages": ages, "yearly": net["yearly"], "first_shortfall_age": net["first_shortfall_age"],
            "spending_cuts": net["spending_cuts"]}


def run_strategy(client: dict, current_portfolio: list[dict], proposal: list[dict] | None, scenario: dict) -> dict:
    """One strategy alone in one scenario (the current portfolio when `proposal` is None): what run_options gives for
    it, without projecting the other side."""
    client = check_client(client)
    return _strategy(client, current_portfolio, proposal, scenario, int(client["current_age"]))


def spending_outcome(client: dict, current_portfolio: list[dict], proposal: list[dict] | None, scenario: dict,
                     age_only: bool = False) -> dict:
    """Only whether the spending was paid in one scenario: first_shortfall_age and spending_cuts, the same values
    run_strategy gives. It runs the after-cost projection alone (the before-cost one does not affect them), so a
    search that asks this thousands of times does half the work.

    age_only=True: the caller reads first_shortfall_age and nothing else, so the projection stops in the year the
    money first runs short (that age is fixed from then on); spending_cuts is then None."""
    client = check_client(client)
    positions, day1 = build_portfolio(current_portfolio, proposal, int(client["current_age"]), gross=False, client=client)
    net = simulate(client, positions, day1, scenario, gross=False, stop_at_shortfall=age_only)
    return {"first_shortfall_age": net["first_shortfall_age"], "spending_cuts": net["spending_cuts"]}


def _scenario_block(client: dict, scenario: dict, n: int, ci: dict, pi: dict) -> dict:
    block = {"name": scenario.get("name") or f"scenario_{n}", "inflation": scenario.get("inflation", client["inflation"]),
             "rates": scenario.get("rates", {}), "strategies": {"CI": ci, "PI": pi}}
    block["comparison"] = {a: _compare(ci["ages"][a], pi["ages"][a]) for a in client["eval_ages"]}
    block["break_even_age"] = _break_even(ci["ages"], pi["ages"])
    return block


def run(client: dict, current_portfolio: list[dict], proposed_portfolio: list[dict], scenarios: list[dict]) -> dict:
    """Project CI and PI in every scenario (net and gross) and compare them at each evaluation age."""
    return run_options(client, current_portfolio, {"": proposed_portfolio}, scenarios)[""]


def run_options(client: dict, current_portfolio: list[dict], options: dict[str, list[dict]], scenarios: list[dict]) -> dict:
    """`run` for several proposed portfolios at once: {name: the result run() gives for it}. The current portfolio is
    projected once per scenario and shared, instead of once per option, so the answers are the same and cheaper."""
    client = check_client(client)
    if not scenarios:
        raise ValueError("Give at least one scenario")
    age = int(client["current_age"])
    results = {name: {"client": client, "scenarios": [], "assumptions": ASSUMPTIONS} for name in options}
    for scenario in scenarios:
        ci = _strategy(client, current_portfolio, None, scenario, age)
        for name, proposal in options.items():
            pi = _strategy(client, current_portfolio, proposal, scenario, age)
            results[name]["scenarios"].append(_scenario_block(client, scenario, len(results[name]["scenarios"]) + 1, ci, pi))
    return results

def _compare(ci: dict, pi: dict) -> dict:
    """PI beats CI when its after-tax wealth is higher. If both are out of money, the one that lasted longer wins."""
    diff = pi["after_tax_wealth"] - ci["after_tax_wealth"]
    if abs(diff) > TIE_DOLLARS:
        winner = "PI" if diff > 0 else "CI"
    else:
        ci_out, pi_out = ci["first_shortfall_age"] or 999, pi["first_shortfall_age"] or 999
        winner = "PI" if pi_out > ci_out else "CI" if ci_out > pi_out else "TIE"
    return {"winner": winner, "pi_beats_ci": winner == "PI", "difference_after_tax": diff,
            "difference_net": pi["wealth"] - ci["wealth"], "difference_gross": pi["gross_wealth"] - ci["gross_wealth"]}

def _break_even(ci: dict, pi: dict) -> int | None:
    """First evaluation age from which PI stays strictly ahead of CI after tax."""
    ahead = None
    for a in sorted(ci):
        if pi[a]["after_tax_wealth"] > ci[a]["after_tax_wealth"] + TIE_DOLLARS:
            ahead = ahead if ahead is not None else a
        else:
            ahead = None
    return ahead

def run_file(path: Path | str) -> dict:
    """Run a JSON input with keys client, current_portfolio, proposed_portfolio, scenarios."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return run(data["client"], data["current_portfolio"], data["proposed_portfolio"], data["scenarios"])

if __name__ == "__main__":
    from report import write_outputs
    write_outputs(run_file(HERE / "sample_input.json"))
