"""Stationary block bootstrap, drift shift and exact-median correction (one or many assets)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

BASES = ("price", "total")


def stationary_bootstrap_indices(n_obs: int, n_paths: int, n_steps: int, mean_block: float,
                                 rng: np.random.Generator) -> np.ndarray:
    """Politis & Romano (1994) stationary bootstrap indices with circular wrap-around.

    Each step starts a new block with probability 1/mean_block (geometric block lengths with mean
    ``mean_block``); otherwise it takes the next month. The random draws do not depend on
    ``mean_block``, so the same seed gives common random numbers across block lengths.
    """
    idx = np.empty((n_paths, n_steps), dtype=int)
    idx[:, 0] = rng.integers(0, n_obs, n_paths)
    restart = rng.random((n_paths, n_steps)) < (1.0 / mean_block)
    fresh = rng.integers(0, n_obs, (n_paths, n_steps))
    for t in range(1, n_steps):
        idx[:, t] = np.where(restart[:, t], fresh[:, t], (idx[:, t - 1] + 1) % n_obs)
    return idx


def stationary_bootstrap(r: np.ndarray, n_paths: int, n_steps: int, mean_block: float,
                         rng: np.random.Generator) -> np.ndarray:
    return np.asarray(r)[stationary_bootstrap_indices(len(r), n_paths, n_steps, mean_block, rng)]


def max_drawdown_paths(paths: np.ndarray) -> np.ndarray:
    """Maximum drawdown along each path (axis 1 is time)."""
    peaks = np.maximum.accumulate(paths, axis=1)
    return (paths / peaks - 1.0).min(axis=1)


def mean_standard_error(r: np.ndarray) -> np.ndarray | float:
    """Standard error of the average monthly log return: sample std / sqrt(n months)."""
    r = np.asarray(r, dtype=float)
    se = np.std(r, ddof=1, axis=0) / np.sqrt(len(r))
    return float(se) if np.ndim(se) == 0 else se


@dataclass
class SimResult:
    price: np.ndarray            # (n_paths, n_steps + 1, n_assets); [:, 0, :] == start
    total: np.ndarray | None     # same shape, dividends reinvested; None without dividend data
    idx: np.ndarray              # (n_paths, n_steps) resampled month indices, shared by all assets
    target_basis: str


def simulate_assets(price_lr: np.ndarray, start, targets, n_paths: int, n_steps: int,
                    mean_block: float, rng: np.random.Generator, exact_median: bool = True,
                    mean_se=None, mean_corr: np.ndarray | None = None,
                    div_lr: np.ndarray | None = None, target_basis: str = "price") -> SimResult:
    """Simulate A assets jointly.

    price_lr : (N, A) monthly price log returns on a common set of months.
    div_lr   : (N, A) monthly dividend log returns (total minus price) on the same months, or None.
               Use zeros for an asset without dividends.
    targets  : A annual median CAGRs (None keeps the asset's historical drift).
    target_basis : "price" -> targets are price CAGRs; "total" -> targets are total-return CAGRs.

    1. Drift shift (price component only): each asset's price returns are demeaned and given the
       monthly log drift that makes the chosen basis hit its target on average
       (price: ln(1+g)/12; total: ln(1+g)/12 - mean dividend return).
    2. ONE set of stationary-bootstrap month indices for all assets and for price and dividend,
       so cross-asset correlation and price/dividend alignment are preserved.
    3. Optional parameter uncertainty: per path, a drift offset ~ N(0, Sigma_mean) on the price
       component, Sigma_mean = diag(se) C diag(se) with C = ``mean_corr``.
    4. Exact median: a constant per-step shift on the price component so the median of the summed
       log return ON THE CHOSEN BASIS over the horizon equals n_steps * target.
    """
    if target_basis not in BASES:
        raise ValueError(f"target_basis must be one of {BASES}")
    r = np.asarray(price_lr, dtype=float)
    if r.ndim == 1:
        r = r[:, None]
    n_obs, n_assets = r.shape
    if len(targets) != n_assets:
        raise ValueError("one target per asset is required")
    d = None
    if div_lr is not None:
        d = np.asarray(div_lr, dtype=float)
        d = d[:, None] if d.ndim == 1 else d
        if d.shape != r.shape or not np.isfinite(d).all():
            raise ValueError("div_lr must be finite and the same shape as price_lr")
    if target_basis == "total" and d is None:
        raise ValueError("target_basis='total' needs dividend data")
    start = np.broadcast_to(np.asarray(start, dtype=float), (n_assets,))

    hist = r.mean(axis=0)
    div_mean = d.mean(axis=0) if d is not None else np.zeros(n_assets)
    on_total = target_basis == "total"
    basis_target = np.array([np.log1p(g) / 12.0 if g is not None else np.nan for g in targets])
    has_t = ~np.isnan(basis_target)
    # monthly drift of the price component
    mu_p = np.where(has_t, basis_target - (div_mean if on_total else 0.0), hist)
    # monthly drift the exact median is pinned to, on the chosen basis
    desired = np.where(has_t, basis_target, hist + (div_mean if on_total else 0.0))

    idx = stationary_bootstrap_indices(n_obs, n_paths, n_steps, mean_block, rng)
    samp = (r - hist + mu_p)[idx]                                   # (paths, steps, A)
    if mean_se is not None and np.any(np.asarray(mean_se) > 0):
        z = rng.standard_normal((n_paths, n_assets))
        if n_assets > 1 and mean_corr is not None:
            z = z @ np.linalg.cholesky(np.asarray(mean_corr, dtype=float)).T
        samp = samp + (z * np.asarray(mean_se, dtype=float))[:, None, :]
    div = d[idx] if d is not None else None
    if exact_median:
        basis_sum = samp.sum(axis=1)
        if on_total:
            basis_sum = basis_sum + div.sum(axis=1)
        med = np.median(basis_sum, axis=0)
        samp = samp + (desired * n_steps - med) / n_steps

    def level(x):
        return np.concatenate([np.broadcast_to(start, (n_paths, 1, n_assets)),
                               start * np.exp(np.cumsum(x, axis=1))], axis=1)

    price = level(samp)
    total = level(samp + div) if div is not None else None
    return SimResult(price, total, idx, target_basis)


def simulate(log_r: np.ndarray, start: float, g: float | None, n_paths: int, n_steps: int,
             mean_block: float, rng: np.random.Generator, exact_median: bool = True,
             mean_se: float = 0.0) -> np.ndarray:
    """Single asset, price only: paths of shape (n_paths, n_steps + 1); column 0 is ``start``."""
    res = simulate_assets(np.asarray(log_r, dtype=float)[:, None], start, [g], n_paths, n_steps,
                          mean_block, rng, exact_median=exact_median,
                          mean_se=np.array([mean_se]) if mean_se > 0 else None)
    return res.price[:, :, 0]
