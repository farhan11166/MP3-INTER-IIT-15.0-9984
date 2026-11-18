"""SIC -> Fama-French 49-industry mapping. Synthetic inputs for the rules, the real files for sanity."""
import csv
from pathlib import Path

import pytest

from core import industry_map as im

DATA = Path(__file__).resolve().parents[1] / "data" / "equity"
REAL = all((DATA / n).exists() for n in ("cik_ticker_sic.csv", "Siccodes49.txt", "49_Industry_Portfolios.csv"))
needs_data = pytest.mark.skipif(not REAL, reason="the data files are not in data/equity/")

DEFINITIONS = """\
 1 Agric  Agriculture
          0100-0199 Agricultural production - crops
          2048-2048 Prepared feeds for animals

 2 Food   Food Products
          2000-2009 Food and kindred products
          2010-2019 Meat products

49 Other  Almost Nothing
          4950-4959 Sanitary services
"""


def test_definitions_are_parsed_into_industries_and_ranges():
    industries, ranges = im.parse_definitions(DEFINITIONS)
    assert [(i.number, i.tag, i.name) for i in industries.values()] == [
        (1, "Agric", "Agriculture"), (2, "Food", "Food Products"), (49, "Other", "Almost Nothing")]
    assert ranges == [(100, 199, 1), (2048, 2048, 1), (2000, 2009, 2), (2010, 2019, 2), (4950, 4959, 49)]


@pytest.mark.parametrize("text,message", [
    ("          0100-0199 Orphan range\n", "before any industry"),
    (" 1 A  Alpha\n          0200-0100 Backwards\n", "reversed"),
    (" 1 A  Alpha\n 1 B  Beta\n", "defined twice"),
    ("nothing here\n", "no industries"),
])
def test_bad_definitions_are_rejected(text, message):
    with pytest.raises(ValueError, match=message):
        im.parse_definitions(text)


def test_overlapping_ranges_are_an_error_but_a_repeat_within_one_industry_is_not():
    im.build_lookup([(100, 199, 1), (150, 160, 1)])
    with pytest.raises(ValueError, match="both industry 1 and industry 2"):
        im.build_lookup([(100, 199, 1), (150, 250, 2)])


def write_files(tmp_path, tickers, columns="id,Agric,Food ," + ",".join(f"I{n}" for n in range(3, 49)) + ",Other"):
    (tmp_path / "defs.txt").write_text(DEFINITIONS)
    (tmp_path / "t.csv").write_text("cik,name,ticker,exchange,sic,sicDescription\n" + tickers)
    (tmp_path / "r.csv").write_text(columns + "\n192607," + ",".join(["1.0"] * 49) + "\n")
    return tmp_path / "t.csv", tmp_path / "defs.txt", tmp_path / "r.csv"


def padded_definitions():
    """Definitions with 49 industries so they match a 49-column header."""
    lines = []
    for n in range(1, 50):
        tag = {1: "Agric", 2: "Food", 49: "Other"}.get(n, f"I{n}")
        lines.append(f"{n:>2} {tag}  Name {n}")
        if n == 1:
            lines += ["          0100-0199 crops", "          2048-2048 feeds"]
        if n == 2:
            lines += ["          2000-2019 food"]
        if n == 49:
            lines += ["          4950-4959 sanitary"]
    return "\n".join(lines) + "\n"


def test_each_status_is_assigned_for_the_right_reason(tmp_path):
    tickers = ('0000000001,"Corn Co",CORN,Nasdaq,0110,Crops\n'
               '0000000002,"Feed Co",FEED,NYSE,2048,Animal feeds\n'
               '0000000003,"Soup Co",SOUP,NYSE,2015,Soup\n'
               '0000000004,"Foreign ADR",ADR,OTC,,\n'
               '0000000005,"Odd",ODD,NYSE,3990,Misc manufacturing\n'
               '0000000006,"Zero",ZERO,NYSE,0000,\n'
               '0000000007,"Waste",WASTE,NYSE,4955,Sanitary\n')
    t, d, r = write_files(tmp_path, tickers)
    d.write_text(padded_definitions())
    rows = {row["ticker"]: row for row in im.build_map(t, d, r)}
    assert (rows["CORN"]["industry_tag"], rows["CORN"]["status"]) == ("Agric", "mapped")
    assert rows["FEED"]["industry_no"] == 1  # 2048 is listed under Agric, not Food
    assert rows["SOUP"]["industry_tag"] == "Food" and rows["SOUP"]["csv_column"] == "Food "  # padding kept
    assert rows["ADR"]["status"] == "no_sic" and rows["ADR"]["industry_tag"] == ""
    assert rows["ODD"]["status"] == "sic_not_in_49" and "no Fama-French" in rows["ODD"]["note"]
    assert rows["ZERO"]["status"] == "sic_not_in_49" and "0000" in rows["ZERO"]["note"]
    assert rows["WASTE"]["industry_no"] == 49 and rows["WASTE"]["industry_tag"] == "Other"  # its own ranges only


