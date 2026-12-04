"""Asset types, accounts, holding variables, the yearly formula per asset, and withdrawals."""
from __future__ import annotations
from dataclasses import dataclass
from taxes import PENALTY_FREE_AGE, Income

# asset_type -> scenario class. The yearly formula for each class is in grow().
ASSET_TYPES = {
    "STOCK": "EQUITY", "MUTUAL_FUND": "EQUITY", "ETF": "EQUITY", "VARIABLE_ANNUITY": "EQUITY",
    "CHECKING": "CASH", "SAVINGS": "CASH", "MONEY_MARKET": "CASH", "CD": "CD",
    "TREASURY_BOND": "BOND", "CORPORATE_BOND": "BOND", "MUNICIPAL_BOND": "BOND", "BOND_FUND": "BOND",
    "FIXED_ANNUITY": "FIXED_ANNUITY", "INCOME_ANNUITY": "INCOME_ANNUITY",
    "WHOLE_LIFE": "INSURANCE", "TERM_LIFE": "TERM_LIFE",
    "REAL_ESTATE": "REAL_ESTATE", "GOLD": "GOLD", "CRYPTO": "CRYPTO", "OTHER": "OTHER",
}
CONTRACT_TYPES = {"FIXED_ANNUITY", "VARIABLE_ANNUITY", "INCOME_ANNUITY", "WHOLE_LIFE", "TERM_LIFE"}
NOT_LIQUID = {"INCOME_ANNUITY", "TERM_LIFE"}  # no cash value: never withdrawn, not counted as wealth
CONTRACT_RATE_CLASSES = {"CD", "INCOME_ANNUITY", "TERM_LIFE"}  # the scenario's class rate is not applied
# Account names -> the two tax treatments that matter here.
ACCOUNTS = {
    "TAXABLE": "TAXABLE", "BROKERAGE": "TAXABLE", "BANK": "TAXABLE",
    "TRAD_IRA": "TRAD_IRA", "TRADITIONAL_IRA": "TRAD_IRA", "401K": "TRAD_IRA", "403B": "TRAD_IRA",
    "457B": "TRAD_IRA", "SEP_IRA": "TRAD_IRA", "SIMPLE_IRA": "TRAD_IRA", "ROLLOVER_IRA": "TRAD_IRA",
    "ROTH_IRA": "ROTH_IRA", "ROTH_401K": "ROTH_IRA",
}
# Money moves between these pools. CONTRACT = annuity / life-insurance contracts held outside an IRA.
POOLS = ("TAXABLE", "TRAD_IRA", "ROTH_IRA", "CONTRACT")
HOLDING_DEFAULTS = {
    "id": None,  # unique id, e.g. "h1"
    "name": "",
    "asset_type": None,  # key of ASSET_TYPES
    "account": "TAXABLE",  # key of ACCOUNTS
    "value": None,  # market value / cash value / premium paid, $ (PI "keep": default = all of it)
    "cost_basis": None,  # after-tax money put in; None = equal to value (no gain)
    "expected_return": 0.0,  # yearly price change, or credited rate for annuities / whole life
    "return_adjustment": 0.0,  # added to the scenario class rate (e.g. +0.01 for a growth fund)
    "income_yield": 0.0,  # yearly dividend / coupon / APY / net rent, reinvested
    "qualified_dividends": True,  # False: dividends taxed as ordinary income (e.g. REITs, bond funds)
    "expense_ratio": 0.0,  # yearly, decimal
    "advisory_fee": 0.0,  # yearly, decimal
    "plan_advisory": None,  # the whole portfolio's advisory fee (backtest/advisory.plan_fee), repeated on each holding
    "contract_fee": 0.0,  # yearly M&E + rider fees for annuities, decimal
    "exit_fee_pct": 0.0,  # charged on the amount sold (redemption fee, exit clause)
    "surrender_schedule": [],  # surrender charge by contract year, e.g. [0.07, 0.06, ...]
    "contract_year": 1,  # current contract year (1 = first year)
    "free_withdrawal_pct": 0.10,  # yearly withdrawal free of surrender charge
    "purchase_fee_pct": 0.0,  # front load / commission on a purchase, decimal
    "transaction_fee": 0.0,  # flat $ per trade
    "short_term_gain": False,  # True: a sale gain is taxed as ordinary income
    # how a sale gain is taxed, when the product says so (GAIN_TREATMENTS); None = by asset type: gold is a
    # collectible, everything else a standard capital gain
    "gain_treatment": None,
    # "ETF" or "MUTUAL_FUND" when the holding is a fund share class projected by what it holds (a bond fund as
    # BOND_FUND, a money market fund as MONEY_MARKET, a gold trust as GOLD): the history replay still uses the fund's
    # own returns (backtest/switch.py); the projection itself does not read this
    "fund": None,
    "maturity_years": 0.0,  # CD: years left to maturity
    "early_withdrawal_months": 0.0,  # CD: penalty = this many months of interest
    "muni_in_state": True,  # municipal bond from the client's state: no state tax on its interest
    "payout_rate": 0.0,  # income annuity: yearly payment / premium
    "payout_start_age": None,  # income annuity: None = already paying
    "cola": 0.0,  # income annuity: yearly increase of the payment
    "exclusion_years": None,  # income annuity: years over which the premium comes back tax-free
    "annual_premium": 0.0,  # whole / term life premium, $ per year
    "premium_years": 0,  # premiums still to pay
    "cost_of_insurance": 0.0,  # whole life: $ per year taken from the cash value
    "death_benefit": 0.0,  # reported separately, never added to wealth
    "term_years": 0,  # term life: years of cover left
    "keep": None,  # PI only: id of the CI holding kept
    "funded_from": None,  # PI only: pool that pays for a new purchase (POOLS)
    # PI only, on a kept TRAD_IRA holding: {"years": N, "bracket": 0.22 or None}. Each year for N years, money is
    # moved to a Roth twin of the holding: up to the top of that federal bracket (after the year's other income),
    # or with bracket None, the whole holding in equal parts. The tax is ordinary income that year.
    "roth_conversion": None,
}
# Withdrawal order. Tiers: taxable first, then tax-deferred (traditional IRAs and non-qualified contracts), Roth last.
# Within a tier: cash, then whichever side of the stock/bond mix is overweight against the age target, then the
# underweight side, then annuities; life-insurance cash value is the very last thing touched anywhere.
WITHDRAWAL_ORDER = {"TAXABLE": 0, "TRAD_IRA": 1, "CONTRACT": 1, "ROTH_IRA": 2}
GROWTH_CLASSES = {"EQUITY", "GOLD", "CRYPTO", "REAL_ESTATE", "OTHER"}      # the "stocks" side of the mix
DEFENSIVE_CLASSES = {"BOND", "CASH", "CD", "FIXED_ANNUITY"}               # the "bonds" side
CLASS_ORDER = {"BOND": 0, "EQUITY": 0, "OTHER": 1, "GOLD": 1, "CRYPTO": 1, "REAL_ESTATE": 2}  # inside a side
MIX_BAND = 0.15   # a side is overweight when its share is more than this far above the age target (recommend/ uses the same)
# A commodity product's tax treatment on sale (the same three as taxes.commodity_sale_income and the history backtest):
# a physically backed metal trust is a collectible (at most 28%), a share or note a standard capital gain, and a
# futures contract under Section 1256 is taxed 60% long term and 40% short term whatever the holding period.
GAIN_TREATMENTS = ("collectibles", "standard_capital", "section_1256")

