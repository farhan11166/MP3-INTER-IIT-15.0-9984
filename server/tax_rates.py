"""A client's own income tax rates for the backtest: federal + state, from the data provided in data/.

The backtest's day-one cost of a switch needs two rates: the tax on a capital gain from selling a holding and the tax on
ordinary income (an IRA conversion, a withdrawal from a traditional account). Instead of one flat rate for everyone these
come from projections/new/taxes.py, the same rules the after-tax comparison uses:

  federal   the 2026 brackets and the capital gains limits (data/2026 Tax Brackets ... .xlsx, data/LTCG Tax Rates 2026.xlsx),
            plus the 3.8% net investment income tax above its threshold
  state     the state's own brackets (data/2026-State-Individual-Income-Tax-Rates-Brackets.xlsx)

Each rate is the extra tax on the slice that the sale adds on top of the client's income, divided by the slice.
"""
from __future__ import annotations

import sys
from pathlib import Path

FLAT_GAIN, FLAT_ORDINARY, FLAT_COLLECTIBLES = 0.15, 0.24, 0.28  # what everyone got before; still the fallback
SLICE = 10_000.0  # the smallest slice measured, when the gain is not known


def _taxes():
    folder = str(Path(__file__).resolve().parent.parent / "projections" / "new")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import taxes  # noqa: E402  (projections/new modules import each other by name)
    return taxes


def commodity_sale_tax(form: dict, gain: float, treatment: str, term: str | None) -> float:
    """Incremental household tax from one commodity sale, using the shared tax engine."""
    taxes = _taxes()
    status = str(form.get("filing_status") or "").upper()
    state = str(form.get("state_code") or form.get("state") or "").upper()
    age = int(form.get("current_age") or 0)
    retired = form.get("retirement_age") is not None and age >= int(form["retirement_age"])
    income = form.get("other_retire_income") if retired else form.get("current_earned_income")
    if status not in taxes.FED_BRACKETS or not state or not age or income is None or str(income).strip() == "":
        raise ValueError("Enter filing status, state, current age and applicable annual income to price this sale.")
    start = int(form.get("social_security_start_age") or 67)
    benefit = float(form.get("social_security_income") or 0) if age >= start else 0.0
    context = taxes.TaxContext(status, state, age, taxes.TAX_YEAR, 1.0)
    baseline = taxes.Income(ordinary=float(income), social_security=benefit)
    sale = taxes.commodity_sale_income(gain, treatment, term)
    try:
        return max(0.0, taxes.total_tax(baseline + sale, context) - taxes.total_tax(baseline, context))
    except (ImportError, OSError, KeyError) as error:
        raise ValueError("The shared federal or state tax tables could not be loaded.") from error