def test_tags_must_match_the_returns_file(tmp_path):
    t, d, r = write_files(tmp_path, '0000000001,"A",A,NYSE,0110,x\n', columns="id,Agric,Wrong," + ",".join(f"I{n}" for n in range(3, 49)) + ",Other")
    d.write_text(padded_definitions())
    with pytest.raises(ValueError, match="tags differ"):
        im.build_map(t, d, r)


def test_repeated_tickers_and_missing_columns_are_rejected(tmp_path):
    t, d, r = write_files(tmp_path, '1,"A",A,NYSE,0110,x\n2,"B",A,NYSE,0120,y\n')
    d.write_text(padded_definitions())
    with pytest.raises(ValueError, match="more than once"):
        im.build_map(t, d, r)
    t.write_text("cik,name,ticker\n1,A,A\n")
    with pytest.raises(ValueError, match="lacks columns"):
        im.build_map(t, d, r)


def test_written_file_keeps_order_leading_zeros_padding_and_numeric_industry_numbers(tmp_path):
    t, d, r = write_files(tmp_path, '0000000001,"Corn, Inc.",CORN,Nasdaq,0110,Crops\n0000000002,"Soup",SOUP,NYSE,2015,Soup\n')
    d.write_text(padded_definitions())
    out = tmp_path / "out.csv"
    im.write_map(im.build_map(t, d, r), out)
    text = out.read_text()
    assert text.splitlines()[0].startswith('"ticker","cik","name"')
    assert ',"0110",' in text and '"Food "' in text and ',1,"Agric"' in text  # sic quoted, industry_no a bare number
    back = list(csv.DictReader(open(out)))
    assert [row["ticker"] for row in back] == ["CORN", "SOUP"] and back[0]["name"] == "Corn, Inc."
    assert back[1]["csv_column"] == "Food "


# ----------------------------- the real files ------------------------------------------------
@needs_data
def test_real_definitions_have_49_industries_and_no_conflicting_ranges():
    industries, ranges = im.parse_definitions((DATA / "Siccodes49.txt").read_text(encoding="utf-8", errors="replace"))
    assert sorted(industries) == list(range(1, 50)) and len(ranges) == 598
    im.build_lookup(ranges)  # raises on any overlap
    im.check_tags(industries, im.read_return_columns(DATA / "49_Industry_Portfolios.csv"))


@needs_data
def test_real_map_known_companies_and_coverage():
    rows = im.build_map(DATA / "cik_ticker_sic.csv", DATA / "Siccodes49.txt", DATA / "49_Industry_Portfolios.csv")
    by = {r["ticker"]: r for r in rows}
    expected = {"AAPL": "Hardw", "MSFT": "Softw", "AMZN": "Rtail", "XOM": "Oil", "JPM": "Banks",
                "PFE": "Drugs", "TSLA": "Autos", "NVDA": "Chips"}
    for ticker, tag in expected.items():
        assert by[ticker]["industry_tag"] == tag, ticker
    mapped = [r for r in rows if r["status"] == "mapped"]
    assert len(mapped) / len(rows) > 0.8
    columns = {c.strip() for c in im.read_return_columns(DATA / "49_Industry_Portfolios.csv")}
    assert {r["industry_tag"] for r in mapped} <= columns
    assert all(r["csv_column"].strip() == r["industry_tag"] for r in mapped)
    assert all(r["status"] != "mapped" for r in rows if not r["sic"] or r["sic"] == "0000")


@needs_data
def test_committed_map_matches_what_the_generator_produces(tmp_path):
    committed = DATA / "ticker_industry49.csv"
    if not committed.exists():
        pytest.skip("run python -m core.industry_map first")
    fresh = tmp_path / "fresh.csv"
    im.write_map(im.build_map(DATA / "cik_ticker_sic.csv", DATA / "Siccodes49.txt", DATA / "49_Industry_Portfolios.csv"), fresh)
    assert committed.read_text(encoding="utf-8") == fresh.read_text(encoding="utf-8"), "regenerate the map"
