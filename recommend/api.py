"""POST /api/recommend_intake: the intake form's JSON in, a recommended portfolio out."""
from __future__ import annotations

from .intake_format import option_from_moves
from .select import recommend
from .verdict import lead_verdict

NAME = "Recommended portfolio"


def recommend_intake(payload: dict) -> dict:
    """The same body as /api/compare_intake. The advisor's proposed options (if any) compete with generated ones.
    Optional: payload["recommend"] = {seed, draws_screen, draws_final}; payload["options"] is passed on to the backtest.

    Adds to the result:
      winner_option  the winning portfolio as an intake-form proposed option (paste it into proposed_options)
      backtest       the history backtest (/api/analyze) of that option against the current portfolio, or
                     {"unavailable": reason} when history for it cannot be built"""
    from server import compare_intake as intake, service
    client, current, advisor = intake.convert(payload)
    settings = payload.get("recommend") or {}
    compare = {"n_draws": 100, **(payload.get("compare") or {})}
    scenarios = compare.get("scenarios") or intake.DEFAULT_SCENARIOS
    scenario = next((s for s in scenarios if s.get("name") == "Base"), scenarios[0])
    kwargs = {k: int(settings[k]) for k in ("seed", "draws_screen", "draws_final") if k in settings}
    if "seed" in compare:
        kwargs.setdefault("seed", compare["seed"])
    if "bad_year_range" in compare:
        kwargs["bad_range"] = compare["bad_year_range"]
    if "bad_year_probability" in compare:
        kwargs["bad_prob"] = service._number(compare, "bad_year_probability", 0, 0, 0.99)
    out = recommend(client, current, advisor, scenario, **kwargs)
    moves = out.pop("_winner_moves", [])
    option = None
    if out["winner"]:
        if out["winner_is_advisor_option"]:
            option = payload["proposed_options"][list(advisor).index(out["winner"])]
        else:
            option = option_from_moves(payload, moves, f"{NAME}: {out['winner']}")
    out["winner_option"] = option
    out["backtest"] = None
    if option is not None:
        body = {k: v for k, v in payload.items() if k not in ("recommend", "proposed_options", "compare")}
        body["proposed_options"] = [option]
        try:
            out["backtest"] = service.analyze(body)
        except (ValueError, KeyError) as error:
            out["backtest"] = {"unavailable": str(error)}
    out["comparison_error"] = None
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
    return out
