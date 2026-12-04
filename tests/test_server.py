"""Local API validation and HTTP round trips with the offline market sources."""
import http.client
import json
import threading
from pathlib import Path

import pytest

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
        {"holding_id": "h1", "asset_class": "SP500_INDEX", "ticker": "SP500", "current_market_value": 50000},
        {"holding_id": "h2", "asset_class": "SP500_INDEX", "ticker": "SP500", "current_market_value": 100000},
    ],
    "proposed_options": [
        {"option_id": "pi1", "option_name": "Reduce the benchmark allocation",
         "holdings": [{"replaces": "h1", "asset_class": "SP500_INDEX", "ticker": "SP500", "proposed_value": 25000}]},
    ],
}


def analyze(payload, **options):
    return service.analyze({**payload, "options": {**DATES, **options}})


def test_analyze_returns_ci_pi_ri_rows_with_real_wealth_and_a_verdict():
    out = analyze(INTAKE)
    assert [r["strategy_type"] for r in out["results"]] == ["CI", "PI", "RI"]
    ci = out["results"][0]
    assert ci["net_wealth_age_60_nominal"] > ci["net_wealth_age_60_real"] > 0
    assert ci["net_wealth_age_70_nominal"] is not None and ci["net_wealth_age_80_nominal"] is None
    assert sum(r["recommendation_verdict"] in ("RECOMMENDED", "RETAIN_CURRENT") for r in out["results"]) == 1
    assert out["options_used"]["start"] == DATES["start"]
    assert any("not a guarantee" in note for note in out["notes"])
    json.dumps(out, allow_nan=False)  # fully JSON-safe


def test_analyze_without_a_proposal_gives_only_the_current_portfolio():
    payload = {key: value for key, value in INTAKE.items() if key != "proposed_options"}
    assert [r["strategy_type"] for r in analyze(payload)["results"]] == ["CI"]


def test_client_proposal_download_uses_the_given_snapshot(live_server, monkeypatch):
    from functools import partial

    from server import proposal_pdf

    # Leave the PDF text streams readable to check values without a separate PDF test dependency.
    monkeypatch.setattr(proposal_pdf, "Canvas", partial(proposal_pdf.Canvas, pageCompression=0))
    payload = {
        "client": {**INTAKE["client"], "persona_name": "Sample & <Family>"},
        "current_holdings": INTAKE["current_holdings"],
        "option": INTAKE["proposed_options"][0],
        "comparison": {"error": "Scenario results are unavailable in this snapshot."},
        "historical": {"series": analyze(INTAKE)["series"][0]},
    }
    conn = http.client.HTTPConnection("127.0.0.1", live_server, timeout=10)
    try:
        conn.request("POST", "/api/client_proposal", json.dumps(payload), {"Content-Type": "application/json"})
        response = conn.getresponse()
        pdf = response.read()
        assert response.status == 200
        assert response.getheader("Content-Type") == "application/pdf"
        assert response.getheader("Content-Disposition") == 'attachment; filename="client-proposal.pdf"'
        assert pdf.startswith(b"%PDF-") and pdf.count(b"/Type /Page\n") == 5
        assert b"Reduce the benchmark allocation" in pdf
        assert b"Sample & <Family>" in pdf.replace(b") Tj (", b"")
        assert b"Scenario results are unavailable in this snapshot." in pdf
    finally:
        conn.close()


def test_proposal_receipts_fit_five_pages_with_each_proposals_own_costs(monkeypatch):
    from functools import partial

    from server import proposal_pdf

    monkeypatch.setattr(proposal_pdf, "Canvas", partial(proposal_pdf.Canvas, pageCompression=0))
    alternatives = [
        {"name": f"Proposal number {i}", "selected": i == 5,
         "charges": {"tax_capital_gains_tax": 1000 + i, "total": 2000 + i}}
        for i in range(1, 6)
    ]
    payload = {
        "client": INTAKE["client"], "current_holdings": INTAKE["current_holdings"],
        "option": {"option_name": alternatives[-1]["name"]}, "alternatives": alternatives,
        "comparison": {}, "historical": {},
    }
    pdf = proposal_pdf.build_proposal(payload)
    assert pdf.count(b"/Type /Page\n") == 5
    assert b"Day-one costs of the other proposals" in pdf
    for i in range(1, 6):
        assert f"(Proposal number {i})".encode() in pdf
        assert f"($1,00{i})".encode() in pdf
        assert f"($2,00{i})".encode() in pdf


