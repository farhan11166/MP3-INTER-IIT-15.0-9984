"""Turn a recommended set of moves into a proposed option in the intake form's own format, so it can be pasted
back into the form, run through /api/analyze (the history backtest) and read by the compare routes."""
from __future__ import annotations

# engine asset_type of the fund bought -> (intake asset_class, ticker). SP500_INDEX is measured from S&P 500 history,
# BOND_FUND from the BND proxy (backtest/market_data.py).
INTAKE_CLASS = {"SP500_INDEX": ("SP500_INDEX", "SP500"), "Low-cost bond fund": ("BOND_FUND", "BND")}


def option_from_moves(payload: dict, moves: list[dict], name: str) -> dict:
    """The intake option that applies `moves` to payload["current_holdings"] and keeps everything else."""
    by_holding = {}
    for m in moves:
        by_holding.setdefault(m["holding"], m)
    rows = []
    for n, current in enumerate(payload["current_holdings"], 1):
        hid = current.get("holding_id") or f"h{n}"
        value = float(current["current_market_value"])
        move = by_holding.get(hid)
        # a kept holding carries everything the current one does (account, fees, an annuity's terms), so the intake
        # reads it as the same holding and not as a sale into a taxable account
        keep = {**{k: v for k, v in current.items() if k not in ("holding_id", "current_market_value")},
                "replaces": hid, "proposed_value": value}
        if move is None:
            rows.append(keep)
            continue
        if move.get("kind") == "CONVERT":
            rows.append({**keep, "account_tax_wrapper": "TRAD_IRA", "roth_conversion": move["conversion"]})
            continue
        left = value - move["amount"]
        partial = left > 0.005 * value
        if partial:
            rows.append({**keep, "proposed_value": round(left, 2)})
        bought = move["new"]
        klass, ticker = INTAKE_CLASS[bought["name"]]
        rows.append({"replaces": None if partial else hid, "asset_class": klass, "ticker": ticker,
                     "proposed_value": round(move["amount"], 2), "expense_ratio": bought["expense_ratio"],
                     "advisory_fee": bought["advisory_fee"], "account_tax_wrapper": bought["account"],
                     "funded_from": bought["funded_from"], "transition_action": "LIQUIDATE_AND_REBUY"})
    return {"option_id": "recommended", "option_name": name,
            "holdings": [{k: v for k, v in r.items() if v is not None or k == "replaces"} for r in rows]}
