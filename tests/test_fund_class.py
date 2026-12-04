"""A fund entered as "ETF" or "Mutual fund" is projected by what it holds: a bond fund as bonds, a money market fund
as cash, a gold trust as gold. The class comes from the fund's SEC holdings report (FundProvider.held_class)."""
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from backtest.providers.funds.provider import FundProvider
from server import fund_class, service

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "projections" / "new"))
from assets import HOLDING_DEFAULTS, Position, normalise  # noqa: E402

END = date(2025, 12, 31)
needs_archive = pytest.mark.skipif(not (ROOT / "data" / "mf_etf_data" / "nport").is_dir(), reason="Local SEC archive required")
BRIEF = ROOT / "data" / "sample_inputs" / "demos" / "brief_2_3_client.json"


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.strip() + "\n", encoding="utf-8")


def archive(tmp_path):
    """Six funds, one holdings report each: bonds, stocks, a fund of the bond fund, a long-short bond fund, a fund of
    futures collateral, and a balanced fund."""
    root = tmp_path / "mf_etf_data"
    funds = [("S1", "Steady Bond Fund", "BONDX"), ("S2", "Broad Stock Fund", "STOCKX"), ("S3", "Income Target Fund", "FOFX"),
             ("S4", "Long Short Credit Fund", "SHORTX"), ("S5", "Managed Futures Fund", "FUTX"), ("S6", "Balanced Fund", "BALX")]
    put(root / "series_class/funds-2024.csv", "CIK,Org Type,Series ID,Series Name,Class ID,Class Name,Class Ticker\n"
        + "\n".join(f"44,30,{series},{name},C{series},Investor,{ticker}" for series, name, ticker in funds))
    folder = root / "nport/2025q1_nport"
    put(folder / "FUND_REPORTED_INFO.tsv", "ACCESSION_NUMBER\tSERIES_ID\n" + "\n".join(f"A{s}\t{s}" for s, _, _ in funds))
    put(folder / "SUBMISSION.tsv", "ACCESSION_NUMBER\tSUB_TYPE\tREPORT_DATE\tFILING_DATE\n"
        + "\n".join(f"A{s}\tNPORT-P\t31-DEC-2024\t15-JAN-2025" for s, _, _ in funds))
    rows = [("AS1", "US Treasury", "DBT", 70), ("AS1", "Mortgage pool", "ABS-MBS", 25), ("AS1", "Cash sweep", "STIV", 5),
            ("AS2", "Apple Inc", "EC", 60), ("AS2", "Preferred Co", "EP", 39), ("AS2", "Cash sweep", "STIV", 1),
            ("AS3", "Steady Bond Fund", "EC", 70), ("AS3", "Broad Stock Fund", "EC", 30),
            ("AS4", "Corporate bond", "DBT", 120), ("AS4", "Treasury short", "DBT", -20),
            ("AS5", "Treasury bill sweep", "STIV", 90), ("AS5", "Commodity swap", "DCO", 10),
            ("AS6", "Apple Inc", "EC", 60), ("AS6", "US Treasury", "DBT", 40)]
    put(folder / "FUND_REPORTED_HOLDING.tsv", "ACCESSION_NUMBER\tHOLDING_ID\tISSUER_NAME\tASSET_CAT\tPERCENTAGE\n"
        + "\n".join(f"{acc}\t{n}\t{name}\t{cat}\t{pct}" for n, (acc, name, cat, pct) in enumerate(rows, 1)))
    return root


def test_a_fund_is_classed_by_its_holdings_report(tmp_path):
    archive(tmp_path)
    p = FundProvider(tmp_path)
    bond = p.held_class("BONDX", END)
    assert bond["class"] == "BOND" and bond["shares"] == pytest.approx({"BOND": 0.95, "CASH": 0.05})
    assert bond["name"] == "Steady Bond Fund"
    assert p.held_class("STOCKX", END)["class"] == "EQUITY"
    fund_of_funds = p.held_class("FOFX", END)   # looked through: 70% of a bond fund, 30% of a stock fund
    assert fund_of_funds["class"] == "BOND"
    assert fund_of_funds["shares"] == pytest.approx({"BOND": 0.665, "CASH": 0.038, "EQUITY": 0.297})
    assert p.held_class("SHORTX", END)["class"] == "BOND"     # a short position is still a bond position
    assert p.held_class("BALX", END)["class"] == "EQUITY"     # the larger side of a balanced fund
    assert p.held_class("FUTX", END) is None                  # cash behind futures: the report cannot say
    assert p.held_class("NOFUND", END) is None and p.held_class("", END) is None
    assert p.held_class("BONDX", date(2025, 1, 1)) is None    # no report filed by then
    assert p.held_class("gld", END)["class"] == "GOLD"        # a commodity trust, by the policy file


