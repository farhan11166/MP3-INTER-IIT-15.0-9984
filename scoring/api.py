"""POST /api/score and /api/score_intake. New routes only; the existing endpoints are untouched."""
from __future__ import annotations

from .portfolio import score_portfolios


def _number(settings: dict, key: str, default, low, high):
    value = settings.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{key} must be a number between {low} and {high}")
    return value


def _run(client, current, options, scenario, settings):
    if not isinstance(settings, dict):
        raise ValueError("score settings must be an object")
    from server.service import history_model
    sampler = history_model(current, options.values(), [scenario]).sampler(scenario)
    return score_portfolios(client, current, options, scenario, int(_number(settings, "n_draws", 100, 5, 500)),
                            int(_number(settings, "seed", 7, 0, 2**31)), sampler=sampler)


def score(payload: dict) -> dict:
    """Body: {client, current_portfolio, proposed_options: [{name, holdings}], scenario: {name, rates}} in the
    projections/new format, plus optional n_draws (100) and seed."""
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    for key in ("client", "current_portfolio", "proposed_options", "scenario"):
        if key not in payload:
            raise ValueError(f"{key} is required")
    raw = payload["proposed_options"]
    if not isinstance(raw, list) or not raw or any(not isinstance(o, dict) or not o.get("name") for o in raw):
        raise ValueError("proposed_options must be a non-empty list of {name, holdings}")
    options = {}
    for o in raw:
        if not isinstance(o.get("holdings"), list) or not o["holdings"]:
            raise ValueError(f"option {o['name']!r} needs a non-empty holdings list")
        if o["name"] in options:
            raise ValueError(f"option name {o['name']!r} is used twice")
        options[o["name"]] = o["holdings"]
    return _run(payload["client"], payload["current_portfolio"], options, payload["scenario"], payload)


def score_intake(payload: dict) -> dict:
    """The intake form's JSON (what /api/compare_intake takes); scored in the Base scenario."""
    from server import compare_intake as intake
    payload, refused = intake.screen_payload(payload)   # a proposal the projection refuses does not stop the others
    if refused and not payload.get("proposed_options"):
        raise ValueError(intake.refused_message(refused))
    client, current, options = intake.convert(payload)
    scenario = next(s for s in intake.DEFAULT_SCENARIOS if s.get("name") == "Base")
    out = _run(client, current, options, scenario, payload.get("compare") or {})
    if refused and isinstance(out, dict):
        out["refused"] = refused
    return out
