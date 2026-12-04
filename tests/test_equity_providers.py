import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from backtest.contracts import AssetRequest, HistoryUnavailable
from backtest.providers.equity import ff49_industry, listed_equity
from backtest.providers.equity.french_data import FACTOR_FILE, INDUSTRY_FILE, SIC_FILE, read_factors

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


def test_stock_proxy_preserves_ticker_cik_sic_and_uses_snapshot_eligibility(industry):
    if not (DATA_DIR / "equity" / listed_equity.TICKER_FILE).exists():
        pytest.skip("Install the ticker source file in data/equity")
    provider = listed_equity.build(DATA_DIR, {"FF49_INDUSTRY": industry})
    request = AssetRequest("LISTED_EQUITY", " msft ", "industry_proxy")
    own = provider.history(request, START, END)   # the stock's own saved prices come first
    if (DATA_DIR / "stocks" / "MSFT.csv").exists():
        assert own.return_basis == "price_return" and own.mapping["history"] == "own_prices"
        assert own.mapping["ticker"] == "MSFT" and "MSFT" in own.source
    provider._stocks = DATA_DIR / "no_saved_prices"   # without them: the industry stand-in, as before
    proxy = provider.history(request, START, END)
    assert proxy.request == request
    assert proxy.points == industry.history(AssetRequest("FF49_INDUSTRY", "Softw"), START, END).points
    assert (proxy.mapping["ticker"], proxy.mapping["cik"], proxy.mapping["sic"], proxy.mapping["industry"]) == (
        "MSFT", "0000789019", "7372", "Softw"
    )
    assert proxy.mapping["eligibility"] == "matched_listing_snapshot"
    nvidia = provider.resolve(AssetRequest("LISTED_EQUITY", "NVDA", "industry_proxy", True))
    assert (nvidia["cik"], nvidia["sic"], nvidia["industry"]) == ("0001045810", "3674", "Chips")
    berkshire_a = provider.resolve(AssetRequest("LISTED_EQUITY", "BRK/A", "industry_proxy", True))
    berkshire_b = provider.resolve(AssetRequest("LISTED_EQUITY", "BRK.B", "industry_proxy", True))
    assert berkshire_a["cik"] == berkshire_b["cik"]
    assert berkshire_a["ticker"] != berkshire_b["ticker"]
    with pytest.raises(HistoryUnavailable) as unavailable:
        provider.history(AssetRequest("LISTED_EQUITY", "ZZZZ9", "industry_proxy"), START, END)
    assert unavailable.value.code == "eligibility_unconfirmed"
    with pytest.raises(HistoryUnavailable) as unavailable:
        provider.history(AssetRequest("LISTED_EQUITY", "MSFT", "actual", True), START, END)
    assert unavailable.value.code == "actual_history_unavailable"


class _Industries:
    def classify_sic(self, sic):
        return {"3571": "Hardw"}.get(sic)

    def history_end(self):
        return date(2025, 12, 31)


def _actual_provider(tmp_path, rows):
    equity = tmp_path / "equity"
    (equity / "stock_total_returns").mkdir(parents=True)
    (equity / listed_equity.TICKER_FILE).write_text(
        "cik,name,ticker,exchange,sic,sicDescription\n320193,Apple Inc.,AAPL,Nasdaq,3571,Electronic Computers\n",
        encoding="utf-8")
    (equity / "stock_total_returns" / "AAPL.csv").write_text(
        "date,total_return_level\n" + "".join(f"{day},{level}\n" for day, level in rows), encoding="utf-8")
    return listed_equity.ListedEquityProvider(tmp_path, _Industries())


ACTUAL = AssetRequest("LISTED_EQUITY", "aapl", "actual")
MONTHS = [date(2024, 12, 31), date(2025, 1, 31), date(2025, 2, 28), date(2025, 3, 31)]


def test_ticker_level_returns_replay_month_end_levels(tmp_path):
    provider = _actual_provider(tmp_path, [(day, 100 * 1.01 ** i) for i, day in enumerate(MONTHS)])
    series = provider.history(ACTUAL, MONTHS[0], MONTHS[-1])
    assert series.return_basis == "total_return" and series.frequency == "monthly"
    assert series.points[-1][1] / series.points[0][1] == pytest.approx(1.01 ** 3)
    assert series.mapping["cik"] == "0000320193"
    assert list(provider.monthly_return_dates(ACTUAL, MONTHS[-1])) == MONTHS[1:]


@pytest.mark.parametrize(("rows", "request_", "code"), [
    ([(day, 100) for day in MONTHS if day.month != 2], ACTUAL, "history_gap"),
    ([(date(2024, 12, 15), 100), (MONTHS[1], 101)], ACTUAL, "invalid_source"),
    ([(day, 100) for day in MONTHS], AssetRequest("LISTED_EQUITY", "MSFT", "actual", True), "actual_history_unavailable"),
    ([(day, 100) for day in MONTHS[:2]], ACTUAL, "partial_coverage"),
])
def test_ticker_level_returns_reject_unusable_files(tmp_path, rows, request_, code):
    provider = _actual_provider(tmp_path, rows)
    with pytest.raises(HistoryUnavailable) as error:
        provider.history(request_, MONTHS[0], MONTHS[-1])
    assert error.value.code == code
