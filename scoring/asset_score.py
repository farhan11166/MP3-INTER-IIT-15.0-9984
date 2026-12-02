"""The 0-100 score of one holding. It depends on the holding's own details, not only its asset class:

    return after cost 25    scenario price return + income - yearly costs
    risk 25                 volatility 12.5 + worst drawdown 12.5, from its saved prices when it has them
    cost and tax drag 15    yearly costs + tax on its income; none for income inside an IRA (tax-deferred)
    access 15               years of lock-up left (surrender schedule, CD maturity, no cash value at all)
    cost to leave or enter 10   charge on selling (surrender, exit fee) + tax on the gain in it, or for a new purchase
                            the front load and flat fee, as a share of ITS OWN amount
    concentration 10        its share of the portfolio, for holdings that are not a diversified pool
"""
from __future__ import annotations

from . import config as C
from .asset_stats import asset_risk
from assets import CONTRACT_TYPES


def _scale(value: float, zero: float, full: float, points: float) -> float:
    """Linear between `zero` (no points) and `full` (all points), kept inside 0..points."""
    return max(0.0, min(points, points * (value - zero) / (full - zero)))


def yearly_cost(spec: dict) -> float:
    return spec["expense_ratio"] + spec["advisory_fee"] + spec["contract_fee"]


def _rates(rates: dict | None) -> dict:
    return rates or {"qualified": C.QUALIFIED_TAX, "ordinary": C.ORDINARY_TAX, "collectibles": C.COLLECTIBLES_TAX}


def tax_drag(spec: dict, asset_class: str, rates: dict | None = None) -> float:
    """Yearly tax on the holding's income, as a share of its value, at the client's rates (scoring/rates.py)."""
    rates = _rates(rates)
    if spec["account"] in ("TRAD_IRA", "ROTH_IRA") or (spec["asset_type"] == "MUNICIPAL_BOND" and spec["muni_in_state"]):
        return 0.0
    if asset_class in ("CASH", "CD", "BOND") or not spec["qualified_dividends"]:
        return spec["income_yield"] * rates["ordinary"]
    return spec["income_yield"] * rates["qualified"]


def lock(spec: dict) -> tuple[float, float]:
    """(years of lock-up left, charge on selling today as a share of the amount sold)."""
    if spec["asset_type"] in ("INCOME_ANNUITY", "TERM_LIFE"):
        return float(C.LOCK_ZERO_YEARS), 1.0
    schedule, year = spec["surrender_schedule"], spec["contract_year"]
    left = sum(1 for rate in schedule[max(year - 1, 0):] if rate > 0)
    now = schedule[year - 1] if 0 < year <= len(schedule) else 0.0
    if spec["asset_type"] == "CD":
        left = max(left, float(spec["maturity_years"]))
    # the surrender charge applies only above the free withdrawal, so selling it all pays on (1 - free share)
    return float(left), now * (1 - spec["free_withdrawal_pct"]) + spec["exit_fee_pct"]


def gain_share(spec: dict) -> float:
    """Share of the holding's value that is untaxed gain (0 without a cost basis or inside an IRA)."""
    value = spec["value"]
    if spec["account"] in ("TRAD_IRA", "ROTH_IRA") or value <= 0:
        return 0.0
    if "_basis" in spec:                       # from the projection engine, after day one
        return max(0.0, 1 - spec["_basis"] / value)
    original = spec.get("_orig_value") or value  # a spec scored on its own: basis belongs to the whole holding
    if spec["cost_basis"] is None or original <= 0:
        return 0.0
    return max(0.0, 1 - spec["cost_basis"] / original)


def transition(spec: dict, charge: float, rates: dict | None = None) -> tuple[float, str]:
    """(cost as a share of the holding's value, what it is). A new purchase pays to get in; any other holding is
    measured by what it would cost to leave."""
    if spec.get("_new"):
        pct, flat = spec["purchase_fee_pct"], spec["transaction_fee"]
        paid = (spec["value"] + flat) / (1 - pct) if pct < 1 else spec["value"]   # value is what is left after the fee
        return (paid - spec["value"]) / paid if paid > 0 else 0.0, "cost to buy (front load and flat fee)"
    rates = _rates(rates)
    ordinary = spec["asset_type"] in CONTRACT_TYPES or spec["short_term_gain"]
    rate = rates["ordinary"] if ordinary else rates["collectibles"] if spec["asset_type"] == "GOLD" else rates["qualified"]
    return charge + gain_share(spec) * rate, "cost to sell (charges and tax on the gain)"


