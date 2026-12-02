"""One lead verdict. The headline is the recommender's own answer (the best overall outcome by portfolio score, see
select.py). Two other checks are shown as support and set the confidence; they never flip the headline:

  score       the recommender: did a portfolio beat the current one by the margin, with the money lasting as often?
  projection  the after-tax comparison on simulated paths drawn from real history (Bear, Base and Bull): is the option
              ahead of the current portfolio in at least 65% of paths in every scenario (Switch)?
  backtest    the switch replayed on real history: did it pay back its cost, per holding changed?

Confidence: High when no check disagrees, Medium when one does or is unclear, Low when two do."""
from __future__ import annotations

SUPPORTS, AGAINST, UNCLEAR, MISSING = "supports", "against", "unclear", "unavailable"


def _simulation(comparison: dict | None, switching: bool) -> dict:
    name = "Projection"
    if not comparison or "overall" not in comparison:
        return {"name": name, "status": MISSING, "detail": "The after-tax comparison could not run."}
    verdicts = comparison["overall"]
    if switching:
        label = verdicts[comparison["options"][0]]["verdict"]
        detail = {"Switch": "Ahead of the current portfolio in at least 65% of simulations in every scenario.",
                  "Keep": "Not ahead of the current portfolio often enough in simulations.",
                  "Can't tell yet": "The result changes with the scenario, or a cost basis is missing."}[label]
        return {"name": name, "status": {"Switch": SUPPORTS, "Keep": AGAINST}.get(label, UNCLEAR), "detail": detail,
                "verdict": label}
    ahead = [n for n, v in verdicts.items() if v["verdict"] == "Switch"]
    if ahead:
        return {"name": name, "status": AGAINST, "verdict": "Switch",
                "detail": f"The advisor's proposal {ahead[0]!r} looks ahead in simulations, but not by enough on the score."}
    return {"name": name, "status": SUPPORTS, "verdict": "Keep",
            "detail": "No proposed option is ahead of the current portfolio often enough in simulations."}


def _history(backtest: dict | None, switching: bool) -> dict:
    name = "Backtest"
    if not switching:
        return {"name": name, "status": MISSING, "detail": "Nothing to replay when the current portfolio is kept."}
    if not backtest or backtest.get("unavailable") or backtest.get("status") != "ok":
        why = (backtest or {}).get("unavailable") or "history is missing for a holding"
        return {"name": name, "status": MISSING, "detail": f"The history backtest could not run: {why}"}
    changed = [d for d in backtest["decisions"] if d["transition_action"] != "RET_AS_IS"]
    if not changed:
        return {"name": name, "status": MISSING, "detail": "No holding changes, so there is nothing to replay."}
    approved = [d for d in changed if d["approve_sleeve"]]
    if len(approved) == len(changed):
        return {"name": name, "status": SUPPORTS, "detail": f"On real history every changed holding ({len(changed)}) paid back its switching cost."}
    if not approved:
        reason = changed[0]["reason"].replace("_", " ")
        return {"name": name, "status": AGAINST, "detail": f"On real history none of the {len(changed)} changed holding(s) was approved ({reason})."}
    return {"name": name, "status": UNCLEAR, "detail": f"On real history {len(approved)} of {len(changed)} changed holdings were approved."}


def lead_verdict(rec: dict, comparison: dict | None, backtest: dict | None) -> dict:
    """The headline, its one-line reason, the three checks and the confidence."""
    switching = rec["verdict"] == "Switch"
    if switching:
        best = rec["winner_detail"]
        score = {"name": "Score", "status": SUPPORTS,
                 "detail": f"Leaves {best['why']['total']:+,.0f} after tax at the last age on average. The money lasts in "
                           f"{best['prob_money_lasts']:.0%} of simulations (current: {rec['current']['prob_money_lasts']:.0%}). "
                           f"Scores {best['score']:.1f} against {rec['current']['score']:.1f}."}
        headline = "Switch to: " + rec["winner"]
    else:
        top = rec["candidates"][0] if rec["candidates"] else None
        score = {"name": "Score", "status": SUPPORTS,
                 "detail": rec["reasons"][0] if top else "No change was found to try."}
        headline = "Keep the current portfolio"
    checks = [score, _simulation(comparison, switching), _history(backtest, switching)]
    against = [c for c in checks if c["status"] == AGAINST]
    unclear = [c for c in checks if c["status"] == UNCLEAR]
    if len(against) >= 2:
        confidence = "Low"
    elif against or unclear:
        confidence = "Medium"
    else:
        confidence = "High"
    reason = score["detail"]
    for c in against + unclear:
        reason += f" But {c['name'].lower()} disagrees: {c['detail']}"
    return {"headline": headline, "verdict": rec["verdict"], "winner": rec.get("winner"), "confidence": confidence,
            "reason": reason, "checks": checks,
            "note": "The headline is the best overall outcome by portfolio score. The simulation and history checks set the "
                    "confidence but never change the headline. Evidence from simulations and history, not a guarantee."}