def gain_income(spec: dict, kind: str, gain: float, years_held: int = 0) -> Income:
    """The tax items of a gain (or, when negative, a capital loss) realised on a taxable holding. `short_term_gain`
    says the holding was bought within the last year: that makes a sale in the first projection year short term
    (ordinary income). From the second year on it has been held more than a year, so the gain is long term."""
    short_term = bool(spec["short_term_gain"]) and years_held < 1
    treatment = spec.get("gain_treatment")
    if treatment is None:   # by asset type, as before: gold is a collectible whatever the holding period
        if kind == "GOLD":
            return Income(collectibles=gain, nii=gain)
        if gain > 0 and short_term:
            return Income(ordinary=gain, nii=gain)
        return Income(ltcg=gain, nii=gain)
    if gain <= 0:  # a loss: a collectible's offsets collectible gains first, the others' are capital losses
        return Income(collectibles=gain, nii=gain) if treatment == "collectibles" else Income(ltcg=gain, nii=gain)
    if treatment == "section_1256":
        return Income(ordinary=0.4 * gain, ltcg=0.6 * gain, nii=gain)
    if short_term:
        return Income(ordinary=gain, nii=gain)
    return Income(collectibles=gain, nii=gain) if treatment == "collectibles" else Income(ltcg=gain, nii=gain)

