"""CI vs PI after costs and taxes, straight from the intake form's JSON (the same payload /api/analyze takes).

convert()  turns the form's client, current_holdings and proposed_options into the input of projections/new
verdict()  turns the Monte Carlo of each option into Switch, Leans switch, Leans keep, Keep or Needs cost basis,
           with reasons; overall_verdict() combines the scenarios
"""
from __future__ import annotations

import re
from datetime import date

from backtest.units import check_rate_units
from backtest.advisory import plan_fees
from backtest.annuity_terms import annuity_account, contract_year, missing_annuity_terms, parse_schedule, refuse_annuitised_sales
from server import fund_class

# Yearly rates by scenario. EQUITY, BOND, REAL_ESTATE, GOLD and CRYPTO are price changes (income yields are added
# separately); CASH is the interest rate. The client's own inflation assumption applies.
#
# Base is the long-run historical average of each class (server/history_mc.py: US stocks since 1872, REITs since 1972,
# gold since 1961, T-bills and Treasury yields since 1962), rounded to half a percent, so the fixed Base projection, the
# Monte Carlo and the backtest all describe the same average future. Crypto keeps a cautious 4%: 13 years of data do
# not measure its average. Bear and Bull are fixed distances below and above Base. If the history files are missing the
# older assumptions (stocks 5.5%) are used instead.
_FALLBACK_BASE = {"EQUITY": 0.055, "BOND": 0.0, "CASH": 0.03, "REAL_ESTATE": 0.03, "GOLD": 0.03, "CRYPTO": 0.04}
_BEAR_OFFSET = {"EQUITY": -0.035, "BOND": -0.005, "CASH": -0.01, "REAL_ESTATE": -0.02, "GOLD": -0.02, "CRYPTO": -0.14}
_BULL_OFFSET = {"EQUITY": 0.03, "BOND": 0.005, "CASH": 0.005, "REAL_ESTATE": 0.02, "GOLD": 0.01, "CRYPTO": 0.06}


def _historical_base() -> tuple[dict, str]:
    """{class: Base price rate} from the return histories, rounded to 0.5%, and where it came from."""
    try:
        import math
        import numpy as np
        from server import history_mc
        rates = dict(_FALLBACK_BASE)
        for key in ("EQUITY", "BOND", "CASH", "REAL_ESTATE", "GOLD"):
            data = history_mc.load(key)
            if data is None:
                return dict(_FALLBACK_BASE), "built-in assumptions (a history file is missing)"
            geo = math.expm1(float(np.log1p(np.maximum(data["returns"], -0.99)).mean()))
            price = geo - (history_mc.ASSUMED_YIELD.get(key, 0.0) if data["kind"] == "total" else 0.0)
            rates[key] = round(price * 200) / 200
        return rates, "the long-run historical average of each class (server/history_mc.py)"
    except Exception as error:  # noqa: BLE001  (no numpy, unreadable file: keep the assumptions)
        return dict(_FALLBACK_BASE), f"built-in assumptions ({error})"


