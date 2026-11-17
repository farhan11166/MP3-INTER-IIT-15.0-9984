import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from backtest.contracts import AssetRequest, HistoryUnavailable
from backtest.providers import ff49_industry, listed_equity
from backtest.providers.french_data import FACTOR_FILE, INDUSTRY_FILE, SIC_FILE, read_factors

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
START, END = date(2024, 12, 31), date(2025, 12, 31)


@pytest.fixture
def industry():
    if not all((DATA_DIR / "equity" / name).exists() for name in (SIC_FILE, INDUSTRY_FILE, FACTOR_FILE)):
        pytest.skip("Install the French source files in data/equity")
    return ff49_industry.build(DATA_DIR, {})


def test_software_path_ties_out_to_all_twelve_reported_returns(industry):
    with (DATA_DIR / "equity" / INDUSTRY_FILE).open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream)
        header = next(row for row in rows if len(row) == 50 and row[1] == "Agric")
        column = [value.strip() for value in header].index("Softw")
        months = {str(202500 + month) for month in range(1, 13)}
        monthly_returns = []
        for row in rows:
            if row and row[0] in months:
                monthly_returns.append(Decimal(row[column]) / 100)
            if row and row[0] == "202512":
                break
    expected = [Decimal(10_000)]
    for monthly_return in monthly_returns:
        expected.append(expected[-1] * (1 + monthly_return))

    path = industry.history(AssetRequest("FF49_INDUSTRY", "Softw"), START, END)
    assert path.return_basis == "total_return"
    assert path.frequency == "monthly"
    assert len(path.points) == len(expected) == 13
    assert path.points[0][0] == START
    assert path.points[-1][0] == END
    assert [level * 10_000 for _, level in path.points] == pytest.approx([float(value) for value in expected])
    assert expected[1] == Decimal("10522")
    assert expected[-1].quantize(Decimal(".01")) == Decimal("12192.65")
    assert industry.factors()[date(1926, 7, 31)] == pytest.approx((.0289, -.0242, -.0275, .0022))


def test_french_coverage_gaps_and_separate_annual_rows(industry):
    assert len(industry.industries()) == 49
    assert list(industry.factors()) == list(industry.returns("Agric"))
    assert next(reversed(industry.factors())) == date(2026, 9, 30)
    with pytest.raises(HistoryUnavailable) as unavailable:
        industry.history(AssetRequest("FF49_INDUSTRY", "Softw"), date(1926, 6, 30), date(1926, 8, 31))
    assert unavailable.value.code == "history_gap"


def test_duplicate_months_are_rejected(tmp_path):
    source = tmp_path / FACTOR_FILE
    source.write_text(",Mkt-RF,SMB,HML,RF\n202501,1,2,3,4\n202501,2,3,4,5\n", encoding="utf-8")
    with pytest.raises(HistoryUnavailable, match="duplicate"):
        read_factors(source)


def test_stock_proxy_preserves_ticker_cik_sic_and_requires_confirmation(industry):
    if not (DATA_DIR / "equity" / listed_equity.TICKER_FILE).exists():
        pytest.skip("Install the ticker source file in data/equity")
    provider = listed_equity.build(DATA_DIR, {"FF49_INDUSTRY": industry})
    request = AssetRequest("LISTED_EQUITY", " msft ", "industry_proxy", True)
    proxy = provider.history(request, START, END)
    assert proxy.request == request
    assert proxy.points == industry.history(AssetRequest("FF49_INDUSTRY", "Softw"), START, END).points
    assert (proxy.mapping["ticker"], proxy.mapping["cik"], proxy.mapping["sic"], proxy.mapping["industry"]) == (
        "MSFT", "0000789019", "7372", "Softw"
    )
    nvidia = provider.resolve(AssetRequest("LISTED_EQUITY", "NVDA", "industry_proxy", True))
    assert (nvidia["cik"], nvidia["sic"], nvidia["industry"]) == ("0001045810", "3674", "Chips")
    berkshire_a = provider.resolve(AssetRequest("LISTED_EQUITY", "BRK/A", "industry_proxy", True))
    berkshire_b = provider.resolve(AssetRequest("LISTED_EQUITY", "BRK.B", "industry_proxy", True))
    assert berkshire_a["cik"] == berkshire_b["cik"]
    assert berkshire_a["ticker"] != berkshire_b["ticker"]
    with pytest.raises(HistoryUnavailable) as unavailable:
        provider.history(AssetRequest("LISTED_EQUITY", "MSFT", "industry_proxy"), START, END)
    assert unavailable.value.code == "eligibility_unconfirmed"
    with pytest.raises(HistoryUnavailable) as unavailable:
        provider.history(AssetRequest("LISTED_EQUITY", "MSFT", "actual", True), START, END)
    assert unavailable.value.code == "actual_history_unavailable"
