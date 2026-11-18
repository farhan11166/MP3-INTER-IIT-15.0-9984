"""The service functions and a real HTTP round trip, with the network forbidden."""
import http.client
import json
import threading
from pathlib import Path

import pytest

from backtest import market_data
from server import service
from server.app import make_server

ROOT = Path(__file__).resolve().parents[1]
DATES = {"start": "2016-01-04", "end": "2025-12-31"}
INTAKE = {
    "schema_version": 3,
    "client": {"persona_id": "T1", "persona_name": "Test", "current_age": 50, "retirement_age": 60,
               "eval_ages": [60, 70, 90], "risk_tolerance": 5, "annual_income_need": 42000,
               "other_retire_income": 28000, "inflation_assumption": 0.025},
    "current_holdings": [
        {"holding_id": "h1", "asset_class": "EQUITY_MUTUAL_FUND", "current_market_value": 50000},
        {"holding_id": "h2", "asset_class": "FIXED_ANNUITY", "current_market_value": 100000},
    ],
    "proposed_options": [
        {"option_id": "pi1", "option_name": "Swap fund",
         "holdings": [{"replaces": "h1", "asset_class": "EQUITY_ETF", "proposed_value": 50000},
                      {"replaces": "h2", "asset_class": "FIXED_ANNUITY", "proposed_value": 100000}]},
    ],
}


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    monkeypatch.setattr(market_data, "urlopen", lambda *a, **k: pytest.fail("no network in tests"))


def analyze(payload, tmp_path, **options):
    return service.analyze({**payload, "options": {**DATES, **options}}, cache_dir=tmp_path)


def test_analyze_returns_ci_pi_ri_rows_with_real_wealth_and_a_verdict(tmp_path):
    out = analyze(INTAKE, tmp_path)
    assert [r["strategy_type"] for r in out["results"]] == ["CI", "PI", "RI"]
    ci = out["results"][0]
    assert ci["net_wealth_age_60_nominal"] > ci["net_wealth_age_60_real"] > 0
    assert ci["net_wealth_age_70_nominal"] is not None and ci["net_wealth_age_80_nominal"] is None
    assert sum(r["recommendation_verdict"] in ("RECOMMENDED", "RETAIN_CURRENT") for r in out["results"]) == 1
    assert out["options_used"]["start"] == DATES["start"]
    assert any("not a guarantee" in note for note in out["notes"])
    json.dumps(out, allow_nan=False)  # fully JSON-safe


def test_analyze_without_a_proposal_gives_only_the_current_portfolio(tmp_path):
    payload = {key: value for key, value in INTAKE.items() if key != "proposed_options"}
    assert [r["strategy_type"] for r in analyze(payload, tmp_path)["results"]] == ["CI"]


def test_the_checked_in_intake_file_runs(tmp_path):
    data = json.loads((ROOT / "input_page" / "tested_csv" / "client-intake.json").read_text(encoding="utf-8"))
    assert analyze(data, tmp_path)["results"][0]["persona_id"] == "001"


@pytest.mark.parametrize("bad", [
    [], "text", {}, {"client": {}}, {"client": {"persona_id": "X", "current_age": 50},
                                     "current_holdings": [{"asset_class": "STOCKS", "current_market_value": 1}]},
])
def test_analyze_rejects_bad_payloads(bad, tmp_path):
    with pytest.raises((ValueError, KeyError, TypeError)):
        analyze(bad, tmp_path) if isinstance(bad, dict) else service.analyze(bad, cache_dir=tmp_path)


@pytest.mark.parametrize("options", [{"gain_tax_rate": 1.5}, {"gain_tax_rate": "high"},
                                     {"start": "2025-01-01", "end": "2020-01-01"}, {"end": "not-a-date"}])
def test_analyze_rejects_bad_options(options, tmp_path):
    with pytest.raises(ValueError):
        analyze(INTAKE, tmp_path, **options)


def test_project_runs_every_method_for_one_holding():
    out = service.project({"asset_type": "EQUITY_ETF", "amount": 50000, "years": 10, "expense_ratio": 0.0075})
    methods = [row["method"] for row in out["table"]]
    assert "fixed_base" in methods and "bootstrap_base" in methods and "replay_history" in methods
    assert any(m.startswith("stress_") for m in methods)
    assert out["shown_years"] == [5, 10]
    assert set(out["replay"]) == {"worst", "best"} and out["skipped"] == {}
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("bad", [{}, {"asset_type": "STOCKS", "amount": 1}, {"asset_type": "CD", "years": 99},
                                 {"asset_type": "CD", "amount": "lots"}, {"asset_type": "CD", "amount": -5}, []])
