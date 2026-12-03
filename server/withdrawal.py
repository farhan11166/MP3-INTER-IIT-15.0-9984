"""Will the money last, and what spending would? For the current portfolio and every proposed option:

  * how often the money lasts to the last age on real-history simulations, and when it runs out on the Base path;
  * the highest yearly spending (today's dollars) that lasts in at least `target` of the simulations, and the
    withdrawal rate that means at retirement;
  * the extra capital that would make today's spending last that often;
  * why it runs out: spending against guaranteed income, the withdrawal rate against the sustainable one, fees and
    taxes paid, and whether the failing runs met bad markets in the first retirement years (sequence risk).

POST /api/withdrawal_intake with the intake form's JSON; optional withdrawal: {n_draws, seed, target}. The answer has
status "none" (with a note) when there is nothing to check: the client is already at the last age, or retires after it."""
from __future__ import annotations

import random
import statistics

from server import compare_intake as intake
from server.service import history_model

DEFAULT_DRAWS, DEFAULT_TARGET, STEPS = 30, 0.90, 9
DOUBLINGS = 8   # the search step doubles until the money stops lasting, so the answer is never the search's own cap
CI_NAME = "Current portfolio (no change)"


def _keep_all(current: list[dict]) -> list[dict]:
    return [{"id": h["id"], "keep": h["id"]} for h in current]


def _scaled(current: list[dict], options: dict[str, list[dict]], scale: float) -> tuple[list[dict], dict[str, list[dict]]]:
    """The holdings and every option with all dollar amounts multiplied by `scale`: values and cost bases of the
    current holdings, and the amounts kept or bought in each option (an option row's value is in dollars, so left
    alone it would park the extra money as cash and sell what it kept)."""
    held = [{**h, "value": float(h["value"]) * scale, **({"cost_basis": float(h["cost_basis"]) * scale} if h.get("cost_basis") is not None else {})}
            for h in current]
    plans = {name: [{**r, **({"value": float(r["value"]) * scale} if r.get("value") is not None else {})} for r in rows]
             for name, rows in options.items()}
    return held, plans


