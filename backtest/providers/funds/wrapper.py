"""One-time share-class costs. Schedule entries are [threshold, decimal rate]."""
from datetime import date
from math import isfinite

from backtest.contracts import HistoryUnavailable


def tier(schedule, value, default):
    for threshold, rate in sorted(schedule, reverse=True):
        if value >= threshold:
            return rate
    return default


def trade_charge(provider, holding, amount, buying, day, *, profile=None, unpriced=None, held_on=None):
    """Cost of buying or selling a fund. Fees are those in force on `day`; how long the holding has been held (the CDSC
    step, the redemption window) is counted to `held_on`, the date of the real switch, and defaults to `day`."""
    if amount <= 0:
        return 0.0
    if holding.asset.kind == 'ETF':
        return amount * provider.policy['etf_half_spread_bps']/10000 + provider.policy['etf_commission']
    def missing(code, detail):
        if unpriced is None:
            raise HistoryUnavailable(code, detail)
        unpriced.append(detail)

    p = profile or provider.profile(holding.asset, day)
    label = p.get('ticker') or holding.ticker
    fees = provider.fees(p, day)
    if not fees:
        side = 'purchase' if buying else 'sale'
        missing('fees_missing', f'{label} {side} fees are unavailable on {day}.')
        return 0.0
    if buying:
        rate = tier(fees.get('load_breakpoints', []), amount, fees.get('front_load_max') or 0)
        cost = amount * rate
    else:
        schedule = fees.get('cdsc_schedule', [])
        redemption = fees.get('redemption_max') or 0
        redemption_days = fees.get('redemption_days')
        if fees.get('cdsc_max') and 'cdsc_schedule' not in fees:
            missing('cdsc_schedule_needed', f'{label} deferred sales charge needs its prospectus schedule.')
        if redemption and redemption_days is None:
            missing('redemption_terms_needed', f'{label} redemption fee needs its prospectus terms.')
            redemption = 0.0
        held_years = 0
        if schedule or redemption:
            purchase = date.fromisoformat(holding.purchase_date) if holding.purchase_date else None
            counted = held_on or day
            if purchase is None or purchase > counted:
                code = 'purchase_date_needed' if purchase is None else 'invalid_purchase_date'
                missing(code, f'{label} holding-period fees need a purchase date on or before {counted}.')
                schedule, redemption = [], 0.0
            else:
                held_years = counted.year-purchase.year - ((counted.month,counted.day) < (purchase.month,purchase.day))
                if redemption_days is not None and (counted-purchase).days >= redemption_days:
                    redemption = 0.0
        cdsc = tier(schedule, held_years, 0)
        cdsc_base = amount
        if cdsc and fees.get('cdsc_base') == 'lesser_of_cost_or_value':
            if holding.cost_basis is None:
                missing('basis_needed', f'{label} deferred sales charge needs a cost basis.')
                cdsc = 0.0
            else:
                cdsc_base *= min(1, holding.cost_basis / holding.value)
        cost = cdsc_base*cdsc + amount*redemption
    if not isfinite(cost) or not 0 <= cost <= amount:
        raise HistoryUnavailable('invalid_charge', 'Fund trade charge is outside the traded value.')
    return cost