def test_proposal_charts_use_the_latest_informative_common_age():
    from server.proposal_pdf import comparison_age

    options = [
        {"checkpoints": {"70": {"difference_after_tax": 1200}, "80": {"difference_after_tax": 0},
                         "90": {"difference_after_tax": 0}}},
        {"checkpoints": {"70": {"difference_after_tax": -600}, "90": {"difference_after_tax": 0}}},
    ]
    assert comparison_age(options, 90) == 70
    options[1]["checkpoints"]["90"]["difference_after_tax"] = 1500
    assert comparison_age(options, 90) == 90


def test_partial_proposal_reports_missing_history_instead_of_empty_windows(monkeypatch):
    from functools import partial

    from server import proposal_pdf

    monkeypatch.setattr(proposal_pdf, "Canvas", partial(proposal_pdf.Canvas, pageCompression=0))
    pdf = proposal_pdf.build_proposal({
        "client": INTAKE["client"],
        "current_holdings": INTAKE["current_holdings"],
        "historical": {"error": "Common-window backtest unavailable.",
                       "issues": [{"message": "BTC: Purchase date is missing."}]},
        "comparison": {"error": "An investable product is required."},
    })
    assert pdf.count(b"/Type /Page\n") == 5
    assert b"Partial analysis" in pdf
    assert b"BTC: Purchase date is missing." in pdf
    assert b"Forward comparison unavailable" in pdf
    assert b"Today CAGR" not in pdf


def test_generated_recommendation_supplies_its_own_projection_and_receipt():
    from io import BytesIO

    from server.proposal_pdf import Proposal

    strategy = {"day1_charges": {"total": 4321}, "ages": {"90": {"after_tax_wealth": 90000}}}
    payload = {"client": {}, "current_holdings": [], "historical": {},
               "option": {"option_name": "Original proposal"},
               "recommendation": {"name": "Generated recommendation", "verdict": "Switch"},
               "comparison": {"recommended": {"scenarios": [
                   {"name": "Base", "strategy": strategy, "break_even_age": 75, "prob_lasts": .95}
               ]}, "scenarios": {"Base": {"current": .65, "prob_lasts": .75}}}}
    report = Proposal(payload, BytesIO())
    assert report.levels({"name": "Base"}, "REC") == [(90, 90000)]
    assert report.pull_ahead({"name": "Base"}, recommended=True) == 75
    assert report.second_receipt["charges"]["total"] == 4321
    tables = []
    report.table = lambda *args, **kwargs: tables.append(args[4])
    report.draw_spending_probabilities([("Base", {})])
    assert tables == [[("Base", "65.0%", "75.0%", "95.0%")]]


def test_futures_omits_empty_probability_table_and_preserves_actual_zero():
    from io import BytesIO

    from server.proposal_pdf import Proposal

    payload = {"client": {}, "current_holdings": [], "comparison": {}, "historical": {},
               "recommendation": {"verdict": "Keep"}}
    report = Proposal(payload, BytesIO())
    tables, headings = [], []
    report.table = lambda *args, **kwargs: tables.append(args[4])
    report.heading = lambda label, *args: headings.append(label)
    cases = [("Bear", {}), ("Base", {}), ("Bull", {})]
    report.draw_spending_probabilities(cases)
    assert headings == ["Spending simulations unavailable"]
    assert tables == []
    report.mc = {"Base": {"current": 0.0, "prob_lasts": 0.25}}
    report.draw_spending_probabilities(cases)
    assert tables == [[("Base", "0.0%", "25.0%", "0.0%")]]


def test_proposal_recovers_selected_scenarios_from_comparison():
    from io import BytesIO

    from server.proposal_pdf import Proposal

    checkpoints = {"90": {"difference_after_tax": 1234}}
    selected = {"name": "Selected", "selected": True}
    payload = {"client": {}, "current_holdings": [], "historical": {}, "alternatives": [selected],
               "comparison": {"plain": {"scenarios": [{"name": "Base", "comparison": checkpoints}]}}}
    report = Proposal(payload, BytesIO())
    assert report.scenario_gap_points(report.alternatives) == (["Base"], [[(0, 1234)]])
    assert "outcomes" not in selected


