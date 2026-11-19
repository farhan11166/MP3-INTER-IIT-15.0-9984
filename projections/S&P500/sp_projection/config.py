"""All settings in one place.

``DEFAULTS`` is the single config block. A JSON file passed with ``--config`` is merged on top of it,
and individual CLI flags override both. Nothing else in the package hardcodes years, horizons,
scenario names or file names.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    # ---- inputs. The first asset is the S&P 500. Paths have no default: give --csv (and
    # optionally --tr-csv) or set them in a --config file. Column names/format are per asset.
    "assets": [
        {"key": "sp500", "name": "S&P 500",
         "csv": None, "date_col": "Date", "price_col": "Price", "date_format": "%m/%d/%Y",
         "thousands": ",",
         # Optional total-return index CSV (same layout). Dividend return per month =
         # total-return log return - price log return. Record where it came from and when.
         "tr_csv": None, "tr_date_col": "Date", "tr_price_col": "Price",
         "tr_date_format": "%m/%d/%Y", "tr_thousands": ",",
         "dividend_source": None, "dividend_accessed": None},
    ],
    # Do the scenario targets refer to the PRICE or the TOTAL-return CAGR? The exact-median
    # correction is applied on this basis. "total" needs a total-return CSV.
    "target_basis": "price",
    "calendar_backend": "auto",      # NYSE calendar for the partial-month check (see trading_calendar.py)
    "out_dir": None,                 # default: projections/S&P500/outputs
    "file_prefix": "sp500",          # prefix of the future-price CSVs
    # ---- simulation
    "seed": 7,
    "n_paths": 10000,
    "horizon_years": 20,
    "report_step_years": 5,          # reporting horizons: every N years up to the horizon (+ horizon)
    "mean_block": 12,                # mean stationary-bootstrap block length, months, or "auto"
    "block_length_series": "squared_demeaned",  # series arch's optimal_block_length uses for "auto"
    "block_comparison": {            # Task 2 (run with --block-comparison)
        "blocks": [12, 24, 36],      # plus the arch recommendation
        "seeds": [7, 8, 9, 10, 11],
        "reference_block": "12",     # label the paired differences are measured against
        "crosscheck_reps": 10000,
        "control_perms": 50,         # permutations for the no-dependence (shuffled) control
        "control_paths": 2000,
    },
    "exact_median": True,            # recentre so the horizon median CAGR equals the target
    "mean_uncertainty": True,        # per-path drift offset ~ N(0, monthly_sd / sqrt(n_months))
    # Scenario = target MEDIAN CAGR. target None = keep history's own drift.
    "scenarios": [
        # Original illustrative values, kept as defaults until you choose. A sourced alternative
        # is in scenarios_recommended.json; see capital_market_assumptions.csv.
        {"key": "low", "label": "Low drift", "target": 0.035,
         "source": "Original illustrative assumption (unsourced). Cross-check: Vanguard Dec 2025 "
                   "~4%-5% total minus ~1.1% yield = 2.9%-3.9% price"},
        {"key": "base", "label": "Base drift", "target": 0.055,
         "source": "Original illustrative assumption (unsourced). Cross-check: JPM 2026 LTCMA 6.7% "
                   "minus ~1.1% yield = 5.6% price"},
        {"key": "historical", "label": "Historical drift", "target": None,
         "source": "Sample mean of the resampled history"},
    ],
    # Multi-asset: a scenario may add "targets": {"<asset key>": cagr or None, ...}; "target" is
    # the first asset's. Every other asset needs an explicit target unless the scenario is
    # historical (target None and no "targets").
    "portfolio": {
        "weights": None,             # e.g. {"sp500": 0.6, "bonds": 0.4}; None = no portfolio
        "rebalance": "annual",       # "monthly", "quarterly", "annual", "none" or months as int
        "start_value": 100.0,
    },
    # ---- retirement check: does the money last to target_age, and at what age does it run out?
    "retirement": {
        "current_age": 70,
        "target_age": 90,
        "withdrawal_rate": 0.04,     # first-year withdrawal as a share of the starting balance (assumption)
        "inflation": 0.03,           # the withdrawal rises by this every year (assumption)
    },
    "save_paths_for": "base",        # scenario key whose individual paths are exported (None = skip)
    "n_saved_paths": 200,
    # ---- walk-forward calibration (Diebold, Gunther & Tay 1998 PIT)
    "calibration": {
        "horizon_years": 10,
        "min_history_months": 84,    # first origin = first year-end with at least this much history
        "n_paths": 2000,
        "shrink_weight": 0.5,        # Bayes-Stein weight on the prior drift
        "prior_scenario": "base",    # scenario whose target is the shrinkage prior
    },
    # ---- charts
    "history_chart_start": "2000-01-01",   # history shown on the fan charts
    "rolling_cagr_years": [10, 20],
    "events": [  # approximate peak-to-trough windows, for annotation only
        ["Dot-com bust", "2000-03-24", "2002-10-09"],
        ["Global financial crisis", "2007-10-09", "2009-03-09"],
        ["COVID crash", "2020-02-19", "2020-03-23"],
        ["2022 rate hikes", "2022-01-03", "2022-10-12"],
    ],
}


@dataclass(frozen=True)
class Scenario:
    key: str
    label: str
    target: float | None
    source: str = ""

    @property
    def slug(self) -> str:
        return self.key if self.target is None else f"{self.key}_{self.target * 100:g}pct"

    def name(self, basis: str = "price") -> str:
        if self.target is None:
            return f"{self.label} (as-is)"
        return f"{self.label} ({self.target * 100:g}% {basis} CAGR)"


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config(path: str | Path | None = None, **overrides: Any) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    if path is not None:
        cfg = deep_merge(cfg, json.loads(Path(path).read_text(encoding="utf-8")))
    cfg = deep_merge(cfg, {k: v for k, v in overrides.items() if v is not None})
    return validate(cfg)


def validate(cfg: dict) -> dict:
    if cfg["horizon_years"] <= 0 or int(cfg["horizon_years"]) != cfg["horizon_years"]:
        raise ValueError("horizon_years must be a positive whole number of years")
    mb = cfg["mean_block"]
    if cfg["n_paths"] < 1 or not (mb == "auto" or (isinstance(mb, (int, float)) and mb >= 1)):
        raise ValueError("n_paths must be >= 1 and mean_block must be >= 1 or 'auto'")
    if cfg["target_basis"] not in ("price", "total"):
        raise ValueError("target_basis must be 'price' or 'total'")
    if not cfg["assets"]:
        raise ValueError("at least one asset is required")
    akeys = [a["key"] for a in cfg["assets"]]
    if len(set(akeys)) != len(akeys):
        raise ValueError(f"duplicate asset keys: {akeys}")
    defaults = DEFAULTS["assets"][0]
    cfg["assets"] = [{**{k: v for k, v in defaults.items() if k not in ("key", "name")}, **a}
                     for a in cfg["assets"]]
    keys = [s["key"] for s in cfg["scenarios"]]
    if len(set(keys)) != len(keys):
        raise ValueError(f"duplicate scenario keys: {keys}")
    return cfg


def scenarios(cfg: dict) -> list[Scenario]:
    first = cfg["assets"][0]["key"]
    return [Scenario(s["key"], s["label"],
                     s["target"] if "target" in s else (s.get("targets") or {}).get(first),
                     s.get("source", "")) for s in cfg["scenarios"]]
