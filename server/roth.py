"""Roth conversion plans compared: convert the traditional IRA money all at once (jumping into higher brackets) or
over the years while staying inside one federal bracket. Everything else in the portfolio is kept as it is.

POST /api/roth_intake with the intake form's JSON. Each plan is run through the after-tax projection (Bear, Base,
Bull) and the real-history Monte Carlo, paired with the current portfolio (no conversion)."""
from __future__ import annotations

import statistics

from server import compare_intake as intake
from server.service import history_model

BRACKETS = (0.12, 0.22, 0.24)
SWITCH_AT = intake.SWITCH_AT
DEFAULT_DRAWS = 100


def roth_intake(payload: dict) -> dict:
    import recommend  # noqa: F401  (puts projections/new on sys.path)
    from assets import CONTRACT_TYPES, normalise
    from projection import check_client, run_options
    from scenarios import monte_carlo_options
    from taxes import FED_BRACKETS, bracket_top

    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    # the conversion question is about the current portfolio only: a problem in a proposal does not stop it
    client, current, _ = intake.convert({**payload, "proposed_options": []})
    settings = payload.get("roth") or {}
    if not isinstance(settings, dict):
        raise ValueError("roth must be an object")
    draws = int(settings.get("n_draws", DEFAULT_DRAWS))
    if not 5 <= draws <= 500:
        raise ValueError("roth.n_draws must be between 5 and 500")
    client = check_client(client)
    specs = [normalise(h) for h in current]
    iras = [s for s in specs if s["account"] == "TRAD_IRA" and s["asset_type"] not in CONTRACT_TYPES and s["value"] > 0]
    if not iras:
        return {"status": "none", "note": "No traditional IRA holding to convert (annuities inside an IRA are not converted here)."}
    ids = {s["id"] for s in iras}
    last_age = max(client["eval_ages"])
    years = min(60, max(90, last_age) - int(client["current_age"]))
    if years < 1:
        return {"status": "none", "note": f"The client is already {client['current_age']}, the last age of the projection; "
                                          "there are no years left in which to convert."}
    plans = {"Convert everything now": {"years": 1, "bracket": None}}
    for rate in BRACKETS:
        plans[f"Fill the {rate:.0%} bracket each year"] = {"years": years, "bracket": rate}
    options = {name: [{"id": s["id"], "keep": s["id"], **({"roth_conversion": plan} if s["id"] in ids else {})}
                      for s in specs] for name, plan in plans.items()}
    scenarios = intake.DEFAULT_SCENARIOS
    base = next(s for s in scenarios if s.get("name") == "Base")
    det = run_options(client, current, options, scenarios)
    sampler = history_model(current, [], [base]).sampler(base)
    mc = monte_carlo_options(client, current, options, base, draws, int(settings.get("seed", 8)), sampler=sampler)

    ci_block = next(b for b in next(iter(det.values()))["scenarios"] if b["name"] == "Base")
    ci = ci_block["strategies"]["CI"]["ages"][last_age]
    rows = []
    for name, plan in plans.items():
        block = next(b for b in det[name]["scenarios"] if b["name"] == "Base")
        pi = block["strategies"]["PI"]
        end = pi["ages"][last_age]
        yearly = pi["yearly"]
        converting = [r for r in yearly if r["roth_converted"] > 0]
        done = end["traditional_balance"] <= 1.0
        m = mc["options"][name]
        by_scenario = {}
        for b in det[name]["scenarios"]:
            a_pi, a_ci = b["strategies"]["PI"]["ages"][last_age], b["strategies"]["CI"]["ages"][last_age]
            by_scenario[b["name"]] = a_pi["after_tax_wealth"] - a_ci["after_tax_wealth"]
        rows.append({
            "name": name, "plan": plan,
            "years_converting": len(converting), "finished": done,
            "finishes_at_age": converting[-1]["age"] if converting and done else None,
            "tax_now": yearly[0]["roth_conversion_tax"] if yearly else 0.0,           # the conversion tax in the first year
            "converted_now": yearly[0]["roth_converted"] if yearly else 0.0,
            "conversion_tax_total": end["cumulative_roth_conversion_tax"],
            "converted_total": end["cumulative_roth_converted"],
            "lifetime_taxes": end["cumulative_taxes"], "lifetime_taxes_change": end["cumulative_taxes"] - ci["cumulative_taxes"],
            "after_tax_wealth": end["after_tax_wealth"], "after_tax_wealth_change": by_scenario.get("Base", 0.0),
            "by_scenario": by_scenario,
            "roth_balance": end["roth_balance"], "traditional_balance": end["traditional_balance"],
            "prob_ahead": m["ages"][last_age]["prob_ahead_of_ci"], "prob_money_lasts": m["prob_money_lasts"],
            "prob_ahead_average": statistics.fmean(
                [v["prob_ahead_of_ci"] for a, v in m["ages"].items() if int(a) > int(client["current_age"])]
                or [v["prob_ahead_of_ci"] for v in m["ages"].values()]),
            "median_change": m["ages"][last_age]["pi_minus_ci"]["median"],
            "bad_run_change": m["ages"][last_age]["pi_minus_ci"].get("p10", m["ages"][last_age]["pi_minus_ci"]["median"]),
            "schedule": [{"age": r["age"], "converted": r["roth_converted"], "tax": r["roth_conversion_tax"]} for r in converting[:12]],
        })
    ci_lasts = mc["CI"]["prob_money_lasts"]
    eligible = [r for r in rows if r["prob_money_lasts"] >= ci_lasts - 0.02]
    # the winner: the plan with the highest median gain among those that are ahead often enough (a plan with a higher
    # median but ahead in too few simulations does not block one that passes)
    # ...and, like the after-tax comparison's verdict, not behind in most simulations over the ages checked: a plan
    # that only pulls ahead at the very end is not called a conversion here while the comparison says keep
    passing = [r for r in eligible if r["prob_ahead"] >= SWITCH_AT and r["median_change"] > 0
               and r["prob_ahead_average"] > intake.LEAN_AT]
    best = max(passing, key=lambda r: (r["median_change"], r["after_tax_wealth_change"])) if passing else None
    if best is not None:
        verdict, winner = "Convert", best["name"]
    else:
        verdict, winner = "Keep the traditional IRA", None
    lump = rows[0]
    staggered = [r for r in rows[1:] if r["converted_total"] > 0]   # a bracket the client's income already fills converts nothing
    best_staggered = max(staggered, key=lambda r: r["median_change"]) if staggered else None
    status = client["filing_status"]
    tops = {f"{rate:.0%}": bracket_top(status, rate, 1.0) for _, rate in FED_BRACKETS[status]}
    tops = {k: v for k, v in tops.items() if v != float("inf")}   # the top bracket has no top (and infinity is not JSON)
    reasons = [f"Traditional IRA money today: {sum(s['value'] for s in iras):,.0f} dollars in {len(iras)} holding(s).",
               f"Converting everything now puts {lump['converted_now']:,.0f} dollars into this year's income and costs "
               f"{lump['tax_now']:,.0f} dollars of tax at once; after tax at {last_age} it is "
               f"{lump['median_change']:+,.0f} dollars against no conversion (median of {draws} simulations)."]
    if best_staggered:
        reasons.append(f"{best_staggered['name']} is {best_staggered['median_change']:+,.0f} dollars at {last_age}, "
                       f"paying {best_staggered['conversion_tax_total']:,.0f} dollars of conversion tax over "
                       f"{best_staggered['years_converting']} years instead of {lump['tax_now']:,.0f} now.")
    else:
        reasons.append("No bracket-at-a-time plan converts anything: the client's other income already fills every bracket tried, "
                       "in every year of the projection.")
    if winner:
        reasons.append(f"{winner} is ahead of no conversion in {best['prob_ahead']:.0%} of simulations.")
    else:
        reasons.append("No plan is ahead of keeping the traditional IRA often enough (65% of simulations) to recommend it.")
    reasons.append("Evidence from projections and history, not tax advice. The Roth five-year rule, state-specific "
                   "retirement income exclusions and IRMAA surcharges are not modelled.")
    return {"status": "ok", "verdict": verdict, "winner": winner, "plans": rows, "reasons": reasons,
            "current": {"after_tax_wealth": ci["after_tax_wealth"], "lifetime_taxes": ci["cumulative_taxes"],
                        "traditional_balance": ci["traditional_balance"], "prob_money_lasts": ci_lasts},
            "ira_holdings": [{"id": s["id"], "name": s["name"], "value": s["value"]} for s in iras],
            "bracket_tops_this_year": tops, "filing_status": status, "last_age": last_age, "draws": draws,
            "horizon_years": years, "brackets_tried": list(BRACKETS)}
