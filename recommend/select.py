"""Pick the best overall outcome.

Best overall outcome = the highest portfolio score (scoring/: 60% holding scores, 40% simulation of the money
lasting and the liquidity margin) among portfolios that pass two guards:
  1. its money lasts at least as often as the current portfolio's (less a small tolerance), and
  2. ties are broken by the score before the cap at 40, so a client whose money fails everywhere still gets an answer.
A change is recommended only if the winner beats the current portfolio by MIN_POINTS_GAIN points and wins in at
least MIN_BATCH_WINS of the 5 draw batches; otherwise the answer is Keep."""
from __future__ import annotations

from . import config as K, moves as M
from scenarios import BAD_YEAR_PROB, BAD_YEAR_RANGE, CI_NAME
from scoring.portfolio import score_portfolios


RULE = {"best_outcome": "highest portfolio score among portfolios whose money lasts at least as often as today's",
        "min_points_gain": K.MIN_POINTS_GAIN, "min_batch_wins": K.MIN_BATCH_WINS, "lasts_tolerance": K.LASTS_TOLERANCE}


def _eligible(entry: dict, ci: dict) -> bool:
    return entry["prob_money_lasts"] >= ci["prob_money_lasts"] - K.LASTS_TOLERANCE


def _gain(entry: dict, ci: dict) -> float:
    """Points above the current portfolio, before the cap at 40, so that a client whose money fails in every
    portfolio can still tell a better one from a worse one. The guard on lasting protects against a cap-dodging pick."""
    return entry["uncapped_score"] - ci["uncapped_score"]


def recommend(client: dict, current: list[dict], advisor: dict[str, list[dict]], scenario: dict, *, seed: int = 7,
              draws_screen: int = K.DRAWS_SCREEN, draws_final: int = K.DRAWS_FINAL,
              bad_prob: float = BAD_YEAR_PROB, bad_range=BAD_YEAR_RANGE) -> dict:
    """advisor = {name: proposed portfolio} (may be empty). Returns the winner, a ranking and the reasons."""
    moves = M.generate(client, current)
    plans = {m["name"]: M.plan(current, [m]) for m in moves}
    screen = score_portfolios(client, current, {**advisor, **plans}, scenario, draws_screen, seed,
                              bad_prob, bad_range) if (advisor or plans) else None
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
            return {**base, "reasons": ["No change was found to try for this portfolio."], "candidates": []}
        ci = screen["current"]
        return {**base, "reasons": [f"None of the {len(moves)} moves tried raised the score without making the money "
                                    "last less often, so the current portfolio stays.",
                                    "This is evidence from simulations and history, not a guarantee."],
                "candidates": [{"name": n, "source": "generated", "score": e["score"], "uncapped_score": e["uncapped_score"],
                                "points_above_current": _gain(e, ci), "prob_money_lasts": e["prob_money_lasts"],
                                "eligible": _eligible(e, ci), "batches_better_than_current": e["batches_better_than_current"],
                                "moves": [x["label"] for x in moves if x["name"] == n]}
                               for n, e in sorted(screen["options"].items(), key=lambda item: screen["ranking"].index(item[0]))]}
    final = score_portfolios(client, current, finalists, scenario, draws_final, seed + 1, bad_prob, bad_range)
    ci = final["current"]
    ok = {n: e for n, e in final["options"].items() if _eligible(e, ci)}
    best = max(ok, key=lambda n: (ok[n]["score"], ok[n]["uncapped_score"], ok[n]["p10_after_tax_wealth"])) if ok else None
    entry = ok.get(best)
    steady = entry is not None and (ci["capped"] or entry["batches_better_than_current"] >= K.MIN_BATCH_WINS)
    wins = entry is not None and _gain(entry, ci) >= K.MIN_POINTS_GAIN and steady
    candidates = []
    for name, e in final["options"].items():
        candidates.append({"name": name, "source": "advisor" if name in advisor else "generated", "score": e["score"],
                           "uncapped_score": e["uncapped_score"],
                           "points_above_current": _gain(e, ci), "prob_money_lasts": e["prob_money_lasts"],
                           "eligible": _eligible(e, ci), "batches_better_than_current": e["batches_better_than_current"],
                           "moves": [x["label"] for x in built.get(name, [])]})
    candidates.sort(key=lambda c: (-c["eligible"], -c["score"], -c["uncapped_score"],
                                   -final["options"][c["name"]]["p10_after_tax_wealth"]))
    reasons = []
    if wins:
        reasons += [f"{best} scores {entry['score']:.1f} against {ci['score']:.1f} for the current portfolio "
                    f"(+{_gain(entry, ci):.1f}{', before the cap at 40' if ci['capped'] else ''})"
                    + ("" if ci["capped"] else f", and was ahead in {entry['batches_better_than_current']} of {entry['batches']} draw batches")
                    + ".",
                    f"Money lasts in {entry['prob_money_lasts']:.0%} of simulations (current: {ci['prob_money_lasts']:.0%})."]
        if best not in advisor and advisor:
            top = max(advisor, key=lambda n: final["options"][n]["score"])
            reasons.append(f"The advisor's best proposal ({top}) scores {final['options'][top]['score']:.1f}.")
    elif entry is not None:
        reasons.append(f"The best candidate ({best}) is only {_gain(entry, ci):+.1f} points from the current "
                       f"portfolio; a change needs at least +{K.MIN_POINTS_GAIN:.0f} points and {K.MIN_BATCH_WINS} of 5 batches.")
    else:
        reasons.append("Every candidate makes the money last less often than the current portfolio does.")
    reasons.append("This is evidence from simulations and history, not a guarantee.")
    return {"verdict": "Switch" if wins else "Keep", "winner": best if wins else None,
            "winner_is_advisor_option": bool(wins and best in advisor),
            "winner_moves": [x["label"] for x in built.get(best, [])] if wins else [],
            "_winner_moves": built.get(best, []) if wins else [],
            "winner_detail": entry if wins else None, "current": ci, "candidates": candidates, "reasons": reasons,
            "moves": [{k: v for k, v in m.items() if k != "new"} for m in moves], "draws": final["draws"],
            "rule": RULE}
