"""Per-asset price histories for the projection: one CSV per asset type, a registry, a panel.

Put a CSV in data/history/ named after the asset type (BOND_FUND.csv, REAL_ESTATE.csv, ...) and the
projection uses it instead of that type's placeholder assumption. data/history/assets.json is
optional: it maps an asset type to a file with non-default columns, a monthly-return layout, and a
source note. See data/history/README.md for the format.

Two kinds of file:
  price       a price or index level with a date (daily, or one row per month dated on the day the
              level was observed). Month-end closes become monthly log returns, exactly as for the
              S&P 500 file, and an unfinished last month is dropped.
  return_pct  one row per month with the month's return in percent (the Fama-French layout, date
              YYYYMM). Missing-data codes such as -99.99 are skipped at the ends of the series.

Check what loaded:   python -m core.history
"""
from __future__ import annotations

import csv
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from .month_rules import month_is_complete

HISTORY_DIR = Path(os.environ.get("LPL_HISTORY_DIR") or Path(__file__).resolve().parent.parent / "data" / "history")
MIN_MONTHS = 24
KINDS = ("price", "return_pct")
_ALLOWED_KEYS = {"file", "kind", "date_col", "value_col", "date_format", "thousands", "missing",
                 "source", "accessed", "license"}


@dataclass(frozen=True)
class HistorySpec:
    asset_type: str
    path: Path
    kind: str = "price"
    date_col: str = "Date"
    value_col: str = "Price"
    date_format: str = "%m/%d/%Y"
    thousands: str | None = ","
    missing: tuple[float, ...] = (-99.99, -999.0)
    source: str = ""
    accessed: str = ""
    license: str = ""


def load_registry(directory: Path | str = HISTORY_DIR, known_types=None) -> dict[str, HistorySpec]:
    """Registered files from assets.json plus any <ASSET_TYPE>.csv found beside it.

    `known_types`, if given, limits auto-discovery to real asset types, so a stray CSV is ignored.
    """
    directory = Path(directory)
    specs: dict[str, HistorySpec] = {}
    registry = directory / "assets.json"
    if registry.exists():
        try:
            entries = json.loads(registry.read_text(encoding="utf-8-sig")).get("assets", {})
        except (json.JSONDecodeError, AttributeError) as error:
            raise ValueError(f"{registry.name} is not valid: {error}") from error
        for asset_type, cfg in entries.items():
            unknown = set(cfg) - _ALLOWED_KEYS
            if unknown:
                raise ValueError(f"{registry.name}: {asset_type} has unknown keys {sorted(unknown)}; "
                                 f"allowed: {sorted(_ALLOWED_KEYS)}")
            if "file" not in cfg:
                raise ValueError(f"{registry.name}: {asset_type} needs a 'file'")
            if cfg.get("kind", "price") not in KINDS:
                raise ValueError(f"{registry.name}: {asset_type} kind must be one of {KINDS}")
            fields = {k: v for k, v in cfg.items() if k != "file"}
            if "missing" in fields:
                fields["missing"] = tuple(float(v) for v in fields["missing"])
            specs[asset_type.upper()] = HistorySpec(asset_type.upper(), directory / cfg["file"], **fields)
    if directory.exists():
        for path in sorted(directory.glob("*.csv")):
            name = path.stem.upper()
            if name not in specs and (known_types is None or name in known_types):
                specs[name] = HistorySpec(name, path)
    return specs


def _number(text: str, spec: HistorySpec, line: int) -> float:
    cleaned = text.strip()
    if spec.thousands:
        cleaned = cleaned.replace(spec.thousands, "")
    try:
        return float(cleaned)
    except ValueError:
        raise ValueError(f"{spec.path.name} line {line}: {text!r} is not a number") from None


def _date(text: str, spec: HistorySpec, line: int) -> datetime:
    try:
        return datetime.strptime(text.strip(), spec.date_format)
    except ValueError:
        raise ValueError(f"{spec.path.name} line {line}: date {text!r} does not match the format "
                         f"{spec.date_format!r}") from None


def _consecutive(keys: list[tuple[int, int]], spec: HistorySpec) -> None:
    for (y0, m0), (y1, m1) in zip(keys, keys[1:]):
        if (y1 * 12 + m1) - (y0 * 12 + m0) != 1:
            raise ValueError(f"{spec.path.name}: months are missing between {y0}-{m0:02d} and {y1}-{m1:02d}; "
                             "the projection needs consecutive months")


