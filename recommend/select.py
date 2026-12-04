"""Pick the best overall outcome.

Best overall outcome = the highest portfolio score (scoring/: 50% holding scores, 50% simulation of the money
lasting, the liquidity margin and the after-tax wealth at the last age) among portfolios that pass two guards:
  1. its money lasts at least as often as the current portfolio's (less a small tolerance), and
  2. ties are broken by the bad-run (10th percentile) after-tax wealth.
A change is recommended only if the winner leaves meaningfully more after-tax money at the last age on average (at
least MIN_MONEY_GAIN dollars and MIN_MONEY_GAIN_SHARE of the current portfolio's median), does not score lower than
the current portfolio (MIN_POINTS_GAIN), and wins in at least MIN_BATCH_WINS of the 5 draw batches; otherwise Keep."""
from __future__ import annotations

from . import config as K, moves as M
from scenarios import CI_NAME
from scoring.portfolio import score_portfolios


RULE = {"best_outcome": "highest portfolio score among portfolios whose money lasts at least as often as today's, "
                        "if it also leaves more after-tax money at the last age",
        "min_points_gain": K.MIN_POINTS_GAIN, "min_money_gain": K.MIN_MONEY_GAIN, "min_money_gain_share": K.MIN_MONEY_GAIN_SHARE, "min_batch_wins": K.MIN_BATCH_WINS, "lasts_tolerance": K.LASTS_TOLERANCE}


def _eligible(entry: dict, ci: dict) -> bool:
    return entry["prob_money_lasts"] >= ci["prob_money_lasts"] - K.LASTS_TOLERANCE


def _gain(entry: dict, ci: dict) -> float:
    """Points above the current portfolio."""
    return entry["score"] - ci["score"]


def _score(client, current, options, scenario, draws, seed, sampler=None):
    return score_portfolios(client, current, options, scenario, n_draws=draws, seed=seed, sampler=sampler)