def test_project_rejects_bad_requests(bad):
    with pytest.raises(ValueError):
        service.project(bad)


@pytest.fixture
def live_server():
    server = make_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request(method, path, body=body, headers=headers or {})
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, data


def test_http_serves_the_page_and_health(live_server):
    status, body = request(live_server, "GET", "/")
    assert status == 200 and b"Client intake" in body
    assert request(live_server, "GET", "/app.js")[0] == 200
    assert json.loads(request(live_server, "GET", "/api/health")[1]) == {"status": "ok"}


@pytest.mark.parametrize("path", ["/../README.md", "/..%2fREADME.md", "/tested_csv/README.md", "/nope.html"])
def test_http_blocks_paths_outside_the_page(live_server, path):
    assert request(live_server, "GET", path)[0] == 404


def test_http_analyze_round_trip_and_error_codes(live_server):
    payload = json.dumps({**INTAKE, "options": DATES}).encode()
    status, body = request(live_server, "POST", "/api/analyze", payload, {"Content-Length": str(len(payload))})
    assert status == 200
    assert [r["strategy_type"] for r in json.loads(body)["results"]] == ["CI", "PI", "RI"]
    status, body = request(live_server, "POST", "/api/analyze", b"{not json", {"Content-Length": "9"})
    assert status == 400 and "error" in json.loads(body)
    bad = json.dumps({"client": {}}).encode()
    assert request(live_server, "POST", "/api/analyze", bad, {"Content-Length": str(len(bad))})[0] == 400
    assert request(live_server, "POST", "/api/unknown", b"{}", {"Content-Length": "2"})[0] == 404


def test_http_project_and_size_limit(live_server):
    payload = json.dumps({"asset_type": "REAL_ESTATE", "amount": 250000, "years": 10}).encode()
    status, body = request(live_server, "POST", "/api/project", payload, {"Content-Length": str(len(payload))})
    assert status == 200 and json.loads(body)["asset_type"] == "REAL_ESTATE"
    assert request(live_server, "POST", "/api/analyze", None, {"Content-Length": "5000000"})[0] == 413


def test_costs_note_appears_when_no_cost_details_are_given(tmp_path):
    notes = analyze(INTAKE, tmp_path)["notes"]
    assert any("day-1 costs are $0" in n for n in notes)


def test_costs_note_disappears_when_costs_are_supplied(tmp_path):
    payload = json.loads(json.dumps(INTAKE))
    payload["current_holdings"][0].update(cost_basis=10000, exit_surrender_pct=0.01)
    out = analyze(payload, tmp_path)
    assert out["results"][1]["total_day1_friction"] > 0
    assert not any("day-1 costs are $0" in n for n in out["notes"])


def test_default_window_gives_ten_year_metrics_or_says_why(tmp_path):
    out = service.analyze(INTAKE, cache_dir=tmp_path)
    assert out["results"][0]["backtest_10yr_net_cagr"] is not None or any("10-year" in n for n in out["notes"])
    start, end = out["options_used"]["start"], out["options_used"]["end"]
    assert int(end[:4]) - int(start[:4]) == service.DEFAULT_WINDOW_YEARS


def test_analyze_returns_month_end_value_series_for_charts(tmp_path):
    out = analyze(INTAKE, tmp_path)
    series = out["series"][0]
    assert series["option_id"] == "pi1" and set(series["values"]) == {"CI", "PI", "RI"}
    n = len(series["dates"])
    assert all(len(values) == n for values in series["values"].values())
    assert series["dates"] == sorted(series["dates"])
    assert series["dates"][0] >= DATES["start"] and series["dates"][-1] <= DATES["end"]
    assert 100 <= n <= 140  # about one point a month over ten years
    months = [day[:7] for day in series["dates"][1:-1]]
    assert len(months) == len(set(months))
    json.dumps(out, allow_nan=False)


