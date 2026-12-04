"""Candidate moves. A move sells some or all of one current holding and buys a plain, low-cost index fund in the
same account (or, for money held in an annuity, in a taxable account). Nothing is invented: a move changes only the
fee, the mix or the concentration, so the engine's own taxes and exit charges decide whether it pays.

A move is {"key", "name", "kind", "holding", "label", "amount", "new"}; `new` is the engine spec that is bought."""
from __future__ import annotations

from . import config as K
from assets import CONTRACT_TYPES, ASSET_TYPES, NOT_LIQUID, normalise, pool_of, target_equity_share  # noqa: F401

EQUITY_COPY, BOND_COPY = "EQUITY_COPY", "BOND_COPY"
LOW_COST_TYPES = {"MUTUAL_FUND": "ETF", "ETF": "ETF", "VARIABLE_ANNUITY": "ETF", "BOND_FUND": "BOND_FUND"}
CONCENTRATION_TYPES = {"STOCK": "ETF", "CRYPTO": "ETF", "GOLD": "ETF", "REAL_ESTATE": "ETF", "CORPORATE_BOND": "BOND_FUND"}


def _index_fund(source: dict, asset_type: str, *, keep_yield: bool) -> dict:
    """The low-cost fund bought. The equity one is named SP500_INDEX so its return, volatility and drawdown are
    measured from the S&P 500 history (scoring/asset_stats.py)."""
    equity = asset_type == "ETF"
    spec = {"id": f"rec-{source['id']}", "name": "SP500_INDEX" if equity else "Low-cost bond fund",
            "asset_type": asset_type, "account": source["account"], "funded_from": pool_of(source),
            "expense_ratio": K.LOW_COST_EXPENSE["EQUITY" if equity else "BOND"],
            "advisory_fee": source["advisory_fee"],
            "plan_advisory": source.get("plan_advisory"),
            "income_yield": source["income_yield"] if keep_yield else (0.013 if equity else 0.04)}
    return spec


def _share_gain(spec: dict) -> float:
    basis = spec["value"] if spec["cost_basis"] is None else spec["cost_basis"]
    return max(0.0, spec["value"] - basis) / spec["value"] if spec["value"] else 0.0


SHORT = {"LOW_COST": "Cheaper copy of", "TRIM": "Trim", "REBALANCE": "Rebalance", "CONVERT": "Roth conversion of"}


# A holding with no ticker is named by its asset class code; this is the code in words, for the text an advisor reads.
CODE_NAMES = {"SP500_INDEX": "S&P 500 index", "DJIA_INDEX": "Dow Jones index", "NASDAQ_INDEX": "Nasdaq Composite index",
              "RUSSELL2000_INDEX": "Russell 2000 index", "MONEY_MARKET": "money market", "BOND_FUND": "bond fund",
              "MUTUAL_FUND": "mutual fund", "ETF": "ETF", "REIT": "REIT", "CRYPTO": "crypto",
              "INDIVIDUAL_STOCK": "stock", "FIXED_ANNUITY": "fixed annuity", "INDEXED_ANNUITY": "indexed annuity"}


def plain_name(source: dict) -> str:
    """A holding's name for a sentence: its ticker, or its asset class in words (never a code such as SP500_INDEX)."""
    name = source.get("name")
    if name in CODE_NAMES:
        return CODE_NAMES[name]
    if not name or name == source["asset_type"]:
        return CODE_NAMES.get(source["asset_type"], source["asset_type"].replace("_", " ").lower())
    return name


def _make(kind: str, source: dict, amount: float, asset_type: str, label: str, *, keep_yield: bool) -> dict:
    shown = plain_name(source)
    return {"key": f"{kind}:{source['id']}", "name": f"{SHORT[kind]} {shown} ({source['id']})", "kind": kind,
            "holding": source["id"], "label": label,
            "amount": amount, "new": _index_fund(source, asset_type, keep_yield=keep_yield)}