def test_proposal_sensitivity_preserves_scenarios_with_the_same_equity_rate():
    from io import BytesIO

    from server.proposal_pdf import Proposal

    def values(at_70):
        return {"70": {"difference_after_tax": at_70}, "90": {"difference_after_tax": 0}}

    option = {
        "checkpoints": values(500),
        "outcomes": [
            {"scenario": "Bull", "rate": .08, "checkpoints": values(3200)},
            {"scenario": "Base", "rate": .08, "checkpoints": values(500)},
            {"scenario": "Bear", "rate": .08, "checkpoints": values(-1100)},
            {"scenario": "Incomplete", "rate": .08, "checkpoints": {}},
        ],
    }
    report = Proposal({"client": {}, "current_holdings": [], "comparison": {},
                       "historical": {}, "alternatives": [option]}, BytesIO())
    assert report.sensitivity_age == 70
    assert report.scenario_gap_points([option]) == (
        ["Bear", "Base", "Bull", "Incomplete"], [[(0, -1100), (1, 500), (2, 3200)]])


def test_proposal_uses_dashboard_recommendation_scores_and_spending(monkeypatch):
    from functools import partial

    from server import proposal_pdf

    monkeypatch.setattr(proposal_pdf, "Canvas", partial(proposal_pdf.Canvas, pageCompression=0))
    payload = json.loads((ROOT / "data/sample_inputs/verify/proposal_snapshot_v407.json").read_text(encoding="utf-8"))
    name = payload["option"]["option_name"]
    payload.update(
        recommendation={"headline": "Review the advisory terms for this client", "verdict": "Switch", "name": name},
        scores={"ranking": [name], "options": {name: {"score": 81.3}}},
        spending={"last_age": 90, "portfolios": [{"name": name, "sustainable_need_today": 68421}]},
    )
    pdf = proposal_pdf.build_proposal(payload)
    assert pdf.count(b"/Type /Page\n") == 5
    assert b"Review the advisory terms for this client" in pdf
    assert b"(81.3)" in pdf
    assert b"($68.4k)" in pdf
    headings = [b"Verdict", b"Holdings", b"Futures", b"Costs", b"Decision"]
    headers = [pdf.index(b"(" + heading + b")") for heading in headings[:1]]
    # These titles appear exclusively in their page's drawing instructions.
    headers.extend(pdf.index(title) for title in (
        b"Holding by holding", b"Three futures, three portfolios", b"What it really costs", b"The recommendation, and what"))
    assert headers == sorted(headers)


def test_the_checked_in_intake_file_runs():
    data = json.loads((ROOT / "tests" / "fixtures" / "benchmark_intake.json").read_text(encoding="utf-8"))
    assert analyze(data)["results"][0]["persona_id"] == "001"


@pytest.mark.parametrize("bad", [
    [], "text", {}, {"client": {}}, {"client": {"persona_id": "X", "current_age": 50},
                                     "current_holdings": [{"asset_class": "SP500_INDEX", "current_market_value": "invalid"}]},
])
def test_analyze_rejects_bad_payloads(bad):
    with pytest.raises((ValueError, KeyError, TypeError)):
        analyze(bad) if isinstance(bad, dict) else service.analyze(bad)


@pytest.mark.parametrize("options", [{"gain_tax_rate": 1.5}, {"gain_tax_rate": "high"},
                                     {"start": "2025-01-01", "end": "2020-01-01"}, {"end": "not-a-date"}])
def test_analyze_rejects_bad_options(options):
    with pytest.raises(ValueError):
        analyze(INTAKE, **options)


def test_project_runs_every_method_for_one_holding():
    out = service.project({"asset_type": "SP500_INDEX", "amount": 50000, "years": 10, "expense_ratio": 0.0075})
    methods = [row["method"] for row in out["table"]]
    assert "fixed_base" in methods and "bootstrap_base" in methods and "replay_history" in methods
    assert any(m.startswith("stress_") for m in methods)
    assert out["shown_years"] == [5, 10]
    assert set(out["replay"]) == {"worst", "best", "real_note"} and out["skipped"] == {}
    assert "observed monthly CPI" in out["replay"]["real_note"]
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("bad", [{}, {"asset_type": "STOCKS", "amount": 1}, {"asset_type": "SP500_INDEX", "years": 99},
                                 {"asset_type": "SP500_INDEX", "amount": "lots"},
                                 {"asset_type": "SP500_INDEX", "amount": -5}, []])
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


