"""Turn a recommended set of moves into a proposed option in the intake form's own format, so it can be pasted
back into the form, run through /api/analyze (the history backtest) and read by the compare routes.

Also the building blocks of the suggested proposals (select.suggest): a *unit* is one change that can be combined
with others, in the form's own rows:
  {"key", "name", "holdings": set of current holding ids it changes, "rows": intake rows, "label", "source"}
Units come from the generated moves and from the advisor's proposals, split into the sleeves that pay for
themselves. Two units can be combined when they change different holdings."""
from __future__ import annotations

# engine asset_type of the fund bought -> (intake asset_class, ticker). SP500_INDEX is measured from S&P 500 history,
# BOND_FUND from the BND proxy (backtest/market_data.py).
INTAKE_CLASS = {"SP500_INDEX": ("SP500_INDEX", "SP500"), "Low-cost bond fund": ("BOND_FUND", "BND")}
SAME_VALUE = 0.01  # a sleeve whose new rows add up to its current value within this share pays for itself


def _current(payload: dict) -> dict[str, dict]:
    return {current.get("holding_id") or f"h{n}": current for n, current in enumerate(payload["current_holdings"], 1)}


HOLDING_ONLY = {"holding_id", "current_market_value", "cost_basis", "purchase_date"}  # not part of a proposed row


def _kept(hid: str, current: dict, value: float) -> dict:
    """A proposed row that keeps (part of) a current holding with all of its own terms, so an annuity keeps its
    contract terms and a fund its expense ratio when the option is read back by /api/analyze or the form."""
    row = {k: v for k, v in current.items() if k not in HOLDING_ONLY and v is not None}
    return {**row, "replaces": hid, "proposed_value": value}


def move_rows(payload: dict, move: dict) -> list[dict]:
    """The intake rows of one generated move: what is left of the holding (if any) and the fund bought."""
    hid = move["holding"]
    current = _current(payload)[hid]
    value = float(current["current_market_value"])
    if move.get("kind") == "CONVERT":  # the whole holding stays, converted to a Roth over the years
        return [{**_kept(hid, current, value), "account_tax_wrapper": "TRAD_IRA", "roth_conversion": move["conversion"]}]
    left = value - move["amount"]
    partial = left > 0.005 * value
    rows = []
    if partial:
        rows.append(_kept(hid, current, round(left, 2)))
    bought = move["new"]
    klass, ticker = INTAKE_CLASS[bought["name"]]
    rows.append({"replaces": None if partial else hid, "asset_class": klass, "ticker": ticker,
                 "proposed_value": round(move["amount"], 2), "expense_ratio": bought["expense_ratio"],
                 "advisory_fee": bought["advisory_fee"], "account_tax_wrapper": bought["account"],
                 "funded_from": bought["funded_from"], "transition_action": "LIQUIDATE_AND_REBUY"})
    return [{k: v for k, v in r.items() if v is not None or k == "replaces"} for r in rows]


def option_from_moves(payload: dict, moves: list[dict], name: str) -> dict:
    """The intake option that applies `moves` to payload["current_holdings"] and keeps everything else."""
    by_holding = {}
    for m in moves:
        by_holding.setdefault(m["holding"], m)
    rows = []
    for hid, current in _current(payload).items():
        move = by_holding.get(hid)
        if move is None:
            rows.append(_kept(hid, current, float(current["current_market_value"])))
        else:
            rows.extend(move_rows(payload, move))
    return {"option_id": "recommended", "option_name": name,
            "holdings": [{k: v for k, v in r.items() if v is not None or k == "replaces"} for r in rows]}


# ----------------------------------------------- suggestion units -----------------------------------------------
def _ticker(row: dict) -> str:
    return str(row.get("ticker") or "").strip().upper()


def _unchanged(row: dict, current: dict) -> bool:
    """The row keeps the holding exactly as it is (same investment, amount and fees)."""
    if row.get("asset_class") != current.get("asset_class") or _ticker(row) != _ticker(current):
        return False
    if abs(float(row.get("proposed_value") or 0) - float(current["current_market_value"])) > 0.5:
        return False
    if str(row.get("transition_action") or "").upper() == "LIQUIDATE_AND_REBUY":
        return False
    return all(row.get(key) is None or row.get(key) == current.get(key) for key in ("expense_ratio", "advisory_fee"))


