"""/api/switch_backtest: the CI -> PI switch backtest of the three backtest scripts, served as JSON.

These use only data checked into the repo (index levels and T-bill yields), not the SEC fund archive."""
import http.client
import json
import threading
from pathlib import Path

import pytest

from server import service
from server.app import make_server

ROOT = Path(__file__).resolve().parents[1]
ANNUITY_CASE = json.loads((ROOT / "backtest" / "Annuities" / "annuity_case.json").read_text(encoding="utf-8"))
TBILL_CASE = json.loads((ROOT / "backtest" / "TBills" / "tbill_case.json").read_text(encoding="utf-8"))
# the T-bill case without its ETF, so it needs no SEC archive
TBILL_ONLY = {**TBILL_CASE, "current_portfolio": TBILL_CASE["current_portfolio"][:1],
              "proposed_portfolio": [{"id": "p1", "keep": "h1", "value": 30000}]}


def test_annuities_route_matches_the_annuity_script():
    # the script's own cash-out rates are the flat 24% and 15%; the route takes the client's rates unless they are given
    out = service.switch_backtest({**ANNUITY_CASE, "backtest": {"income_tax": 0.24, "gain_tax": 0.15}}, "annuities")
    assert "The cash-out tax rates were set in the request." in out["notes"]   # not necessarily first: a missing SEC archive adds a note on top
    assert out["assets"] == "annuities" and out["start"] == "2015-12-31" and out["end"] == "2025-12-31"
    first, second = out["options"]
    assert first["name"] == "Move the Nasdaq and small-cap sleeves into the S&P 500"
    assert {h["source"] for h in first["current"]} == {"Nasdaq Composite price index", "Russell 2000 price index",
                                                       "Dow Jones price index"}
    assert round(first["day1_costs"]["tax"]) == 23588   # the sale stacks on year-0 investment income at the Base rates (historical averages)
    yearly = first["yearly"]
    assert len(yearly["rows"]) == 11 and yearly["rows"][0]["date"] == "2015-12-31"
    assert round(yearly["rows"][-1]["ci_after_tax"]) == 732098 and round(yearly["rows"][-1]["pi_after_tax"]) == 642723
    assert yearly["summary"]["pi_ahead"] == 0 and yearly["summary"]["periods"] == 10
    assert yearly["summary"]["CI"]["cagr"] == pytest.approx(0.1281, abs=5e-5)
    assert [r["switch_on"] for r in first["later_switch"]][:2] == ["2015-12-31", "2016-12-31"]
    assert first["monthly"]["summary"]["periods"] == 72 and len(first["monthly"]["rows"]) == 73
    assert second["yearly"]["summary"]["pi_ahead"] == 10
    assert "tbill_model" not in out
    json.dumps(out, allow_nan=False)  # what the HTTP layer sends


def test_all_assets_gives_the_same_index_result_and_honours_dates():
    out = service.switch_backtest({**ANNUITY_CASE, "backtest": {"start": "2018-12-31", "end": "2024-12-31"}})
    assert out["assets"] == "all" and out["start"] == "2018-12-31" and out["monthly_start"] == "2019-12-31"
    assert [r["date"] for r in out["options"][0]["yearly"]["rows"]][-1] == "2024-12-31"
    assert len(out["options"][0]["later_switch"]) == 6


def test_tbills_route_uses_yields_and_checks_the_projection_model():
    out = service.switch_backtest(TBILL_ONLY, "tbills")
    option = out["options"][0]
    assert option["current"][0]["source"] == "T-bill yield (DGS1)"
    assert option["yearly"]["summary"]["periods"] == 10
    model = out["tbill_model"]
    assert model["fitted_to"] == 2015 and [y["year"] for y in model["years"]] == list(range(2016, 2026))
    assert {g["name"] for g in model["growth"]} >= {"actual", "AR(1) model"}
    # "all" includes the model whenever the current portfolio holds T-bills
    assert "tbill_model" in service.switch_backtest(TBILL_ONLY)


def test_intake_form_with_treasury_and_index_rows_runs_on_all_assets():
    intake = {"client": ANNUITY_CASE["client"],
              "current_holdings": [{"holding_id": "h1", "asset_class": "TREASURY", "current_market_value": 40000,
                                    "cost_basis": 40000},
                                   {"holding_id": "h2", "asset_class": "NASDAQ_INDEX", "current_market_value": 60000,
                                    "cost_basis": 30000}],
              "proposed_options": [{"option_id": "pi1", "option_name": "All into the S&P 500",
                                    "holdings": [{"replaces": "h1", "asset_class": "SP500_INDEX",
                                                  "proposed_value": 40000}]}]}
    out = service.switch_backtest(intake)
    sources = {h["id"]: h["source"] for h in out["options"][0]["current"]}
    assert sources == {"h1": "T-bill yield (DGS1)", "h2": "Nasdaq Composite price index"}
    assert "S&P 500 price index" in {h["source"] for h in out["options"][0]["proposed"]}
    assert "tbill_model" in out


def test_funds_route_asks_for_a_ticker_on_an_index_row():
    with pytest.raises(ValueError, match="needs a fund ticker"):
        service.switch_backtest(ANNUITY_CASE, "funds")