def test_http_benchmark_works_with_stock_provider_disabled(live_server, tmp_path, monkeypatch):
    config = json.loads((ROOT / "backtest" / "providers.json").read_text(encoding="utf-8"))
    config["FF49_INDUSTRY"]["module"] = "backtest.providers.absent_optional_module"
    config["FF49_INDUSTRY"]["enabled"] = False
    local_config = tmp_path / "providers.json"
    local_config.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("MP3_PROVIDER_CONFIG", str(local_config))

    status, body = request(live_server, "GET", "/api/capabilities")
    assert status == 200
    providers = {item["kind"]: item for item in json.loads(body)["providers"]}
    assert providers["SP500_INDEX"]["available"]
    assert not providers["FF49_INDUSTRY"]["available"]
    assert not providers["LISTED_EQUITY"]["available"]

    payload = {"start": "2024-12-31", "end": "2025-12-31",
               "asset": {"kind": "SP500_INDEX", "identifier": "SP500"},
               "comparison": {"kind": "LISTED_EQUITY", "identifier": "MSFT", "mode": "industry_proxy"}}
    status, body = request(live_server, "POST", "/api/history", json.dumps(payload))
    assert status == 200
    out = json.loads(body)
    assert out["status"] == "incomplete" and out["comparison_status"] == "unavailable"
    index, stock = out["results"]
    assert index["return_basis"] == "price_return"
    assert index["metrics"]["ending_value"] == pytest.approx(11638.78, abs=0.01)
    assert stock["status"] == "unavailable"


def test_http_equity_model_and_forecast(live_server):
    source_dir = ROOT / "data" / "equity"
    if not all((source_dir / name).is_file() for name in (
        "49_Industry_Portfolios.csv", "F-F_Research_Data_Factors.csv", "Siccodes49.txt",
    )):
        pytest.skip("Install the offline French source files")
    payload = {"asset": {"kind": "FF49_INDUSTRY", "identifier": "Softw"}, "as_of": "2025-12-31",
               "evaluation_start": "2025-01-31"}
    status, body = request(live_server, "POST", "/api/model", json.dumps(payload))
    model = json.loads(body)
    assert status == 200 and model["status"] == "ok"
    assert model["fit"]["training_end"] < payload["as_of"]
    assert model["evaluation"]["observations"] == 12

    forecast_params = {**payload, "years": 5, "amount": 10000, "paths": 16, "seed": 11}
    status, body = request(live_server, "POST", "/api/forecast", json.dumps(forecast_params))
    forecast = json.loads(body)
    assert status == 200 and forecast["status"] == "ok"
    path = forecast["path"]
    assert len(path) == 61 and path[-1]["month"] == "2030-12-31"
    assert path[0]["p50"] == 10000
    assert all(row["p10"] <= row["p50"] <= row["p90"] for row in path)
    status, body = request(live_server, "POST", "/api/forecast", json.dumps({**forecast_params, "years": 6}))
    assert status == 400 and "taper length" in json.loads(body)["error"]


def test_http_project_and_size_limit(live_server):
    payload = json.dumps({"asset_type": "SP500_INDEX", "amount": 250000, "years": 10}).encode()
    status, body = request(live_server, "POST", "/api/project", payload, {"Content-Length": str(len(payload))})
    assert status == 200 and json.loads(body)["asset_type"] == "SP500_INDEX"
    assert request(live_server, "POST", "/api/analyze", None, {"Content-Length": "5000000"})[0] == 413


def test_costs_note_appears_when_no_cost_details_are_given():
    notes = analyze(INTAKE)["notes"]
    assert any("day-1 costs are $0" in n for n in notes)


def test_costs_note_disappears_when_costs_are_supplied():
    payload = json.loads(json.dumps(INTAKE))
    payload["current_holdings"][0].update(cost_basis=10000, exit_surrender_pct=0.01)
    out = analyze(payload)
    assert out["results"][1]["total_day1_friction"] > 0
    assert not any("day-1 costs are $0" in n for n in out["notes"])


def test_default_window_gives_ten_year_metrics_or_says_why():
    out = service.analyze(INTAKE)
    assert out["results"][0]["backtest_10yr_net_cagr"] is not None or any("10-year" in n for n in out["notes"])
    start, end = out["options_used"]["start"], out["options_used"]["end"]
    assert int(end[:4]) - int(start[:4]) == service.DEFAULT_WINDOW_YEARS