def recommend(client: dict, current: list[dict], advisor: dict[str, list[dict]], scenario: dict, *, seed: int = 7,
              draws_screen: int = K.DRAWS_SCREEN, draws_final: int = K.DRAWS_FINAL, sampler=None) -> dict:
    """advisor = {name: proposed portfolio} (may be empty). Returns the winner, a ranking and the reasons."""
    moves = M.generate(client, current)
    plans = {m["name"]: M.plan(current, [m]) for m in moves}
    screen = _score(client, current, {**advisor, **plans}, scenario, draws_screen, seed, sampler) if (advisor or plans) else None
    finalists, built = dict(advisor), {}
    if screen:
        ci = screen["current"]
        gain = lambda m: _gain(screen["options"][m["name"]], ci)  # noqa: E731
        helpful = [m for m in moves if m["name"] in screen["options"] and gain(m) > 0
                   and _eligible(screen["options"][m["name"]], ci)]
        helpful.sort(key=lambda m: -gain(m))
        for m in helpful[:3]:
            finalists[m["name"]] = plans[m["name"]]
            built[m["name"]] = [m]
        if len(helpful) > 1:
            finalists["recommended mix"] = M.plan(current, helpful)
            built["recommended mix"] = helpful
    if not finalists:
        base = {"verdict": "Keep", "winner": None, "winner_is_advisor_option": False, "winner_moves": [],
                "_winner_moves": [], "winner_detail": None, "current": screen["current"] if screen else None,
                "draws": screen["draws"] if screen else 0, "rule": RULE,
                "moves": [{k: v for k, v in m.items() if k != "new"} for m in moves]}
        if not screen:
            return {**base, "reasons": ["No change was found to try for this portfolio."], "candidates": [], "_candidate_moves": {}}
        ci = screen["current"]
        return {**base, "reasons": [f"None of the {len(moves)} moves tried raised the score without making the money "
                                    "last less often, so the current portfolio stays.",
                                    "This is evidence from simulations and history, not a guarantee."],
                "candidates": sorted([{"name": n, "source": "generated", "score": e["score"],
                                       "points_above_current": _gain(e, ci), "prob_money_lasts": e["prob_money_lasts"],
                                       "eligible": _eligible(e, ci), "batches_better_than_current": e["batches_better_than_current"],
                                       "moves": [x["label"] for x in moves if x["name"] == n]}
                                      for n, e in screen["options"].items()], key=lambda c: (-c["eligible"], -c["score"])),
                "_candidate_moves": {m["name"]: [m] for m in moves}}
    final = _score(client, current, finalists, scenario, draws_final, seed + 1, sampler)
    ci = final["current"]
    ok = {n: e for n, e in final["options"].items() if _eligible(e, ci)}
    best = max(ok, key=lambda n: (ok[n]["score"], ok[n]["p10_after_tax_wealth"])) if ok else None
    entry = ok.get(best)
    steady = entry is not None and entry["batches_better_than_current"] >= K.MIN_BATCH_WINS
    bar = max(K.MIN_MONEY_GAIN, K.MIN_MONEY_GAIN_SHARE * ci["median_after_tax_wealth"])
    # meaningfully more after-tax money at the last age: in the middle draw, or on average with the middle draw also
    # ahead. The average alone is not enough: a few extreme simulated markets carry it, so on its own it changed the
    # verdict from one random seed to the next.
    typical = entry.get("typical_gain", entry["why"]["total"]) if entry is not None else 0.0
    by_middle = entry is not None and typical >= bar
    richer = by_middle or (entry is not None and entry["why"]["total"] >= bar and typical > 0)
    # a client whose money runs out in every draw has no wealth at the last age to compare: lasting longer counts instead
    longer = (entry is not None and ci["prob_money_lasts"] == 0 and ci["average_failure_age"] is not None
              and entry["average_failure_age"] is not None
              and entry["average_failure_age"] - ci["average_failure_age"] >= K.MIN_YEARS_LONGER)
    wins = entry is not None and _gain(entry, ci) >= K.MIN_POINTS_GAIN and steady and (richer or longer)
    candidates = []
    for name, e in final["options"].items():
        candidates.append({"name": name, "source": "advisor" if name in advisor else "generated", "score": e["score"],
                           "after_tax_gain": e["why"]["total"], "bad_run_gain": e["why"]["bad_run_total_10th_percentile"],
                           "points_above_current": _gain(e, ci), "prob_money_lasts": e["prob_money_lasts"],
                           "eligible": _eligible(e, ci), "batches_better_than_current": e["batches_better_than_current"],
                           "moves": [x["label"] for x in built.get(name, [])]})
    candidates.sort(key=lambda c: (-c["eligible"], -c["score"]))
    reasons = []
    if wins:
        money = (f"leaves ${typical:,.0f} more after tax at the last age in the middle simulated market (future dollars)" if by_middle else
                 f"leaves ${entry['why']['total']:,.0f} more after tax at the last age on average (future dollars)" if richer else
                 f"makes the money last {entry['average_failure_age'] - ci['average_failure_age']:.1f} years longer on average "
                 f"(to {entry['average_failure_age']:.0f} instead of {ci['average_failure_age']:.0f}; it runs out in every test either way)")
        reasons += [f"{best} {money}, and has an overall "
                    f"rating of {entry['score']:.0f} out of 100, against {ci['score']:.0f} for the current portfolio. The rating "
                    "adds up how good each holding is (return, risk, fees, taxes) and how the simulations turn out. It came "
                    f"out ahead in {entry['batches_better_than_current']} of {entry['batches']} groups of tests.",
                    f"The money lasts in {round(entry['prob_money_lasts'] * final['draws'])} of {final['draws']} simulated markets "
                    f"(current portfolio: {round(ci['prob_money_lasts'] * final['draws'])})."]
        if best not in advisor and advisor:
            top = max(advisor, key=lambda n: final["options"][n]["score"])
            reasons.append(f"The best proposal entered ({top}) is rated {final['options'][top]['score']:.0f}.")
    elif entry is not None and not (richer or longer):
        total = min(typical, entry["why"]["total"])
        left = ("the same amount" if abs(total) < 0.5 else f"{'-' if total < 0 else '+'}${abs(total):,.0f}")
        reasons.append(f"The best change found ({best}) leaves {left} after tax at the last age in the "
                       f"middle simulated market or on average, under the ${bar:,.0f} needed to be worth a change (it moves the rating by "
                       f"{_gain(entry, ci):+.1f} out of 100)."
                       + (f" The money runs out in every test either way, at {entry['average_failure_age']:.0f} instead of "
                          f"{ci['average_failure_age']:.0f} on average." if ci["prob_money_lasts"] == 0 and entry["average_failure_age"] else ""))
    elif entry is not None and not steady:
        reasons.append(f"The best change found ({best}) leaves {entry['why']['total']:+,.0f} after tax at the last age on "
                       f"average, but comes out ahead in only {entry['batches_better_than_current']} of {entry['batches']} "
                       f"groups of tests; we only suggest a change that is ahead in {K.MIN_BATCH_WINS}.")
    elif entry is not None:
        reasons.append(f"The best change found ({best}) moves the overall rating by {_gain(entry, ci):+.1f} out of 100; "
                       f"we do not suggest a change that lowers it.")
    else:
        reasons.append("Every candidate makes the money last less often than the current portfolio does.")
    reasons.append("This is evidence from simulations and history, not a guarantee.")
    return {"verdict": "Switch" if wins else "Keep", "winner": best if wins else None,
            "winner_is_advisor_option": bool(wins and best in advisor),
            "winner_moves": [x["label"] for x in built.get(best, [])] if wins else [],
            "_winner_moves": built.get(best, []) if wins else [],
            "winner_detail": entry if wins else None, "current": ci, "candidates": candidates, "reasons": reasons,
            "moves": [{k: v for k, v in m.items() if k != "new"} for m in moves], "draws": final["draws"],
            "rule": RULE, "_candidate_moves": built}