@pytest.mark.parametrize("payload,assets", [
    ([], "all"), ({}, "all"), ({"client": {}}, "all"), (ANNUITY_CASE, "bonds"),
    ({**ANNUITY_CASE, "backtest": {"start": "2020-12-31", "end": "2015-12-31"}}, "all"),
    ({**ANNUITY_CASE, "backtest": {"start": "31/12/2015"}}, "all"),
    ({**ANNUITY_CASE, "backtest": {"income_tax": 2}}, "all"),
    ({**ANNUITY_CASE, "backtest": {"tickers": {"h1": 5}}}, "all"),
    ({**ANNUITY_CASE, "backtest": []}, "all"),
])
def test_switch_backtest_rejects_bad_requests(payload, assets):
    with pytest.raises(ValueError):
        service.switch_backtest(payload, assets)


@pytest.fixture
def live_server():
    server = make_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def post(port, path, payload):
    body = json.dumps(payload).encode()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    conn.request("POST", path, body=body, headers={"Content-Length": str(len(body))})
    response = conn.getresponse()
    data = json.loads(response.read())
    conn.close()
    return response.status, data


def test_http_switch_backtest_routes(live_server):
    status, body = post(live_server, "/api/switch_backtest/annuities", ANNUITY_CASE)
    assert status == 200 and body["assets"] == "annuities" and len(body["options"]) == 2
    status, body = post(live_server, "/api/switch_backtest", TBILL_ONLY)
    assert status == 200 and "tbill_model" in body
    status, body = post(live_server, "/api/switch_backtest/funds", ANNUITY_CASE)
    assert status == 400 and "needs a fund ticker" in body["error"]
    assert post(live_server, "/api/switch_backtest/bonds", ANNUITY_CASE)[0] == 404


def test_without_given_rates_the_route_uses_the_clients_federal_and_state_rates():
    from server.tax_rates import client_tax_rates, total_gain
    out = service.switch_backtest(ANNUITY_CASE, "annuities")
    rates = client_tax_rates(ANNUITY_CASE["client"], gain=total_gain(ANNUITY_CASE["current_holdings"]))
    assert rates["note"] in out["notes"] and "state tax" in rates["note"]
    flat = service.switch_backtest({**ANNUITY_CASE, "backtest": {"income_tax": 0.24, "gain_tax": 0.15}}, "annuities")
    # day-one tax already uses real brackets; the rates decide the after-tax value if the portfolio is cashed out
    last = lambda result: result["options"][0]["yearly"]["rows"][-1]["ci_after_tax"]  # noqa: E731
    assert last(out) < last(flat)  # a California filer's 26% on gains takes more than the flat 15%


def test_backtest_wrappers_from_the_page_are_recognised_and_ira_distributions_are_taxed():
    from backtest.runner import wrapper_code
    from backtest.engine import TAXABLE
    assert wrapper_code("TAXABLE") == TAXABLE and wrapper_code("") == TAXABLE and wrapper_code("Roth 401k") == "ROTH_IRA"
    assert wrapper_code("TRAD_IRA") == "TRAD_IRA" and wrapper_code("401(k)") == "TRAD_IRA"
    from server import service
    base = {"client": {"persona_id": "T1", "current_age": 50, "retirement_age": 65, "annual_income_need": 40000, "filing_status": "SINGLE",
                       "risk_tolerance": 5, "eval_ages": [65, 90]},
            "current_holdings": [{"holding_id": "h1", "asset_class": "SP500_INDEX", "ticker": "SP500", "current_market_value": 100000,
                                  "cost_basis": 40000, "account_tax_wrapper": "TAXABLE"}],
            "proposed_options": [{"option_id": "pi1", "option_name": "to cash",
                                  "holdings": [{"replaces": "h1", "asset_class": "MONEY_MARKET", "proposed_value": 100000, "account_tax_wrapper": "TAXABLE"}]}]}
    pi_row = lambda out: next(r for r in out["results"] if r["strategy_type"] == "PI")  # noqa: E731
    row = pi_row(service.analyze(base))
    assert row["day1_cap_gains_tax"] > 0   # a taxable sale from the page's "TAXABLE" wrapper is taxed
    ira = json.loads(json.dumps(base))
    ira["current_holdings"][0].update(account_tax_wrapper="TRAD_IRA", cost_basis=60000)
    ira["proposed_options"][0]["holdings"][0]["account_tax_wrapper"] = "TAXABLE"
    row = pi_row(service.analyze(ira))
    assert row["day1_conversion_income_tax"] > 0 and row["day1_early_penalty_tax"] > 0   # a distribution at 50: tax and penalty


def test_metal_products_replay_their_metals_benchmark_prices():
    """A gold, silver or platinum product follows its metal's monthly average benchmark prices in the switch replay, so a
    client who holds one still gets the replay: the kept platinum on platinum, the silver bought on silver."""
    demo = json.loads((ROOT / "data" / "sample_inputs" / "demos" / "commodities_only.json").read_text(encoding="utf-8"))
    out = service.switch_backtest(demo)
    option = out["options"][0]
    current = {row["name"]: row["source"] for row in option["current"]}
    proposed = {row["name"]: row["source"] for row in option["proposed"]}
    assert current == {"GLD": "Gold benchmark monthly average prices", "PPLT": "Platinum benchmark monthly average prices"}
    assert proposed["SLV"] == "Silver benchmark monthly average prices"
    assert proposed["PPLT"] == "Platinum benchmark monthly average prices"
    summary = option["yearly"]["summary"]
    assert summary["periods"] == 10 and summary["CI"]["value"] > 0 and summary["PI"]["value"] > 0
    assert summary["CI"]["value"] != summary["PI"]["value"]   # gold and silver did not move alike
    assert any("monthly average benchmark prices" in note for note in out["notes"])