def test_analyze_returns_month_end_value_series_for_charts():
    out = analyze(INTAKE)
    series = out["series"][0]
    assert series["option_id"] == "pi1" and set(series["values"]) == {"CI", "PI", "RI"}
    n = len(series["dates"])
    assert all(len(values) == n for values in series["values"].values())
    assert series["dates"] == sorted(series["dates"])
    assert series["dates"][0] >= DATES["start"] and series["dates"][-1] <= DATES["end"]
    assert 100 <= n <= 140  # about one point a month over ten years
    months = [day[:7] for day in series["dates"][1:-1]]
    assert len(months) == len(set(months))
    one_year = series["windows"]["1yr"]
    assert one_year["dates"][-1] == series["dates"][-1]
    assert 12 <= len(one_year["dates"]) <= 15
    assert set(one_year["real"]["values"]) == {"CI", "PI", "RI"}
    json.dumps(out, allow_nan=False)


def test_short_chart_history_reports_unavailable_windows():
    out = service.analyze({**INTAKE, "options": {"start": "2024-01-01", "end": "2025-12-31"}})
    series = out["series"][0]
    assert series["windows"]["1yr"]["dates"][-1] == series["dates"][-1]
    for key in ("3yr", "5yr", "10yr"):
        assert "shared history" in series["windows"][key]["unavailable"]


def test_series_without_a_proposal_has_only_the_current_portfolio():
    payload = {key: value for key, value in INTAKE.items() if key != "proposed_options"}
    assert set(analyze(payload)["series"][0]["values"]) == {"CI"}


def test_series_start_lower_for_a_proposal_that_pays_day_one_costs():
    payload = json.loads(json.dumps(INTAKE))
    payload["current_holdings"][0].update(cost_basis=10000, exit_surrender_pct=0.01)
    values = analyze(payload)["series"][0]["values"]
    assert values["PI"][0] < values["CI"][0]


def test_project_returns_yearly_curves_for_every_method():
    out = service.project({"asset_type": "SP500_INDEX", "amount": 50000, "years": 10, "inflation": 0.03})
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


def test_project_portfolios_reports_retirement_funding_beyond_the_chart_horizon():
    payload = {**PORTFOLIOS, "years": 1, "n_paths": 100, "retirement": {
        "current_age": 80, "retirement_age": 85, "annual_income_need": 1e10,
        "other_retire_income": None,
    }}
    result = service.project_portfolios(payload)["portfolios"][0]
    assert len(result["series"]["nominal"]["p50"]) == 2
    assert result["retirement_funding"] == {
        "probability_through_age_90": 0, "average_shortfall_age": 85,   # tested at 85 .. 89, five years past the chart
    }
    payload["retirement"]["annual_income_need"] = None
    assert service.project_portfolios(payload)["portfolios"][0]["retirement_funding"] is None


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


def test_projection_takes_retirement_spending_and_its_income_tax_out_of_the_paths():
    holdings = [{"asset_type": "ETF", "amount": 600000, "account": "TRAD_IRA"},
                {"asset_type": "ETF", "amount": 400000, "account": "ROTH_IRA"}]
    request = {"years": 30, "inflation": 0.025, "n_paths": 300, "portfolios": [{"name": "CI", "holdings": holdings}],
               "retirement": {"current_age": 60, "retirement_age": 65, "annual_income_need": 80000, "other_retire_income": 0,
                              "filing_status": "MFJ", "state_code": "TX", "social_security_income": 30000,
                              "social_security_start_age": 67}}
    out = service.project_portfolios(request)["portfolios"][0]
    after, plain = out["after_withdrawals"], out["series"]["nominal"]["p50"]
    p50 = after["series"]["nominal"]["p50"]
    assert p50[:6] == plain[:6]                         # nothing comes out before retirement (year 5 = age 65 starts it)
    assert p50[-1] < plain[-1]
    assert after["ordinary_share"] == pytest.approx(0.6) and after["gain_share"] == 0
    # the first retirement year: 80,000 of spending plus the tax on an IRA withdrawal (Roth money is tax-free)
    assert after["first_year_tax_today"] > 0
    assert after["first_withdrawal_today"] == pytest.approx(80000 + after["first_year_tax_today"], rel=1e-3)
    request.pop("retirement")
    assert service.project_portfolios(request)["portfolios"][0]["after_withdrawals"] is None