def target_equity_share(age: int, tolerance: float | None = 5) -> float:
    """A plain age rule for the stocks side of the mix: 110 minus age, tilted 2 points for every step of risk
    tolerance (1..10) away from the middle, kept between 30% and 80%."""
    return min(0.80, max(0.30, (110 - age) / 100 + 0.02 * (float(tolerance or 5) - 5)))

def normalise(raw: dict, *, proposed: bool = False) -> dict:
    """Fill defaults, check the values, return a clean holding spec."""
    if not isinstance(raw, dict):
        raise ValueError("Each holding must be a dict")
    unknown = set(raw) - set(HOLDING_DEFAULTS)
    if unknown:
        raise ValueError(f"Holding {raw.get('id')!r}: unknown keys {sorted(unknown)}")
    spec = {**HOLDING_DEFAULTS, **{k: v for k, v in raw.items() if v is not None}}
    if not spec["id"]:
        raise ValueError("Every holding needs an id")
    if spec["keep"] is not None:
        if not proposed:
            raise ValueError(f"{spec['id']}: 'keep' is only for proposed holdings")
        return spec  # completed later from the kept CI holding
    spec["asset_type"] = str(spec["asset_type"] or "").upper()
    if spec["asset_type"] not in ASSET_TYPES:
        raise ValueError(f"{spec['id']}: asset_type must be one of {sorted(ASSET_TYPES)}")
    account = str(spec["account"]).upper()
    if account not in ACCOUNTS:
        raise ValueError(f"{spec['id']}: account must be one of {sorted(ACCOUNTS)}")
    spec["account"] = ACCOUNTS[account]
    if spec["value"] is None or spec["value"] < 0:
        raise ValueError(f"{spec['id']}: value must be given and not negative")
    for key in ("expense_ratio", "advisory_fee", "contract_fee", "exit_fee_pct", "purchase_fee_pct",
                "free_withdrawal_pct", "payout_rate"):
        if not 0 <= spec[key] <= 1:
            raise ValueError(f"{spec['id']}: {key} must be a decimal between 0 and 1")
    if any(not 0 <= x <= 1 for x in spec["surrender_schedule"]):
        raise ValueError(f"{spec['id']}: surrender_schedule entries must be decimals between 0 and 1")
    if spec["gain_treatment"] is not None and spec["gain_treatment"] not in GAIN_TREATMENTS:
        raise ValueError(f"{spec['id']}: gain_treatment must be one of {GAIN_TREATMENTS}")
    if spec["funded_from"] is not None:
        spec["funded_from"] = str(spec["funded_from"]).upper()
        if spec["funded_from"] not in POOLS:
            raise ValueError(f"{spec['id']}: funded_from must be one of {POOLS}")
    if spec["asset_type"] == "TERM_LIFE":
        spec["value"] = 0.0
    if spec["roth_conversion"] is not None:
        spec["roth_conversion"] = check_conversion(spec["id"], spec["roth_conversion"], spec["account"])
    return spec


