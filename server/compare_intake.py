"""CI vs PI after costs and taxes, straight from the intake form's JSON (the same payload /api/analyze takes).

convert()  turns the form's client, current_holdings and proposed_options into the input of projections/new
verdict()  turns the Monte Carlo of each option into Switch, Keep or Can't tell yet, with reasons
"""
from __future__ import annotations

from datetime import date

from backtest.units import check_rate_units
from backtest.engine import INDEX_IDENTIFIERS
from backtest.annuity_terms import contract_year, missing_annuity_terms, parse_schedule, refuse_annuitised_sales

# Yearly rates by scenario. EQUITY, BOND, REAL_ESTATE, GOLD and CRYPTO are price changes (income yields are added
# separately); CASH is the interest rate. The same rates as projections/new/sample_input.json, but without its
# per-scenario inflation: the client's own inflation assumption applies.
DEFAULT_SCENARIOS = [
    {"name": "Bear", "rates": {"EQUITY": 0.02, "BOND": -0.005, "CASH": 0.02, "REAL_ESTATE": 0.01, "GOLD": 0.01,
                               "CRYPTO": -0.1}},
    {"name": "Base", "rates": {"EQUITY": 0.055, "BOND": 0.0, "CASH": 0.03, "REAL_ESTATE": 0.03, "GOLD": 0.03,
                               "CRYPTO": 0.04}},
    {"name": "Bull", "rates": {"EQUITY": 0.085, "BOND": 0.005, "CASH": 0.035, "REAL_ESTATE": 0.05, "GOLD": 0.04,
                               "CRYPTO": 0.1}},
]

# form asset class -> (projections/new asset_type, yearly income yield assumed when the form has none)
ASSET_MAP = {
    "SP500_INDEX": ("ETF", 0.013), "DJIA_INDEX": ("ETF", 0.018), "NASDAQ_INDEX": ("ETF", 0.007),
    "RUSSELL2000_INDEX": ("ETF", 0.012), "ETF": ("ETF", 0.013), "MUTUAL_FUND": ("MUTUAL_FUND", 0.013),
    "INDIVIDUAL_STOCK": ("STOCK", 0.013), "TREASURY": ("TREASURY_BOND", 0.04), "MONEY_MARKET": ("MONEY_MARKET", 0.03),
    "BOND_FUND": ("BOND_FUND", 0.04), "CORPORATE_BOND": ("CORPORATE_BOND", 0.05), "MUNICIPAL_BOND": ("MUNICIPAL_BOND", 0.03),
    "FIXED_ANNUITY": ("FIXED_ANNUITY", 0.0), "INDEXED_ANNUITY": ("FIXED_ANNUITY", 0.0),
    "VARIABLE_ANNUITY": ("VARIABLE_ANNUITY", 0.0), "CD": ("CD", 0.04), "REAL_ESTATE": ("REAL_ESTATE", 0.03),
    "CRYPTO": ("CRYPTO", 0.0), "GOLD_COMMODITIES": ("GOLD", 0.0), "OTHER": ("OTHER", 0.0),
    "EQUITY_MUTUAL_FUND": ("MUTUAL_FUND", 0.013), "EQUITY_ETF": ("ETF", 0.013), "TARGET_DATE_FUND": ("MUTUAL_FUND", 0.013),
    "REIT": ("REAL_ESTATE", 0.038),  # Nareit All Equity REITs dividend yield, about 3.8% (data/history source file)
}
NON_QUALIFIED_DIVIDENDS = {"REIT"}  # REIT dividends are mostly ordinary income, not qualified dividends
BASE_EQUITY_RATE = 0.055  # the Base scenario's equity price rate (see DEFAULT_SCENARIOS)
SWITCH_AT, KEEP_AT = 0.65, 0.35  # share of simulations in which the option ends ahead of the current portfolio


def _type(code: str, where: str) -> tuple[str, float]:
    if code == "COMMODITY":
        raise ValueError(f"{where}: commodity benchmarks are available for historical backtesting only.")
    if code not in ASSET_MAP:
        raise ValueError(f"{where}: no after-tax projection for asset class {code!r}")
    return ASSET_MAP[code]


