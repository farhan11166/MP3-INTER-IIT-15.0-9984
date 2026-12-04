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
from server import parallel
from server.service import history_model

DEFAULT_DRAWS, DEFAULT_TARGET, STEPS = 100, 0.90, 9   # the same draws and seed as the comparison, score and recommendation
DOUBLINGS = 8   # the search step doubles until the money stops lasting, so the answer is never the search's own cap
CI_NAME = "Current portfolio (no change)"
PARALLEL_FROM = 40   # draws from which one plan per worker process pays for itself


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


def _engine():
    import recommend  # noqa: F401  (puts projections/new on sys.path)
    import projection
    return projection


class _Search:
    """What the spending searches need, as plain values, so one plan's search can run in its own process.

    A plan is the current portfolio, a proposed option, or the current portfolio under other withdrawal settings.
    Each plan is projected on its own: a check of one plan never projects the others."""

    def __init__(self, client: dict, current: list[dict], options: dict, plans: dict, paths: list[dict], target: float):
        self.client, self.current, self.options, self.plans, self.paths, self.target = client, current, options, plans, paths, target
        self.draws = len(paths)
        # the fewest lasting draws that meet the target: once a check has that many, or can no longer reach it, it is decided
        self.needed = next(k for k in range(self.draws + 1) if k / self.draws >= target)
        self.need = float(client["annual_income_need"])
        self.value_today = sum(float(h["value"]) for h in current)

    @staticmethod
    def _at_scale(cl: dict, scale: float) -> dict:
        """The client of a scaled copy: an IRA contribution the proposal makes is scaled with every other amount, so
        the year's limit is scaled too (the copy asks how much capital the plan needs, not whether a larger
        contribution would be allowed)."""
        return cl if scale == 1.0 else {**cl, "contribution_scale": scale}

    def _sides(self, cl: dict, name: str, opts: dict) -> tuple[dict, list[dict] | None]:
        """The client and the proposal to project for one plan (no proposal: the current portfolio)."""
        if self.plans[name]:
            return {**cl, **self.plans[name]}, None
        return cl, (None if name == CI_NAME else opts[name])

    def full(self, cl: dict, scenario: dict, name: str) -> dict:
        """The whole strategy result of one plan in one scenario."""
        cl, proposal = self._sides(cl, name, self.options)
        return _engine().run_strategy(cl, self.current, proposal, scenario)

    def paid(self, cl: dict, scenario: dict, name: str, scale: float = 1.0, age_only: bool = False) -> dict:
        """Whether one plan's spending was paid in one scenario, with every dollar amount scaled by `scale`.
        age_only: only first_shortfall_age is read, so the projection may stop at the first short year."""
        held, opts = (self.current, self.options) if scale == 1.0 else _scaled(self.current, self.options, scale)
        cl, proposal = self._sides(self._at_scale(cl, scale), name, opts)
        return _engine().spending_outcome(cl, held, proposal, scenario, age_only=age_only)

    def meets(self, cl: dict, name: str, order: list[int], scale: float = 1.0) -> bool:
        """Whether one plan's money lasts in at least `target` of the draws. The same answer as counting every draw:
        it stops as soon as the count can no longer change it, and tries the draws that failed before first."""
        held, opts = (self.current, self.options) if scale == 1.0 else _scaled(self.current, self.options, scale)
        cl, proposal = self._sides(self._at_scale(cl, scale), name, opts)
        outcome = _engine().spending_outcome
        ok = failed = 0
        for i in order:
            if outcome(cl, held, proposal, self.paths[i], age_only=True)["first_shortfall_age"] is None:
                ok += 1
                if ok >= self.needed:
                    return True
            else:
                failed += 1
                if failed > self.draws - self.needed:
                    return False
        return ok >= self.needed

    def highest_need(self, name: str, lasting: float, order: list[int]) -> float:
        """The highest yearly spending (today's dollars) whose money lasts in at least `target` of the draws. When
        today's spending lasts, the ceiling doubles until the money stops lasting, so a well-funded client's answer is
        not the search's own cap."""
        client, need = self.client, self.need
        if lasting >= self.target:
            lo = hi = need
            step = max(need, self.value_today * 0.04, 10000.0)
            for _ in range(DOUBLINGS):
                hi = lo + step
                if not self.meets({**client, "annual_income_need": hi}, name, order):
                    break
                lo, step = hi, step * 2
            else:
                return hi   # lasts even at the highest level tried
        else:
            lo, hi = 0.0, need
        for _ in range(STEPS):
            mid = (lo + hi) / 2
            if self.meets({**client, "annual_income_need": mid}, name, order):
                lo = mid
            else:
                hi = mid
        return lo

    def capital_multiple(self, name: str, lasting: float, order: list[int]) -> float | None:
        """How many times today's holdings would make today's spending last in `target` of the draws. When four times
        is not enough the ceiling keeps doubling, so a plan that is far short gets a figure, not just "more than";
        None only when even the last ceiling tried (about a thousand times) is not enough."""
        if lasting >= self.target:
            return 1.0
        lo, hi = 1.0, 4.0
        for _ in range(DOUBLINGS + 1):
            if self.meets(self.client, name, order, hi):
                break
            lo, hi = hi, hi * 2
        else:
            return None
        for _ in range(STEPS - 2):
            mid = (lo + hi) / 2
            if self.meets(self.client, name, order, mid):
                hi = mid
            else:
                lo = mid
        return hi

    def ages(self, name: str) -> list:
        """The age one plan's money ran out in each draw at today's spending (None: it lasted)."""
        return [self.paid(self.client, scenario, name, age_only=True)["first_shortfall_age"] for scenario in self.paths]

    def search(self, name: str, ages: list, part: str) -> dict:
        """One of a plan's two searches, given its `ages`: "spending" is the spending that lasts and, under
        guardrails, the cuts that level needs; "capital" is the capital that would make today's spending last."""
        lasting = sum(age is None for age in ages) / self.draws
        # the draws that ran out first, earliest first: a level that fails is then found out after a few draws
        order = sorted(range(self.draws), key=lambda i: (ages[i] is None, ages[i] or 0))
        if part == "capital":
            return {"multiple": self.capital_multiple(name, lasting, order)}
        sustainable = self.highest_need(name, lasting, order)
        cut_share = lowest = None
        if (self.plans[name].get("spending_rule") or self.client["spending_rule"]) == "guardrails":
            at_level = {**self.client, "annual_income_need": sustainable}
            runs = [self.paid(at_level, scenario, name)["spending_cuts"] for scenario in self.paths]
            cut = [r for r in runs if r["years_reduced"]]
            cut_share = len(cut) / self.draws
            lowest = statistics.fmean(r["lowest_spending_today"] for r in cut) if cut else None
        return {"sustainable": sustainable, "cut_share": cut_share, "lowest": lowest}