def _what(row: dict) -> str:
    name = _ticker(row) or str(row.get("asset_class") or "holding").replace("_", " ").lower()
    return name


def _describe(rows: list[dict], current: dict | None) -> str:
    bought = " + ".join(f"{_what(r)} ${float(r.get('proposed_value') or 0):,.0f}"
                        + (f" at a {float(r['advisory_fee']):.2%} advisory fee" if r.get("advisory_fee") is not None
                           and current is not None and r.get("advisory_fee") != current.get("advisory_fee") else "")
                        for r in rows if float(r.get("proposed_value") or 0) > 0) or "sold to cash"
    if current is None:
        return f"buy {bought}"
    return f"{_what(current)} ${float(current['current_market_value']):,.0f} → {bought}"


def move_unit(payload: dict, move: dict) -> dict:
    return {"key": move["key"], "name": move["name"], "holdings": {move["holding"]}, "rows": move_rows(payload, move),
            "label": move["label"], "source": "generated"}


def advisor_units(payload: dict, names: list[str]) -> list[dict]:
    """Per advisor proposal: one unit with all of its changes, and (when it splits) one unit per sleeve that pays for
    itself plus one for the rest. A sleeve that needs money from another sleeve's sale, and every new purchase not
    tied to a holding, stay together in the rest, so no unit buys with money it does not have."""
    current = _current(payload)
    units = []
    for k, (name, option) in enumerate(zip(names, payload.get("proposed_options") or [])):
        first = len(units)
        by_hid, loose = {}, []
        for row in option.get("holdings") or []:
            hid = row.get("replaces")
            (by_hid.setdefault(hid, []) if hid in current else loose).append(row)
        changed = {hid: rows for hid, rows in by_hid.items()
                   if not (len(rows) == 1 and _unchanged(rows[0], current[hid]))}
        if not changed and not loose:
            continue
        whole_rows = [row for rows in changed.values() for row in rows] + loose
        units.append({"key": f"advisor{k}:all", "name": f"All of {name}", "holdings": set(changed),
                      "rows": whole_rows, "label": f"Everything {name} changes", "source": name, "whole": True})
        own = [hid for hid, rows in changed.items()
               if abs(sum(float(r.get("proposed_value") or 0) for r in rows) - float(current[hid]["current_market_value"]))
               <= max(1.0, SAME_VALUE * float(current[hid]["current_market_value"]))]
        rest = [hid for hid in changed if hid not in own]
        parts = [{"key": f"advisor{k}:{hid}", "name": f"{name}: {_what(current[hid])} ({hid}) only",
                  "holdings": {hid}, "rows": changed[hid], "label": f"From {name}: {_describe(changed[hid], current[hid])}",
                  "source": name} for hid in own]
        if rest or loose:
            rows = [row for hid in rest for row in changed[hid]] + loose
            what = "; ".join([_describe(changed[hid], current[hid]) for hid in rest] + [_describe([r], None) for r in loose])
            parts.append({"key": f"advisor{k}:rest", "name": f"{name}: the rest", "holdings": set(rest), "rows": rows,
                          "label": f"From {name}: {what}", "source": name})
        if len(parts) > 1:
            units.extend(parts)
        for unit in units[first:]:   # the proposal's own advisory fee travels with every piece of it
            unit["advisory"] = option.get("advisory")
    return units


def option_from_units(units: list[dict], name: str, option_id: str) -> dict:
    """One proposed option made of units on different holdings; every other holding is kept as it is."""
    out = {"option_id": option_id, "option_name": name, "holdings": [dict(row) for unit in units for row in unit["rows"]]}
    fees = [unit.get("advisory") for unit in units]
    if fees and fees[0] is not None and all(fee == fees[0] for fee in fees):
        out["advisory"] = fees[0]   # pieces of one adviser's proposal are priced at that adviser's fee
    return out
