"""Rebuild tests/page/fixture.json: the d305 demo (and the underfunded d304 spending check) run through the API
handlers with small draw counts. Run from the repo root: python tests/page/make_fixture.py"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from server.app import ROUTES  # noqa: E402

DEMOS = ROOT / "data" / "sample_inputs" / "demos"
d = json.loads((DEMOS / "d305_traditional_ira_roth_question.json").read_text(encoding="utf-8"))
u = json.loads((DEMOS / "d304_underfunded_on_purpose.json").read_text(encoding="utf-8"))
compare = {"n_draws": 20}
fx = {"payload": {**d, "options": {}},
      "analysis": ROUTES["/api/analyze"](d),
      "comparison": ROUTES["/api/compare_intake"]({**d, "compare": compare}),
      "scores": ROUTES["/api/score_intake"]({**d, "compare": compare}),
      "recommendation": ROUTES["/api/recommend_intake"]({**d, "compare": compare, "recommend": {"draws_screen": 8, "draws_final": 12}}),
      "roth": ROUTES["/api/roth_intake"]({**d, "roth": {"n_draws": 10}}),
      "withdrawal": ROUTES["/api/withdrawal_intake"]({**d, "withdrawal": {"n_draws": 6}}),
      "withdrawal_underfunded": ROUTES["/api/withdrawal_intake"]({**u, "withdrawal": {"n_draws": 6}})}
(ROOT / "tests" / "page" / "fixture.json").write_text(json.dumps(fx, allow_nan=False), encoding="utf-8")
print("wrote tests/page/fixture.json")
