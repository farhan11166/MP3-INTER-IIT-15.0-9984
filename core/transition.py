"""Basic transition-cost calculator.

Compare each holding's value before and after a proposed change and charge
whatever applies to the direction of the change:

* value went down  -> an amount was sold: exit/surrender charge plus tax on
  the realised gain;
* value went up    -> an amount was bought: purchase charge only (a purchase
  triggers no tax; tax belongs to the sale).

Simplifications (document these in the report):
* Gains are realised in proportion to the share sold (average-cost basis), after the exit or surrender charge.
* Losses are not harvested: a holding sold below basis realises no gain.
* One flat gain-tax rate is applied to all taxable holdings. Holdings in
  tax-advantaged wrappers (IRA, Roth, annuity) are marked taxable=False, and
  Roth conversions are NOT modelled here yet.
* Purchase charges are paid on top of the amount bought.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Position:
    holding_id: str
    before: float = 0.0
    after: float = 0.0
    cost_basis: float | None = None  # None: assume no unrealised gain
    sell_charge_pct: float = 0.0     # exit / surrender charge, as a decimal
    buy_charge_pct: float = 0.0      # purchase fee / load / slippage, decimal
    taxable: bool = True             # False: gains not taxed on sale


def _check(position: Position) -> None:
    if not position.holding_id:
        raise ValueError("holding_id is required")
    for name in ("before", "after", "sell_charge_pct", "buy_charge_pct"):
        if getattr(position, name) < 0:
            raise ValueError(f"{position.holding_id}: {name} cannot be negative")
    if position.cost_basis is not None and position.cost_basis < 0:
        raise ValueError(f"{position.holding_id}: cost_basis cannot be negative")
    for name in ("sell_charge_pct", "buy_charge_pct"):
        if getattr(position, name) > 1:
            raise ValueError(f"{position.holding_id}: {name} must be a decimal, e.g. 0.01")


def realised_gain(position: Position) -> float:
    """Positive proceeds after the sale fee and the basis allocated to the sale."""
    sold = max(0.0, position.before - position.after)
    if not position.taxable or position.cost_basis is None or not sold:
        return 0.0
    return max(0.0, (position.before * (1 - position.sell_charge_pct)
                     - position.cost_basis) * sold / position.before)


def evaluate(positions: list[Position], gain_tax_rate: float = 0.15) -> dict:
    """Return per-holding line items and totals for a before/after change."""
    if not 0 <= gain_tax_rate <= 1:
        raise ValueError("gain_tax_rate must be between 0 and 1")
    seen: set[str] = set()
    lines = []
    for p in positions:
        _check(p)
        if p.holding_id in seen:
            raise ValueError(f"duplicate holding_id: {p.holding_id}")
        seen.add(p.holding_id)

        delta = p.after - p.before
        sold = max(0.0, -delta)
        bought = max(0.0, delta)

        surrender = sold * p.sell_charge_pct
        gain = realised_gain(p)
        gain_tax = gain * gain_tax_rate
        buy_charge = bought * p.buy_charge_pct

        lines.append({
            "holding_id": p.holding_id,
            "action": "sell" if sold else "buy" if bought else "hold",
            "before": p.before,
            "after": p.after,
            "amount_sold": sold,
            "amount_bought": bought,
            "surrender_charge": surrender,
            "realised_gain": gain,
            "capital_gains_tax": gain_tax,
            "buy_charge": buy_charge,
            "total_cost": surrender + gain_tax + buy_charge,
        })

    total_sold = sum(l["amount_sold"] for l in lines)
    total_bought = sum(l["amount_bought"] for l in lines)
    sell_costs = sum(l["surrender_charge"] + l["capital_gains_tax"] for l in lines)
    buy_costs = sum(l["buy_charge"] for l in lines)
    return {
        "lines": lines,
        "total_sold": total_sold,
        "total_bought": total_bought,
        "total_surrender_charges": sum(l["surrender_charge"] for l in lines),
        "total_capital_gains_tax": sum(l["capital_gains_tax"] for l in lines),
        "total_buy_charges": buy_costs,
        "total_cost": sell_costs + buy_costs,
        # Cash needed from outside the portfolio (positive) or left over
        # as cash (negative) after proceeds net of sell costs fund the buys.
        "funding_gap": total_bought + buy_costs - (total_sold - sell_costs),
    }
