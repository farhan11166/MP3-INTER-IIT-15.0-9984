"""One lead verdict. The headline is the recommender's own answer (the best overall outcome by portfolio score, see
select.py). Two other checks are shown as support and set the confidence; they never flip the headline:

  score       the recommender: did a portfolio beat the current one by the margin, with the money lasting as often?
  projection  the after-tax comparison on simulated paths drawn from real history (Bear, Base and Bull): is the option
              ahead of the current portfolio in at least 65% of paths in every scenario (Switch)?
  backtest    the switch replayed on real history: did it pay back its cost, per holding changed?

Confidence: High when no check disagrees, Medium when one does or is unclear, Low when two do."""
from __future__ import annotations

from . import config as K

SUPPORTS, AGAINST, UNCLEAR, MISSING = "supports", "against", "unclear", "unavailable"


def _simulation(comparison: dict | None, switching: bool) -> dict:
    name = "Projection"
    if not comparison or "overall" not in comparison:
        return {"name": name, "status": MISSING, "detail": "The after-tax comparison could not run."}
    verdicts = comparison["overall"]
    if switching:
        label = verdicts[comparison["options"][0]]["verdict"]
        detail = {"Switch": "Ahead of the current portfolio in at least 65% of simulations in every scenario.",
                  "Leans switch": "Ahead of the current portfolio more often than not, but not clearly enough, or not in "
                                  "every scenario.",
                  "Leans keep": "Ahead of the current portfolio in at most half of the simulations, or the money runs out "
                                "more often.",
                  "Needs cost basis": "Ahead often enough, but a holding it sells has no cost basis, so the tax on the "
                                      "sale is understated.",
                  "Keep": "Not ahead of the current portfolio often enough in simulations."}.get(label, "")
        return {"name": name, "status": {"Switch": SUPPORTS, "Keep": AGAINST}.get(label, UNCLEAR), "detail": detail,
                "verdict": label}
    ahead = [n for n, v in verdicts.items() if v["verdict"] == "Switch"]
    if ahead:
        return {"name": name, "status": AGAINST, "verdict": "Switch",
                "detail": f"The advisor's proposal {ahead[0]!r} looks ahead in simulations, but not by enough on the score."}
    leaning = [n for n, v in verdicts.items() if v["verdict"] in ("Leans switch", "Needs cost basis")]
    if leaning:   # not a clear "keep": the comparison leans the other way, so it does not back the headline
        return {"name": name, "status": UNCLEAR, "verdict": verdicts[leaning[0]]["verdict"],
                "detail": f"The advisor's proposal {leaning[0]!r} is ahead of the current portfolio more often than not "
                          "in simulations, but not clearly enough to recommend it."}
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
        average, typical = best["why"]["total"], best.get("typical_gain")
        # the switch rule accepts a gain in the middle simulated market (select.recommend). When a few extreme markets
        # make the average negative, quoting the average alone would read as "switch, and end up poorer"
        money = (f"Leaves {average:+,.0f} after tax at the last age on average." if typical is None or average > 0 else
                 f"Leaves {typical:+,.0f} after tax at the last age in the middle simulated market (the average is "
                 f"{average:+,.0f}: a few extreme markets pull it down).")
        score = {"name": "Score", "status": SUPPORTS,
                 "detail": f"{money} The money lasts in "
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


# ---------------------------------------------- the plain-language summary ----------------------------------------------
# What the top of the results page says, in short sentences with dollar amounts. Every figure comes from the
# recommender, the suggestions and one plain projection (Base scenario, no random crashes); nothing new is assumed.
BETTER_SHARE = 0.01  # an option is "better" or "worse" than keeping only if it moves wealth by more than 1% of the portfolio
# How the share of simulated markets in which the money lasts is put into words. These are choices, not facts: planners
# commonly want 85% to 90% before calling a spending plan safe.
SAFE_SHARE = 0.90    # at or above: "Yes, very likely"
THIN_SHARE = 0.75    # at or above (and under SAFE_SHARE): "Probably, but with little margin"; under it: "At risk"
PLACES = {"CONTRACT": "the annuity", "TAXABLE": "the regular account", "TRAD_IRA": "the IRA", "ROTH_IRA": "the Roth IRA"}


def _dollars(amount: float) -> str:
    step = 1000 if abs(amount) >= 10000 else 100
    return f"${round(abs(amount) / step) * step:,.0f}"


def _plain_note(note: str) -> str:
    """The projection's day-1 notes, in plain words."""
    import re
    m = re.match(r"\$([\d,]+) of (\w+) money is not allocated by the PI and is held as cash", note)
    if m:
        return f"${m.group(1)} from {PLACES.get(m.group(2), m.group(2))} is not reinvested and would sit in cash."
    m = re.match(r"(\w+): sale proceeds after costs cover ([\d.]+)% of the proposed purchases", note)
    if m:
        if float(m.group(2)) < 1:
            return (f"A new holding is set to be held in {PLACES.get(m.group(1), m.group(1))}, but nothing sold there pays "
                    "for it, and money cannot simply be moved into an IRA. Check the new holding's tax wrapper (for "
                    "example, choose Non-qualified when it replaces an annuity held outside an IRA).")
        if float(m.group(2)) >= 95:
            return ""  # exit charges shave a little off what can be bought: expected, not a problem
        return f"Only {m.group(2)}% of the new holdings in {PLACES.get(m.group(1), m.group(1))} can be paid for."
    m = re.match(r"(\w+): no cost basis given", note)
    if m:
        return f"{m.group(1)}: no cost basis was entered, so the tax on selling it is taken as zero."
    return note


def _deterministic(client: dict, current: list[dict], plan, scenario: dict) -> dict:
    """One projection in a normal market (Base rates, no crashes): when the money runs out and the day-1 costs."""
    from projection import run
    strategies = run(client, current, plan, [scenario])["scenarios"][0]["strategies"]
    strategy = strategies["PI"] if plan is not None else strategies["CI"]
    charges = strategy.get("day1_charges") or {}
    return {"runs_out": strategy["first_shortfall_age"],
            "day1": charges.get("exit_and_surrender", 0.0) + charges.get("purchase_fees", 0.0) + charges.get("tax_total", 0.0)}


def _affordable(client: dict, current: list[dict], scenario: dict) -> float:
    """The yearly spending (today's money) at which the current portfolio lasts to the last age in a normal market."""
    low, high = 0.0, float(client["annual_income_need"])
    for _ in range(18):
        mid = (low + high) / 2
        if _deterministic({**client, "annual_income_need": mid}, current, None, scenario)["runs_out"] is None:
            low = mid
        else:
            high = mid
    return low


def plain_summary(client: dict, current: list[dict], advisor: dict[str, list[dict]], rec: dict, suggestions: dict,
                  scenario: dict) -> dict:
    """{headline, why, changes, warnings, proposals: [{name, verdict, text, warnings}], money_lasts, alternatives}.

    The suggestion is the portfolio that leaves the most money after fees, switching costs and taxes while the money
    lasts at least as often as today (select.suggest, goal "most_money"); every option is judged on the same
    simulations. Wealth is the average after tax at the last evaluation age, in today's money (client's inflation)."""
    from projection import build_portfolio
    from .select import _fee_cost
    age0, last = client["current_age"], max(client["eval_ages"])
    inflation = client.get("inflation", 0.025)
    today = lambda amount: amount / (1 + inflation) ** max(0, last - age0)  # noqa: E731
    total = sum(float(h["value"]) for h in current)
    table = (suggestions or {}).get("table") or []
    ci = table[0]["metrics"] if table else (rec.get("current") or {})  # the same simulations as the options
    ci_fees = _fee_cost(client, current, None)["yearly_rate"]
    # how many simulated markets the figures below come from, so every share is written as a count ("75 of 100")
    draws = int(((suggestions or {}).get("draws") if table else None) or rec.get("draws") or 0)
    runs = f"{draws} simulated markets" if draws else "our simulated markets"
    count = lambda share: f"{round(share * draws)} of {draws}" if draws else f"{share:.0%}"  # noqa: E731
    out = {"why": [], "changes": [], "proposals": [], "alternatives": [], "draws": draws}

    def warnings_of(plan) -> list[str]:
        """Plain warnings, the ones that move money (cash left over, a wrong account) first."""
        import re
        _, day1 = build_portfolio(current, plan, age0, gross=False)
        sold = {item.get("holding") for item in day1.items if item.get("step") == "sell"}

        def applies(note: str) -> bool:   # a missing cost basis only matters for a holding this plan sells
            missing = re.match(r"(\w+): no cost basis given", note)
            return missing is None or missing.group(1) in sold
        notes = [n for n in dict.fromkeys(_plain_note(n) for n in day1.notes if applies(n)) if n]
        return sorted(notes, key=lambda n: 0 if ("cash" in n or "wrapper" in n) else 1)

    pick = next((s for s in (suggestions or {}).get("suggestions", []) if "most_money" in s["goals"]), None)
    if pick is not None and pick.get("_plan") is not None:
        plan, m = pick["_plan"], pick["metrics"]
        wealth = today(m["wealth_vs_current"])
        fees = m["yearly_fee_rate"]
        day1 = _deterministic(client, current, plan, scenario)["day1"]
        from_advisor = pick["source"] == "advisor"
        # the same decision as the lead verdict (select.recommend): when that says keep, this pick is the best of the
        # changes tried, offered as an option to look at, not as the recommendation
        keep = rec.get("verdict") == "Keep"
        out["headline"] = ((f"Keep the current portfolio; the closest alternative is {pick['name']}" if from_advisor
                            else "Keep the current portfolio; a few changes are worth a look") if keep
                           else f"We suggest: {pick['name']}" if from_advisor
                           else "We suggest a few changes to the current portfolio")
        if keep:
            out["why"].append("No change beat the current portfolio clearly and consistently enough to recommend it; "
                              "this is the best of the changes tried.")
        out["suggested_option"] = pick.get("option")
        out["suggested_name"] = pick["name"] if from_advisor else None  # the page's backtest card follows this proposal
        out["warnings"] = warnings_of(plan)
        if wealth > 0:
            out["why"].append(f"Averaged over {runs}, it ends with about {_dollars(wealth)} more after tax at age {last} "
                              "(today's money) than the current portfolio.")
        if fees < ci_fees - 0.0001:
            out["why"].append(f"Yearly fees fall from {ci_fees:.2%} to {fees:.2%} of the portfolio: about "
                              f"{_dollars((ci_fees - fees) * total)} a year less on today's balance.")
        out["why"].append(f"Switching costs about {_dollars(day1)} once (exit charges and tax on what is sold)."
                          if day1 >= 50 else "Switching costs nothing up front: no exit charges and no tax on the sales.")
        if m["prob_money_lasts"] > ci.get("prob_money_lasts", 0) + 0.005:
            out["why"].append(f"The money lasts to {last} in {count(m['prob_money_lasts'])} simulated markets, against "
                              f"{count(ci['prob_money_lasts'])} for the current portfolio.")
        elif ci.get("prob_money_lasts") is not None and ci["prob_money_lasts"] < SAFE_SHARE:
            # the switch is the smaller question when the plan itself is short of safe and the switch does not help it
            out["why"].append(f"It does not make the money last more often: {count(m['prob_money_lasts'])} simulated markets "
                              f"with it, {count(ci['prob_money_lasts'])} without. The bigger risk is the yearly spending, "
                              "not the choice of investments (see \"Will the money last?\").")
        if out["warnings"]:
            out["why"].append("Fix the problems listed below before acting on this; they change the numbers.")
        out["changes"] = [c.replace("Everything ", "All of ").replace(" changes", "") if c.startswith("Everything ") else c
                          for c in pick["changes"]] if not from_advisor else [f"Use {pick['name']} as entered."]
    else:
        out["headline"] = "We suggest keeping the current portfolio"
        tested = ("including the proposal entered" if len(advisor) == 1 else "including the proposals entered") if advisor else ""
        out["why"].append(f"No change we tested{', ' + tested + ',' if tested else ''} ends with clearly more money after fees, "
                          f"switching costs and taxes{f' across {runs}' if draws else ''}.")
        if ci.get("prob_money_lasts") is not None and ci["prob_money_lasts"] < SAFE_SHARE:
            out["why"].append(f"The money lasts to {last} in {count(ci['prob_money_lasts'])} simulated markets. The bigger risk "
                              "is the yearly spending, not the choice of investments (see \"Will the money last?\").")

    # each proposal the advisor entered, against keeping the current portfolio
    rows = {r["name"]: r["metrics"] for r in (suggestions or {}).get("table", []) if r.get("kind") == "advisor"}
    for name, plan in advisor.items():
        warnings = warnings_of(plan)
        m = rows.get(name)
        if m is None:
            out["proposals"].append({"name": name, "verdict": "Not compared", "text": "", "warnings": warnings})
            continue
        wealth = today(m["wealth_vs_current"])
        verdict = ("Better than keeping" if wealth > BETTER_SHARE * total
                   else "Worse than keeping" if wealth < -BETTER_SHARE * total else "About the same as keeping")
        text = (f"Averaged over {runs}, it ends with about {_dollars(wealth)} {'more' if wealth > 0 else 'less'} after tax "
                f"at age {last} (today's money)." if abs(wealth) >= 100 else "It hardly changes the money left at the end.")
        if abs(m["yearly_fee_rate"] - ci_fees) >= 0.0001:
            text += f" Yearly fees: {m['yearly_fee_rate']:.2%} instead of {ci_fees:.2%}."
        if (verdict == "Better than keeping" and ci.get("prob_money_lasts") is not None
                and m["prob_money_lasts"] < ci["prob_money_lasts"] - K.LASTS_TOLERANCE):
            verdict = "More money on average, but runs out more often"   # the guard the recommendation applies
            text += (f" The money lasts in {count(m['prob_money_lasts'])} simulated markets, against "
                     f"{count(ci['prob_money_lasts'])} for the current portfolio.")
        if wealth < -BETTER_SHARE * total and any("cash" in w or "wrapper" in w for w in warnings):
            text += " The main reason is the problem below."
        out["proposals"].append({"name": name, "verdict": verdict, "text": text, "warnings": warnings})

    # will the money last?
    need = float(client["annual_income_need"])
    normal = _deterministic(client, current, None, scenario)["runs_out"]
    chance = ci.get("prob_money_lasts")
    if normal is None and (chance is None or chance >= 0.5):
        # graded, not a flat yes: 77 of 100 is not a safe plan, and an advisor would not call it one
        level = "safe" if chance is None or chance >= SAFE_SHARE else "thin" if chance >= THIN_SHARE else "risk"
        answer = {"safe": "Yes, very likely" if chance is not None else "Yes, at average returns",
                  "thin": "Probably, but with little margin", "risk": "At risk"}[level]
        text = f"Spending {_dollars(need)} a year (today's money), the savings last past {last} at steady average returns"
        if chance is None:
            text += "."
        elif level == "safe":
            text += f", and in {count(chance)} simulated markets that include random crash years."
        else:
            failed = f"{draws - round(chance * draws)} of {draws}" if draws else f"{1 - chance:.0%} of"
            text += (f". But once crash years are included the money runs out before {last} in {failed} simulated markets "
                     f"(it lasts in {count(chance)}). A plan is usually called safe at about "
                     f"{round(SAFE_SHARE * 100)} of 100.")
        out["money_lasts"] = {"answer": answer, "level": level, "text": text,
                              "note": "" if level == "safe" else
                              "Switching investments changes this only a little; spending less, saving more or retiring "
                              "later changes it far more. The spending section below shows the amount that would be safe."}
    else:
        affordable = _affordable(client, current, scenario)
        at_retirement = need * (1 + inflation) ** max(0, client["retirement_age"] - age0)
        text = f"The client plans to spend {_dollars(need)} a year in today's money"
        text += (f" (about {_dollars(at_retirement)} a year by age {client['retirement_age']} with {inflation:.1%} inflation). "
                 if client["retirement_age"] > age0 else ". ")
        text += (f"Even at steady average returns the savings run out at about age {normal}. " if normal is not None
                 else "At steady average returns the savings last, but bad market years can empty them. ")
        if chance is not None:
            text += (f"The money lasted to {last} in only {count(chance)} simulated markets that include random crash years. "
                     if round(chance * (draws or 100)) > 0 else
                     f"The money did not last to {last} in any of the {runs}. ")
        text += (f"To last to {last} at steady average returns, spending would need to be about {_dollars(affordable)} a year "
                 "(today's money), or the client would need to save more or retire later.")
        out["money_lasts"] = {"answer": "Probably not" if (chance or 0) < 0.5 else "Not at average returns",
                              "level": "short", "text": text, "affordable": affordable, "runs_out_age": normal,
                              "note": "Switching investments changes this only a little; how much is spent each year "
                                      "matters far more."}

    # the stock share against the age rule the engine itself uses (110 minus age, tilted by risk tolerance): one line,
    # only when it is well off, because neither the score nor the switch verdict says anything about the overall mix
    try:
        from assets import ASSET_TYPES, MIX_BAND, normalise, target_equity_share
        specs = [normalise(h) for h in current]
        equity = sum(s["value"] for s in specs if ASSET_TYPES[s["asset_type"]] == "EQUITY")
        share, target = equity / total, target_equity_share(age0, client.get("risk_tolerance"))
        if abs(share - target) > MIX_BAND:
            out["mix"] = (f"Stocks are {share:.0%} of the current portfolio. A common guide for age {age0} at this risk "
                          f"tolerance is about {target:.0%}. "
                          + ("More in stocks means bigger falls in a crash, which hurts most in the years around retirement."
                             if share > target else "Less in stocks usually means slower growth over a long retirement."))
    except Exception:  # an unusual holding: say nothing about the mix
        pass

    # other good options, one line each; options with the same result are named together
    lines: dict[str, list[str]] = {}
    for s in (suggestions or {}).get("suggestions", []):
        if s.get("source") == "suggested" and s is not pick:
            m = s["metrics"]
            gain = today(m["wealth_vs_current"])
            money = ("about the same" if abs(gain) < 50 else f"{_dollars(gain)} {'more' if gain >= 0 else 'less'}")
            # what the option is: its first change, and how many more there are
            what = s["changes"][0].split(" (")[0] if s.get("changes") else s["name"]
            more = len(s.get("changes") or []) - 1
            what += f", and {more} more change{'s' if more > 1 else ''}" if more > 0 else ""
            result = f"{what}. That leaves {money} after tax at {last}, with fees of {m['yearly_fee_rate']:.2%} a year."
            goals = [g.strip() for g in s["title"].replace("Best for: ", "").lower().split(",")]
            lines.setdefault(result, []).extend(goals)
    out["alternatives"] = [f"If {' or '.join(goals)} matters most: {result}" for result, goals in lines.items()]
    out.setdefault("warnings", [])
    return out
