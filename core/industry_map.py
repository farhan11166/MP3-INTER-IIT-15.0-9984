"""Map each listed ticker to one of the 49 Fama-French industries, through its SIC code.

Inputs (all in data/equity/):
  cik_ticker_sic.csv        cik, name, ticker, exchange, sic, sicDescription   (one row per ticker)
  Siccodes49.txt            the 49 industry definitions: "<n> <Tag> <Name>" then "<lo>-<hi> <description>" lines
  49_Industry_Portfolios.csv   monthly returns whose column headers are the 49 tags

Output: data/equity/ticker_industry49.csv, one row per input ticker, in input order:
  ticker, cik, name, exchange, sic, sic_description,
  industry_no, industry_tag, industry_name, csv_column, status, note

  industry_tag   the tag without padding ("Food")
  csv_column     the column header exactly as it appears in 49_Industry_Portfolios.csv ("Food ", with its
                 trailing space), so a join on the raw header cannot silently miss
  status         mapped | no_sic | sic_not_in_49
                 no_sic        the ticker file has no SIC code (mostly foreign ADRs, OTC names and funds)
                 sic_not_in_49 a code that none of the 49 definitions covers (including the placeholder 0000)
                 Fama-French leave such stocks out of the 49 portfolios, and so does this file: nothing is
                 forced into "Other" (49), which has only its own four small ranges.

Caveat: the SIC code is the company's CURRENT one. Fama-French reassign it every June, so a stock's industry
in the past may differ from the one given here.

Run:  python -m core.industry_map
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "equity"  # the inputs and the generated map live together
SIC_TXT = DATA_DIR / "Siccodes49.txt"
OUT_FIELDS = ("ticker", "cik", "name", "exchange", "sic", "sic_description", "industry_no", "industry_tag",
              "industry_name", "csv_column", "status", "note")
_HEADER = re.compile(r"^\s*(\d{1,2})\s+(\S+)\s+(.*\S)\s*$")
_RANGE = re.compile(r"^\s*(\d{4})-(\d{4})\b\s*(.*?)\s*$")


@dataclass(frozen=True)
class Industry:
    number: int
    tag: str
    name: str


def parse_definitions(text: str) -> tuple[dict[int, Industry], list[tuple[int, int, int]]]:
    """Industries by number, and (low, high, industry number) SIC ranges, from Siccodes49.txt."""
    industries: dict[int, Industry] = {}
    ranges: list[tuple[int, int, int]] = []
    current = None
    for number, line in enumerate(text.splitlines(), 1):
        span = _RANGE.match(line)
        if span:
            if current is None:
                raise ValueError(f"line {number}: a SIC range appears before any industry")
            low, high = int(span.group(1)), int(span.group(2))
            if low > high:
                raise ValueError(f"line {number}: range {low}-{high} is reversed")
            ranges.append((low, high, current))
            continue
        head = _HEADER.match(line)
        if head:
            current = int(head.group(1))
            if current in industries:
                raise ValueError(f"line {number}: industry {current} is defined twice")
            industries[current] = Industry(current, head.group(2), head.group(3))
    if not industries:
        raise ValueError("no industries found")
    return industries, ranges


def build_lookup(ranges: list[tuple[int, int, int]]) -> list[int | None]:
    """A 10,000-entry table from SIC code to industry number. Overlapping ranges are an error."""
    table: list[int | None] = [None] * 10_000
    for low, high, industry in ranges:
        for code in range(low, high + 1):
            if table[code] not in (None, industry):
                raise ValueError(f"SIC {code:04d} is in both industry {table[code]} and industry {industry}")
            table[code] = industry
    return table


def read_return_columns(path: Path | str) -> list[str]:
    """The 49 column headers exactly as written (padding included), from the first header row."""
    with open(path, encoding="utf-8-sig") as stream:
        for line in stream:
            cells = line.rstrip("\r\n").split(",")
            if len(cells) >= 50 and cells[1].strip() == "Agric":
                return cells[1:50]
    raise ValueError(f"{Path(path).name}: no header row starting with the Agric column")


def check_tags(industries: dict[int, Industry], columns: list[str]) -> None:
    """The definitions and the returns file must name the same 49 industries in the same order."""
    expected = [industries[n].tag for n in sorted(industries)]
    found = [c.strip() for c in columns]
    if expected != found:
        wrong = [(n + 1, e, f) for n, (e, f) in enumerate(zip(expected, found)) if e != f]
        raise ValueError(f"industry tags differ between the definitions and the returns file: {wrong[:5]} "
                         f"({len(expected)} against {len(found)} tags)")


def map_row(row: dict, industries: dict[int, Industry], lookup: list[int | None], columns: list[str]) -> dict:
    """One output row for one input row."""
    out = {"ticker": row["ticker"].strip(), "cik": row["cik"].strip(), "name": row["name"].strip(),
           "exchange": row["exchange"].strip(), "sic": row["sic"].strip(),
           "sic_description": row["sicDescription"].strip(), "industry_no": "", "industry_tag": "",
           "industry_name": "", "csv_column": "", "status": "", "note": ""}
    sic = out["sic"]
    if not sic:
        out.update(status="no_sic", note="no SIC code in the ticker file")
    elif not sic.isdigit() or len(sic) > 4:
        out.update(status="no_sic", note=f"SIC {sic!r} is not a four-digit code")
    else:
        number = lookup[int(sic)]
        if number is None:
            out.update(status="sic_not_in_49", note="SIC 0000 means no code is assigned" if int(sic) == 0
                       else "no Fama-French 49-industry definition covers this SIC code")
        else:
            industry = industries[number]
            out.update(industry_no=number, industry_tag=industry.tag, industry_name=industry.name,
                       csv_column=columns[number - 1], status="mapped")
    return out


def build_map(tickers_path: Path | str, definitions_path: Path | str, returns_path: Path | str) -> list[dict]:
    industries, ranges = parse_definitions(Path(definitions_path).read_text(encoding="utf-8", errors="replace"))
    lookup = build_lookup(ranges)
    columns = read_return_columns(returns_path)
    check_tags(industries, columns)
    with open(tickers_path, newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        needed = {"cik", "name", "ticker", "exchange", "sic", "sicDescription"}
        if needed - set(reader.fieldnames or []):
            raise ValueError(f"{Path(tickers_path).name} lacks columns {sorted(needed - set(reader.fieldnames or []))}")
        rows = [map_row(row, industries, lookup, columns) for row in reader if (row["ticker"] or "").strip()]
    seen = Counter(r["ticker"] for r in rows)
    repeated = [t for t, n in seen.items() if n > 1]
    if repeated:
        raise ValueError(f"tickers appear more than once: {repeated[:5]}")
    return rows


def write_map(rows: list[dict], path: Path | str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=OUT_FIELDS, quoting=csv.QUOTE_NONNUMERIC)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)  # QUOTE_NONNUMERIC: text (including padded headers) is quoted, numbers are not


def summary(rows: list[dict]) -> str:
    status = Counter(r["status"] for r in rows)
    by_industry = Counter((r["industry_no"], r["industry_tag"]) for r in rows if r["status"] == "mapped")
    lines = [f"{len(rows):,} tickers: " + ", ".join(f"{k} {v:,}" for k, v in status.most_common()),
             f"mapped share {status['mapped'] / len(rows):.1%}; industries used: {len(by_industry)} of 49"]
    lines.append("largest: " + ", ".join(f"{tag} {n:,}" for (_, tag), n in by_industry.most_common(5)))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tickers", default=DATA_DIR / "cik_ticker_sic.csv")
    parser.add_argument("--sic", default=DATA_DIR / "Siccodes49.txt")
    parser.add_argument("--returns", default=DATA_DIR / "49_Industry_Portfolios.csv")
    parser.add_argument("--out", default=DATA_DIR / "ticker_industry49.csv")
    args = parser.parse_args(argv)
    try:
        rows = build_map(args.tickers, args.sic, args.returns)
    except (OSError, ValueError) as error:
        print(f"Could not build the map: {error}", file=sys.stderr)
        return 1
    write_map(rows, args.out)
    print(summary(rows))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
