"""Annuity contract terms: what an annuity row must give, and what they cost to leave.

Annuities have no central database, so every term is typed in from the contract; there are no defaults. Only two
types are covered, both non-qualified unless the row says otherwise:

  FIXED_ANNUITY    (FA)   guaranteed rate of compounding
  INDEXED_ANNUITY  (FIA)  index benchmark, cap, floor, participation rate

Both also give: issue date, tax wrapper (qualified / non-qualified), contract status (accumulation / annuitised),
accumulation term, surrender schedule, free withdrawal, payout rate (or amount) with its frequency, and the payout
start date.
"""
from __future__ import annotations

import re
from datetime import date

PAYOUTS_PER_YEAR = {"monthly": 12, "quarterly": 4, "semiannual": 2, "annual": 1}
WRAPPERS = ("qualified", "qualified_roth", "non_qualified")   # qualified = held in a traditional IRA; qualified_roth = in a Roth IRA
STATUSES = ("accumulation", "annuitised")


def annuity_account(wrapper) -> str | None:
    """The account a contract sits in for its tax wrapper: TRAD_IRA for qualified (also "traditional IRA", "IRA",
    "401k"), ROTH_IRA for qualified_roth (anything with "roth"), TAXABLE for non-qualified. None when unreadable."""
    code = str(wrapper or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not code:
        return None
    if "roth" in code:
        return "ROTH_IRA"
    if re.match(r"^non_?qualified$", code) or code in ("nq", "taxable"):
        return "TAXABLE"
    if "qualified" in code or "ira" in code or "trad" in code or "401" in code:
        return "TRAD_IRA"
    return None

_COMMON = (("annuity_issue_date", "the issue date"),
           ("annuity_wrapper", "the tax wrapper (qualified: traditional IRA, qualified_roth: Roth IRA, or non-qualified)"),
           ("contract_status", "the contract status (accumulation or annuitised)"),
           ("annuity_term_years", "the accumulation term in years"),
           ("surrender_schedule", "the surrender schedule (enter 0 if there is none)"),
           ("free_withdrawal_pct", "the free withdrawal percentage"), ("payout_frequency", "the payout frequency"),
           ("payout_start_date", "the payout start date"))
ANNUITY_REQUIRED = {  # the terms an annuity row must give
    "INDEXED_ANNUITY": (("annuity_index", "the index benchmark"), ("cap_rate", "the cap"),
                        ("floor_rate", "the floor (guaranteed minimum)"), ("participation_rate", "the participation rate"),
                        *_COMMON),
    "FIXED_ANNUITY": (("fixed_rate", "the guaranteed rate"), *_COMMON),
}


def _blank(value) -> bool:
    return str(value if value is not None else "").strip() == ""


def missing_annuity_terms(row: dict) -> list[str]:
    """What an annuity row still has to give (empty for every other asset class and for a complete annuity)."""
    required = ANNUITY_REQUIRED.get(str(row.get("asset_class") or "").upper(), ())
    missing = [label for key, label in required if _blank(row.get(key))]
    if required and _blank(row.get("payout_rate")) and _blank(row.get("payout_amount")):
        missing.append("the payout rate or amount")
    return missing


def parse_schedule(value) -> list[float]:
    """Surrender charge for each contract year as decimals, from percents typed like '7, 6, 5, 0'."""
    if value is None or str(value).strip() == "":
        return []
    items = value if isinstance(value, (list, tuple)) else re.split(r"[,\s;|]+", str(value).strip())
    try:
        percents = [float(item) for item in items if str(item).strip() != ""]
    except ValueError:
        raise ValueError("The surrender schedule must be percents separated by commas, for example 7, 6, 5, 4, 3, 2, 1") from None
    if any(not 0 <= p <= 100 for p in percents):
        raise ValueError("Each surrender charge must be between 0% and 100%")
    if any(percents) and all(p < 1 for p in percents) and any(p != int(p) for p in percents):
        raise ValueError("The surrender schedule is in percents (7 means 7%), but these look like decimals: "
                         f"{', '.join(f'{p:g}' for p in percents)}. Enter them as {', '.join(f'{p * 100:g}' for p in percents)}.")
    return [p / 100 for p in percents]


def contract_year(issue, today: date) -> int:
    """Contract year on `today`: 1 during the first year after the issue date."""
    issued = issue if isinstance(issue, date) else date.fromisoformat(str(issue))
    if issued > today:
        raise ValueError(f"The issue date {issued} is in the future")
    years = today.year - issued.year - ((today.month, today.day) < (issued.month, issued.day))
    return years + 1


def surrender_charge(row: dict, today: date) -> tuple[int, float, float]:
    """(contract year, charge from the schedule, charge on a full surrender after the free withdrawal)."""
    year = contract_year(row["annuity_issue_date"], today)
    schedule = parse_schedule(row.get("surrender_schedule"))
    rate = schedule[year - 1] if 0 < year <= len(schedule) else 0.0
    free = float(row.get("free_withdrawal_pct") or 0.0)
    if not 0 <= free <= 1:  # a decimal: 0.10 is 10%
        raise ValueError(f"free_withdrawal_pct = {free:g} must be a decimal between 0 and 1 (0.10 means 10%).")
    return year, rate, rate * (1 - free)


def refuse_annuitised_sales(data: dict) -> None:
    """An annuitised contract is paying out and cannot be sold or reduced: refuse a proposal that does."""
    annuitised = {row.get("holding_id") or f"h{n}": row for n, row in enumerate(data.get("current_holdings") or [], 1)
                  if str(row.get("asset_class") or "").upper() in ANNUITY_REQUIRED
                  and str(row.get("contract_status") or "").lower() == "annuitised"}
    for option in data.get("proposed_options") or []:
        for h in option.get("holdings") or []:
            old = annuitised.get(h.get("replaces"))
            if old is not None and (h.get("asset_class") != old.get("asset_class")
                                    or float(h.get("proposed_value") or 0) < float(old["current_market_value"]) - 0.005):
                raise ValueError(f"Holding {h['replaces']} is an annuitised contract, which cannot be sold or reduced. "
                                 "Keep it as it is in every proposal.")


def prepare_rows(data: dict, today: date) -> tuple[dict, list[str]]:
    """The intake with each annuity's surrender charge turned into an exit charge, and notes that explain it.

    The charge is the one a sale TODAY would pay: the schedule entry for the current contract year, on the part of the
    contract above the free withdrawal. An annuitised contract cannot be sold: a proposal that sells or reduces it is
    refused."""
    out = {**data, "current_holdings": [dict(row) for row in data.get("current_holdings") or []]}
    notes = []
    for n, row in enumerate(out["current_holdings"], 1):
        kind, hid = str(row.get("asset_class") or "").upper(), row.get("holding_id") or f"h{n}"
        if kind not in ANNUITY_REQUIRED or not (row.get("current_market_value") or 0) > 0:
            continue
        missing = missing_annuity_terms(row)
        if missing:
            raise ValueError(f"{kind.replace('_', ' ').title()} {hid} needs {', '.join(missing)}. "
                             "Enter the contract's terms; there are no defaults.")
        if annuity_account(row.get("annuity_wrapper")) is None:
            raise ValueError(f"{kind.replace('_', ' ').title()} {hid}: annuity_wrapper must be qualified (traditional IRA), "
                             f"qualified_roth (Roth IRA) or non_qualified, not {row.get('annuity_wrapper')!r}")
        year, rate, effective = surrender_charge(row, today)
        if _blank(row.get("exit_surrender_pct")):   # a blank from a file or the API means "use the schedule"
            row["exit_surrender_pct"] = effective
        notes.append(f"{kind.replace('_', ' ').title()} {hid}: contract year {year}; surrender charge {rate:.1%} from the "
                     f"schedule, {effective:.2%} of the contract after the {float(row['free_withdrawal_pct']):.0%} free "
                     "withdrawal, charged if it is sold today.")
    refuse_annuitised_sales(out)
    return out, notes
