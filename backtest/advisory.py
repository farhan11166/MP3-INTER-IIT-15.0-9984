"""The advisory fee of a whole portfolio (not of one holding), as the intake form gives it.

Three ways an adviser is paid:
  aum              a yearly % of the assets under management (the portfolio's value), billed monthly, quarterly,
                   semi-annually or annually
  retainer         a fixed dollar amount per billing period, whatever the portfolio is worth
  aum_performance  the AUM fee, plus once a year a share of the return above a hurdle rate

The current portfolio's fee is `current_advisory` on the request; a proposed option's is its own `advisory`
(absent: the same as the current portfolio's, i.e. the same adviser on the same terms).
"""

from __future__ import annotations

FREQUENCIES = {"monthly": 12, "quarterly": 4, "semi_annual": 2, "annual": 1}
FEE_TYPES = ("none", "aum", "retainer", "aum_performance")
MAX_AUM_RATE = 0.10  # a yearly rate above 10% is a percent typed as a number (1 for 1%)
NO_FEE = {"aum_rate": 0.0, "retainer": 0.0, "performance_rate": 0.0, "hurdle_rate": 0.0}


def _number(form: dict, key: str, where: str, low: float, high: float, *, open_low: bool = True) -> float:
    try:
        value = float(form.get(key))
    except (TypeError, ValueError):
        raise ValueError(f"{where}: {key} is required for this fee type and must be a number") from None
    if not (low < value if open_low else low <= value) or value > high:
        raise ValueError(f"{where}: {key} must be {'above' if open_low else 'at least'} {low:g} and at most {high:g}"
                         + (" (a decimal: 0.01 is 1%)" if high <= 1 else ""))
    return value


def plan_fee(form, where: str = "advisory") -> dict | None:
    """The engine's form of a fee: {aum_rate, retainer, performance_rate, hurdle_rate}, all per year. None when the
    form is absent (the caller decides what that means); NO_FEE when it says there is none.

    aum_rate is the effective yearly rate: a rate r billed n times a year takes r/n of the balance each time, so
    1 - (1 - r/n)^n of it in a year. retainer is dollars a year in today's money."""
    if form in (None, "", {}):
        return None
    if not isinstance(form, dict):
        raise ValueError(f"{where} must be an object with fee_type")
    kind = str(form.get("fee_type") or "none").lower()
    if kind not in FEE_TYPES:
        raise ValueError(f"{where}: fee_type must be one of {', '.join(FEE_TYPES)}")
    fee = dict(NO_FEE)
    if kind == "none":
        return fee
    frequency = str(form.get("billing_frequency") or "annual").lower().replace("-", "_")
    if frequency not in FREQUENCIES:
        raise ValueError(f"{where}: billing_frequency must be one of {', '.join(FREQUENCIES)}")
    periods = FREQUENCIES[frequency]
    if kind == "retainer":
        fee["retainer"] = _number(form, "retainer_amount", where, 0.0, 1e9, open_low=False) * periods
        return fee
    rate = _number(form, "aum_rate", where, 0.0, MAX_AUM_RATE, open_low=False)
    fee["aum_rate"] = 1 - (1 - rate / periods) ** periods
    if kind == "aum_performance":
        fee["hurdle_rate"] = _number(form, "hurdle_rate", where, 0.0, 1.0, open_low=False)
        fee["performance_rate"] = _number(form, "performance_fee_rate", where, 0.0, 1.0, open_low=False)
    return fee


def plan_fees(payload: dict) -> tuple[dict | None, list[dict | None]]:
    """(the current portfolio's fee, each proposed option's fee). Both are None when no fee is entered anywhere, so
    a request without advisory fees is untouched. An option without its own fee pays the current portfolio's."""
    current = plan_fee(payload.get("current_advisory"), "current_advisory")
    options = [plan_fee(option.get("advisory"), f"{option.get('option_name') or option.get('option_id') or 'option'}: advisory")
               for option in payload.get("proposed_options") or []]
    if current is None and all(fee is None for fee in options):
        return None, [None] * len(options)
    current = current or dict(NO_FEE)
    return current, [dict(current) if fee is None else fee for fee in options]


def equivalent_rate(fee: dict | None, portfolio_value: float) -> float:
    """The fee as one yearly rate on the portfolio, for the history replay (which charges a rate per holding): the
    AUM rate plus the retainer as a share of today's value. The performance fee is not in it."""
    if not fee:
        return 0.0
    return fee["aum_rate"] + (fee["retainer"] / portfolio_value if portfolio_value > 0 else 0.0)