# ------------------------------------------- suggested proposals, by goal -------------------------------------------
# Each goal says how much better a portfolio is than the current one (positive = better), from the same simulations
# the score uses (scoring/portfolio.score_portfolios, "why": exact differences against the current portfolio at the
# last evaluation age). Every goal except the safest income must also keep the money lasting as often as today's.
def _wealth(e: dict) -> float:
    return e["why"]["total"]                                   # mean after-tax wealth, vs current


def _tax(e: dict) -> float:
    return e["why"]["memo_extra_tax_paid"] - e["why"]["tax_owed_if_cashed_out"]   # tax paid + owed on cash-out, vs current


def _cost(e: dict) -> float:
    return e["fee_cost"]["total"]


def _fee_cost(client: dict, current: list[dict], plan: list[dict] | None) -> dict:
    """Fees and switch costs from the holdings themselves, not from simulated dollars (a portfolio that grows more
    pays more fee dollars, and a fund's own expenses are inside its price): the day-1 exit, surrender and purchase
    charges plus the yearly fee rate (expense + advisory + contract) on today's money for every year to the last
    evaluation age."""
    from backtest.advisory import equivalent_rate
    from projection import build_portfolio
    positions, day1 = build_portfolio(current, plan, client["current_age"], gross=False, client=client)
    total = sum(p.value for p in positions) or 1.0
    rate = sum(p.value * (p.spec.get("expense_ratio", 0.0) + p.spec.get("advisory_fee", 0.0)
                          + p.spec.get("contract_fee", 0.0)) for p in positions) / total
    plan_fee = next((p.spec["plan_advisory"] for p in positions if p.spec.get("plan_advisory")), None)
    rate += equivalent_rate(plan_fee, total)   # the portfolio's AUM fee and retainer, as a yearly rate
    years = max(1, max(client["eval_ages"]) - client["current_age"])
    switch = day1.exit_and_surrender + day1.purchase_fees
    return {"yearly_rate": rate, "day1": switch, "years": years, "total": switch + rate * total * years}


def _with_costs(scored: dict, client: dict, current: list[dict], plans: dict[str, list[dict]]) -> dict:
    scored["current"]["fee_cost"] = _fee_cost(client, current, None)
    for name, entry in scored["options"].items():
        entry["fee_cost"] = _fee_cost(client, current, plans[name])
    return scored