def _fees(row: dict) -> dict:
    out = {}
    for form, engine in (("expense_ratio", "expense_ratio"), ("advisory_fee", "advisory_fee")):
        if row.get(form) is not None:
            out[engine] = float(row[form])
    return out


def _holding(row: dict, hid: str, value: float, where: str) -> dict:
    check_rate_units(row, f"{where}: ")
    asset_type, yield_ = _type(row.get("asset_class"), where)
    code = row["asset_class"]
    name = code if code in INDEX_IDENTIFIERS else row.get("ticker") or code
    spec = {"id": hid, "name": name, "asset_type": asset_type, "value": value,
            "income_yield": yield_, **_fees(row)}
    if row.get("asset_class") in NON_QUALIFIED_DIVIDENDS:
        spec["qualified_dividends"] = False
    missing = missing_annuity_terms(row)
    if missing:
        raise ValueError(f"{where}: {asset_type.replace('_', ' ').title()} needs {', '.join(missing)}. "
                         "Enter the contract's terms; there are no defaults.")
    if row.get("asset_class") == "INDEXED_ANNUITY":
        # no market path in this engine: credit the Base equity rate through the contract's cap, floor and participation
        spec["expected_return"] = min(max(float(row["participation_rate"]) * BASE_EQUITY_RATE, float(row["floor_rate"])),
                                      float(row["cap_rate"]))
    elif row.get("asset_class") == "FIXED_ANNUITY":
        spec["expected_return"] = float(row["fixed_rate"])  # the guaranteed rate
    if row.get("asset_class") in ("INDEXED_ANNUITY", "FIXED_ANNUITY"):
        # the contract's own wrapper, surrender schedule, free withdrawal and age: this engine charges the surrender
        spec["account"] = "TRAD_IRA" if str(row["annuity_wrapper"]).lower() == "qualified" else "TAXABLE"
        spec["surrender_schedule"] = parse_schedule(row["surrender_schedule"])
        spec["free_withdrawal_pct"] = float(row["free_withdrawal_pct"])
        spec["contract_year"] = contract_year(row["annuity_issue_date"], date.today())
    if row.get("account_tax_wrapper"):
        spec["account"] = str(row["account_tax_wrapper"]).upper()
    if row.get("funded_from"):  # a purchase paid from another pool, e.g. an ETF bought with annuity money
        spec["funded_from"] = str(row["funded_from"]).upper()
    if row.get("cost_basis") is not None:
        spec["cost_basis"] = float(row["cost_basis"])
    if row.get("exit_surrender_pct") is not None:
        spec["exit_fee_pct"] = float(row["exit_surrender_pct"])
    return spec


def _ticker(row: dict) -> str:
    return str(row.get("ticker") or "").strip().upper()