def generate(client: dict, current: list[dict]) -> list[dict]:
    """Every sensible single move for this client's holdings, each on a different holding or of a different kind."""
    specs = [normalise(h) for h in current]
    specs = [s for s in specs if s["value"] > 0 and s["asset_type"] not in NOT_LIQUID]
    total = sum(s["value"] for s in specs)
    if total <= 0:
        return []
    moves, used = [], set()
    name = plain_name
    # 1. a cheaper copy of the same holding
    for s in specs:
        cost = s["expense_ratio"] + s["contract_fee"]
        if s["asset_type"] in LOW_COST_TYPES and cost >= K.HIGH_COST and s["value"] >= K.MIN_MOVE_VALUE:
            into = LOW_COST_TYPES[s["asset_type"]]
            moves.append(_make("LOW_COST", s, s["value"], into,
                               f"Swap {name(s)} (${s['value']:,.0f}) for a low-cost index "
                               f"{'fund' if into == 'ETF' else 'bond fund'}: fees drop from {cost:.2%} to "
                               f"{K.LOW_COST_EXPENSE['EQUITY' if into == 'ETF' else 'BOND']:.2%} a year", keep_yield=True))
            used.add(s["id"])
    # 2. trim one big undiversified holding
    for s in specs:
        share = s["value"] / total
        if s["asset_type"] in CONCENTRATION_TYPES and share > K.CONCENTRATED_ABOVE and s["id"] not in used:
            amount = (share - K.TRIM_TO) * total
            if amount >= K.MIN_MOVE_VALUE:
                into = CONCENTRATION_TYPES[s["asset_type"]]
                moves.append(_make("TRIM", s, min(amount, s["value"]), into,
                                   f"Sell ${min(amount, s['value']):,.0f} of {name(s)} so it is {K.TRIM_TO:.0%} of the "
                                   f"portfolio instead of {share:.0%}, and put that money in a low-cost index "
                                   f"{'fund' if into == 'ETF' else 'bond fund'} (less riding on one investment)", keep_yield=False))
                used.add(s["id"])
    # 3. bring the stock/bond mix toward an age-based target
    equity = sum(s["value"] for s in specs if ASSET_TYPES[s["asset_type"]] == "EQUITY")
    share, target = equity / total, target_equity_share(client["current_age"], client.get("risk_tolerance"))
    sheltered = lambda s: 0 if s["account"] in ("TRAD_IRA", "ROTH_IRA") else 1  # noqa: E731
    if share > target + K.EQUITY_TOLERANCE:
        pool = [s for s in specs if ASSET_TYPES[s["asset_type"]] == "EQUITY" and s["id"] not in used
                and s["asset_type"] != "VARIABLE_ANNUITY"]
        if pool:
            s = min(pool, key=lambda s: (sheltered(s), _share_gain(s), -s["value"]))
            amount = min(s["value"], (share - target) * total)
            if amount >= K.MIN_MOVE_VALUE:
                moves.append(_make("REBALANCE", s, amount, "BOND_FUND",
                                   f"Move ${amount:,.0f} of {name(s)} into a bond fund, so stocks are about {target:.0%} of the "
                                   f"portfolio instead of {share:.0%} (a common rule of thumb at age {client['current_age']})", keep_yield=False))
    elif share < target - K.EQUITY_TOLERANCE:
        pool = [s for s in specs if ASSET_TYPES[s["asset_type"]] in ("BOND", "CASH") and s["asset_type"] != "CD"
                and s["id"] not in used]
        if pool:
            s = min(pool, key=lambda s: (sheltered(s), _share_gain(s), -s["value"]))
            amount = min(s["value"], (target - share) * total)
            if amount >= K.MIN_MOVE_VALUE:
                moves.append(_make("REBALANCE", s, amount, "ETF",
                                   f"Move ${amount:,.0f} of {name(s)} into a low-cost stock index fund, so stocks are about "
                                   f"{target:.0%} of the portfolio instead of {share:.0%} (a common rule of thumb at age "
                                   f"{client['current_age']})", keep_yield=False))
    # 4. convert a traditional IRA to a Roth over the years, filling one federal bracket each year
    years = max(1, min(60, max(90, *client.get("eval_ages", [90])) - int(client["current_age"])))
    for s in specs:
        if s["account"] == "TRAD_IRA" and s["asset_type"] not in CONTRACT_TYPES and s["value"] >= K.MIN_MOVE_VALUE:
            for bracket in K.CONVERSION_BRACKETS:
                moves.append({"key": f"CONVERT:{s['id']}:{bracket:.2f}", "kind": "CONVERT", "holding": s["id"], "amount": 0.0,
                              "name": f"{SHORT['CONVERT']} {name(s)} within the {bracket:.0%} bracket ({s['id']})",
                              "label": f"Convert {name(s)} to a Roth IRA over the years, each year up to the top of the "
                                       f"{bracket:.0%} federal bracket after the year's other income (tax paid from cash "
                                       f"and taxable holdings; no RMDs on the Roth money)",
                              "new": None, "conversion": {"years": years, "bracket": bracket}})
    return moves


def plan(current: list[dict], moves: list[dict]) -> list[dict]:
    """The proposed portfolio (projections/new format) that applies `moves` and keeps every other holding.
    A second move on a holding that is already moved is skipped."""
    by_holding, taken = {}, set()
    for m in moves:
        if m["holding"] not in taken:
            taken.add(m["holding"])
            by_holding[m["holding"]] = m
    out = []
    for h in current:
        m = by_holding.get(h["id"])
        if m is None:
            out.append({"id": h["id"], "keep": h["id"]})
            continue
        if m["kind"] == "CONVERT":
            out.append({"id": h["id"], "keep": h["id"], "roth_conversion": m["conversion"]})
            continue
        left = float(h["value"]) - m["amount"]
        if left > 0.005 * float(h["value"]):
            out.append({"id": h["id"], "keep": h["id"], "value": left})
        out.append({**m["new"], "value": m["amount"]})
    return out