GOALS = [
    {"goal": "most_money", "title": "Most money for retirement",
     "means": "highest average after-tax wealth at the last evaluation age",
     "gain": lambda e, ci: _wealth(e), "min_gain": K.MIN_DOLLAR_GAIN, "guard": True},
    {"goal": "safest_income", "title": "Safest retirement income",
     "means": "money lasts in the most simulations, then the best bad-case (10th percentile) after-tax wealth",
     "gain": lambda e, ci: (e["prob_money_lasts"] - ci["prob_money_lasts"]) * 1e9
                           + (e["p10_after_tax_wealth"] - ci["p10_after_tax_wealth"]),
     "min_gain": K.MIN_DOLLAR_GAIN, "guard": False},
    {"goal": "lowest_tax", "title": "Lowest tax",
     "means": "fewest dollars of tax paid along the way plus tax owed if everything is cashed out at the end "
              "(a slower-growing portfolio also owes less, so read it beside the wealth column)",
     "gain": lambda e, ci: -_tax(e), "min_gain": K.MIN_DOLLAR_GAIN, "guard": True},
    {"goal": "lowest_cost", "title": "Lowest fees and switching costs",
     "means": "least paid in day-1 exit and purchase charges plus the yearly fee rate (expense, advisory and contract "
              "fees) on today's money to the last evaluation age",
     "gain": lambda e, ci: _cost(ci) - _cost(e), "min_gain": K.MIN_DOLLAR_GAIN, "guard": True},
    {"goal": "best_overall", "title": "Best all-round",
     "means": "highest overall rating out of 100: how good each holding is (return, risk, fees, taxes) and how often "
              "the money lasts",
     "gain": lambda e, ci: _gain(e, ci), "min_gain": K.MIN_POINTS_GAIN, "guard": True},
]


def _metrics(e: dict | None, ci_cost: float) -> dict:
    """What the page shows for one portfolio; differences are against the current portfolio (0 for it)."""
    if e is None:
        return {}
    why = e.get("why")
    return {"score": e["score"], "prob_money_lasts": e["prob_money_lasts"],
            "p10_after_tax_wealth": e["p10_after_tax_wealth"], "median_liquidity_margin": e["median_liquidity_margin"],
            "wealth_vs_current": _wealth(e) if why else 0.0, "tax_vs_current": _tax(e) if why else 0.0,
            "costs_vs_current": _cost(e) - ci_cost, "yearly_fee_rate": e["fee_cost"]["yearly_rate"],
            "day1_cost": e["fee_cost"]["day1"]}


def _named(units: list[dict]) -> dict[str, list[dict]]:
    out, seen = {}, set()
    for unit in units:
        name, n = unit["name"], 2
        while name in seen:
            name, n = f"{unit['name']} ({n})", n + 1
        seen.add(name)
        out[name] = [unit]
    return out


def _combine(units: list[dict]) -> list[dict]:
    """Greedy: take units best first, each on holdings no earlier unit has changed."""
    taken, used = [], set()
    for unit in units:
        if unit.get("whole") and not unit["holdings"]:
            continue  # only new purchases: cannot tell which holding pays for them
        if used.isdisjoint(unit["holdings"]):
            taken.append(unit)
            used |= unit["holdings"]
    return taken