def check_conversion(hid: str, plan, account: str) -> dict:
    if account != "TRAD_IRA":
        raise ValueError(f"{hid}: roth_conversion is only for a traditional IRA holding")
    if not isinstance(plan, dict) or set(plan) - {"years", "bracket"}:
        raise ValueError(f"{hid}: roth_conversion must be {{'years': N, 'bracket': rate or null}}")
    years = plan.get("years")
    if not isinstance(years, int) or isinstance(years, bool) or not 1 <= years <= 60:
        raise ValueError(f"{hid}: roth_conversion years must be a whole number from 1 to 60")
    bracket = plan.get("bracket")
    if bracket is not None and not (isinstance(bracket, (int, float)) and 0 < bracket < 1):
        raise ValueError(f"{hid}: roth_conversion bracket must be a federal rate such as 0.22, or null")
    return {"years": years, "bracket": None if bracket is None else float(bracket)}

def pool_of(spec: dict) -> str:
    if spec["account"] in ("TRAD_IRA", "ROTH_IRA"):
        return spec["account"]
    return "CONTRACT" if spec["asset_type"] in CONTRACT_TYPES else "TAXABLE"

@dataclass
class Position:
    """A holding during the projection: its spec plus the values that change every year."""
    spec: dict
    value: float
    basis: float
    contract_year: int = 1
    years_held: int = 0
    premiums_left: int = 0
    term_left: int = 0
    death_benefit: float = 0.0
    year_start_value: float = 0.0
    withdrawn_this_year: float = 0.0
    excluded_per_year: float | None = None   # an income annuity's tax-free part of each payment, set at the first one

    @property
    def pool(self) -> str:
        return pool_of(self.spec)

    @property
    def kind(self) -> str:
        return self.spec["asset_type"]

    @property
    def liquid(self) -> bool:
        return self.kind not in NOT_LIQUID

def new_position(spec: dict, value: float, basis: float) -> Position:
    return Position(spec, value, basis, int(spec["contract_year"]), 0, int(spec["premium_years"]),
                    int(spec["term_years"]), float(spec["death_benefit"]))

def scenario_rate(spec: dict, scenario: dict, year: int = 0) -> float:
    """The holding's rate in this scenario: by id, then asset_type, then class (+ adjustment), then its own.

    A scenario may also give `paths`: {key: [rate for year 0, year 1, ...]}. A path replaces that key's rate
    in the given year (the last value repeats), which is how bad years are placed at chosen times."""
    rates = dict(scenario.get("rates") or {})
    for key, path in (scenario.get("paths") or {}).items():
        rates[key] = path[min(year, len(path) - 1)]
    cls = ASSET_TYPES[spec["asset_type"]]
    if spec["id"] in rates:
        return float(rates[spec["id"]])
    if spec["asset_type"] in ("STOCK", "CRYPTO") and spec["name"]:  # its own price history (server/history_mc.py)
        own = f"{spec['asset_type']}:{str(spec['name']).strip().upper()}"
        if own in rates:
            return float(rates[own]) + spec["return_adjustment"]
    if spec["asset_type"] in rates:
        return float(rates[spec["asset_type"]]) + spec["return_adjustment"]
    if cls in rates and cls not in CONTRACT_RATE_CLASSES and rates[cls] is not None:
        return float(rates[cls]) + spec["return_adjustment"]
    own = spec["income_yield"] if cls in ("CASH", "CD") else spec["expected_return"]
    return own + spec["return_adjustment"]

def surrender_rate(p: Position) -> float:
    schedule = p.spec["surrender_schedule"]
    return schedule[p.contract_year - 1] if 0 < p.contract_year <= len(schedule) else 0.0