def convert(payload: dict) -> tuple[dict, list[dict], dict[str, list[dict]]]:
    """(client, current_portfolio, {option name: proposed portfolio}) for projections/new."""
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    form = payload.get("client") or {}
    for key in ("current_age", "retirement_age", "annual_income_need"):
        if form.get(key) is None:
            raise ValueError(f"client.{key} is required for the after-tax comparison")
    ages = [a for a in (form.get("eval_ages") or [60, 70, 80, 90]) if a >= form["current_age"]]
    if not ages:
        ages = [max(90, form["current_age"])]
    client = {"current_age": form["current_age"], "retirement_age": form["retirement_age"],
              "annual_income_need": form["annual_income_need"], "eval_ages": ages,
              "filing_status": form.get("filing_status") or "SINGLE", "state": form.get("state_code") or "",
              "earned_income": form.get("current_earned_income") or 0.0}
    if form.get("inflation_assumption") is not None:
        client["inflation"] = form["inflation_assumption"]
    if form.get("withdrawal_rate_rule") is not None:
        check_rate_units({"withdrawal_rate_rule": form["withdrawal_rate_rule"]}, "client: ")
        client["withdrawal_rate_rule"] = float(form["withdrawal_rate_rule"])
    if form.get("social_security_income"):  # yearly benefit in today's dollars; the engine taxes it by the IRS formula
        client.update(social_security=form["social_security_income"],
                      social_security_start_age=form.get("social_security_start_age") or 67)
    if form.get("other_retire_income"):  # treated as a taxable pension that starts at retirement
        client.update(pension=form["other_retire_income"], pension_start_age=form["retirement_age"])
    rows = payload.get("current_holdings") or []
    if not rows:
        raise ValueError("current_holdings is required")
    refuse_annuitised_sales(payload)
    current, by_id = [], {}
    for n, row in enumerate(rows, 1):
        hid = row.get("holding_id") or f"h{n}"
        if row.get("current_market_value") is None:
            raise ValueError(f"holding {hid}: current_market_value is required")
        by_id[hid] = row
        current.append(_holding(row, hid, float(row["current_market_value"]), f"holding {hid}"))
    from scoring.portfolio import CI_NAME
    options = {}
    for k, option in enumerate(payload.get("proposed_options") or [], 1):
        name = option.get("option_name") or option.get("option_id") or f"Option {k}"
        original = name
        suffix = k
        while name in options or name == CI_NAME:
            name = f"{original} ({suffix})"
            suffix += 1
        listed, plan = set(), []
        for n, row in enumerate(option.get("holdings") or [], 1):
            value = row.get("proposed_value")
            if value is None:
                raise ValueError(f"{name}: every proposed holding needs proposed_value")
            old = row.get("replaces")
            # the same holding only if the class AND the ticker match: AAPL -> NVDA is a sale and a purchase
            same = (old in by_id and row.get("asset_class") == by_id[old].get("asset_class")
                    and _ticker(row) == _ticker(by_id[old])
                    and str(row.get("transition_action") or "").upper() != "LIQUIDATE_AND_REBUY")
            if old in by_id:
                listed.add(old)
            if same:
                if value > 0:  # same kind of holding: keep it (a part of it if the amount is lower)
                    plan.append({**{k_: v for k_, v in _holding(row, old, float(value), name).items()
                                    if k_ in _fees(row) or k_ == "id" or k_ == "value"}, "keep": old})
            elif value > 0:  # a different holding or a forced sale and rebuy: sell the old one, buy this
                plan.append(_holding(row, f"{name[:12]}-new{n}", float(value), name))
        plan += [{"id": hid, "keep": hid} for hid in by_id if hid not in listed]  # not mentioned: left as is
        options[name] = plan
    return client, current, options


def verdict(result: dict, day1_notes: list[str]) -> dict:
    """One verdict per option and scenario from a monte_carlo_options result, then one overall.

    Switch: the option ends ahead of the current portfolio in at least 65% of simulations and its money lasts
    at least as often. Keep: it is ahead in at most 35%. Otherwise Can't tell yet. A Switch is held back to
    Can't tell yet while a cost basis is missing, because the tax on selling is then understated."""
    ci_lasts = result["CI"]["prob_money_lasts"]
    out = {}
    for name, o in result["options"].items():
        ahead = sum(v["prob_ahead_of_ci"] for v in o["ages"].values()) / len(o["ages"])
        lasts = o["prob_money_lasts"]
        gain = sum(v["pi_minus_ci"]["median"] for v in o["ages"].values()) / len(o["ages"])
        reasons = [f"Ahead of the current portfolio in {ahead:.0%} of simulations.",
                   f"Money lasts in {lasts:.0%} of simulations (current: {ci_lasts:.0%}).",
                   f"Typical difference after tax: {gain:+,.0f} dollars."]
        if ahead >= SWITCH_AT and lasts >= ci_lasts - 0.02:
            label = "Switch"
            if any("no cost basis" in n for n in day1_notes):
                label = "Can't tell yet"
                reasons.append("A cost basis is missing, so the tax on selling is understated. Enter it to firm this up.")
        elif ahead <= KEEP_AT:
            label = "Keep"
        else:
            label = "Can't tell yet"
            reasons.append("The result depends too much on how markets turn out.")
        out[name] = {"verdict": label, "prob_ahead": ahead, "prob_lasts": lasts, "typical_gain": gain, "reasons": reasons}
    return out