def _read(spec: HistorySpec) -> list[tuple[int, dict]]:
    if not spec.path.exists():
        raise ValueError(f"{spec.asset_type}: file {spec.path} not found")
    with open(spec.path, newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        missing = [c for c in (spec.date_col, spec.value_col) if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{spec.path.name}: no column {missing}; the file has {reader.fieldnames}")
        return [(reader.line_num, row) for row in reader if (row.get(spec.date_col) or "").strip()]


def load_series(spec: HistorySpec) -> tuple[list[str], np.ndarray]:
    """Month labels ('YYYY-MM', consecutive) and monthly log returns for one asset."""
    rows = _read(spec)
    if not rows:
        raise ValueError(f"{spec.path.name}: the file has no data rows")
    if spec.kind == "return_pct":
        by_month: dict[tuple[int, int], float | None] = {}
        for line, row in rows:
            day = _date(row[spec.date_col], spec, line)
            key = (day.year, day.month)
            if key in by_month:
                raise ValueError(f"{spec.path.name} line {line}: month {day:%Y-%m} appears twice")
            raw = (row[spec.value_col] or "").strip()
            value = None if raw == "" else _number(raw, spec, line)
            by_month[key] = None if value is None or any(abs(value - m) < 1e-9 for m in spec.missing) else value
        keys = sorted(by_month)
        while keys and by_month[keys[0]] is None:  # the asset did not exist yet
            keys.pop(0)
        while keys and by_month[keys[-1]] is None:
            keys.pop()
        if any(by_month[k] is None for k in keys):
            gap = next(k for k in keys if by_month[k] is None)
            raise ValueError(f"{spec.path.name}: missing-data code inside the series at {gap[0]}-{gap[1]:02d}")
        _consecutive(keys, spec)
        pct = np.array([by_month[k] for k in keys])
        if (pct <= -100).any():
            raise ValueError(f"{spec.path.name}: a monthly return of -100% or worse cannot be a log return")
        returns = np.log1p(pct / 100.0)
    else:
        points: list[tuple[datetime, float]] = []
        for line, row in rows:
            value = _number(row[spec.value_col], spec, line)
            if value <= 0:
                raise ValueError(f"{spec.path.name} line {line}: price {value} must be positive")
            points.append((_date(row[spec.date_col], spec, line), value))
        points.sort()
        for (d0, _), (d1, _) in zip(points, points[1:]):
            if d0 == d1:
                raise ValueError(f"{spec.path.name}: the date {d0:%Y-%m-%d} appears twice")
        first_of, last_of = {}, {}
        for day, value in points:
            first_of.setdefault((day.year, day.month), (day, value))
            last_of[(day.year, day.month)] = (day, value)
        keys = sorted(last_of)
        if not month_is_complete(last_of[keys[-1]][0].date()):  # the latest month is unfinished
            keys.pop()
        if not keys:
            raise ValueError(f"{spec.path.name}: no complete month")
        _consecutive(keys, spec)
        prices = [last_of[k][1] for k in keys]
        first_day, first_price = first_of[keys[0]]
        returns_list = [np.log(b / a) for a, b in zip(prices, prices[1:])]
        if first_day < last_of[keys[0]][0]:  # daily data: measure the first month from its first price
            returns_list.insert(0, np.log(prices[0] / first_price))
        else:  # one row per month: there is no earlier close, so the first month has no return
            keys = keys[1:]
        returns = np.array(returns_list)
    if len(returns) < MIN_MONTHS:
        raise ValueError(f"{spec.path.name}: {len(returns)} months of returns; at least {MIN_MONTHS} are needed")
    return [f"{y}-{m:02d}" for y, m in keys], returns


@dataclass(frozen=True)
class Panel:
    """Monthly log returns for several assets over the months they all share."""

    keys: tuple[str, ...]  # the first key is the base asset (the S&P 500)
    months: tuple[str, ...]
    returns: np.ndarray  # (n_months, n_keys)
    info: dict

    def column(self, key: str) -> np.ndarray:
        return self.returns[:, self.keys.index(key)]


def build_panel(series: dict[str, tuple[list[str], np.ndarray]]) -> Panel:
    """Align assets on the months they all have (an inner join). The first entry is the base."""
    keys = tuple(series)
    common = sorted(set.intersection(*(set(months) for months, _ in series.values())))
    if len(common) < MIN_MONTHS:
        spans = ", ".join(f"{k} {m[0]} to {m[-1]}" for k, (m, _) in series.items())
        raise ValueError(f"Only {len(common)} months are shared by all assets ({spans}); "
                         f"at least {MIN_MONTHS} are needed")
    where = {key: {m: i for i, m in enumerate(months)} for key, (months, _) in series.items()}
    matrix = np.column_stack([series[key][1][[where[key][m] for m in common]] for key in keys])
    starts = {key: months[0] for key, (months, _) in series.items()}
    ends = {key: months[-1] for key, (months, _) in series.items()}
    info = {
        "start": common[0], "end": common[-1], "months": len(common),
        "own_range": {key: (starts[key], ends[key]) for key in keys},
        "limits_start": [k for k in keys if starts[k] == common[0]] if len(keys) > 1 else [],
        "limits_end": [k for k in keys if ends[k] == common[-1]] if len(keys) > 1 else [],
    }
    return Panel(keys, tuple(common), matrix, info)


def describe(spec: HistorySpec) -> dict:
    """Coverage and basic statistics of one history file (raises ValueError if it cannot be used)."""
    months, returns = load_series(spec)
    return {"asset_type": spec.asset_type, "file": spec.path.name, "kind": spec.kind, "start": months[0],
            "end": months[-1], "months": len(months), "mean_annual_log": float(returns.mean() * 12),
            "vol_annual": float(returns.std(ddof=1) * np.sqrt(12)), "source": spec.source, "accessed": spec.accessed}


def main(argv: list[str] | None = None) -> int:
    from .asset_projection import ASSET_MODELS  # imported here: asset_projection imports this module

    directory = Path(argv[0]) if argv else HISTORY_DIR
    specs = load_registry(directory, known_types=set(ASSET_MODELS))
    print(f"History folder: {directory}")
    if not specs:
        print("No history files found: every asset type except the S&P 500 uses its placeholder assumption.")
    bad = 0
    for asset_type, spec in sorted(specs.items()):
        try:
            d = describe(spec)
            print(f"  OK     {asset_type:<20}{d['file']:<28}{d['start']} to {d['end']}  {d['months']:>4} months  "
                  f"mean {d['mean_annual_log']:+.1%}/yr  vol {d['vol_annual']:.1%}"
                  + ("" if d["source"] else "  (no source recorded)"))
        except ValueError as error:
            bad += 1
            print(f"  ERROR  {asset_type:<20}{error}")
    unknown = sorted(set(asset_type for asset_type in specs if asset_type not in ASSET_MODELS))
    for name in unknown:
        print(f"  NOTE   {name} is not a known asset type, so it will never be used")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