def test_only_fund_rows_with_a_ticker_are_looked_up(monkeypatch):
    asked = []
    monkeypatch.setattr(fund_class, "_held", lambda ticker, day: asked.append(ticker) or {"class": "BOND", "shares": {"BOND": 1.0}})
    assert fund_class.held_class({"asset_class": "ETF", "ticker": " shy "})["label"] == "a bond fund"
    for row in ({"asset_class": "ETF"}, {"asset_class": "INDIVIDUAL_STOCK", "ticker": "SHY"},
                {"asset_class": "BOND_FUND", "ticker": "BND"}, {"asset_class": "MUTUAL_FUND", "ticker": ""}):
        assert fund_class.held_class(row) is None
    assert asked == ["SHY"]
    monkeypatch.setattr(fund_class, "_held", lambda ticker, day: {"class": "EQUITY", "shares": {"EQUITY": 1.0}})
    assert fund_class.held_class({"asset_class": "ETF", "ticker": "VTI"}) is None   # a stock fund keeps the form's class
    monkeypatch.setattr(fund_class, "_held", lambda ticker, day: None)
    assert fund_class.held_class({"asset_class": "ETF", "ticker": "ZZZZ"}) is None  # unknown: keeps the form's class


def test_the_comparison_projects_a_bond_fund_as_bonds_and_the_replay_keeps_its_own_returns(monkeypatch):
    """No archive needed: the lookup is stubbed. An ETF of bonds becomes a BOND_FUND holding that remembers it is an
    ETF, a money market fund a MONEY_MARKET one, and the switch replay still asks for each fund's own returns."""
    from backtest import switch
    from server.compare_intake import convert, reclassed_funds
    held = {"BND": "BOND", "VMFXX": "CASH", "GLD": "GOLD", "VTI": "EQUITY"}
    monkeypatch.setattr(fund_class, "_held", lambda ticker, day: {"class": held[ticker], "shares": {held[ticker]: 1.0}})
    row = lambda n, kind, ticker: {"holding_id": f"h{n}", "asset_class": kind, "ticker": ticker,  # noqa: E731
                                   "current_market_value": 1000, "cost_basis": 1000, "account_tax_wrapper": "TAXABLE"}
    payload = {"client": {"current_age": 60, "retirement_age": 65, "annual_income_need": 100},
               "current_holdings": [row(1, "ETF", "BND"), row(2, "MUTUAL_FUND", "VMFXX"), row(3, "ETF", "GLD"),
                                    row(4, "ETF", "VTI"), row(5, "MONEY_MARKET", None)],
               "proposed_options": [{"option_id": "p", "option_name": "Keep", "holdings": []}]}
    _, current, _ = convert(payload)
    assert [(s["asset_type"], s.get("fund"), s["income_yield"]) for s in current] == [
        ("BOND_FUND", "ETF", 0.04), ("MONEY_MARKET", "MUTUAL_FUND", 0.03), ("GOLD", "ETF", 0.0), ("ETF", None, 0.013),
        ("MONEY_MARKET", None, 0.03)]
    assert reclassed_funds(current) == {"BND": "a bond fund", "VMFXX": "a money market fund", "GLD": "gold"}
    assert "BND as a bond fund, GLD as gold and VMFXX as a money market fund" in fund_class.note(reclassed_funds(current))
    assert fund_class.note({}) is None

    rates = switch.AllRates(None, {s["id"]: payload["current_holdings"][n]["ticker"] for n, s in enumerate(current)}, {})
    positions = [Position(normalise({**HOLDING_DEFAULTS, **s}), 1.0, 1.0) for s in current]
    assert [rates.source(p) for p in positions] == ["BND", "VMFXX", "GLD", "VTI", "T-bill yield (DGS1)"]
    assert [rates.tbill(p) for p in positions] == [False, False, False, False, True]


@needs_archive
def test_the_briefs_client_holds_a_treasury_etf_and_a_gold_etf():
    data = json.loads(BRIEF.read_text(encoding="utf-8"))
    from server.compare_intake import convert
    _, current, _ = convert(data)
    kinds = {s["name"]: (s["asset_type"], s.get("fund")) for s in current}
    assert kinds["SHY"] == ("BOND_FUND", "ETF") and kinds["GLD"] == ("GOLD", "ETF")
    assert kinds["VTI"] == ("ETF", None) and kinds["VFIAX"] == ("MUTUAL_FUND", None)   # stock funds are untouched
    out = service.compare_intake({**data, "compare": {"n_draws": 8}})
    assert {"BOND", "GOLD", "EQUITY"} <= set(out["history"]["assets"])   # simulated from bond and gold history too
    assert any("GLD as gold and SHY as a bond fund" in note for note in out["notes"])
    assert out["funds_note"] in out["notes"]   # the page shows this one under the verdicts
    assert service._projection_type("ETF", "SHY") == "BOND_FUND" and service._projection_type("ETF", "GLD") == "GOLD_COMMODITIES"
    assert service._projection_type("ETF", "VTI") == "EQUITY_ETF" and service._projection_type("ETF") == "EQUITY_ETF"

    replay = service.switch_backtest(data)["options"][0]
    assert {row["name"]: row["source"] for row in replay["current"] if row["name"] in ("SHY", "GLD")} == {"SHY": "SHY", "GLD": "GLD"}
    assert replay["yearly"]["summary"]["periods"] == 10   # GLD's calendar years come from its issuer month-end closes
