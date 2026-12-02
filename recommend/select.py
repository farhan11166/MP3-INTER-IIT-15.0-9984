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
    richer = entry is not None and entry["why"]["total"] >= bar   # meaningfully more after-tax money at the last age
    wins = entry is not None and _gain(entry, ci) >= K.MIN_POINTS_GAIN and steady and richer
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
        reasons += [f"{best} leaves {entry['why']['total']:+,.0f} after tax at the last age on average, and scores "
                    f"{entry['score']:.1f} against {ci['score']:.1f} for the current portfolio "
                    f"(+{_gain(entry, ci):.1f}), ahead in {entry['batches_better_than_current']} of {entry['batches']} draw batches.",
                    f"Money lasts in {entry['prob_money_lasts']:.0%} of simulations (current: {ci['prob_money_lasts']:.0%})."]
        if best not in advisor and advisor:
            top = max(advisor, key=lambda n: final["options"][n]["score"])
            reasons.append(f"The advisor's best proposal ({top}) scores {final['options'][top]['score']:.1f}.")
    elif entry is not None and not richer:
        reasons.append(f"The best candidate ({best}) leaves {entry['why']['total']:+,.0f} after tax at the last age on "
                       f"average, under the {bar:,.0f} needed to be worth a change (it scores {_gain(entry, ci):+.1f} points).")
    elif entry is not None and not steady:
        reasons.append(f"The best candidate ({best}) leaves {entry['why']['total']:+,.0f} after tax at the last age on "
                       f"average, but is ahead in only {entry['batches_better_than_current']} of {entry['batches']} draw "
                       f"batches; a change needs {K.MIN_BATCH_WINS}.")
    elif entry is not None:
        reasons.append(f"The best candidate ({best}) scores {_gain(entry, ci):+.1f} points against the current portfolio; "
                       f"a change may not score lower.")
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