# Jobs for the worker processes: the _Search values, then what to do with them.
def _ages_job(job: tuple) -> list:
    state, name = job
    return _Search(*state).ages(name)


def _search_job(job: tuple) -> dict:
    state, name, ages, part = job
    return _Search(*state).search(name, ages, part)


def withdrawal_intake(payload: dict) -> dict:
    projection = _engine()
    check_client = projection.check_client
    from scenarios import _horizon, _one_draw

    payload, refused = intake.screen_payload(payload)   # a refused proposal is left out; the others still run
    client, current, options = intake.convert(payload)
    settings = payload.get("withdrawal") or {}
    if not isinstance(settings, dict):
        raise ValueError("withdrawal must be an object")
    draws = int(settings.get("n_draws", DEFAULT_DRAWS))
    target = float(settings.get("target", DEFAULT_TARGET))
    if not 5 <= draws <= 300 or not 0.5 <= target <= 1.0:
        raise ValueError("withdrawal.n_draws must be 5..300 and target 0.5..1")
    client = check_client(client)
    years, rng = _horizon(client), random.Random(int(settings.get("seed", 8)))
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
    # the plans: the current portfolio, every option, and the current portfolio under the other withdrawal settings
    plans = {CI_NAME: {}, **{name: {} for name in options}}
    variants = _variants(client, current, (payload.get("client") or {}))
    plans.update({name: settings for name, settings in variants.items()})
    first_retirement_years = range(retire - age0, min(retire - age0 + 5, years))

    need = float(client["annual_income_need"])
    value_today = sum(float(h["value"]) for h in current)
    state = (client, current, options, plans, paths, target)
    search = _Search(*state)
    # The plans do not depend on each other, and nor do a plan's two searches, so each runs in its own worker process
    # when there are enough draws to be worth it: first every plan at today's spending, then the searches.
    spread = parallel.map_jobs if draws >= PARALLEL_FROM else (lambda job, jobs: [job(j) for j in jobs])
    ages = dict(zip(plans, spread(_ages_job, [(state, name) for name in plans])))
    found = {name: {"ages": ages[name]} for name in plans}
    searches = [(name, part) for name in plans for part in ("spending", "capital")]
    for (name, _), result in zip(searches, spread(_search_job, [(state, name, ages[name], part) for name, part in searches])):
        found[name].update(result)
    now = {name: sum(age is None for age in ages[name]) / draws for name in plans}
    # per-draw detail for the current spending: failure ages and the early-retirement market of each run
    detail = {name: {"fail": [], "early_ok": [], "early_fail": []} for name in plans}
    for index, scenario in enumerate(paths):
        early = statistics.fmean(scenario["paths"]["EQUITY"][t] for t in first_retirement_years) if len(first_retirement_years) else None
        for name in plans:
            age = found[name]["ages"][index]
            if age is None:
                detail[name]["early_ok"].append(early)
            else:
                detail[name]["fail"].append(age)
                detail[name]["early_fail"].append(early)
    base_run = {name: search.full(client, base, name) for name in plans}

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
        # to the nearest dollar, half up, so the table, the sentences and the browser all print the same figure
        sustainable = float(int(found[name]["sustainable"] + 0.5))
        sustainable_r = sustainable * index_r
        multiple = found[name]["multiple"]
        end = strat["ages"][last]
        d = detail[name]
        fail_age = strat["first_shortfall_age"]
        # under guardrails, the cuts the sustainable spending level needs across the draws (the Base path is smooth)
        cut_share, lowest = found[name]["cut_share"], found[name]["lowest"]
        rows.append({
            "name": name, "variant": bool(plans[name]), "settings": plans[name], "prob_money_lasts": now[name], "target": target,
            "cut_share_at_sustainable": cut_share, "lowest_spending_at_sustainable": lowest,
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
    best = max((r for r in rows if not r["variant"]), key=lambda r: (r["prob_money_lasts"], r["sustainable_need_today"]))
    ci = rows[0]
    return {"status": "ok", "refused": refused, "draws": draws, "target": target, "retirement_age": retire, "last_age": last,
            "portfolios": rows, "best": best["name"],
            "spending_rule": intake.spending_rule(payload),
            "settings": {k: client[k] for k in ("withdrawal_strategy", "withdrawal_bracket", "spending_rule", "liquidity_buffer")},
            "suggested_withdrawal_rate": ci["sustainable_withdrawal_rate"], "suggested_need_today": ci["sustainable_need_today"],
            "suggestion": _suggestion(ci, retire, target),
            "strategy_notes": [_strategy_note(r, ci, target) for r in rows if r["variant"]],
            "note": f"Spending is in today's dollars and rises with inflation. Spending \"lasts\" when the money reaches age {last} "
                    f"in at least {target:.0%} of {draws} simulated markets drawn from real history. The withdrawal rate is what "
                    "the portfolio pays in the first retirement year (spending minus Social Security, pension and annuity "
                    "income) divided by its value that year. Evidence, not a guarantee."}


def _variants(client: dict, current: list[dict], form: dict) -> dict[str, dict]:
    """The current portfolio under the withdrawal settings the advisor did not pick: {row name: client overrides}."""
    out = {}
    if any(h.get("account") == "TRAD_IRA" for h in current):
        if client["withdrawal_strategy"] == "conventional":
            out[f"Current portfolio: what if money comes from the IRA first, up to the top of the {client['withdrawal_bracket']:.0%} tax bracket"] = {"withdrawal_strategy": "bracket_fill"}
        else:
            out["Current portfolio: what if taxable money is spent first, then the IRA, then the Roth"] = {"withdrawal_strategy": "conventional"}
    if client["spending_rule"] == "fixed":
        out["Current portfolio: what if spending is cut 10% after the portfolio falls behind plan (guardrails)"] = {"spending_rule": "guardrails"}
    else:
        out["Current portfolio: what if spending is never cut (no guardrails)"] = {"spending_rule": "fixed"}
    buffer = form.get("min_liquidity_buffer")
    try:
        buffer = float(buffer) if buffer not in (None, "") else 0.0
    except (TypeError, ValueError):
        buffer = 0.0
    has_cash = any(h.get("asset_type") in ("CHECKING", "SAVINGS", "MONEY_MARKET") for h in current)
    if buffer > 0 and has_cash and not client["liquidity_buffer"]:
        out[f"Current portfolio: what if ${buffer:,.0f} is kept in cash to spend in years stocks fall"] = {"liquidity_buffer": buffer}
    elif client["liquidity_buffer"]:
        out["Current portfolio: what if cash is spent first (no reserve held back)"] = {"liquidity_buffer": 0.0}
    return out


def _strategy_note(r: dict, ci: dict, target: float) -> str:
    """One sentence on what a withdrawal setting changes for the current portfolio, in dollars."""
    label = r["name"].split(": ", 1)[1].removeprefix("what if ")
    a, b = r["sustainable_need_today"], ci["sustainable_need_today"]
    odds = f"{target:.0%} of simulated markets"
    if b > 0 and abs(a - b) / b < 0.01:
        verdict = f"makes little difference: about ${a:,.0f} a year lasts in {odds} either way"
    elif a > b:
        change = f" ({(a - b) / b:+.0%})" if b else ""
        verdict = f"lets spending rise to about ${a:,.0f} a year from ${b:,.0f}{change}, still lasting in {odds}"
    else:
        verdict = f"lowers the spending that lasts in {odds} to about ${a:,.0f} a year, from ${b:,.0f}"
    extra = ""
    lasts = f"; at today's spending the money lasts in {r['prob_money_lasts']:.0%} of them, against {ci['prob_money_lasts']:.0%} now"
    if r["settings"].get("spending_rule") == "guardrails":
        share, lowest = r["cut_share_at_sustainable"], r["lowest_spending_at_sustainable"]
        cost = (f"but spending is cut in some year in {share:.0%} of them (to about ${lowest:,.0f} at the lowest, in today's dollars)"
                if share else "with no spending cut in any of them")
        extra = f"{lasts}, {cost}"
    elif r["prob_money_lasts"] != ci["prob_money_lasts"]:
        extra = lasts
    return f"If {label}: this {verdict}{extra}."


def _suggestion(r: dict, retire: int, target: float) -> str:
    """One sentence on the withdrawal rate the current portfolio can carry, against the one planned."""
    now, can = r["withdrawal_rate_now"], r["sustainable_withdrawal_rate"]
    odds = f"{target:.0%} of simulated markets"
    amount = f"${r['sustainable_need_today']:,.0f} a year in today's dollars"
    if now is None or can is None:
        return f"The current portfolio can pay about {amount} and still last in {odds}."
    takes = f"The plan takes {now:.1%} of the portfolio in the first retirement year (age {retire})."
    if can > now * 1.02:
        return f"{takes} There is room for more: {can:.1%}, about {amount}, still lasts in {odds}."
    if can < now * 0.98:
        return f"{takes} That is too much: only {can:.1%}, about {amount}, lasts in {odds}."
    return f"{takes} That is about right: {can:.1%}, about {amount}, lasts in {odds}."


def _why(r: dict, client: dict, retire: int, last: int, draws: int) -> list[str]:
    """Plain sentences on why the money does or does not last at today's spending."""
    out = []
    if r["prob_money_lasts"] >= r["target"]:
        out.append(f"At ${r['need_today']:,.0f} a year the money lasts to {last} in {r['prob_money_lasts']:.0%} of simulated markets. "
                   f"Spending could rise to about ${r['sustainable_need_today']:,.0f} and still last in {r['target']:.0%}.")
        return out
    out.append(f"At ${r['need_today']:,.0f} a year the money lasts to {last} in only {r['prob_money_lasts']:.0%} of simulated markets"
               + (f", and runs out at about {r['average_failure_age']:.0f} on average" if r["average_failure_age"] else "")
               + (f". At steady average returns it runs out at {r['base_runs_out_at']}, {r['base_years_short']} years short." if r["base_runs_out_at"] else "."))
    if r["withdrawal_rate_now"] is not None:
        out.append(f"At retirement ({retire}) spending is ${r['need_at_retirement']:,.0f} a year in that year's dollars. Social Security, "
                   f"pension and annuity payments cover ${r['guaranteed_at_retirement']:,.0f}, so the portfolio must pay "
                   f"${r['from_portfolio_at_retirement']:,.0f}: {r['withdrawal_rate_now']:.1%} of the ${r['wealth_at_retirement']:,.0f} it holds then. "
                   f"It can safely pay about {r['sustainable_withdrawal_rate']:.1%}.")
    share = f", {r['spending_change_share']:+.0%}" if r["spending_change_share"] is not None else ""
    change = f"{'-' if r['spending_change'] < 0 else '+'}${abs(r['spending_change']):,.0f}"
    out.append(f"Spending of ${r['sustainable_need_today']:,.0f} a year today ({change}{share}) "
               f"would last in {r['target']:.0%} of simulated markets"
               + (f". So would today's spending with about ${r['extra_capital_needed']:,.0f} more invested now"
                  + (f", {r['capital_multiple'] - 1:.0f} times today's portfolio: the plan depends on the spending, not on which investments are held."
                     if r["capital_multiple"] > 4 else ".") if r["extra_capital_needed"] else "."))
    failing, lasting = r["early_return_when_failing"], r["early_return_when_lasting"]
    if failing is not None and lasting is not None:
        if failing < lasting:
            out.append(f"Sequence risk: where the money ran out, stocks returned {failing:.1%} a year in the first five retirement "
                       f"years, against {lasting:.1%} where it lasted. A weak market early in retirement, while money is being "
                       "taken out, is what breaks the plan.")
        else:
            out.append(f"Not a sequence-risk story: early markets were no worse where the money ran out ({failing:.1%} a year in the "
                       f"first five retirement years, against {lasting:.1%} where it lasted). The spending is simply too high "
                       "for this portfolio.")
    elif failing is not None:
        out.append("Every simulation ran out of money, so the spending level is the problem, not the timing of a bad market.")
    out.append(f"At steady average returns, fees and charges take ${r['fees_paid_base']:,.0f} and taxes ${r['taxes_paid_base']:,.0f} "
               "over the projection.")
    return out


