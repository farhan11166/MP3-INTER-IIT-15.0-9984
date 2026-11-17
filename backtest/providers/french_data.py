"""Read the original monthly tables and SIC ranges from the French Data Library."""

from __future__ import annotations

import csv
import math
import re
from datetime import date
from pathlib import Path

from backtest.contracts import HistoryUnavailable, month_end

INDUSTRY_FILE = "49_Industry_Portfolios.csv"
FACTOR_FILE = "F-F_Research_Data_Factors.csv"
SIC_FILE = "Siccodes49.txt"
FACTOR_NAMES = ("Mkt-RF", "SMB", "HML", "RF")
MONTHLY_INDUSTRY_HEADING = "Average Value Weighted Returns -- Monthly"
INDUSTRY_HEADING = re.compile(r"\s*(\d{1,2})\s+(\S+)\s+(.+?)\s*")
SIC_RANGE = re.compile(r"\s*(\d{4})-(\d{4})(?:\s+.*)?")
MISSING_RETURNS = {-99.99, -999.0}


def shift_month_end(day: date, months: int) -> date:
    year, month_index = divmod(day.year * 12 + day.month - 1 + months, 12)
    return month_end(date(year, month_index + 1, 1))


def _invalid(path: Path, message: str) -> HistoryUnavailable:
    return HistoryUnavailable("invalid_source", f"{path.name}: {message}")


def read_sic_definitions(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Return industry names in source order and the SIC-to-industry lookup."""
    industries: dict[str, str] = {}
    industries_by_sic: dict[str, str] = {}
    current = ""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        raise HistoryUnavailable("missing_source", f"Cannot read {path.name}: {exc.strerror}") from exc
    except UnicodeError as exc:
        raise _invalid(path, "expected UTF-8 text") from exc

    for line in lines:
        if not line.strip():
            continue
        bounds = SIC_RANGE.fullmatch(line)
        if bounds:
            first, last = map(int, bounds.groups())
            if not current or first > last:
                raise _invalid(path, f"invalid SIC range: {line.strip()}")
            for number in range(first, last + 1):
                sic = f"{number:04d}"
                previous = industries_by_sic.setdefault(sic, current)
                if previous != current:
                    raise _invalid(path, f"SIC {sic} appears in both {previous} and {current}")
            continue
        heading = INDUSTRY_HEADING.fullmatch(line)
        if not heading:
            raise _invalid(path, f"unrecognized SIC definition: {line.strip()}")
        number, current, name = heading.groups()
        if int(number) != len(industries) + 1 or current in industries:
            raise _invalid(path, f"invalid or duplicate industry heading: {line.strip()}")
        industries[current] = name
    if len(industries) != 49 or "Other" not in industries:
        raise _invalid(path, "expected all 49 industry definitions including Other")
    return industries, industries_by_sic


def _return_decimal(
    raw: str, path: Path, line_number: int, *, unlevered_return: bool
) -> float | None:
    try:
        value = float(raw)
    except ValueError as exc:
        raise _invalid(path, f"invalid number at line {line_number}") from exc
    if value in MISSING_RETURNS:
        return None
    if not math.isfinite(value) or (unlevered_return and value <= -100):
        raise _invalid(path, f"invalid return at line {line_number}")
    return value / 100


def _read_monthly_table(
    path: Path, columns: tuple[str, ...], *, heading: str | None = None
) -> dict[date, tuple[float | None, ...]]:
    samples: dict[date, tuple[float | None, ...]] = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            if heading and not any(row and row[0].strip() == heading for row in reader):
                raise _invalid(path, f"missing section heading {heading!r}")
            expected = ("", *columns)
            headers = None
            for row in reader:
                cells = tuple(cell.strip() for cell in row)
                if not any(cells):
                    continue
                if heading or cells == expected:
                    headers = cells
                    break
                if cells[0].startswith("Annual Factors:"):
                    break
            if headers != expected:
                raise _invalid(path, "monthly column headers do not match the expected schema")
            for row in reader:
                if not row or not any(cell.strip() for cell in row):
                    if samples:
                        break
                    continue
                period = row[0].strip()
                if len(row) != len(expected) or not re.fullmatch(r"[0-9]{6}", period):
                    raise _invalid(path, f"malformed monthly record at line {reader.line_num}")
                try:
                    observation = month_end(date(int(period[:4]), int(period[4:]), 1))
                except ValueError as exc:
                    raise _invalid(path, f"invalid month {period} at line {reader.line_num}") from exc
                if samples and observation <= next(reversed(samples)):
                    raise _invalid(path, f"duplicate or out-of-order month {period}")
                samples[observation] = tuple(
                    _return_decimal(cell, path, reader.line_num, unlevered_return=heading is not None)
                    for cell in row[1:]
                )
    except OSError as exc:
        raise HistoryUnavailable("missing_source", f"Cannot read {path.name}: {exc.strerror}") from exc
    except (UnicodeError, csv.Error) as exc:
        raise _invalid(path, str(exc)) from exc
    if not samples:
        raise _invalid(path, "no monthly data rows")
    return samples


def read_industry_returns(path: Path, columns: tuple[str, ...]) -> dict[date, tuple[float | None, ...]]:
    return _read_monthly_table(path, columns, heading=MONTHLY_INDUSTRY_HEADING)


def read_factors(path: Path) -> dict[date, tuple[float, float, float, float]]:
    factors: dict[date, tuple[float, float, float, float]] = {}
    for day, (market, size, value, risk_free) in _read_monthly_table(path, FACTOR_NAMES).items():
        if market is not None and size is not None and value is not None and risk_free is not None:
            factors[day] = (market, size, value, risk_free)
    return factors
