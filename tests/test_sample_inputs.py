"""The sample intake files stay valid, S&P-only, and runnable through the backend."""
import json
from pathlib import Path

import pytest

from backtest import market_data
from server import service

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "sample_inputs"
FILES = sorted(p for p in SAMPLES.glob("*.json") if p.name != "all_personas.json")
SP500_TYPES = {"EQUITY_MUTUAL_FUND", "EQUITY_ETF"}
DATES = {"start": "2015-11-14", "end": "2025-12-31"}


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    monkeypatch.setattr(market_data, "urlopen", lambda *a, **k: pytest.fail("no network in tests"))


def test_there_are_samples():
    assert len(FILES) >= 5


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_sample_is_sp500_only_and_runs(path, tmp_path):
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 3
    holdings = data["current_holdings"] + [h for o in data["proposed_options"] for h in o["holdings"]]
    assert {h["asset_class"] for h in holdings} <= SP500_TYPES
    out = service.analyze({**data, "options": DATES}, cache_dir=tmp_path)
    assert out["results"][0]["strategy_type"] == "CI"
    assert len(out["results"]) == 1 + 2 * len(data["proposed_options"])


def test_every_proposal_replaces_real_holdings_and_ids_are_unique():
    for path in FILES:
        data = json.loads(path.read_text(encoding="utf-8"))
        ids = [h["holding_id"] for h in data["current_holdings"]]
        assert len(ids) == len(set(ids))
        for option in data["proposed_options"]:
            assert {h["replaces"] for h in option["holdings"] if h["replaces"]} <= set(ids)


def test_all_personas_file_is_the_five_samples_in_one_list():
    combined = json.loads((SAMPLES / "all_personas.json").read_text(encoding="utf-8"))
    singles = [json.loads(p.read_text(encoding="utf-8")) for p in FILES if p.stem.startswith("p10")]
    assert [c["client"]["persona_id"] for c in combined] == [s["client"]["persona_id"] for s in singles]


def test_cost_example_produces_day_one_costs(tmp_path):
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text(encoding="utf-8"))
    out = service.analyze({**data, "options": DATES}, cache_dir=tmp_path)
    assert out["results"][1]["total_day1_friction"] == pytest.approx(0.15 * (50000 - 10000) + 0.01 * 50000)