def withdrawal_intake(payload: dict) -> dict:
    import recommend  # noqa: F401  (puts projections/new on sys.path)
    from projection import check_client, run_options
    from scenarios import _horizon, _one_draw

    client, current, options = intake.convert(payload)
    settings = payload.get("withdrawal") or {}
    if not isinstance(settings, dict):
        raise ValueError("withdrawal must be an object")
    draws = int(settings.get("n_draws", DEFAULT_DRAWS))
    target = float(settings.get("target", DEFAULT_TARGET))
    if not 5 <= draws <= 300 or not 0.5 <= target <= 1.0:
        raise ValueError("withdrawal.n_draws must be 5..300 and target 0.5..1")
    client = check_client(client)
    years, rng = _horizon(client), random.Random(int(settings.get("seed", 7)))
    if years < 1:
        return {"status": "none", "note": f"The client is already {client['current_age']}, the last age of the projection; "
                                          "there are no years left to project, so the spending check does not apply."}
    retire, age0, last = max(client["retirement_age"], client["current_age"]), client["current_age"], max(90, *client["eval_ages"])
    if retire >= last:
        return {"status": "none", "note": f"Retirement at {retire} comes after the projection's last age ({last}), so no spending is "
                                          "drawn from the portfolio inside it. Add an evaluation age past the retirement age to check spending."}
    base = next(s for s in intake.DEFAULT_SCENARIOS if s.get("name") == "Base")
    sampler = history_model(current, list(options.values()), [base]).sampler(base)
    paths = [_one_draw(base, years, rng, sampler)[0] for _ in range(draws)]
    plans = {CI_NAME: _keep_all(current), **options}
    first_retirement_years = range(retire - age0, min(retire - age0 + 5, years))

    def strategies(cl: dict, scenario: dict) -> dict:
        """{plan name: strategy result} for one scenario (CI projected once)."""
        out = run_options(cl, current, options or {"_": _keep_all(current)}, [scenario])
        first = next(iter(out.values()))["scenarios"][0]
        got = {CI_NAME: first["strategies"]["CI"]}
        for name in options:
            got[name] = out[name]["scenarios"][0]["strategies"]["PI"]
        return got

    def lasts(cl: dict, scale: float = 1.0) -> dict:
        """{plan: share of draws in which the money lasts}, with every dollar amount scaled by `scale`."""
        held, scaled = _scaled(current, options, scale)
        count = {name: 0 for name in plans}
        for scenario in paths:
            out = run_options(cl, held, scaled or {"_": _keep_all(held)}, [scenario])
            first = next(iter(out.values()))["scenarios"][0]
            count[CI_NAME] += first["strategies"]["CI"]["first_shortfall_age"] is None
            for name in options:
                count[name] += out[name]["scenarios"][0]["strategies"]["PI"]["first_shortfall_age"] is None
        return {name: n / draws for name, n in count.items()}

    need = float(client["annual_income_need"])
    value_today = sum(float(h["value"]) for h in current)
    now = lasts(client)
    # per-draw detail for the current spending: failure ages and the early-retirement market of each run
    detail = {name: {"fail": [], "early_ok": [], "early_fail": []} for name in plans}
    for scenario in paths:
        got = strategies(client, scenario)
        early = statistics.fmean(scenario["paths"]["EQUITY"][t] for t in first_retirement_years) if len(first_retirement_years) else None
        for name, strat in got.items():
            if strat["first_shortfall_age"] is None:
                detail[name]["early_ok"].append(early)
            else:
                detail[name]["fail"].append(strat["first_shortfall_age"])
                detail[name]["early_fail"].append(early)
    base_run = strategies(client, base)

    def highest_need(name: str) -> float:
        """The highest yearly spending (today's dollars) whose money lasts in at least `target` of the draws. When
        today's spending lasts, the ceiling doubles until the money stops lasting, so a well-funded client's answer is
        not the search's own cap."""
        if now[name] >= target:
            lo = hi = need
            step = max(need, value_today * 0.04, 10000.0)
            for _ in range(DOUBLINGS):
                hi = lo + step
                if lasts({**client, "annual_income_need": hi})[name] < target:
                    break
                lo, step = hi, step * 2
            else:
                return hi   # lasts even at the highest level tried
        else:
            lo, hi = 0.0, need
        for _ in range(STEPS):
            mid = (lo + hi) / 2
            if lasts({**client, "annual_income_need": mid})[name] >= target:
                lo = mid
            else:
                hi = mid
        return lo

    def capital_multiple(name: str) -> float | None:
        """How many times today's holdings would make today's spending last in `target` of the draws."""
        if now[name] >= target:
            return 1.0
        lo, hi = 1.0, 4.0
        if lasts(client, hi)[name] < target:
            return None
        for _ in range(STEPS - 2):
            mid = (lo + hi) / 2
            if lasts(client, mid)[name] >= target:
                hi = mid
            else:
                lo = mid
        return hi

    rows = []
    for name in plans:
        strat = base_run[name]
        yearly = strat["yearly"]
        # the first retirement year's row; None when retirement comes after the projection ends
        at_retire = next((r for r in yearly if r["age"] == retire), None)
        guaranteed = at_retire["guaranteed_income"] if at_retire else 0.0
        wealth_r = at_retire["wealth_start"] if at_retire else None
        index_r = (1 + float(client["inflation"])) ** (retire - age0)
        need_r = need * index_r
        from_portfolio = max(0.0, need_r - guaranteed)
        sustainable = highest_need(name)
        sustainable_r = sustainable * index_r
        multiple = capital_multiple(name)
        end = strat["ages"][last]
        d = detail[name]
        fail_age = strat["first_shortfall_age"]
        rows.append({
            "name": name, "prob_money_lasts": now[name], "target": target,
            "average_failure_age": statistics.fmean(d["fail"]) if d["fail"] else None,
            "base_runs_out_at": fail_age, "base_years_short": (last - fail_age) if fail_age is not None else 0,
            "need_today": need, "need_at_retirement": need_r, "guaranteed_at_retirement": guaranteed,
            "from_portfolio_at_retirement": from_portfolio, "wealth_at_retirement": wealth_r,
            "withdrawal_rate_now": from_portfolio / wealth_r if wealth_r else None,
            "sustainable_need_today": sustainable, "sustainable_need_at_retirement": sustainable_r,
            "sustainable_withdrawal_rate": max(0.0, sustainable_r - guaranteed) / wealth_r if wealth_r else None,
            "spending_change": sustainable - need, "spending_change_share": (sustainable - need) / need if need > 0 else None,
            "retires_in_projection": at_retire is not None,
            "capital_multiple": multiple, "extra_capital_needed": (multiple - 1) * value_today if multiple else None,
            "fees_paid_base": end["cumulative_fees_and_charges"], "taxes_paid_base": end["cumulative_taxes"],
            "early_return_when_lasting": statistics.fmean(x for x in d["early_ok"] if x is not None) if any(x is not None for x in d["early_ok"]) else None,
            "early_return_when_failing": statistics.fmean(x for x in d["early_fail"] if x is not None) if any(x is not None for x in d["early_fail"]) else None,
        })
        rows[-1]["why"] = _why(rows[-1], client, retire, last, draws)
    best = max(rows, key=lambda r: (r["prob_money_lasts"], r["sustainable_need_today"]))
    return {"status": "ok", "draws": draws, "target": target, "retirement_age": retire, "last_age": last,
            "portfolios": rows, "best": best["name"],
            "note": "Spending is in today's dollars and rises with inflation. The sustainable level is the highest spending "
                    f"whose money lasts to {last} in at least {target:.0%} of {draws} simulations drawn from real history; the "
                    "withdrawal rate is the first retirement year's draw from the portfolio (spending less guaranteed income) "
                    "over the portfolio's value that year. Evidence, not a guarantee."}


