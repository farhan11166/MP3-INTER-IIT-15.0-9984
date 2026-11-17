"""Task 4: several assets on a common monthly sample, joint simulation and a portfolio."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .marketdata import align_monthly, load_price_csv, monthly_series

NO_DIVIDENDS = "none: price-only input (no total-return CSV supplied)"
REBALANCE = {"monthly": 1, "quarterly": 3, "annual": 12, "none": 0}


@dataclass
class Market:
    keys: list[str]
    names: dict[str, str]
    px: dict[str, pd.Series]              # daily prices, full own history
    price_lr: pd.DataFrame                # common complete months x assets
    div_lr: pd.DataFrame | None           # same shape; 0 for assets without a total-return CSV
    has_div: dict[str, bool]
    dividend_source: dict[str, str]
    month_info: dict[str, dict]
    sample: dict = field(default_factory=dict)

    @property
    def start_levels(self) -> np.ndarray:
        return np.array([self.px[k].iloc[-1] for k in self.keys])

    @property
    def last_date(self) -> pd.Timestamp:
        return self.px[self.keys[0]].index[-1]


def load_asset(asset: dict, backend: str) -> dict:
    """Daily prices, complete-month log returns and (optionally) dividend log returns of one asset."""
    px = load_price_csv(asset["csv"], asset["date_col"], asset["price_col"], asset["date_format"],
                        asset["thousands"])
    lr_p, monthly, info = monthly_series(px, backend)
    series = {"price": lr_p}
    if asset.get("tr_csv"):
        tr = load_price_csv(asset["tr_csv"], asset["tr_date_col"], asset["tr_price_col"],
                            asset["tr_date_format"], asset["tr_thousands"])
        series["total"], _, info["tr"] = monthly_series(tr, backend)
    aligned, align_info = align_monthly(series)
    div = aligned["total"] - aligned["price"] if "total" in aligned else None
    source = NO_DIVIDENDS
    if div is not None:
        source = (f"{asset.get('dividend_source') or 'UNSPECIFIED SOURCE'}; file "
                  f"{Path(asset['tr_csv']).name}; accessed {asset.get('dividend_accessed') or 'UNSPECIFIED'}")
    return {"px": px, "monthly": monthly, "lr": aligned["price"], "div": div, "info": info,
            "align": align_info, "dividend_source": source}


def load_market(assets: list[dict], backend: str = "auto") -> Market:
    """Load every asset and keep only the months all of them have (shorter histories truncate the
    sample for every asset). Months are complete months on the NYSE calendar."""
    loaded = {a["key"]: load_asset(a, backend) for a in assets}
    keys = [a["key"] for a in assets]
    price, info = align_monthly({k: loaded[k]["lr"] for k in keys})
    has_div = {k: loaded[k]["div"] is not None for k in keys}
    div = None
    if any(has_div.values()):
        div = pd.DataFrame({k: (loaded[k]["div"] if has_div[k] else pd.Series(0.0, index=price.index))
                            .reindex(price.index) for k in keys})
        if div.isna().any().any():  # a total-return file shorter than the common price sample
            keep = div.notna().all(axis=1)
            price, div = price[keep], div[keep]
            info["common_start"], info["common_end"] = price.index[0].date(), price.index[-1].date()
            info["n_months"] = len(price)
    info["truncated_by"] = [k for k in keys if info["own_start"][k] == max(info["own_start"].values())]
    return Market(keys, {a["key"]: a.get("name", a["key"]) for a in assets},
                  {k: loaded[k]["px"] for k in keys}, price, div, has_div,
                  {k: loaded[k]["dividend_source"] for k in keys},
                  {k: loaded[k]["info"] for k in keys}, info)


def scenario_targets(scenario_cfg: dict, asset_keys: list[str]) -> list[float | None]:
    """Per-asset targets. ``target`` is the first asset's target; ``targets`` maps asset key ->
    target. A scenario whose target is None (historical drift) defaults every asset to None;
    otherwise every additional asset must be given explicitly (no silent defaults)."""
    tmap = dict(scenario_cfg.get("targets") or {})
    first = asset_keys[0]
    if first not in tmap:
        tmap[first] = scenario_cfg.get("target")
    out = []
    for k in asset_keys:
        if k in tmap:
            out.append(tmap[k])
        elif scenario_cfg.get("target") is None and not scenario_cfg.get("targets"):
            out.append(None)
        else:
            raise ValueError(f"scenario {scenario_cfg['key']!r} has no target for asset {k!r}")
    return out


def portfolio_paths(levels: np.ndarray, weights, rebalance_every: int, start_value: float = 1.0
                    ) -> np.ndarray:
    """Portfolio value paths (n_paths, n_steps + 1) from asset level paths (n_paths, T+1, A).

    rebalance_every: months between rebalances back to ``weights`` (1 = monthly, 12 = annual,
    0 = never, i.e. buy and hold).
    """
    w = np.asarray(weights, dtype=float)
    if not np.isclose(w.sum(), 1.0):
        raise ValueError(f"weights must sum to 1 (got {w.sum():.6f})")
    growth = levels[:, 1:, :] / levels[:, :-1, :]
    n_paths, n_steps, _ = growth.shape
    V = np.empty((n_paths, n_steps + 1))
    V[:, 0] = start_value
    hold = np.broadcast_to(start_value * w, (n_paths, len(w))).copy()
    for t in range(n_steps):
        hold *= growth[:, t, :]
        V[:, t + 1] = hold.sum(axis=1)
        if rebalance_every and (t + 1) % rebalance_every == 0:
            hold = V[:, t + 1, None] * w
    return V


def correlation_check(hist_lr: pd.DataFrame, sim_levels: np.ndarray) -> pd.DataFrame:
    """Historical vs simulated correlation of monthly log returns for every asset pair."""
    sim = np.diff(np.log(sim_levels), axis=1).reshape(-1, sim_levels.shape[2])
    h = np.corrcoef(hist_lr.values, rowvar=False)
    s = np.corrcoef(sim, rowvar=False)
    keys = list(hist_lr.columns)
    rows = []
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            rows.append({"asset_1": keys[i], "asset_2": keys[j], "historical_corr": h[i, j],
                         "simulated_corr": s[i, j], "difference": s[i, j] - h[i, j]})
    return pd.DataFrame(rows)
