"""Work out each verification client's results a second time, by hand rules, and compare with the engine.

The "expected" side below uses nothing from the engine: only the client's JSON file, the raw files in data/
(S&P 500 closes, dividend yield, 1-year Treasury yield) and the 2026 federal tax numbers typed out here. The
"engine" side is server.service.analyze, the same call the dashboard makes. Run from the repo root:

    python data/sample_inputs/verify/cross_check.py                 # prints the comparison, writes the files below
    python data/sample_inputs/verify/cross_check.py --as-of 2026-12-04

Writes, next to this file:
    WORKINGS.md           the arithmetic for every client, step by step, to follow with a calculator
    expected_results.csv  the hand-rule figures (one row per client and strategy)
    engine_results.csv    the engine's figures for the same columns
    comparison.csv        every figure side by side with the difference and MATCH / DIFF

Limits of the hand rules (the script stops rather than guess outside them): states without an income tax, no
Social Security in the year of the sale, one taxed sale per option, and S&P 500 / Russell 2000 / Treasury / money
market / fixed annuity holdings. The contract year of an annuity depends on today's date, hence --as-of.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DATA = ROOT / "data"

# ---- 2026 federal numbers (IRS Rev. Proc. 2025-32), typed here on purpose instead of read from the engine ----
BRACKETS = {"SINGLE": [(0, .10), (12400, .12), (50400, .22), (105700, .24), (201775, .32), (256225, .35), (640600, .37)],
            "MFJ": [(0, .10), (24800, .12), (100800, .22), (211400, .24), (403550, .32), (512450, .35), (768700, .37)]}
STANDARD = {"SINGLE": 16100, "MFJ": 32200}
EXTRA_65 = {"SINGLE": 2050, "MFJ": 1650}          # per person aged 65 or over
SENIOR, SENIOR_PHASEOUT = 6000, {"SINGLE": 75000, "MFJ": 150000}   # per person 65+, less 6% of income above the limit
GAINS_15_FROM, GAINS_20_FROM = {"SINGLE": 49450, "MFJ": 98900}, {"SINGLE": 545500, "MFJ": 613700}
NIIT, NIIT_FROM = 0.038, {"SINGLE": 200000, "MFJ": 250000}
NO_INCOME_TAX = {"TX", "FL", "NV", "WA", "WY", "SD", "AK", "TN", "NH"}  # WA taxes large capital gains only
PENALTY, PENALTY_FREE_AGE = 0.10, 60
HORIZONS = (1, 3, 5, 10)
EVAL_AGES = (60, 70, 80, 90)


def money(x: float) -> str:
    return f"${x:,.2f}"


def bracket_tax(income: float, status: str) -> float:
    table, tax = BRACKETS[status], 0.0
    for i, (low, rate) in enumerate(table):
        high = table[i + 1][0] if i + 1 < len(table) else math.inf
        tax += max(0.0, min(income, high) - low) * rate
    return tax


def federal_tax(status: str, age: int, ordinary: float, gains: float = 0.0, investment: float = 0.0) -> dict:
    """One year's federal tax: `ordinary` through the brackets, long-term `gains` stacked on top at 0/15/20%,
    plus 3.8% on investment income above the threshold."""
    people = 2 if status == "MFJ" else 1
    income = ordinary + gains
    deduction = STANDARD[status]
    if age >= 65:
        deduction += EXTRA_65[status] * people + max(0.0, SENIOR * people - 0.06 * max(0.0, income - SENIOR_PHASEOUT[status]))
    taxable_ordinary = max(0.0, ordinary - deduction)
    taxable_gains = max(0.0, gains - max(0.0, deduction - ordinary))
    top = taxable_ordinary + taxable_gains
    at15 = max(0.0, min(top, GAINS_20_FROM[status]) - max(taxable_ordinary, GAINS_15_FROM[status]))
    at20 = max(0.0, top - max(taxable_ordinary, GAINS_20_FROM[status]))
    niit = NIIT * max(0.0, min(investment, income - NIIT_FROM[status]))
    return {"deduction": deduction, "taxable_ordinary": taxable_ordinary, "taxable_gains": taxable_gains,
            "ordinary_tax": bracket_tax(taxable_ordinary, status), "gains_tax": 0.15 * at15 + 0.20 * at20, "niit": niit,
            "total": bracket_tax(taxable_ordinary, status) + 0.15 * at15 + 0.20 * at20 + niit}


# ---- raw market data ----
def read_sp500() -> dict[date, float]:
    with (DATA / "S&P_500_Historical_Data.csv").open(encoding="utf-8-sig", newline="") as stream:
        return {datetime.strptime(r["Date"], "%m/%d/%Y").date(): float(r["Price"].replace(",", ""))
                for r in csv.DictReader(stream)}


def month_end(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def month_ends(start: date, end: date) -> list[date]:
    days, day = [], month_end(start)
    while day <= end:
        days.append(day)
        day = month_end(day + timedelta(days=1))
    return days


def sp500_daily(start: date, end: date) -> dict[date, float]:
    """Price index, every trading day, as growth of 1 from `start`."""
    closes = read_sp500()
    return {day: closes[day] / closes[start] for day in sorted(closes) if start <= day <= end}


def sp500_total_return(start: date, end: date) -> dict[date, float]:
    """Month-end growth of 1: the month's price change plus one twelfth of the previous month's dividend yield."""
    closes = read_sp500()
    last_close = {}
    for day in sorted(closes):
        last_close[(day.year, day.month)] = closes[day]
    with (DATA / "sp500-dividend-yield.csv").open(encoding="utf-8-sig", newline="") as stream:
        dividend = {r["date"][:7]: float(r["dividend_yield"]) / 100 for r in csv.DictReader(stream)}
    days = month_ends(start, end)
    level, out = 1.0, {days[0]: 1.0}
    for before, after in zip(days, days[1:]):
        level *= (last_close[(after.year, after.month)] / last_close[(before.year, before.month)]
                  + dividend[f"{before:%Y-%m}"] / 12)
        out[after] = level
    return out


def sp500_monthly_price(start: date, end: date) -> dict[date, float]:
    """Month-end growth of 1 on the price index alone (used beside other price-only indexes)."""
    closes = read_sp500()
    last_close = {}
    for day in sorted(closes):
        last_close[(day.year, day.month)] = closes[day]
    days = month_ends(start, end)
    return {day: last_close[(day.year, day.month)] / last_close[(days[0].year, days[0].month)] for day in days}


def russell2000(start: date, end: date) -> dict[date, float]:
    """Month-end growth of 1 on the Russell 2000 price index (the file has one row per month, dated the 1st)."""
    with (DATA / "US Small Cap 2000 Historical Data.csv").open(encoding="utf-8-sig", newline="") as stream:
        close = {r["Date"][6:] + "-" + r["Date"][:2]: float(r["Price"].replace(",", "")) for r in csv.DictReader(stream)}
    days = month_ends(start, end)
    return {day: close[f"{day:%Y-%m}"] / close[f"{days[0]:%Y-%m}"] for day in days}


def treasury(start: date, end: date) -> dict[date, float]:
    """Month-end growth of 1 at each calendar year's 1-year Treasury yield, spread evenly over its months."""
    with (DATA / "TBill.csv").open(encoding="utf-8-sig", newline="") as stream:
        yearly = {int(r["observation_date"][:4]): float(r["DGS1"]) / 100 for r in csv.DictReader(stream) if r["DGS1"].strip()}
    level, out = 1.0, {}
    for i, day in enumerate(month_ends(start, end)):
        if i:
            level *= (1 + yearly[day.year]) ** (1 / 12)
        out[day] = level
    return out