def _why(r: dict, client: dict, retire: int, last: int, draws: int) -> list[str]:
    """Plain sentences on why the money does or does not last at today's spending."""
    out = []
    if r["prob_money_lasts"] >= r["target"]:
        out.append(f"At {r['need_today']:,.0f} dollars a year the money lasts to {last} in {r['prob_money_lasts']:.0%} of simulations. "
                   f"Spending could rise to about {r['sustainable_need_today']:,.0f} and still last in {r['target']:.0%}.")
        return out
    out.append(f"At {r['need_today']:,.0f} dollars a year the money lasts to {last} in only {r['prob_money_lasts']:.0%} of simulations"
               + (f", running out at {r['average_failure_age']:.0f} on average" if r["average_failure_age"] else "")
               + (f"; on the Base path it runs out at {r['base_runs_out_at']}, {r['base_years_short']} years short." if r["base_runs_out_at"] else "."))
    if r["withdrawal_rate_now"] is not None:
        out.append(f"At retirement ({retire}) spending is {r['need_at_retirement']:,.0f} a year in that year's dollars; guaranteed income "
                   f"(Social Security, pension, annuity payments) covers {r['guaranteed_at_retirement']:,.0f}, so the portfolio must pay "
                   f"{r['from_portfolio_at_retirement']:,.0f}: {r['withdrawal_rate_now']:.1%} of the {r['wealth_at_retirement']:,.0f} it holds then. "
                   f"A draw this portfolio sustains with {r['target']:.0%} confidence is about {r['sustainable_withdrawal_rate']:.1%}.")
    share = f", {r['spending_change_share']:+.0%}" if r["spending_change_share"] is not None else ""
    out.append(f"Spending of {r['sustainable_need_today']:,.0f} a year today ({r['spending_change']:+,.0f}{share}) "
               f"would last in {r['target']:.0%} of simulations"
               + (f"; so would today's spending with about {r['extra_capital_needed']:,.0f} more invested now." if r["extra_capital_needed"] else "."))
    failing, lasting = r["early_return_when_failing"], r["early_return_when_lasting"]
    if failing is not None and lasting is not None:
        if failing < lasting:
            out.append(f"Sequence risk: in the runs where the money ran out, stocks returned {failing:.1%} a year on average "
                       f"in the first five retirement years, against {lasting:.1%} in the runs where it lasted. "
                       "Selling into a weak market early in retirement is what breaks a plan; the withdrawal rate decides how exposed it is.")
        else:
            out.append(f"Not a sequence-risk story: the runs where the money ran out had stocks returning {failing:.1%} a year on average "
                       f"in the first five retirement years, no worse than the {lasting:.1%} in the runs where it lasted. "
                       "The spending level itself is too high for this portfolio, whatever the early markets do.")
    elif failing is not None:
        out.append("Every simulation ran out of money, so there is no run where it lasted to compare early markets against: "
                   "the spending level is the problem, not the timing of a bad market.")
    out.append(f"On the Base path, fees and charges take {r['fees_paid_base']:,.0f} and taxes {r['taxes_paid_base']:,.0f} over the projection; "
               "every dollar of either is a dollar not compounding.")
    return out