def test_series_without_a_proposal_has_only_the_current_portfolio(tmp_path):
    payload = {key: value for key, value in INTAKE.items() if key != "proposed_options"}
    assert set(analyze(payload, tmp_path)["series"][0]["values"]) == {"CI"}


def test_series_start_lower_for_a_proposal_that_pays_day_one_costs(tmp_path):
    payload = json.loads(json.dumps(INTAKE))
    payload["current_holdings"][0].update(cost_basis=10000, exit_surrender_pct=0.01)
    values = analyze(payload, tmp_path)["series"][0]["values"]
    assert values["PI"][0] < values["CI"][0]


def test_project_returns_yearly_curves_for_every_method():
    out = service.project({"asset_type": "EQUITY_ETF", "amount": 50000, "years": 10, "inflation": 0.03})
    assert set(out["series"]) == {row["method"] for row in out["table"]}
    for curves in out["series"].values():
        for basis in ("nominal", "real"):
            assert all(len(curve) == 11 for curve in curves[basis].values())
        assert curves["nominal"]["p50"][0] == curves["real"]["p50"][0] == 50000
        assert curves["real"]["p50"][10] < curves["nominal"]["p50"][10]
    sim = out["series"]["bootstrap_base"]["nominal"]
    assert all(lo <= mid <= hi for lo, mid, hi in zip(sim["p10"], sim["p50"], sim["p90"]))


# ----------------------------- several portfolios on shared paths -----------------------------
PORTFOLIOS = {"years": 10, "n_paths": 300, "portfolios": [
    {"name": "Current", "holdings": [{"asset_type": "EQUITY_MUTUAL_FUND", "amount": 50000},
                                     {"asset_type": "FIXED_ANNUITY", "amount": 100000}]},
    {"name": "Proposal", "holdings": [{"asset_type": "EQUITY_ETF", "amount": 50000},
                                      {"asset_type": "FIXED_ANNUITY", "amount": 100000}]}]}


def test_project_portfolios_returns_one_curve_set_per_portfolio_on_shared_paths():
    out = service.project_portfolios(PORTFOLIOS)
    assert [p["name"] for p in out["portfolios"]] == ["Current", "Proposal"]
    current, proposal = out["portfolios"]
    assert current["amount"] == proposal["amount"] == 150000
    for basis in ("nominal", "real"):
        for curve in current["series"][basis].values():
            assert len(curve) == 11
    # a mutual fund and an ETF both follow the S&P with no fee difference, on the same paths
    assert current["series"]["nominal"] == proposal["series"]["nominal"]
    assert current["holdings"][1]["basis"] == "assumed rate"
    assert out["start_date"] and "months" in out["sample"]
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("bad", [
    {}, {"portfolios": []}, {"portfolios": [{"name": "A"}]},
    {"portfolios": [{"name": "A", "holdings": [{"asset_type": "STOCKS", "amount": 1}]}]},
    {"portfolios": [{"name": "A", "holdings": [{"asset_type": "CD", "amount": -1}]}]},
    {"portfolios": [{"name": "A", "holdings": [{"asset_type": "CD", "amount": 1}]},
                    {"name": "A", "holdings": [{"asset_type": "CD", "amount": 1}]}]},
    {"portfolios": [{"name": "A", "holdings": [{"asset_type": "CD", "amount": 1}]}], "scenario": "moon"},
    {"portfolios": [{"name": "A", "holdings": [{"asset_type": "CD", "amount": 1}]}], "years": 99},
])
def test_project_portfolios_rejects_bad_requests(bad):
    with pytest.raises(ValueError):
        service.project_portfolios(bad)


def test_http_project_portfolios_round_trip(live_server):
    payload = json.dumps(PORTFOLIOS).encode()
    status, body = request(live_server, "POST", "/api/project_portfolios", payload, {"Content-Length": str(len(payload))})
    assert status == 200 and len(json.loads(body)["portfolios"]) == 2
    bad = json.dumps({"portfolios": []}).encode()
    assert request(live_server, "POST", "/api/project_portfolios", bad, {"Content-Length": str(len(bad))})[0] == 400


def test_project_reports_the_data_basis():
    out = service.project({"asset_type": "BOND_FUND", "amount": 1000, "years": 5})
    assert out["basis"] == "own history file" or out["basis"].startswith("placeholder")  # depends on data/history
