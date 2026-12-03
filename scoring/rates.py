"""The client's own tax rates for the holding score: the same numbers the backtest uses (server/tax_rates.py), which come
from the engine's tax rules (projections/new/taxes.py). Replaces the fixed 15% and 24%, which are only the fallback."""
from __future__ import annotations

from . import config as C


def flat_rates() -> dict:
    return {"qualified": C.QUALIFIED_TAX, "ordinary": C.ORDINARY_TAX, "collectibles": C.COLLECTIBLES_TAX,
            "note": f"Flat {C.QUALIFIED_TAX:.0%} / {C.ORDINARY_TAX:.0%} / {C.COLLECTIBLES_TAX:.0%} (no income on the form to work the client's own from)."}


def client_rates(client: dict, specs: list[dict]) -> dict:
    """{"qualified", "ordinary", "collectibles", "note"}: what a dollar of dividend or gain, of ordinary income, and of
    gold gain costs this client (federal + 3.8% NIIT + state), measured on the unrealised gain they hold."""
    from server.tax_rates import client_tax_rates, total_gain
    earned, pension = client.get("earned_income") or None, client.get("pension") or None
    if pension is None and client.get("social_security"):   # retired on Social Security alone: that is the income
        pension = 0.0
    form = {"filing_status": client.get("filing_status"), "state_code": client.get("state"),
            "current_age": client["current_age"], "retirement_age": client["retirement_age"],
            "current_earned_income": earned, "other_retire_income": pension,
            "social_security_income": client.get("social_security") or None}
    gain = total_gain([{"current_market_value": s["value"], "cost_basis": s["cost_basis"]} for s in specs
                       if s["account"] not in ("TRAD_IRA", "ROTH_IRA") and s.get("cost_basis") is not None])
    rates = client_tax_rates(form, gain=gain)
    if rates.get("federal_source") is None:
        return flat_rates()
    return {"qualified": rates["gain"], "ordinary": rates["ordinary"], "collectibles": rates["collectibles"],
            "note": rates["note"]}
