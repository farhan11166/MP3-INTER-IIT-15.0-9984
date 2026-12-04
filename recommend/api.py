"""POST /api/recommend_intake: the intake form's JSON in, a recommended portfolio out."""
from __future__ import annotations

from .intake_format import option_from_moves
from .select import recommend, suggest
from .verdict import lead_verdict, plain_summary

NAME = "Recommended portfolio"


def recommend_intake(payload: dict) -> dict:
    """The same body as /api/compare_intake. The advisor's proposed options (if any) compete with generated ones.
    Optional: payload["recommend"] = {seed, draws_screen, draws_final}; payload["options"] is passed on to the backtest.

    Adds to the result:
      winner_option     the winning portfolio as an intake-form proposed option (paste it into proposed_options)
      suggested_option  when the advisor gave no proposal: the winner, or else the best generated candidate, as a
                        proposed option the page can compare and load into the form (None when nothing was found);
                        suggested_is_recommended says whether it is the winner or only the best thing tried
      backtest          the history backtest (/api/analyze) of the winner against the current portfolio, or
                        {"unavailable": reason} when history for it cannot be built"""
    from server import compare_intake as intake, service
    # a proposal the projection refuses is left out (and reported); the others, and the search, still run
    payload, refused = intake.screen_payload(payload)
    client, current, advisor = intake.convert(payload)
    settings = payload.get("recommend") or {}
    scenario = next(s for s in intake.DEFAULT_SCENARIOS if s.get("name") == "Base")
    kwargs = {k: int(settings[k]) for k in ("seed", "draws_screen", "draws_final") if k in settings}
    for key in ("draws_screen", "draws_final"):   # the same ceiling as /api/compare, so one request cannot tie up the server
        if key in kwargs and not 1 <= kwargs[key] <= 500:
            raise ValueError(f"recommend.{key} must be between 1 and 500")
    # the same real-history paths as the comparison; generated moves only buy equity and bond index funds
    kwargs["sampler"] = service.history_model(current, list(advisor.values()) + [[{"asset_type": "ETF"}, {"asset_type": "BOND_FUND"}]],
                                              [scenario]).sampler(scenario)
    out = recommend(client, current, advisor, scenario, **kwargs)
    moves = out.pop("_winner_moves", [])
    candidate_moves = out.pop("_candidate_moves", {})
    option = None
    if out["winner"]:
        if out["winner_is_advisor_option"]:
            option = payload["proposed_options"][list(advisor).index(out["winner"])]
        else:
            option = option_from_moves(payload, moves, f"{NAME}: {out['winner']}")
    out["winner_option"] = option
    out["suggested_option"], out["suggested_is_recommended"] = None, bool(option)
    if not payload.get("proposed_options"):
        if option is not None:
            out["suggested_option"] = option
        else:   # the best thing tried, so the advisor has something concrete to compare and edit
            best = next((c for c in out["candidates"] if c["name"] in candidate_moves), None)
            if best is not None:
                out["suggested_option"] = option_from_moves(payload, candidate_moves[best["name"]], f"Suggested (not recommended): {best['name']}")
    out["backtest"] = None
    if option is not None:
        body = {k: v for k, v in payload.items() if k not in ("recommend", "proposed_options", "compare")}
        body["proposed_options"] = [option]
        try:
            out["backtest"] = service.analyze(body)
        except (ValueError, KeyError) as error:
            out["backtest"] = {"unavailable": str(error)}
    out["comparison_error"] = None
    compare = {"n_draws": 100, **(payload.get("compare") or {})}
    body = {k: v for k, v in payload.items() if k not in ("recommend", "compare")}
    try:  # the simulation check: the winner on its own, or (when keeping) the advisor's own options
        if option is not None:
            comparison = service.compare_intake({**body, "proposed_options": [option], "compare": compare})
        elif payload.get("proposed_options"):
            comparison = service.compare_intake({**body, "compare": compare})
        else:
            comparison = None
    except (ValueError, KeyError) as error:
        comparison, out["comparison_error"] = None, str(error)
    out["lead"] = lead_verdict(out, comparison, out["backtest"])
    try:  # several proposals, each the best found for one goal (most money, safest income, lowest tax, lowest cost)
        out["suggestions"] = suggest(payload, client, current, advisor, scenario, **kwargs)
    except (ValueError, KeyError) as error:
        out["suggestions"] = {"error": str(error)}
    try:  # the short, plain-language answer shown at the top of the results page
        out["plain"] = plain_summary(client, current, advisor, out, out["suggestions"], scenario)
        fee_warnings = service.fund_fee_warnings(payload)
        out["plain"]["warnings"] = fee_warnings + out["plain"]["warnings"]
        fix = "Fix the problems listed below before acting on this; they change the numbers."
        if fee_warnings and out["plain"]["changes"] and fix not in out["plain"]["why"]:
            out["plain"]["why"].append(fix)
    except (ValueError, KeyError) as error:
        out["plain"] = {"error": str(error)}
    for item in (out["suggestions"] or {}).get("suggestions", []) if isinstance(out["suggestions"], dict) else []:
        item.pop("_plan", None)  # engine detail, not for the page
    out["refused"] = refused   # {proposal name: why the projection refused it}; it took no part in the above
    if refused and isinstance(out.get("plain"), dict) and "warnings" in out["plain"]:
        out["plain"]["warnings"] = [f"{name} was not compared: {why}" for name, why in refused.items()] + out["plain"]["warnings"]
    return out