def client_tax_rates(form: dict | None, gain: float = 0.0, ordinary: float = 0.0) -> dict:
    """{"gain": rate, "ordinary": rate, "note": text} for the client form (filing_status, state_code, incomes, ages).

    `gain` and `ordinary` are the dollars the sale adds (the total unrealised gain, the amount converted or withdrawn);
    with none given a $10,000 slice is measured. Missing filing status means Single and a missing state means no state
    tax, and the note says so. If the tax rules cannot be loaded the old flat 15% and 24% are returned, saying so."""
    form = form or {}
    try:
        taxes = _taxes()
        status = str(form.get("filing_status") or "").upper()
        assumed = []
        if status not in taxes.FED_BRACKETS:
            status = "SINGLE"
            assumed.append("filing status")
        state = str(form.get("state_code") or form.get("state") or "").upper()
        if not state:
            assumed.append("state")
        age = int(form.get("current_age") or 50)
        retired = form.get("retirement_age") is not None and age >= int(form["retirement_age"])
        raw = (form.get("other_retire_income", form.get("pension")) if retired
               else form.get("current_earned_income", form.get("earned_income")))
        if raw is None:  # no income on the form: a rate worked out from zero income would be 0%, so do not guess
            return {"gain": FLAT_GAIN, "ordinary": FLAT_ORDINARY, "collectibles": FLAT_COLLECTIBLES, "ordinary_gain": FLAT_ORDINARY, "federal_source": None,
                    "note": f"Tax rates are the flat {FLAT_GAIN:.0%} on gains and {FLAT_ORDINARY:.0%} on ordinary income "
                            "because the form gives no income to work the client's own rates from."}
        income = float(raw)
        context = taxes.TaxContext(status, state, age, taxes.TAX_YEAR, 1.0)
        benefit = float(form.get("social_security_income") or 0) if retired else 0.0
        base = taxes.Income(ordinary=income, social_security=benefit)
        cost = taxes.total_tax(base, context)
        gain_slice, ordinary_slice = max(gain, SLICE), max(ordinary, SLICE)
        gain_tax = taxes.total_tax(base + taxes.Income(ltcg=gain_slice, nii=gain_slice), context) - cost
        ordinary_tax = taxes.total_tax(base + taxes.Income(ordinary=ordinary_slice), context) - cost
        # for a stock sale, split by holding term, with NIIT apart (the engine adds it to either term's rate)
        long_only = taxes.total_tax(base + taxes.Income(ltcg=gain_slice), context) - cost
        short_only = taxes.total_tax(base + taxes.Income(ordinary=gain_slice), context) - cost
        niit = gain_tax - long_only
        collectibles_tax = taxes.total_tax(base + taxes.Income(collectibles=gain_slice, nii=gain_slice), context) - cost
        # a gain taxed as ordinary income that also counts as investment income (a non-qualified annuity's gain)
        ordinary_gain_tax = taxes.total_tax(base + taxes.Income(ordinary=ordinary_slice, nii=ordinary_slice), context) - cost
    except Exception as error:  # a missing openpyxl or workbook, or an unknown state: fall back, and say so
        return {"gain": FLAT_GAIN, "ordinary": FLAT_ORDINARY, "collectibles": FLAT_COLLECTIBLES, "ordinary_gain": FLAT_ORDINARY, "federal_source": None,
                "note": f"Tax rates are the flat {FLAT_GAIN:.0%} on gains and {FLAT_ORDINARY:.0%} on ordinary income "
                        f"because the federal and state tax data could not be used ({error})."}
    where = f"{state} state tax" if state else "no state tax"
    filer = {"SINGLE": "a single", "MFJ": "a married (filing jointly)", "MFS": "a married (filing separately)",
             "HOH": "a head-of-household"}.get(str(status).upper(), f"a {status}")
    note = (f"Tax rates come from the provided tax data for {filer} filer with ${income:,.0f} of income and {where}: "
            f"{gain_tax / gain_slice:.1%} on capital gains (federal 0/15/20%, plus 3.8% NIIT above its threshold, plus state) "
            f"and {ordinary_tax / ordinary_slice:.1%} on ordinary income (federal brackets plus state)."
            + (f" Assumed: {' and '.join(assumed)} (not on the form)." if assumed else ""))
    return {"gain": gain_tax / gain_slice, "ordinary": ordinary_tax / ordinary_slice, "note": note,
            "stock_long_term": long_only / gain_slice, "stock_short_term": short_only / gain_slice,
            "stock_niit": max(0.0, niit) / gain_slice, "collectibles": collectibles_tax / gain_slice,
            "ordinary_gain": ordinary_gain_tax / ordinary_slice, "federal_source": taxes.FEDERAL_SOURCE}


def total_gain(rows: list[dict]) -> float:
    """The unrealised gain on the current holdings that give both a value and a cost basis."""
    return sum(max(0.0, float(r["current_market_value"]) - float(r["cost_basis"])) for r in rows
               if r.get("current_market_value") is not None and r.get("cost_basis") is not None)


def switch_sales(data: dict) -> dict[str, dict]:
    """{option_id: {"gain": dollars, "ordinary": dollars}}: what each proposed option sells on day one, taxed by the
    projection engine's own day-one rules (the same sale, the same account moves). `gain` is the long-term and gold
    gain realised, `ordinary` the gain taxed as ordinary income (annuities, short-term, an IRA distribution).
    Empty when the form cannot be run through the engine; the caller then keeps its flat rates."""
    try:
        from server import compare_intake as intake
        _taxes()
        from projection import build_portfolio
        data, _ = intake.screen_payload(data)
        client, current, options = intake.convert(data)
        out = {}
        for raw, plan in zip(data.get("proposed_options") or [], options.values()):
            _, day1 = build_portfolio(current, plan, client["current_age"], gross=False, client=client)
            items = day1.taxable_items
            out[raw.get("option_id") or ""] = {"gain": max(0.0, items.ltcg + items.collectibles),
                                              "ordinary": max(0.0, items.ordinary)}
        return out
    except Exception:  # an unsupported holding or missing input: no per-option rates
        return {}