def assess(parts: dict, total: float) -> dict:
    """Rating and the parts that carried or sank the score: {"rating", "strengths", "weaknesses"}. Each part is
    {"part", "points", "of"}, ordered best first (strengths) and worst first (weaknesses)."""
    half = C.RISK_POINTS / 2
    top = {"return": C.RETURN_POINTS, "volatility": half, "drawdown": half, "cost": C.COST_POINTS,
           "access": C.ACCESS_POINTS, "transition": C.TRANSITION_POINTS, "concentration": C.CONCENTRATION_POINTS}
    share = {k: parts[k] / top[k] for k in top}
    pick = lambda keys: [{"part": k, "points": parts[k], "of": top[k]} for k in keys[:C.HIGHLIGHTS_SHOWN]]  # noqa: E731
    order = sorted(share, key=lambda k: -share[k])
    rating = "Strong" if total >= C.RATING_STRONG else "Weak" if total < C.RATING_WEAK else "Fair"
    return {"rating": rating,
            "strengths": pick([k for k in order if share[k] >= C.STRENGTH_AT]),
            "weaknesses": pick([k for k in reversed(order) if share[k] <= C.WEAKNESS_AT])}


def score_asset(spec: dict, asset_class: str, rate: float, *, share: float = 0.0, annual_need: float = 0.0,
                rates: dict | None = None, market=None) -> dict:
    """`spec` is a normalised holding and `rate` is its scenario's yearly price return.
    `share` its fraction of the portfolio, `annual_need` the client's yearly spending need in dollars, `rates` the
    client's tax rates (scoring/rates.py; the flat fallback when not given)."""
    value = spec["value"]
    income = 0.0 if asset_class in ("CASH", "CD") else spec["income_yield"]
    risk = asset_risk(spec["name"], spec["asset_type"], rate, market=market)
    cost = yearly_cost(spec)
    # Reported fund returns already include distributions and fund expenses.
    historical_net_return = (risk["price_return"] + (1 - risk["total_return_weight"]) * income
                             - cost + risk["embedded_expense_weight"] * spec["expense_ratio"])
    net_return = rate + income - cost
    drag = cost + tax_drag(spec, asset_class, rates)
    years, charge = lock(spec)
    leave, leave_what = transition(spec, charge, rates)
    pooled = spec["asset_type"] not in C.UNDIVERSIFIED
    half = C.RISK_POINTS / 2
    parts = {
        "return": _scale(net_return, C.RETURN_ZERO, C.RETURN_FULL, C.RETURN_POINTS),
        "volatility": _scale(risk["volatility"], C.VOL_ZERO, C.VOL_FULL, half),
        "drawdown": _scale(risk["drawdown"], C.DRAWDOWN_ZERO, 0.0, half),
        "cost": _scale(drag, C.COST_ZERO, 0.0, C.COST_POINTS),
        "access": _scale(years / C.LOCK_ZERO_YEARS, 1.0, 0.0, C.ACCESS_POINTS),
        "transition": _scale(leave, C.TRANSITION_ZERO, 0.0, C.TRANSITION_POINTS),
        "concentration": C.CONCENTRATION_POINTS if pooled else
        _scale(share, C.CONCENTRATION_ZERO, C.CONCENTRATION_FULL, C.CONCENTRATION_POINTS),
    }
    parts["risk"] = parts["volatility"] + parts["drawdown"]
    total = sum(parts[k] for k in ("return", "risk", "cost", "access", "transition", "concentration"))
    liquid = 0.0 if spec["asset_type"] in ("INCOME_ANNUITY", "TERM_LIFE") else value
    return {"id": spec["id"], "name": spec["name"] or spec["asset_type"], "asset_type": spec["asset_type"],
            "account": spec["account"], "value": value, "weight": share, "score": total, "points": parts,
            "new_purchase": bool(spec.get("_new")),
            **assess(parts, total),
            "points_contributed": share * total,
            "dollars": {"yearly_cost": value * cost, "yearly_tax_drag": value * (drag - cost),
                        "cost_to_leave_or_enter": value * leave, "yearly_income": value * income},
            "measures": {"net_return": net_return,
                         "history_based_net_return": historical_net_return if risk["months"] else None,
                         "volatility": risk["volatility"], "worst_drawdown": risk["drawdown"],
                         "yearly_cost_and_tax_drag": drag, "lock_up_years_left": years, "charge_on_selling": charge,
                         "transition_cost": leave, "transition_is": leave_what, "gain_share": gain_share(spec),
                         "share_of_portfolio": share, "diversified_pool": pooled,
                         "years_of_need_covered": (liquid / annual_need) if annual_need > 0 else None},
            "measured": risk["months"] > 0, "source": risk["source"]}