def suggest(payload: dict, client: dict, current: list[dict], advisor: dict[str, list[dict]], scenario: dict, *,
            seed: int = 7, draws_screen: int = K.DRAWS_SCREEN, draws_final: int = K.DRAWS_FINAL, sampler=None) -> dict:
    """Several proposals, each the best found for one goal (GOALS), built from the current holdings, the generated
    moves and the advisor's own proposals (split into sleeves that pay for themselves, so a sleeve of one proposal
    can be combined with a sleeve of another, or with a move on a holding the proposal leaves alone).

    1. screen: every unit on its own, on draws_screen simulations;
    2. per goal: the two best units, and the best units on different holdings combined into one mix;
    3. final: those finalists and the advisor's proposals on draws_final fresh simulations; per goal the best one
       that beats the current portfolio (by K.MIN_DOLLAR_GAIN dollars, or K.MIN_POINTS_GAIN score points).
    Returns {"goals", "suggestions": [one per distinct winning portfolio], "table": current, advisor and suggested
    portfolios side by side, "draws"}."""
    from server.compare_intake import convert
    from .intake_format import advisor_units, move_unit, option_from_units

    units = [move_unit(payload, m) for m in M.generate(client, current)] + advisor_units(payload, list(advisor))
    singles = _named(units)

    def plans(candidates: dict[str, list[dict]]) -> dict[str, list[dict]]:
        options = [option_from_units(us, name, f"s{n}") for n, (name, us) in enumerate(candidates.items(), 1)]
        _, _, converted = convert({**payload, "proposed_options": options})
        return converted

    finalists: dict[str, list[dict]] = {}
    if singles:
        screened = plans(singles)
        screen = _with_costs(_score(client, current, screened, scenario, draws_screen, seed, sampler), client, current, screened)
        ci = screen["current"]
        for goal in GOALS:
            def ok(name):
                e = screen["options"][name]
                return goal["gain"](e, ci) > 0 and (not goal["guard"] or _eligible(e, ci))
            helpful = sorted((n for n in singles if ok(n)), key=lambda n: -goal["gain"](screen["options"][n], ci))
            for name in [n for n in helpful if not singles[n][0].get("whole")][:2]:  # a whole proposal is already in
                finalists.setdefault(name, singles[name])
            # two mixes: best units first (a whole proposal may come first), and sleeves and moves only, so a
            # proposal's best sleeve can sit beside a move on a holding the rest of that proposal would change
            for label, pool in (("", helpful), (" (sleeves)", [n for n in helpful if not singles[n][0].get("whole")])):
                mix = _combine([singles[n][0] for n in pool])
                if len(mix) > 1:
                    finalists.setdefault(f"Best mix for {goal['title'].lower()}{label}", mix)
    # the same portfolio reached two ways is scored once
    unique, seen = {}, set()
    for name, us in finalists.items():
        signature = frozenset(u["key"] for u in us)
        if signature not in seen:
            seen.add(signature)
            unique[name] = us
    contest = {**advisor, **(plans(unique) if unique else {})}
    if not contest:
        return {"goals": [{k: g[k] for k in ("goal", "title", "means")} for g in GOALS], "suggestions": [],
                "table": [], "draws": 0,
                "note": "There is nothing to change: no proposal was entered and no move applies to these holdings."}
    final = _with_costs(_score(client, current, contest, scenario, draws_final, seed + 1, sampler), client, current, contest)
    ci = final["current"]
    ci_cost = _cost(ci)
    by_name: dict[str, dict] = {}
    for goal in GOALS:
        candidates = [n for n, e in final["options"].items() if not goal["guard"] or _eligible(e, ci)]
        best = max(candidates, key=lambda n: goal["gain"](final["options"][n], ci), default=None)
        gain = goal["gain"](final["options"][best], ci) if best is not None else 0.0
        if best is None or gain < goal["min_gain"] or gain <= 0:
            continue  # the current portfolio is already the best found for this goal (a tie with it is not a win)
        if best not in by_name:
            us = unique.get(best)
            by_name[best] = {
                "name": best, "goals": [], "source": "advisor" if best in advisor else "suggested",
                "changes": [u["label"] for u in us] if us else ["The advisor's proposal as entered"],
                "from": sorted({u["source"] for u in us}) if us else [best],
                "option": option_from_units(us, f"Suggested: {best}", f"suggested-{len(by_name) + 1}") if us else None,
                "metrics": _metrics(final["options"][best], ci_cost), "_plan": contest[best]}
        by_name[best]["goals"].append(goal["goal"])
    titles = {g["goal"]: g["title"] for g in GOALS}
    for s in by_name.values():  # named by what it is best at, e.g. "Best for: Lowest tax"
        s["title"] = ("Best for: " if s["source"] == "suggested" else f"{s['name']}, best for: ") +             ", ".join(titles[g] for g in s["goals"])
        if s["option"]:
            s["option"]["option_name"] = s["title"]
    reasons = {}
    for goal in GOALS:
        winner = next((s for s in by_name.values() if goal["goal"] in s["goals"]), None)
        reasons[goal["goal"]] = (f"{winner['title']}: the best of {len(contest)} portfolios compared for this goal."
                                 if winner else "Nothing tried beats the current portfolio on this goal, so keep it.")
    table = [{"name": "Current portfolio (CI)", "kind": "current", "goals": [], "metrics": _metrics(ci, ci_cost)}]
    table += [{"name": n, "kind": "advisor", "goals": by_name.get(n, {}).get("goals", []),
               "metrics": _metrics(final["options"][n], ci_cost)} for n in advisor]
    table += [{"name": s["title"], "kind": "suggested", "goals": s["goals"], "metrics": s["metrics"]}
              for s in by_name.values() if s["source"] == "suggested"]
    return {"goals": [{k: g[k] for k in ("goal", "title", "means")} | {"result": reasons[g["goal"]]} for g in GOALS],
            "suggestions": list(by_name.values()), "table": table, "draws": final["draws"],
            "tried": len(singles) + len(unique)}