def grow(p: Position, rate: float, gross: bool) -> tuple[Income, float, float]:
    """Apply one year of the asset's formula. Returns (taxable investment income, gross gain, net gain).

    V = value at the start of the year, r = scenario rate, y = income_yield, fees = ER + advisory + contract:
      EQUITY / REAL_ESTATE / GOLD / CRYPTO / OTHER / BOND:  V' = V (1 + r + y - fees)
      CASH / CD:                                            V' = V (1 + r - fees)  (r is the APY)
      FIXED_ANNUITY:                                        V' = V (1 + r - fees)  (r is the credited rate)
      WHOLE_LIFE:                                           V' = (V + premium)(1 + r) - cost_of_insurance
      INCOME_ANNUITY, TERM_LIFE:                            no balance (they pay income / cover only)
    Income (y, or r for CASH/CD) is reinvested; in a taxable account it is taxed that year.
    """
    s, v, cls = p.spec, p.value, ASSET_TYPES[p.kind]
    income = Income()
    fees = 0.0 if gross else s["expense_ratio"] + s["advisory_fee"] + s["contract_fee"]
    if p.kind in NOT_LIQUID:
        return income, 0.0, 0.0
    if p.kind == "WHOLE_LIFE":
        premium = s["annual_premium"] if p.premiums_left > 0 else 0.0
        p.premiums_left -= premium > 0
        p.basis += premium
        grown = (v + premium) * (1 + rate)
        p.value = max(0.0, grown - (0.0 if gross else s["cost_of_insurance"]))
        return income, grown - v - premium, p.value - v - premium
    price, yield_ = (0.0, rate) if cls in ("CASH", "CD", "FIXED_ANNUITY") else (rate, s["income_yield"])
    earned = v * yield_
    gross_gain = v * (price + yield_)
    p.value = max(0.0, v * (1 + price + yield_ - fees))
    if gross or p.pool != "TAXABLE" or earned <= 0:
        return income, gross_gain, p.value - v
    # reinvested income has already been taxed. The fees came out of it, so only what is left adds to the basis:
    # otherwise the basis climbs above the value and the fees turn into a deductible capital loss.
    p.basis += max(0.0, earned - v * fees)
    if p.kind == "MUNICIPAL_BOND":
        income.state_only = 0.0 if s["muni_in_state"] else earned
    elif p.kind == "TREASURY_BOND":
        income.ordinary = income.state_exempt = income.nii = earned
    elif cls in ("EQUITY", "OTHER") and s["qualified_dividends"]:
        income.qualified_div = income.nii = earned
    else:
        income.ordinary = income.nii = earned
    return income, gross_gain, p.value - v

def take(p: Position, amount: float, age: int, gross: bool, *, inside_pool: bool = False) -> tuple[float, Income, float]:
    """Remove `amount` of value from a position. Returns (cash received, taxable income, charges paid).

    inside_pool=True: the money stays in the same account type (a sale inside an IRA, a 1035 exchange), so
    only taxable-account gains are taxed; leaving the account is taxed when it is spent or moved.
    """
    amount = min(amount, p.value)
    if amount <= 0:
        return 0.0, Income(), 0.0
    s, income = p.spec, Income()
    share = amount / p.value
    basis_out = p.basis * share
    charge = 0.0
    if not gross:
        charge += amount * s["exit_fee_pct"]
        if s["surrender_schedule"]:
            # the yearly free withdrawal is never charged, also when the whole contract is surrendered or exchanged
            # (the same rule as the history backtest, backtest/annuity_terms.surrender_charge)
            free = max(0.0, s["free_withdrawal_pct"] * p.year_start_value - p.withdrawn_this_year)
            charge += surrender_rate(p) * max(0.0, amount - free)
        if p.kind == "CD" and p.years_held < s["maturity_years"]:
            charge += amount * s["income_yield"] * s["early_withdrawal_months"] / 12
        if inside_pool:
            charge += s["transaction_fee"]
        charge = min(charge, amount)
        early = age < PENALTY_FREE_AGE
        if p.pool == "TAXABLE":
            gain = amount - charge - basis_out  # the exit charge (a CDSC, redemption fee) lowers the amount realised
            if gain:  # a loss is set against the year's gains, then $3,000 of ordinary income, then carried
                income = gain_income(s, p.kind, gain, p.years_held)
        elif not inside_pool:
            if p.pool == "TRAD_IRA":
                income.ordinary = amount
                income.penalty_base = amount if early else 0.0
            elif p.pool == "ROTH_IRA":
                earnings = max(0.0, amount - p.basis) if early else 0.0
                basis_out = min(amount, p.basis)
                income.ordinary = income.penalty_base = earnings
            elif p.kind == "WHOLE_LIFE":  # basis comes out first
                basis_out = min(amount, p.basis)
                income.ordinary = amount - basis_out
            else:  # non-qualified annuity: gains come out first
                gain = min(amount, max(0.0, p.value - p.basis))
                basis_out = amount - gain
                income.ordinary = income.nii = gain
                income.penalty_base = gain if early else 0.0
    if p.kind == "WHOLE_LIFE" and p.value:
        p.death_benefit *= 1 - share
    p.value -= amount
    p.basis = max(0.0, p.basis - basis_out)
    p.withdrawn_this_year += amount
    return amount - charge, income, charge

