"""The example portfolios remain runnable through the shared analysis API."""
import json
from pathlib import Path

import pytest

from server import service

DATA = Path(__file__).resolve().parents[1] / "data"
SAMPLES = DATA / "sample_inputs"
FILES = sorted(p for p in SAMPLES.glob("*.json") if p.name not in {"all_personas.json", "equity_proxy.json"})


def test_there_are_samples():
    assert len(FILES) >= 5


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_sample_is_sp500_only_and_runs(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 3
    holdings = data["current_holdings"] + [h for o in data["proposed_options"] for h in o["holdings"]]
    assert {(h["asset_class"], h["ticker"]) for h in holdings} == {("SP500_INDEX", "SP500")}
    out = service.analyze(data)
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
    assert combined == singles


def test_cost_example_produces_day_one_costs():
    from server.tax_rates import client_tax_rates
    data = json.loads((SAMPLES / "with_cost_details_example.json").read_text(encoding="utf-8"))
    out = service.analyze(data)
    sold = 50000 - 10000  # option 1 sells the first sleeve; its gain is what is taxed
    rates = client_tax_rates(data["client"], gain=sold)  # the client's federal + state rate on a sale of that size
    assert rates["gain"] > 0.15  # a California single filer earning 145,000 pays more than the old flat 15%
    assert out["results"][1]["total_day1_friction"] == pytest.approx(rates["gain"] * (sold - 0.01 * 50000) + 0.01 * 50000, rel=0.01)  # gain after the exit charge
    assert "CA state tax" in out["notes"][0]
    assert any("charged at the client's rate on what that option sells" in n for n in out["notes"])
    # a rate set in the request options still wins, and the notes say it was set there
    flat = service.analyze({**data, "options": {**data["options"], "gain_tax_rate": 0.15}})
    assert flat["results"][1]["total_day1_friction"] == pytest.approx(0.15 * (50000 - 10000 - 0.01 * 50000) + 0.01 * 50000)
    assert flat["notes"][0] == "The tax rates were set in the request options."


def test_sample_ticker_proxies_pass_through_portfolio_engine():
    if not all((DATA / "equity" / name).is_file() for name in (
        "49_Industry_Portfolios.csv", "Siccodes49.txt", "cik_ticker_sic.csv",
    )):
        pytest.skip("Install the offline equity source files")
    data = json.loads((SAMPLES / "equity_proxy.json").read_text(encoding="utf-8"))
    out = service.analyze(data)
    assert [row["strategy_type"] for row in out["results"]] == ["CI", "PI", "RI"]
    assert out["series"][0]["dates"][0] == "2024-12-31"
    assert out["series"][0]["dates"][-1] == "2025-12-31"
    assert out["series"][0]["values"]["CI"][-1] == pytest.approx(11473.78)   # MSFT's own month-end closes, price only
    assert all(row["net_wealth_age_90_nominal"] is not None for row in out["results"])  # retirement values for any mix