def fixed_annuity(rate: float, start: date, end: date) -> dict[date, float]:
    return {day: (1 + rate) ** (i / 12) for i, day in enumerate(month_ends(start, end))}


# ---- the hand rules ----
def anniversary(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def annual_rate(dates: list[date], values: list[float]) -> float:
    return (values[-1] / values[0]) ** (365.25 / (dates[-1] - dates[0]).days) - 1


def drawdown(values: list[float]) -> float:
    peak = worst = 0.0
    for value in values:
        peak = max(peak, value)
        worst = max(worst, 1 - value / peak)
    return worst


def holding_key(row: dict) -> tuple:
    return (row["asset_class"], row.get("account_tax_wrapper", "TAXABLE"), row.get("fixed_rate"))


def day_one(client: dict, old: dict, new: dict, today: date, w: list[str]) -> dict:
    """Costs of changing one holding: surrender charge, tax on the gain or on the converted amount, early penalty."""
    cost = {"exit": 0.0, "gains_tax": 0.0, "conversion_tax": 0.0, "penalty": 0.0}
    before, after = float(old["current_market_value"]), float(new["proposed_value"])
    converted = old.get("account_tax_wrapper") == "TRAD_IRA" and new.get("account_tax_wrapper") == "ROTH_IRA"
    replaced = holding_key(old) != holding_key({**new, "account_tax_wrapper": new.get("account_tax_wrapper", old.get("account_tax_wrapper", "TAXABLE"))})
    sold = before if replaced or converted else max(0.0, before - after)
    if not sold:
        return cost
    status, age = client["filing_status"], int(client["current_age"])
    retired = age >= int(client["retirement_age"])
    income = float(client["other_retire_income"] if retired else client["current_earned_income"])
    if client["state_code"] not in NO_INCOME_TAX or (retired and float(client.get("social_security_income") or 0)):
        sys.exit(f"{client['persona_id']}: the hand rules cover a sale in a state without income tax and without Social Security")
    base = federal_tax(status, age, income)
    w.append(f"- Income before the switch {money(income)} ({status}, age {age}); deduction {money(base['deduction'])}; "
             f"taxable {money(base['taxable_ordinary'])}; federal tax {money(base['total'])}.")
    if converted:
        after_tax = federal_tax(status, age, income + sold)
        cost["conversion_tax"] = after_tax["total"] - base["total"]
        w.append(f"- Roth conversion of {money(sold)} is ordinary income in full: taxable income becomes "
                 f"{money(after_tax['taxable_ordinary'])}, federal tax {money(after_tax['total'])}.")
        w.append(f"- **Conversion tax** = {money(after_tax['total'])} - {money(base['total'])} = **{money(cost['conversion_tax'])}** "
                 f"({cost['conversion_tax'] / sold:.3%} of the amount).")
        return cost
    charge = 0.0
    annuity = old["asset_class"] == "FIXED_ANNUITY"
    if annuity:
        issued = date.fromisoformat(old["annuity_issue_date"])
        year = today.year - issued.year - ((today.month, today.day) < (issued.month, issued.day)) + 1
        schedule = [float(x) / 100 for x in str(old["surrender_schedule"]).replace(",", " ").split()]
        listed = schedule[year - 1] if year <= len(schedule) else 0.0
        charge = listed * (1 - float(old["free_withdrawal_pct"]))
        cost["exit"] = sold * charge
        w.append(f"- Annuity issued {issued}: on {today} it is in contract year {year}; schedule charge {listed:.1%}, "
                 f"less the {float(old['free_withdrawal_pct']):.0%} free withdrawal = {charge:.2%} of the contract.")
        w.append(f"- **Surrender charge** = {money(sold)} x {charge:.2%} = **{money(cost['exit'])}**.")
    basis = old.get("cost_basis")
    gain = 0.0 if basis is None else max(0.0, (before * (1 - charge) - float(basis)) * sold / before)
    w.append(f"- Realised gain = ({money(before)}{f' x (1 - {charge:.2%})' if charge else ''} - basis {money(float(basis or 0))}) "
             f"x {money(sold)} sold / {money(before)} held = {money(gain)}.")
    if annuity:   # an annuity's gain is ordinary income (and investment income), with a 10% penalty before 59 1/2
        after_tax = federal_tax(status, age, income + gain, investment=gain)
        cost["gains_tax"] = after_tax["total"] - base["total"]
        w.append(f"- An annuity's gain is ordinary income: income {money(income + gain)}, deduction {money(after_tax['deduction'])}, "
                 f"taxable {money(after_tax['taxable_ordinary'])}, federal tax {money(after_tax['total'])} (NIIT {money(after_tax['niit'])}).")
        w.append(f"- **Tax on the gain** = {money(after_tax['total'])} - {money(base['total'])} = **{money(cost['gains_tax'])}**.")
        if age < PENALTY_FREE_AGE:
            cost["penalty"] = PENALTY * gain
            w.append(f"- Under 59 1/2: **early-withdrawal penalty** = 10% x {money(gain)} = **{money(cost['penalty'])}**.")
        else:
            w.append("- Aged 59 1/2 or over: no early-withdrawal penalty.")
    elif gain:
        after_tax = federal_tax(status, age, income, gains=gain, investment=gain)
        cost["gains_tax"] = after_tax["total"] - base["total"]
        w.append(f"- Long-term gain stacked on taxable income {money(after_tax['taxable_ordinary'])}: "
                 f"{money(after_tax['gains_tax'])} at 0/15/20% (15% from {money(GAINS_15_FROM[status])}), plus NIIT "
                 f"3.8% x {money(after_tax['niit'] / NIIT)} = {money(after_tax['niit'])}.")
        w.append(f"- **Capital gains tax** = **{money(cost['gains_tax'])}** ({cost['gains_tax'] / gain:.3%} of the gain).")
    return cost


INTEREST = {"TREASURY", "MONEY_MARKET", "FIXED_ANNUITY"}   # total-return holdings: the S&P 500 beside them gets dividends
PRICE_ONLY = {"RUSSELL2000_INDEX"}                           # monthly price indexes: the S&P 500 beside them stays price


def series_for(row: dict, start: date, end: date, basis: str) -> dict[date, float]:
    kind = row["asset_class"]
    if kind == "SP500_INDEX":
        return {"daily": sp500_daily, "monthly_total": sp500_total_return, "monthly_price": sp500_monthly_price}[basis](start, end)
    if kind == "RUSSELL2000_INDEX":
        return russell2000(start, end)
    if kind in ("TREASURY", "MONEY_MARKET"):
        return treasury(start, end)
    if kind == "FIXED_ANNUITY":
        return fixed_annuity(float(row["fixed_rate"]), start, end)
    sys.exit(f"the hand rules do not cover {kind}")


def strategy(client: dict, rows: list[tuple[dict, float, float]], budget: float, start: date, end: date,
             basis: str, label: str, w: list[str]) -> dict:
    """rows: (holding, money invested after day-one costs, yearly fee). Returns the figures of one portfolio."""
    paths = []
    for row, _, fee in rows:
        raw = series_for(row, start, end, basis)
        paths.append({day: level * (1 - fee) ** ((day - start).days / 365.25) for day, level in raw.items()})
    dates = sorted(set.intersection(*(set(p) for p in paths)))
    value = [sum(amount * path[day] for (_, amount, _), path in zip(rows, paths)) for day in dates]
    invested = value[0]
    net = [budget, *value[1:]]   # measured from the money held before the day-one costs
    out = {"net_invested_principal_day1": invested,
           "annual_fee_drag_bps": 10000 * sum(amount * fee for _, amount, fee in rows) / invested}
    for years in HORIZONS:
        first = next(i for i, day in enumerate(dates) if day >= anniversary(end, years))
        out[f"backtest_{years}yr_net_cagr"] = annual_rate(dates[first:], net if first == 0 else value[first:])
    out["max_drawdown_10yr"] = drawdown([budget, *value] if budget > invested else value)
    out["_invested_rate"] = annual_rate(dates, value)
    # the retirement projection grows every holding at its own 10-year rate after fees; the portfolio's rate is
    # the average of those rates, weighted by the money in each holding
    rates = [annual_rate(dates, [path[day] for day in dates]) for path in paths]
    rate = sum(amount * r for (_, amount, _), r in zip(rows, rates)) / invested
    w.append(f"\n**{label}: growth and retirement**\n")
    w.append("| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |")
    w.append("|---|---:|---:|---:|---:|")
    for (row, amount, fee), path, r in zip(rows, paths, rates):
        w.append(f"| {row['asset_class']} | {money(amount)} | {fee:.2%} | {path[dates[-1]]:.6f} | {r:.4%} |")
    w.append(f"\n- History used: {dates[0]} to {dates[-1]} ({ {'daily': 'daily closes, price index', 'monthly_total': 'month-end, S&P 500 with dividends', 'monthly_price': 'month-end, price indexes without dividends'}[basis] }); "
             f"value at the end {money(value[-1])}; 10-year rate from the {money(budget)} held before costs = "
             f"{out['backtest_10yr_net_cagr']:.4%}; largest fall {out['max_drawdown_10yr']:.2%}.")
    w.append(f"- Projection rate = weighted average of the holding rates = **{rate:.4%}** on {money(invested)}.")
    age, retire = int(client["current_age"]), int(client["retirement_age"])
    inflation = float(client["inflation_assumption"])
    gap = float(client["annual_income_need"]) - float(client["other_retire_income"])
    wealth, runs_out = invested, None
    w.append(f"- From age {retire} the portfolio pays {money(gap)} a year in today's money, rising {inflation:.1%} a year "
             "(grow for the year, then pay).\n")
    w.append("| Age | Opening balance | In today's money | Withdrawal that year |")
    w.append("|---:|---:|---:|---:|")
    for a in range(age, 91):
        prices = (1 + inflation) ** (a - age)
        withdrawal = max(0.0, gap * prices) if a >= retire else 0.0
        if a in EVAL_AGES:
            out[f"net_wealth_age_{a}_nominal"], out[f"net_wealth_age_{a}_real"] = wealth, wealth / prices
            out[f"implied_withdrawal_rate_age_{a}"] = withdrawal / wealth if wealth else None
        if a in EVAL_AGES or a == age or a == retire or (runs_out is None and a >= retire and withdrawal > wealth * (1 + rate)):
            w.append(f"| {a} | {money(wealth)} | {money(wealth / prices)} | {money(withdrawal)} |")
        wealth *= 1 + rate
        if a >= retire:
            if runs_out is None and withdrawal > wealth:
                runs_out = a
            wealth = max(0.0, wealth - withdrawal)
    out["money_runs_out_age"] = runs_out
    out["survival_prob_age_90"] = float(runs_out is None or runs_out > max(89, age))
    w.append(f"\n- Money runs out: **{'never before 90' if runs_out is None else f'during age {runs_out}'}**; "
             f"lasts to 90: **{'yes' if out['survival_prob_age_90'] else 'no'}**.")
    weight = (float(client["risk_tolerance"]) - 1) / 9
    out["composite_utility_score"] = 100 * (out["survival_prob_age_90"] + weight * out["backtest_10yr_net_cagr"]
                                            - (1 - weight) * out["max_drawdown_10yr"])
    w.append(f"- Score = 100 x (lasts {out['survival_prob_age_90']:.0f} + {weight:.3f} x {out['backtest_10yr_net_cagr']:.4f} "
             f"- {1 - weight:.3f} x {out['max_drawdown_10yr']:.4f}) = **{out['composite_utility_score']:.2f}**.")
    return out


FIELDS = ("day1_cap_gains_tax", "day1_conversion_income_tax", "day1_early_penalty_tax", "day1_exit_surrender_cost",
          "total_day1_friction", "net_invested_principal_day1", "annual_fee_drag_bps", "breakeven_years",
          *(f"backtest_{y}yr_net_cagr" for y in HORIZONS), "max_drawdown_10yr",
          *(f"net_wealth_age_{a}_nominal" for a in EVAL_AGES), *(f"net_wealth_age_{a}_real" for a in EVAL_AGES),
          *(f"implied_withdrawal_rate_age_{a}" for a in EVAL_AGES),
          "survival_prob_age_90", "money_runs_out_age", "composite_utility_score")


def expected(doc: dict, today: date, w: list[str]) -> list[dict]:
    client, current = doc["client"], doc["current_holdings"]
    start, end = (date.fromisoformat(doc["options"][k]) for k in ("start", "end"))
    budget = sum(float(h["current_market_value"]) for h in current)
    w.append(f"\n## {client['persona_id']}: {client['persona_name']}\n")
    w.append(f"{client['client_notes']}\n")
    w.append(f"Age {client['current_age']}, retires at {client['retirement_age']}, {client['filing_status']} in "
             f"{client['state_code']}, risk {client['risk_tolerance']}/10, portfolio {money(budget)}.")
    zero = {"day1_cap_gains_tax": 0.0, "day1_conversion_income_tax": 0.0, "day1_early_penalty_tax": 0.0,
            "day1_exit_surrender_cost": 0.0, "total_day1_friction": 0.0}
    rows = []
    for option in [None, *doc["proposed_options"]]:
        if option is None:
            label, costs = "CI (current)", zero
            holdings = [(h, float(h["current_market_value"]), float(h.get("advisory_fee") or 0)) for h in current]
        else:
            label = f"PI ({option['option_name']})"
            w.append(f"\n### {label}\n\n**Day-one costs**\n")
            by_id = {h["holding_id"]: h for h in current}
            holdings, total = [], dict.fromkeys(("exit", "gains_tax", "conversion_tax", "penalty"), 0.0)
            for new in option["holdings"]:
                old = by_id[new["replaces"]]
                cost = day_one(client, old, new, today, w)
                for key in total:
                    total[key] += cost[key]
                merged = {**({} if new["asset_class"] != old["asset_class"] else old), **new}
                fee = float(new.get("advisory_fee") or 0)   # the fee typed on the proposed row
                holdings.append((merged, float(new["proposed_value"]) - sum(cost.values()), fee))
            costs = {"day1_cap_gains_tax": total["gains_tax"], "day1_conversion_income_tax": total["conversion_tax"],
                     "day1_early_penalty_tax": total["penalty"], "day1_exit_surrender_cost": total["exit"],
                     "total_day1_friction": sum(total.values())}
            w.append(f"- **Total day-one cost = {money(costs['total_day1_friction'])}**, paid out of the holding that was "
                     f"sold; {money(budget - costs['total_day1_friction'])} stays invested." if costs["total_day1_friction"]
                     else "- Nothing is sold, so there is no day-one cost.")
        # one history for the current and the proposed holdings together: daily when all of it is the S&P 500, else
        # month-end, with the S&P 500's dividends added when an interest-paying holding sits beside it
        compared = option or (doc["proposed_options"] or [None])[0]
        kinds = {h["asset_class"] for h in current} | {h["asset_class"] for h in (compared or {}).get("holdings", [])}
        basis = "daily" if kinds == {"SP500_INDEX"} else "monthly_total" if kinds & INTEREST else "monthly_price"
        out = strategy(client, [x for x in holdings if x[1] > 0], budget, start, end, basis, label, w)
        if option is None:
            base = out
            out["breakeven_years"] = 0.0
        else:
            cost, keep, switch = costs["total_day1_friction"], base["_invested_rate"], out["_invested_rate"]
            if switch < keep or cost >= budget or (cost > 0 and switch == keep):
                years = 99.0
            else:
                years = 0.0 if cost <= 0 else min(99.0, round(-math.log1p(-cost / budget) / (math.log1p(switch) - math.log1p(keep)), 1))
            out["breakeven_years"] = years
            w.append(f"- Break-even: the money invested grew {switch:.4%} a year against {keep:.4%} for the current portfolio"
                     + (", so the cost is never earned back (shown as 99)." if years == 99.0 else
                        f"; the cost of {money(cost)} is earned back in **{years} years**."))
        rows.append({"persona_id": client["persona_id"], "strategy_type": "CI" if option is None else "PI",
                     "option_id": "" if option is None else option["option_id"], **costs, **out})
    return rows


def close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= max(0.01, 1e-6 * max(abs(a), abs(b))) if abs(a) > 5 or abs(b) > 5 else abs(a - b) <= 1e-6


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--as-of", default=date.today().isoformat(), help="date used for the annuity contract year")
    args = parser.parse_args()
    today = date.fromisoformat(args.as_of)
    if today != date.today():
        print(f"note: the engine always uses today's date ({date.today()}); --as-of {today} changes the hand side only")
    sys.path.insert(0, str(ROOT))
    from server import service   # the engine side: the same call as the dashboard's Run analysis

    workings = ["# Verification clients: the arithmetic, step by step",
                f"\nWritten by `cross_check.py` on {date.today()} (annuity contract years as of {today}). Every figure here "
                "is worked out from the client file and the raw data files, without the engine; `comparison.csv` sets "
                "them beside the engine's."]
    expected_rows, engine_rows, comparison = [], [], []
    for path in sorted(HERE.glob("v*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        mine = expected(doc, today, workings)
        result = service.analyze(doc)
        if result["status"] != "ok":
            sys.exit(f"{path.name}: the engine answered {result['status']}")
        theirs = [r for r in result["results"] if r["strategy_type"] != "RI"]   # RI repeats CI or PI
        verdicts = {r["strategy_type"]: r["recommendation_verdict"] for r in result["results"]}
        for hand, engine in zip(mine, theirs, strict=True):
            key = {"persona_id": hand["persona_id"], "strategy_type": hand["strategy_type"], "option_id": hand["option_id"]}
            expected_rows.append({**key, **{f: hand.get(f) for f in FIELDS}})
            engine_rows.append({**key, **{f: engine[f] for f in FIELDS}, "recommendation_verdict": verdicts[hand["strategy_type"]]})
            for field in FIELDS:
                a, b = hand.get(field), engine[field]
                comparison.append({**key, "metric": field, "expected": a, "engine": b,
                                   "difference": None if a is None or b is None else b - a,
                                   "result": "MATCH" if close(a, b) else "DIFF"})
    for name, rows in (("expected_results.csv", expected_rows), ("engine_results.csv", engine_rows), ("comparison.csv", comparison)):
        with (HERE / name).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    diffs = [row for row in comparison if row["result"] == "DIFF"]
    show = lambda x: "" if x is None else f"{x:,.2f}" if abs(x) >= 5 else f"{x:.6f}"  # noqa: E731
    workings.append(f"\n## Comparison with the engine\n\n{len(comparison) - len(diffs)} of {len(comparison)} figures match"
                    + ("." if not diffs else "; these do not (engine minus expected):\n\n"
                       "| Client | Strategy | Figure | Expected | Engine | Difference |\n|---|---|---|---:|---:|---:|\n"
                       + "\n".join(f"| {r['persona_id']} | {r['strategy_type']} | {r['metric']} | {show(r['expected'])} | "
                                   f"{show(r['engine'])} | {show(r['difference'])} |" for r in diffs)))
    (HERE / "WORKINGS.md").write_text("\n".join(workings) + "\n", encoding="utf-8")
    print(f"{len(comparison) - len(diffs)} of {len(comparison)} figures match the engine")
    for r in diffs:
        print(f"  DIFF {r['persona_id']} {r['strategy_type']} {r['metric']}: expected {r['expected']}, engine {r['engine']}")
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main())