def growth_share(positions: list) -> float | None:
    """The stocks side (equity, gold, crypto, real estate, other) as a share of the liquid investments, cash and
    annuities included; None when there is nothing to weigh."""
    total = growth = 0.0
    for p in positions:
        cls = ASSET_TYPES[p.kind]
        if not p.liquid or p.value <= 0 or cls not in GROWTH_CLASSES | DEFENSIVE_CLASSES:
            continue
        total += p.value
        growth += p.value if cls in GROWTH_CLASSES else 0.0
    return growth / total if total > 0 else None

def withdrawal_order(positions: list, age: int, *, tolerance: float | None = 5, reserve: float = 0.0, capped: bool = True):
    """(key, cap): the key sorts `positions` into the order money is taken out at this age, and cap(p) is the most a
    position gives up in this pass.
      1. taxable accounts, 2. tax-deferred (traditional IRAs and non-qualified contracts), 3. Roth, and life-insurance
         cash value after everything;
      inside each tier: cash, CDs, then the side of the stock/bond mix that is overweight against the age target
      (110 minus age tilted by risk tolerance, 30%..80% in stocks, with a band of MIX_BAND either way), then an
      annuity's charge-free yearly allowance, then the other side, then annuities. Selling the overweight side first
      is a rebalance paid for by the spending the client needs anyway; inside the band bonds go before stocks, the
      classic order that keeps the growth assets compounding.
    With capped=True, cash below `reserve` (a liquidity reserve, taxable cash first) and annuity money beyond the
    free allowance are held back; the caller makes a second, uncapped pass when that is not enough."""
    share, target = growth_share(positions), target_equity_share(age, tolerance)
    stocks_heavy = share is not None and share > target + MIX_BAND
    protected, left = {}, (reserve if capped else 0.0)
    for p in sorted((p for p in positions if ASSET_TYPES[p.kind] == "CASH" and p.value > 0), key=lambda p: WITHDRAWAL_ORDER[p.pool]):
        protected[id(p)] = min(p.value, left)
        left -= protected[id(p)]

    def free_room(p: Position) -> float:
        """An annuity's withdrawal this year that carries no surrender charge, while a charge is in force."""
        if not (p.kind in ("FIXED_ANNUITY", "VARIABLE_ANNUITY") and surrender_rate(p) > 0 and age >= PENALTY_FREE_AGE):
            return 0.0
        return max(0.0, p.spec["free_withdrawal_pct"] * p.year_start_value - p.withdrawn_this_year)

    def key(p: Position) -> tuple:
        if p.kind == "WHOLE_LIFE":
            return (9, 0, 0)
        cls = ASSET_TYPES[p.kind]
        if cls == "CASH":
            rank = 0
        elif cls == "CD":
            rank = 1
        elif p.kind in ("FIXED_ANNUITY", "VARIABLE_ANNUITY"):
            rank = 2.5 if capped and free_room(p) > 0 else 4
        elif (cls in GROWTH_CLASSES) == stocks_heavy:
            rank = 2   # the overweight side (bonds, when stocks are not overweight)
        else:
            rank = 3   # the other side
        return (WITHDRAWAL_ORDER[p.pool], rank, CLASS_ORDER.get(cls, 1))

    def cap(p: Position) -> float:
        if not capped:
            return float("inf")
        if id(p) in protected:
            return max(0.0, p.value - protected[id(p)])
        if p.kind in ("FIXED_ANNUITY", "VARIABLE_ANNUITY") and surrender_rate(p) > 0:
            return free_room(p)
        return float("inf")
    return key, cap