BASE_RATES, BASE_SOURCE = _historical_base()
DEFAULT_SCENARIOS = [
    {"name": "Bear", "rates": {k: round(v + _BEAR_OFFSET[k], 4) for k, v in BASE_RATES.items()}},
    {"name": "Base", "rates": dict(BASE_RATES)},
    {"name": "Bull", "rates": {k: round(v + _BULL_OFFSET[k], 4) for k, v in BASE_RATES.items()}},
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
BASE_EQUITY_RATE = BASE_RATES["EQUITY"]  # the Base scenario's equity price rate (see DEFAULT_SCENARIOS)
SWITCH_AT, KEEP_AT = 0.65, 0.35  # share of simulations in which the option ends ahead of the current portfolio
LEAN_AT = 0.5  # between KEEP_AT and SWITCH_AT: ahead more often than not leans switch, otherwise leans keep
SWITCH, LEANS_SWITCH, LEANS_KEEP, KEEP, NEEDS_BASIS = "Switch", "Leans switch", "Leans keep", "Keep", "Needs cost basis"


# A commodity benchmark row enters the after-tax comparison through the investable product the client holds or
# would buy. Only precious metals have a model there (the GOLD class: its scenario rates, a collectible by default);
# the other commodities (energy, base metals, crops) stay in the history backtest only.
PRECIOUS_METALS = {"GOLD", "SILVER", "PLATINUM"}
COMMODITY_TREATMENTS = ("collectibles", "standard_capital", "section_1256")
TAXABLE_ACCOUNTS = {"", "TAXABLE", "BROKERAGE", "BANK"}


def _commodity_terms(row: dict, where: str, current: bool) -> dict:
    """The engine terms of a commodity row: its product, how a sale is taxed and the product's sale fee. A row that
    cannot be modelled after tax says which field is missing, so the advisor can fill it in."""
    code = str(row.get("commodity") or "").strip().upper()
    label = code.replace("_", " ").title() or "the commodity"
    if code not in PRECIOUS_METALS:
        raise ValueError(f"{where}: the after-tax comparison models gold, silver and platinum products only; "
                         f"{label} is available in the history backtest only.")
    product = str(row.get("commodity_product") or "").strip().upper()
    if not product:
        raise ValueError(f"{where}: enter the product name or ticker for the {label} exposure (for example GLD) "
                         "to include it in the after-tax comparison.")
    terms = {"name": product}
    treatment = str(row.get("commodity_tax_treatment") or "").strip().lower()
    if treatment:
        if treatment not in COMMODITY_TREATMENTS:
            raise ValueError(f"{where}: commodity_tax_treatment must be one of {COMMODITY_TREATMENTS}, not {treatment!r}")
        terms["gain_treatment"] = treatment
    elif current and str(row.get("account_tax_wrapper") or "").upper() in TAXABLE_ACCOUNTS:
        # a purchase with no treatment is taxed as a collectible (a physically backed metal trust such as GLD)
        raise ValueError(f"{where}: choose the {label} product's tax treatment on sale (collectible, standard capital "
                         "gain or Section 1256) to include it in the after-tax comparison.")
    if str(row.get("gain_term") or "").lower() in ("short", "long"):  # the history backtest's own field
        terms["short_term_gain"] = str(row["gain_term"]).lower() == "short"
    if row.get("commodity_exit_fee") not in (None, ""):
        terms["exit_fee_pct"] = float(row["commodity_exit_fee"])
    return terms


def _type(code: str, where: str) -> tuple[str, float]:
    if code == "COMMODITY":
        return "GOLD", 0.0   # a precious-metal product; _commodity_terms checks the row
    if code not in ASSET_MAP:
        raise ValueError(f"{where}: no after-tax projection for asset class {code!r}")
    return ASSET_MAP[code]


# "ETF" and "Mutual fund" say how a fund is wrapped, not what is in it: SHY is an ETF of Treasuries and GLD an ETF of
# gold, and neither behaves like stocks. server/fund_class says what a fund holds and which form class that is.
def reclassed_funds(*portfolios) -> dict[str, str]:
    """{ticker: what it is projected as} for the converted holdings whose fund was classed by what it holds."""
    found = {}
    for spec in (spec for rows in portfolios for spec in rows or [] if spec.get("fund")):
        held = fund_class.held_class({"asset_class": spec["fund"], "ticker": spec.get("name")})
        if held:
            found[held["ticker"]] = held["label"]
    return found


# The terms that make an annuity a particular contract. A proposed annuity row that gives any of them differently from
# the current contract it replaces is a new contract, not the same one kept (convert: an exchange).
CONTRACT_TERMS = ("fixed_rate", "annuity_issue_date", "surrender_schedule", "annuity_term_years", "cap_rate", "floor_rate",
                  "participation_rate", "annuity_index", "free_withdrawal_pct")


def _new_contract(row: dict, current: dict) -> bool:
    """True when `row` proposes a different annuity contract from `current` (both annuities, some term differs)."""
    if row.get("asset_class") not in ("FIXED_ANNUITY", "INDEXED_ANNUITY"):
        return False
    def same(a, b):
        if a in (None, "") or b in (None, ""):
            return True   # a term the row leaves out is the current contract's
        try:
            return abs(float(a) - float(b)) < 1e-9
        except (TypeError, ValueError):
            return str(a).replace(" ", "").lower() == str(b).replace(" ", "").lower()
    return any(not same(row.get(term), current.get(term)) for term in CONTRACT_TERMS)


def _fees(row: dict) -> dict:
    out = {}
    for form, engine in (("expense_ratio", "expense_ratio"), ("advisory_fee", "advisory_fee")):
        if row.get(form) is not None:
            out[engine] = float(row[form])
    return out


def _holding(row: dict, hid: str, value: float, where: str, current: bool = False) -> dict:
    check_rate_units(row, f"{where}: ")
    asset_type, yield_ = _type(row.get("asset_class"), where)
    held = fund_class.held_class(row)   # an ETF or mutual fund of bonds, cash or a metal; None for a stock fund
    if held:
        asset_type, yield_ = ASSET_MAP[fund_class.HELD_AS[held["class"]]]
    spec = {"id": hid, "name": row.get("ticker") or row.get("asset_class"), "asset_type": asset_type, "value": value,
            "income_yield": yield_, **_fees(row)}
    if held:
        spec["fund"] = row["asset_class"]   # still a fund share class: the replay uses its own returns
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
        account = annuity_account(row["annuity_wrapper"])   # qualified: traditional IRA; qualified_roth: Roth IRA; non_qualified: taxable
        if account is None:
            raise ValueError(f"{where}: annuity_wrapper must be qualified (traditional IRA), qualified_roth (Roth IRA) or "
                             f"non_qualified, not {row['annuity_wrapper']!r}")
        spec["account"] = account
        spec["surrender_schedule"] = parse_schedule(row["surrender_schedule"])
        spec["free_withdrawal_pct"] = float(row["free_withdrawal_pct"])
        spec["contract_year"] = contract_year(row["annuity_issue_date"], date.today())
    if row.get("account_tax_wrapper"):
        spec["account"] = str(row["account_tax_wrapper"]).upper()
    if row.get("funded_from"):  # a purchase paid from another pool, e.g. an ETF bought with annuity money
        spec["funded_from"] = str(row["funded_from"]).upper()
    if row.get("cost_basis") is not None:
        spec["cost_basis"] = float(row["cost_basis"])
    if row.get("purchase_date"):  # bought within the last year: the gain is short term (ordinary income), as in the backtest
        try:
            bought = date.fromisoformat(str(row["purchase_date"])[:10])
        except ValueError:
            raise ValueError(f"{where}: purchase_date must be a date such as 2024-03-31") from None
        spec["short_term_gain"] = (date.today() - bought).days <= 365
    if row.get("exit_surrender_pct") is not None:
        spec["exit_fee_pct"] = float(row["exit_surrender_pct"])
    if row.get("asset_class") == "COMMODITY":
        spec.update(_commodity_terms(row, where, current))
    return spec


def _account(spec: dict) -> str:
    """The engine's account pool of a converted holding (TAXABLE, TRAD_IRA, ROTH_IRA)."""
    import recommend  # noqa: F401  (puts projections/new on sys.path)
    from assets import ACCOUNTS
    account = str(spec.get("account") or "TAXABLE").upper()
    if account not in ACCOUNTS:
        raise ValueError(f"{spec['id']}: account_tax_wrapper must be one of {sorted(ACCOUNTS)}")
    return ACCOUNTS[account]


def _conversion(plan, where: str, client: dict) -> dict:
    """{years, bracket} for a Roth conversion plan on a kept traditional IRA holding. The form sends a bracket rate
    ("0.22": fill that bracket each year until the holding is converted) or "all" (everything in the first year);
    an export may send the object {years, bracket} itself."""
    horizon = max(1, min(60, max(90, *client["eval_ages"]) - int(client["current_age"])))
    if isinstance(plan, dict):
        years, bracket = plan.get("years"), plan.get("bracket")
        return {"years": int(years) if years is not None else horizon, "bracket": None if bracket in (None, "") else float(bracket)}
    text = str(plan).strip().lower()
    if text in ("all", "now"):
        return {"years": 1, "bracket": None}
    try:
        rate = float(text)
    except ValueError:
        raise ValueError(f"{where}: roth_conversion must be 'all' or a federal bracket rate such as 0.22") from None
    return {"years": horizon, "bracket": rate / 100 if rate > 1 else rate}


STRATEGIES = {"conventional": "conventional", "bracket_fill": "bracket_fill"}
SPENDING_RULES = ("fixed", "guardrails")
CASH_RESERVE = ("spend_first", "keep_for_down_years")


def _withdrawal_settings(form: dict) -> dict:
    """The engine's withdrawal settings from the form: withdrawal_strategy ("conventional", "bracket_fill", or
    "bracket_0.22" naming the bracket), withdrawal_bracket, spending_rule ("fixed" / "guardrails") and cash_reserve
    ("spend_first" / "keep_for_down_years", which keeps min_liquidity_buffer back in years stocks did not fall)."""
    out = {}
    strategy = str(form.get("withdrawal_strategy") or "conventional").strip().lower()
    m = re.fullmatch(r"bracket(?:_fill)?[_ ]?(\d*\.?\d+)?%?", strategy)
    if m:
        out["withdrawal_strategy"] = "bracket_fill"
        if m.group(1):
            rate = float(m.group(1))
            out["withdrawal_bracket"] = rate / 100 if rate > 1 else rate
    elif strategy == "conventional":
        out["withdrawal_strategy"] = "conventional"
    else:
        raise ValueError("client.withdrawal_strategy must be 'conventional', 'bracket_fill' or 'bracket_<rate>' such as bracket_0.22")
    if form.get("withdrawal_bracket") not in (None, ""):
        rate = _num(form, "withdrawal_bracket", "client")
        out["withdrawal_bracket"] = rate / 100 if rate > 1 else rate
    rule = str(form.get("spending_rule") or "fixed").strip().lower()
    if rule not in SPENDING_RULES:
        raise ValueError(f"client.spending_rule must be one of {SPENDING_RULES}")
    out["spending_rule"] = rule
    reserve = str(form.get("cash_reserve") or "spend_first").strip().lower()
    if reserve not in CASH_RESERVE:
        raise ValueError(f"client.cash_reserve must be one of {CASH_RESERVE}")
    if reserve == "keep_for_down_years" and form.get("min_liquidity_buffer") not in (None, ""):
        out["liquidity_buffer"] = max(0.0, _num(form, "min_liquidity_buffer", "client"))
    return out


def spending_from_rate(client: dict, current: list[dict], rate: float) -> float:
    """The yearly spending, in today's dollars, that a withdrawal rate means: the rate times the starting balance
    (the portfolio's value at the start of the first retirement year on the Base path, today's value when the
    client is already retired), which the engine then raises by inflation every year. The balance does not depend
    on spending, because nothing is drawn before retirement."""
    import recommend  # noqa: F401  (puts projections/new on sys.path)
    from projection import check_client, run_options
    if not 0 < rate <= 1:
        raise ValueError("client.withdrawal_rate_rule must be a decimal share of the portfolio a year, e.g. 0.04")
    cl = check_client({**client, "annual_income_need": 0.0})
    base = next(s for s in DEFAULT_SCENARIOS if s.get("name") == "Base")
    run = run_options(cl, current, {"_": [{"id": h["id"], "keep": h["id"]} for h in current]}, [base])
    yearly = run["_"]["scenarios"][0]["strategies"]["CI"]["yearly"]
    retire = max(cl["retirement_age"], cl["current_age"])
    row = next((r for r in yearly if r["age"] == retire), None)
    balance = row["wealth_start"] if row else sum(float(h["value"]) for h in current)
    index = (1 + float(cl["inflation"])) ** (retire - cl["current_age"]) if row else 1.0
    return rate * balance / index


def _by_rate_chosen(form: dict) -> bool:
    """The page's spending box is set to "% of the balance at retirement" (client.spending_input == "rate") and a rate
    is given: the rate then sets the spending, ahead of a dollar need and of the 80%-of-salary rule."""
    return form.get("spending_input") == "rate" and form.get("withdrawal_rate_rule") not in (None, "")


def spending_rule(payload: dict) -> str:
    """Which rule set the yearly spending: "entered", "salary" (80% of earned income) or "rate" (withdrawal rate
    times the starting balance)."""
    form = payload.get("client") or {}
    if _by_rate_chosen(form):
        return "rate"
    if form.get("annual_income_need") not in (None, ""):
        return "entered"
    if form.get("current_earned_income") not in (None, ""):
        return "salary"
    return "rate" if form.get("withdrawal_rate_rule") not in (None, "") else "entered"


def _ticker(row: dict) -> str:
    """What identifies the holding beside its class: the ticker, or for a commodity row its metal and product (gold
    in GLD and gold in IAU are different holdings)."""
    if row.get("asset_class") == "COMMODITY":
        return f"{row.get('commodity') or ''}:{row.get('commodity_product') or ''}".strip().upper()
    return str(row.get("ticker") or "").strip().upper()


def _num(container: dict, key: str, where: str) -> float:
    """A number from the form or a file (a numeric string is accepted), with a clear message when it is not one."""
    value = container.get(key)
    try:
        if isinstance(value, bool):
            raise TypeError
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{where}.{key} must be a number, not {value!r}") from None


def convert(payload: dict) -> tuple[dict, list[dict], dict[str, list[dict]]]:
    """(client, current_portfolio, {option name: proposed portfolio}) for projections/new."""
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    form = payload.get("client") or {}
    if _by_rate_chosen(form):
        form = {**form, "annual_income_need": None}   # the rate is the entry; it is turned into dollars below
    elif form.get("annual_income_need") in (None, "") and form.get("current_earned_income") not in (None, ""):
        # the page's own rule when the need is blank: 80% of the salary (the usual replacement rate)
        form = {**form, "annual_income_need": round(0.8 * _num(form, "current_earned_income", "client"))}
    by_rate = form.get("annual_income_need") in (None, "") and form.get("withdrawal_rate_rule") not in (None, "")
    if by_rate:
        form = {**form, "annual_income_need": 0.0}   # replaced below, once the holdings are known
    for key in ("current_age", "retirement_age", "annual_income_need"):
        if form.get(key) in (None, ""):
            raise ValueError(f"client.{key} is required for the after-tax comparison"
                             + (" (or current_earned_income, from which 80% is taken, or withdrawal_rate_rule, "
                                "a share of the balance at retirement)" if key == "annual_income_need" else ""))
    form = {**form, "current_age": int(_num(form, "current_age", "client")), "retirement_age": int(_num(form, "retirement_age", "client")),
            "annual_income_need": _num(form, "annual_income_need", "client")}
    # evaluation ages below the client's age are dropped; a client past 90 is evaluated at their own age
    ages = [int(a) for a in (form.get("eval_ages") or [60, 70, 80, 90]) if int(a) >= form["current_age"]] or [max(90, form["current_age"])]
    client = {"current_age": form["current_age"], "retirement_age": form["retirement_age"],
              "annual_income_need": form["annual_income_need"], "eval_ages": ages,
              "filing_status": form.get("filing_status") or "SINGLE", "state": form.get("state_code") or "",
              "earned_income": form.get("current_earned_income") or 0.0}
    if form.get("inflation_assumption") is not None:
        client["inflation"] = form["inflation_assumption"]
    if form.get("risk_tolerance") not in (None, ""):
        try:
            client["risk_tolerance"] = max(1.0, min(10.0, float(form["risk_tolerance"])))
        except (TypeError, ValueError):
            raise ValueError("client.risk_tolerance must be a number from 1 (very cautious) to 10 (very aggressive)") from None
    client.update(_withdrawal_settings(form))
    if form.get("social_security_income"):  # yearly benefit in today's dollars; the engine taxes it by the IRS formula
        client.update(social_security=form["social_security_income"],
                      social_security_start_age=form.get("social_security_start_age") or 67)
    if form.get("other_retire_income"):  # treated as a taxable pension that starts at retirement
        client.update(pension=form["other_retire_income"], pension_start_age=form["retirement_age"])
    rows = payload.get("current_holdings") or []
    if not rows:
        raise ValueError("current_holdings is required")
    refuse_annuitised_sales(payload)
    current, by_id, account_of = [], {}, {}
    for n, row in enumerate(rows, 1):
        hid = row.get("holding_id") or f"h{n}"
        if row.get("current_market_value") is None:
            raise ValueError(f"holding {hid}: current_market_value is required")
        by_id[hid] = row
        current.append(_holding(row, hid, _num(row, "current_market_value", f"holding {hid}"), f"holding {hid}",
                                current=True))
        account_of[hid] = _account(current[-1])
    fee_now, fee_options = plan_fees(payload)   # the portfolio's advisory fee: None everywhere when none is entered
    if fee_now is not None:
        current = [{**spec, "plan_advisory": fee_now} for spec in current]
    if by_rate:
        client["annual_income_need"] = spending_from_rate(client, current, _num(form, "withdrawal_rate_rule", "client"))
    options = {}
    for k, option in enumerate(payload.get("proposed_options") or [], 1):
        name = option.get("option_name") or option.get("option_id") or f"Option {k}"
        if name in options:
            name = f"{name} ({k})"
        listed, plan = set(), []
        for n, row in enumerate(option.get("holdings") or [], 1):
            if row.get("proposed_value") is None:
                raise ValueError(f"{name}: every proposed holding needs proposed_value")
            value = _num(row, "proposed_value", f"{name} holding {n}")
            old = row.get("replaces")
            if old in by_id and not row.get("account_tax_wrapper") and by_id[old].get("account_tax_wrapper"):
                # a row that names the holding it replaces and says nothing about the account stays in that account
                # (otherwise an IRA holding would read as a sale into a taxable account: a full distribution)
                row = {**row, "account_tax_wrapper": by_id[old]["account_tax_wrapper"]}
            if (old in by_id and row.get("asset_class") == "COMMODITY" == by_id[old].get("asset_class")
                    and row.get("commodity") == by_id[old].get("commodity")):
                # the same metal: a row that leaves out the product or its tax terms (the page asks for them on the
                # current holding only) is the current product
                inherited = {key: by_id[old].get(key) for key in ("commodity_product", "commodity_tax_treatment")
                             if row.get(key) in (None, "") and by_id[old].get(key) not in (None, "")}
                row = {**row, **inherited}
            # the same holding only if the class AND the ticker match: AAPL -> NVDA is a sale and a purchase. An
            # annuity has no ticker, so one whose contract terms differ is a new contract: the old one is surrendered
            # and the new one bought inside the contract account (a 1035 exchange: no tax, the surrender charge applies)
            same = (old in by_id and row.get("asset_class") == by_id[old].get("asset_class")
                    and _ticker(row) == _ticker(by_id[old])
                    and str(row.get("transition_action") or "").upper() != "LIQUIDATE_AND_REBUY"
                    and not _new_contract(row, by_id[old]))
            if old in by_id:
                listed.add(old)
            if same and value > 0:
                spec = _holding(row, old, float(value), name)
                if _account(spec) != account_of[old]:
                    # the same holding in another account: sold and bought back there, paid from the old account
                    # (a traditional IRA -> Roth row is a conversion of the whole amount on day one)
                    plan.append({**_holding(row, f"{name[:12]}-new{n}", float(value), name), "funded_from": account_of[old]})
                else:  # same kind of holding: keep it (a part of it if the amount is lower)
                    kept = {**{k_: v for k_, v in spec.items() if k_ in _fees(row) or k_ == "id" or k_ == "value"}, "keep": old}
                    plan_ = row.get("roth_conversion") if row.get("roth_conversion") is not None else row.get("roth_conversion_bracket")
                    if plan_ not in (None, ""):  # a plan to convert it to a Roth over the years (or all at once)
                        kept["roth_conversion"] = _conversion(plan_, name, client)
                    plan.append(kept)
            elif value > 0:  # a different holding or a forced sale and rebuy: sell the old one, buy this
                plan.append(_holding(row, f"{name[:12]}-new{n}", float(value), name))
        plan += [{"id": hid, "keep": hid} for hid in by_id if hid not in listed]  # not mentioned: left as is
        if fee_options[k - 1] is not None:  # every row of the plan, kept ones too, pays the option's own fee
            plan = [{**spec, "plan_advisory": fee_options[k - 1]} for spec in plan]
        options[name] = plan
    return client, current, options


def screen_payload(payload: dict) -> tuple[dict, dict[str, str]]:
    """Check every proposed option on its own, so that one the projection refuses does not stop the others.

    Each option is converted and its day 1 built (projections/new/projection.py build_portfolio: the sales, the
    purchases, the account moves and the IRA contribution rules) by itself. Returns the payload with only the options
    that pass, in their order, and {option name: why it was refused}. The client and current holdings are checked
    too: a problem there is not an option's and still raises."""
    from server.tax_rates import _taxes
    _taxes()   # puts projections/new on the path
    from projection import build_portfolio, check_client
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    options = payload.get("proposed_options") or []
    if not options:
        return payload, {}
    client, current, _ = convert({**payload, "proposed_options": []})
    age = int(client["current_age"])
    kept, refused = [], {}
    for k, option in enumerate(options, 1):
        name = option.get("option_name") or option.get("option_id") or f"Option {k}"
        if not (option.get("option_name") or option.get("option_id")):
            option = {**option, "option_name": name}   # keeps its number when an earlier option is refused
        if name in refused:
            name = f"{name} ({k})"
        try:
            _, _, converted = convert({**payload, "proposed_options": [option]})
            for plan in converted.values():
                build_portfolio(current, plan, age, gross=False, client=check_client(dict(client)))
        except ValueError as error:
            # the engine names a proposed row "<first 12 letters of the option>-new<row>": say "Row <row>" instead
            label = next(iter(convert_names({**payload, "proposed_options": [option]})), name)
            refused[name] = re.sub(rf"^{re.escape(label[:12])}-new(\d+): ", r"Row \1: ", str(error))
            continue
        kept.append(option)
    return {**payload, "proposed_options": kept}, refused


def convert_names(payload: dict) -> list[str]:
    """The names convert() gives the proposed options (the option name, else its id, else Option k)."""
    return [o.get("option_name") or o.get("option_id") or f"Option {k}" for k, o in enumerate(payload.get("proposed_options") or [], 1)]


def refused_message(refused: dict[str, str]) -> str:
    """One sentence per refused option, for an answer that has nothing left to compare."""
    return "No proposal could be compared. " + " ".join(f"{name}: {why}" for name, why in refused.items())


def verdict(result: dict, day1_notes: list[str], current_age: int | None = None, sold: dict[str, set] | None = None) -> dict:
    """One verdict per option and scenario from a monte_carlo_options result.

    `ahead` = share of simulations in which the option ends ahead of the current portfolio, averaged over the
    evaluation ages after the current age (the day-one snapshot says nothing). `lasts ok` = its money lasts at least
    as often as the current portfolio's, within 2 points.
      Switch            ahead >= 65% and lasts ok
      Leans switch      ahead > 50% (below 65%) and lasts ok
      Leans keep        ahead 35% to 50%, or ahead more often but the money runs out more often
      Keep              ahead <= 35%
      Needs cost basis  would be Switch, but it sells a holding whose cost basis is missing, so the tax on that sale is
                        understated. `sold` = {option name: ids of the holdings it sells on day one}; without it any
                        missing basis holds back."""
    ci_lasts = result["CI"]["prob_money_lasts"]
    no_basis = {n.split(":", 1)[0] for n in day1_notes if "no cost basis" in n}
    out = {}
    for name, o in result["options"].items():
        ages = {a: v for a, v in o["ages"].items() if current_age is None or int(a) > current_age} or o["ages"]
        ahead = sum(v["prob_ahead_of_ci"] for v in ages.values()) / len(ages)
        lasts = o["prob_money_lasts"]
        lasts_ok = lasts >= ci_lasts - 0.02
        gain = sum(v["pi_minus_ci"]["median"] for v in ages.values()) / len(ages)
        reasons = [f"Ahead of the current portfolio in {ahead:.0%} of simulated markets (average of the ages checked).",
                   f"The money lasts in {lasts:.0%} of them (current portfolio: {ci_lasts:.0%}).",
                   f"Middle difference after tax: {'-' if gain < 0 else '+'}${abs(gain):,.0f}."]
        if ahead <= KEEP_AT:
            label = KEEP
        elif not lasts_ok:
            label = LEANS_KEEP
            reasons.append("It is ahead often, but the money runs out more often than with the current portfolio.")
        elif ahead >= SWITCH_AT:
            label = SWITCH
            if no_basis and (sold is None or no_basis & sold.get(name, set())):
                label = NEEDS_BASIS
                reasons.append("A cost basis is missing on a holding this option sells, so the tax on selling is understated. Enter it to firm this up.")
        elif ahead > LEAN_AT:
            label = LEANS_SWITCH
            reasons.append(f"That is ahead more often than not, but under the {SWITCH_AT:.0%} needed for a firm \"switch\": "
                           "the result depends on how markets turn out.")
        else:
            label = LEANS_KEEP
            reasons.append(f"That is ahead in half or fewer, but above the {KEEP_AT:.0%} that would make it a firm \"don’t switch\": "
                           "the result depends on how markets turn out.")
        out[name] = {"verdict": label, "prob_ahead": ahead, "prob_lasts": lasts, "typical_gain": gain, "reasons": reasons}
    return out


def overall_verdict(marks: dict[str, str], central: str = "Base") -> str:
    """One verdict from the verdict in each scenario: the shared one when they agree; otherwise the central (Base)
    scenario's, softened to a lean because the scenarios disagree (with no Base, the more common direction)."""
    distinct = set(marks.values())
    if len(distinct) == 1:
        return distinct.pop()
    soften = {SWITCH: LEANS_SWITCH, KEEP: LEANS_KEEP}
    if central in marks:
        return soften.get(marks[central], marks[central])
    switching = sum(1 if m in (SWITCH, LEANS_SWITCH, NEEDS_BASIS) else -1 for m in marks.values())
    return LEANS_SWITCH if switching > 0 else LEANS_KEEP
