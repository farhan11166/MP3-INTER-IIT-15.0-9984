"""Forward projection of one holding: pick an asset type and an amount, get its value by year.

PROTOTYPE. The only market data is the repo's S&P 500 price history, so:

* equity-like types resample real S&P months (stationary block bootstrap);
* annuity types are built on top of the same S&P paths or on a contract rate;
* every other type uses a labelled PLACEHOLDER assumption (median growth, volatility,
  correlation with equities) that must be replaced with sourced data.

Historical replay uses observed CPI for real values. Other methods use a fixed inflation assumption.
All holdings share one Market, so a current and a proposed portfolio see identical shocks.

Time steps follow calendar months. When the data ends mid-month, the first step covers only the rest
of that month (a fraction of a month), then each step is one whole calendar month. Drift scales with
the fraction and volatility with its square root. When the data ends on a month-end there is no such
step and the horizon is exactly years x 12 whole months.

Several methods can be run on the same holding (project_all_methods):
  fixed_<scenario>       one constant growth rate, no randomness;
  bootstrap_<scenario>   thousands of resampled S&P paths;
  replay_history         every actual historical start month, replayed as it happened;
  stress_<episode>       a real crash (dot-com, 2008, COVID, 2022) at the start, then base growth.

Run a demo:  python -m core.asset_projection [ASSET_TYPE] [AMOUNT] [YEARS]
"""
from __future__ import annotations

import csv
import sys
import zlib
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

import numpy as np

from backtest.contracts import month_end
from backtest.sources.french import shift_month_end

from . import stock_proxy, tbill
from .history import HISTORY_DIR, Panel, build_panel, load_registry, load_series
from .inflation import CPI_FILE, DEFAULT_INFLATION, load_monthly_cpi
from .retirement_rule import last_funded_age

SP500_CSV = Path(__file__).resolve().parent.parent / "data" / "S&P_500_Historical_Data.csv"
MEAN_BLOCK = 12  # mean bootstrap block length, months
# Target MEDIAN price CAGR of the S&P paths; None keeps history's own drift.
SCENARIOS: dict[str, float | None] = {"low": 0.035, "base": 0.055, "historical": None}
# Target MEDIAN price CAGR of a coin with saved prices (data/crypto/<SYMBOL>.csv). The coin's own months set the shape
# (volatility, crashes, how it moves with the S&P 500); its historical drift (BTC about 89% a year since 2012) is far
# too high to project, so the level is the Bear / Base crypto rate of the after-tax comparison
# (server/compare_intake.DEFAULT_SCENARIOS). The "historical" scenario keeps the coin's own drift.
CRYPTO_SCENARIOS: dict[str, float | None] = {"low": -0.10, "base": 0.04, "historical": None}


@dataclass(frozen=True)
class AssetModel:
    """How one asset type is projected. median_cagr/vol/corr are used by 'assumption' and 'fixed'."""

    kind: str  # equity | variable | indexed | fixed | short_rate | assumption
    median_cagr: float = 0.0
    vol: float = 0.0
    corr_equity: float = 0.0
    contract_fee: float = 0.0  # extra annual fee taken inside the product
    floor: float = 0.0  # indexed annuity: lowest credited annual return
    cap: float = 0.06  # indexed annuity: highest credited annual return
    participation: float = 1.0  # indexed annuity: share of the index return credited
    note: str = ""


_PLACEHOLDER = "PLACEHOLDER assumption, replace with sourced data"
ASSET_MODELS: dict[str, AssetModel] = {
    "SP500_INDEX": AssetModel("equity", note="Observed S&P 500 price index"),
    "EQUITY_MUTUAL_FUND": AssetModel("equity", note="S&P 500 history as proxy"),
    "EQUITY_ETF": AssetModel("equity", note="S&P 500 history as proxy"),
    "INDIVIDUAL_STOCK": AssetModel("assumption", 0.07, 0.28, 0.65, note=_PLACEHOLDER + " (single-stock risk)"),
    "TARGET_DATE_FUND": AssetModel("assumption", 0.06, 0.12, 0.95, note=_PLACEHOLDER),
    "BOND_FUND": AssetModel("assumption", 0.035, 0.05, 0.10, note=_PLACEHOLDER),
    "TREASURY": AssetModel("short_rate", 0.035, note="T-bill rate model; 3.5% fixed only if its data file is missing"),
    "CORPORATE_BOND": AssetModel("assumption", 0.045, 0.07, 0.40, note=_PLACEHOLDER),
    "MUNICIPAL_BOND": AssetModel("assumption", 0.03, 0.05, 0.20, note=_PLACEHOLDER),
    "FIXED_ANNUITY": AssetModel("fixed", 0.0325, note="Contract rate; override with the contract's rate"),
    "VARIABLE_ANNUITY": AssetModel("variable", contract_fee=0.0225, note="S&P paths minus contract fees"),
    "INDEXED_ANNUITY": AssetModel("indexed", floor=0.0, cap=0.06, participation=1.0,
                                  note="S&P annual return, floored and capped; cap/floor illustrative"),
    "MONEY_MARKET": AssetModel("short_rate", 0.04, note="T-bill rate model; 4% fixed only if its data file is missing"),
    "CD": AssetModel("fixed", 0.042, note="Stated CD rate; " + _PLACEHOLDER),
    # REITs: shape from FTSE Nareit All Equity REITs history (data/history/REAL_ESTATE.csv); the level follows the
    # S&P scenario (see FOLLOWS_SCENARIO). 5.5% / 17% / 0.70 are used only if that file is missing.
    "REAL_ESTATE": AssetModel("assumption", 0.055, 0.17, 0.70,
                              note="FTSE Nareit REIT history; level follows the S&P scenario (5.5% placeholder if no file)"),
    "GOLD_COMMODITIES": AssetModel("assumption", 0.03, 0.15, 0.0, note=_PLACEHOLDER),
    # Used only when no coin is named (or its prices are not saved); a named coin is projected on its own history.
    "CRYPTO": AssetModel("assumption", 0.04, 0.60, 0.30, note=_PLACEHOLDER + " (no coin selected)"),
    "OTHER": AssetModel("equity", note="S&P 500 history as proxy; " + _PLACEHOLDER),
}
# History-driven types whose median level follows the S&P scenario (low / base) rather than a fixed assumption:
# over 1972-2026 the Nareit All Equity REITs total return (10.9% a year) matched the S&P 500's.
FOLLOWS_SCENARIO = {"REAL_ESTATE"}
_COMMODITY_MODEL = AssetModel("commodity", note="World Bank Pink Sheet monthly average prices. "
                              "Changes in benchmark price only. Product fees, futures roll and collateral returns "
                              "are not in the price series.")
_OVERRIDABLE = {"median_cagr", "vol", "corr_equity", "contract_fee", "floor", "cap", "participation"}
# Types a history file can drive. Fixed-rate types stay on their contract or cash rate.
HISTORY_KINDS = ("equity", "variable", "indexed", "assumption")


from .month_rules import month_is_complete, stub_fraction  # noqa: E402,F401  (re-exported)


def load_sp500_last_date(path: Path | str = SP500_CSV) -> date:
    """The last trading date in the S&P CSV (where the projection starts)."""
    with open(path, newline="", encoding="utf-8-sig") as stream:
        return max(datetime.strptime(r["Date"], "%m/%d/%Y") for r in csv.DictReader(stream)).date()


def _weights(n_whole: int, stub: float) -> np.ndarray:
    """Length of each step in months: an optional first step of `stub` months, then whole months."""
    if not 0 <= stub < 1:
        raise ValueError("stub must be a fraction of a month between 0 and 1")
    return np.concatenate([[stub] if stub > 0 else [], np.ones(n_whole)])


def _scale_first_step(first, normal: float, stub: float):
    """A partial month: drift shrinks by the fraction, the deviation from normal by its square root."""
    return stub * normal + np.sqrt(stub) * (first - normal)


# ----------------------------- market data ----------------------------------
def load_sp500_monthly(path: Path | str = SP500_CSV) -> tuple[list[str], np.ndarray]:
    """Month labels ('YYYY-MM') and month-end log returns from the daily S&P CSV.

    The final month is dropped unless the data reaches the end of it (see month_is_complete); the
    first month is measured from the first daily price.
    """
    with open(path, newline="", encoding="utf-8-sig") as stream:
        rows = [(datetime.strptime(r["Date"], "%m/%d/%Y"), float(r["Price"].replace(",", "")))
                for r in csv.DictReader(stream)]
    if not rows:
        raise ValueError("S&P 500 file is empty")
    rows.sort()
    month_end: dict[tuple[int, int], tuple[datetime, float]] = {}
    for day, price in rows:
        month_end[(day.year, day.month)] = (day, price)
    keys = sorted(month_end)
    if not month_is_complete(month_end[keys[-1]][0].date()):  # month not finished yet
        keys.pop()
    prices = [month_end[k][1] for k in keys]
    returns = [np.log(prices[0] / rows[0][1])]  # first month measured from the first daily price
    returns += [np.log(b / a) for a, b in zip(prices, prices[1:])]
    return [f"{y}-{m:02d}" for y, m in keys], np.array(returns)


def bootstrap_indices(n: int, n_paths: int, n_steps: int, mean_block: int,
                      rng: np.random.Generator) -> np.ndarray:
    """Month indices for the stationary block bootstrap (Politis & Romano 1994), circular.

    Every asset in a panel reads the same indices, so cross-asset correlation is preserved.
    """
    idx = np.empty((n_paths, n_steps), dtype=int)
    idx[:, 0] = rng.integers(0, n, n_paths)
    restart = rng.random((n_paths, n_steps)) < 1.0 / mean_block
    fresh = rng.integers(0, n, (n_paths, n_steps))
    for t in range(1, n_steps):
        idx[:, t] = np.where(restart[:, t], fresh[:, t], (idx[:, t - 1] + 1) % n)
    return idx


def mean_standard_error(r: np.ndarray) -> float:
    """Standard error of the average monthly log return: sample std / sqrt(n months)."""
    return float(np.std(r, ddof=1) / np.sqrt(len(r))) if len(r) > 1 else 0.0


@dataclass(frozen=True)
class Market:
    """Shared monthly S&P log-return paths, shape (n_paths, n_steps)."""

    equity_log: np.ndarray
    scenario: str
    seed: int
    method: str = "bootstrap"
    deterministic: bool = False  # True: no randomness anywhere, including placeholder assets
    labels: tuple[str, ...] = ()  # one label per path, e.g. the start month of a replayed window
    normal_monthly: float = 0.0  # S&P monthly log return that counts as "no shock"
    ref_std: float = 0.0  # monthly volatility of the S&P history, used to scale other assets
    stub: float = 0.0  # fraction of a month covered by the first step (0 = no partial first step)
    start_date: str = ""  # last data date, where the projection starts
    asset_log: dict = field(default_factory=dict)  # own-history paths by asset type, each (n_paths, n_steps)
    own_series: bool = False  # True: equity_log is this holding's OWN history (a replay of its file)
    sample: dict = field(default_factory=dict)  # months shared by the assets in the panel
    real_deflators: np.ndarray | None = None
    real_note: str = ""

    @property
    def n_paths(self) -> int:
        return self.equity_log.shape[0]

    @property
    def stub_steps(self) -> int:
        return 1 if self.stub > 0 else 0

    @property
    def weights(self) -> np.ndarray:
        """Length of each step in months (the first is the stub, if any)."""
        return _weights(self.equity_log.shape[1] - self.stub_steps, self.stub)

    @property
    def years(self) -> int:
        return (self.equity_log.shape[1] - self.stub_steps) // 12


def commodity_key(commodity: str | None) -> str:
    code = (commodity or "").strip().upper()
    if not code:
        raise ValueError("Select a commodity benchmark for the projection.")
    return f"COMMODITY:{code}"


def crypto_key(symbol: str | None) -> str:
    code = (symbol or "").strip().upper()
    if not code:
        raise ValueError("Enter the coin symbol (for example BTC) for the projection.")
    return f"CRYPTO:{code}"


def crypto_target(scenario: str) -> float | None:
    """The median yearly growth a coin is projected at in this scenario (None: its own historical drift)."""
    return CRYPTO_SCENARIOS.get(scenario, CRYPTO_SCENARIOS["base"])


def _monthly_target(key: str, j: int, scenario: str, targets: dict | None, mean: float) -> float:
    """Monthly log growth the asset's median path is pinned to. S&P: the scenario; others: see below."""
    if key.startswith("COMMODITY:"):
        return float(mean)
    if key.startswith("CRYPTO:"):
        annual = crypto_target(scenario)
        return float(np.log1p(annual) / 12) if annual is not None else float(mean)
    if j == 0:
        annual = SCENARIOS[scenario]
    elif targets and key in targets:
        annual = targets[key]
    elif scenario == "historical":
        annual = None  # every asset keeps its own historical drift
    else:  # shape from history, level from the assumption table (equity-like types follow the S&P scenario)
        model = ASSET_MODELS[key]
        annual = (model.median_cagr if model.kind == "assumption" and key not in FOLLOWS_SCENARIO
                  else SCENARIOS[scenario])
    return float(np.log1p(annual) / 12) if annual is not None else float(mean)


def optimal_mean_block(log_returns: np.ndarray, series: str = "squared_demeaned") -> float:
    """Stationary-bootstrap block length in months from arch (Politis and White 2004, with the Patton, Politis
    and White 2009 correction), at least 1. Needs the optional arch package. About 12.3 for the S&P 500 file."""
    from arch.bootstrap import optimal_block_length  # optional dependency, imported only when asked for

    r = np.asarray(log_returns, dtype=float)
    d = r - r.mean()
    x = {"returns": r, "squared_demeaned": d ** 2, "absolute_demeaned": np.abs(d)}[series]
    return max(1.0, float(optimal_block_length(x)["stationary"].iloc[0]))


def build_panel_market(panel: Panel, years: int, *, scenario: str = "base", n_paths: int = 2000,
                       seed: int = 7, mean_uncertainty: bool = True, stub: float = 0.0,
                       start_date: str = "", targets: dict | None = None,
                       mean_block: float | str = MEAN_BLOCK) -> Market:
    """Bootstrap the panel's shared months so all assets move together as they did historically.

    Per asset: returns are shifted to its target growth, get a drift error (correlated across assets
    through the sample covariance), and a final nudge pins its horizon median to the target.
    `targets` maps an asset type to a target CAGR (or None for its historical mean).
    `mean_block` is the mean block length in months: a number (default 12), or "auto" for arch's choice
    on the first asset (the S&P 500), which needs the optional arch package.
    """
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario {scenario!r}; choose from {sorted(SCENARIOS)}")
    if years < 1 or n_paths < 1:
        raise ValueError("years and n_paths must be at least 1")
    returns = panel.returns
    n, k = returns.shape
    if mean_block == "auto":
        try:
            mean_block = optimal_mean_block(returns[:, 0])
        except ImportError:
            raise ValueError('mean_block="auto" needs the arch package: pip install arch') from None
    if not isinstance(mean_block, (int, float)) or isinstance(mean_block, bool) or mean_block < 1:
        raise ValueError('mean_block must be a number of months, at least 1, or "auto"')
    w = _weights(years * 12, stub)
    n_steps = len(w)
    mean = returns.mean(axis=0)
    m = np.array([_monthly_target(key, j, scenario, targets, mean[j]) for j, key in enumerate(panel.keys)])
    shifted = returns - mean + m
    rng = np.random.default_rng(seed)
    x = shifted[bootstrap_indices(n, n_paths, n_steps, mean_block, rng)]  # (paths, steps, assets)
    if stub > 0:
        x[:, 0, :] = stub * m + np.sqrt(stub) * (x[:, 0, :] - m)
    if mean_uncertainty:
        if k == 1:
            eps = rng.normal(0.0, mean_standard_error(returns[:, 0]), size=(n_paths, 1))
        else:  # one drift error per asset, correlated like the assets are
            chol = np.linalg.cholesky(np.cov(returns, rowvar=False) / n + 1e-14 * np.eye(k))
            eps = rng.standard_normal((n_paths, k)) @ chol.T
        x = x + eps[:, None, :] * w[None, :, None]
    # Skewed blocks pull the median above the mean; recentre so each horizon median hits its target
    # (the total time is the sum of the step lengths in months).
    delta = (m * w.sum() - np.median(x.sum(axis=1), axis=0)) / w.sum()
    x = x + w[None, :, None] * delta[None, None, :]
    return Market(x[:, :, 0], scenario, seed, method=f"bootstrap_{scenario}", normal_monthly=float(m[0]),
                  ref_std=_history_std(returns[:, 0]), stub=stub, start_date=start_date,
                  asset_log={key: x[:, :, j] for j, key in enumerate(panel.keys)
                             if j > 0 or key.startswith(("COMMODITY:", "CRYPTO:"))},
                  sample=dict(panel.info))


def build_market(log_returns: np.ndarray, years: int, *, scenario: str = "base", n_paths: int = 2000,
                 seed: int = 7, mean_uncertainty: bool = True, stub: float = 0.0,
                 start_date: str = "", mean_block: float | str = MEAN_BLOCK) -> Market:
    """Bootstrap S&P months, set the median growth to the scenario target, add mean uncertainty.

    `stub` is the fraction of a month left in the current month (see stub_fraction); with stub > 0
    the path has one extra, shorter first step and then `years * 12` whole months.
    """
    panel = Panel(("SP500",), (), np.asarray(log_returns, dtype=float)[:, None], {})
    return build_panel_market(panel, years, scenario=scenario, n_paths=n_paths, seed=seed,
                              mean_uncertainty=mean_uncertainty, stub=stub, start_date=start_date,
                              mean_block=mean_block)


def _history_std(log_returns: np.ndarray) -> float:
    return float(np.std(log_returns, ddof=1)) if len(log_returns) > 1 else 0.0


def _scenario_monthly(log_returns: np.ndarray, scenario: str) -> float:
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario {scenario!r}; choose from {sorted(SCENARIOS)}")
    target = SCENARIOS[scenario]
    return float(np.log1p(target) / 12) if target is not None else float(log_returns.mean())


def build_fixed_market(log_returns: np.ndarray, years: int, *, scenario: str = "base",
                       seed: int = 7, stub: float = 0.0, start_date: str = "") -> Market:
    """One path that grows by the same amount every month. No randomness."""
    if years < 1:
        raise ValueError("years must be at least 1")
    monthly = _scenario_monthly(log_returns, scenario)
    return Market((monthly * _weights(years * 12, stub))[None, :], scenario, seed, method=f"fixed_{scenario}",
                  deterministic=True, normal_monthly=monthly, ref_std=_history_std(log_returns),
                  stub=stub, start_date=start_date)


def build_replay_market(log_returns: np.ndarray, months: list[str], years: int, *,
                        seed: int = 7, stub: float = 0.0, start_date: str = "",
                        own_series: bool = False, cpi: dict[date, float] | None = None) -> Market:
    """Every actual start month in the history, replayed for the horizon (overlapping windows)."""
    if years < 1:
        raise ValueError("years must be at least 1")
    n_steps = len(_weights(years * 12, stub))
    if len(log_returns) < n_steps:
        raise ValueError(f"Only {len(log_returns)} months of history; {n_steps} are needed for a "
                         f"{years}-year replay")
    starts = range(len(log_returns) - n_steps + 1)
    windows = np.stack([log_returns[i:i + n_steps] for i in starts])
    normal = float(log_returns.mean())
    if stub > 0:
        windows[:, 0] = _scale_first_step(windows[:, 0], normal, stub)
    if cpi is None:
        cpi = load_monthly_cpi(SP500_CSV.with_name(CPI_FILE))
    dates = [month_end(date.fromisoformat(month + "-01")) for month in months]
    cpi_steps = []
    for i, day in enumerate(dates):
        previous = dates[i - 1] if i else shift_month_end(day, -1)
        if previous not in cpi or day not in cpi or shift_month_end(previous, 1) != day:
            cpi_steps.append(np.nan)
        else:
            cpi_steps.append(np.log(cpi[day] / cpi[previous]))
    inflation_windows = np.stack([cpi_steps[i:i + n_steps] for i in starts])
    inflation_windows *= _weights(years * 12, stub)
    deflators = _yearly(inflation_windows, int(stub > 0))
    covered = [day for day, step in zip(dates, cpi_steps, strict=True) if np.isfinite(step)]
    note = "Real replay values use observed monthly CPI and are in each replay's start-date dollars."
    if not np.isfinite(deflators[:, 1:]).any():
        note = "Real replay unavailable after the starting value. CPI covers no reported horizon."
    elif not np.isfinite(deflators).all():
        note += (f" CPI return months overlap {covered[0]} to {covered[-1]}. "
                 "Each horizon uses only replay windows with complete CPI through that horizon.")
    return Market(windows, "history", seed, method="replay_history", labels=tuple(months[i] for i in starts),
                  normal_monthly=normal, ref_std=_history_std(log_returns), stub=stub, start_date=start_date,
                  own_series=own_series, real_deflators=deflators, real_note=note)


STRESS_EPISODES: dict[str, tuple[str, str]] = {
    # Approximate month-end ranges of the four episodes the repo already annotates.
    "dotcom": ("2000-04", "2002-10"),
    "gfc": ("2007-11", "2009-03"),
    "covid": ("2020-02", "2020-03"),
    "rates2022": ("2022-01", "2022-10"),
}


def build_stress_market(log_returns: np.ndarray, months: list[str], years: int, episode: str, *,
                        scenario: str = "base", seed: int = 7, stub: float = 0.0,
                        start_date: str = "") -> Market:
    """One path: the real months of a crash first, then steady growth at the scenario rate."""
    if episode not in STRESS_EPISODES:
        raise ValueError(f"Unknown stress episode {episode!r}; choose from {sorted(STRESS_EPISODES)}")
    first, last = STRESS_EPISODES[episode]
    crash = np.array([r for m, r in zip(months, log_returns) if first <= m <= last])
    n_steps = len(_weights(years * 12, stub))
    if len(crash) == 0:
        raise ValueError(f"No history for stress episode {episode!r} ({first} to {last})")
    if len(crash) > n_steps:
        raise ValueError(f"The {episode} episode lasts {len(crash)} months; use at least "
                         f"{-(-len(crash) // 12)} years")
    normal = _scenario_monthly(log_returns, scenario)
    path = np.concatenate([crash, np.full(n_steps - len(crash), normal)])
    if stub > 0:
        path[0] = _scale_first_step(path[0], normal, stub)
    return Market(path[None, :], f"{episode}+{scenario}", seed, method=f"stress_{episode}",
                  deterministic=True, normal_monthly=normal, ref_std=_history_std(log_returns),
                  stub=stub, start_date=start_date)


BAD_YEAR_PROB = 1 / 6.6  # share of calendar years the US market lost 10% or more (1927-2025)
BAD_YEAR_RANGE = (-0.21, -0.10)  # size of a bad year: a draw between these (the historical average is -21%)
NORMAL_YEAR_SD = 0.10  # yearly spread of the ordinary years


def build_bad_years_market(log_returns: np.ndarray, years: int, *, scenario: str = "base", n_paths: int = 1000,
                           seed: int = 7, stub: float = 0.0, start_date: str = "",
                           bad_prob: float = BAD_YEAR_PROB, bad_range: tuple[float, float] = BAD_YEAR_RANGE,
                           normal_sd: float = NORMAL_YEAR_SD) -> Market:
    """Monte Carlo of the plain growth formula with random bad years.

    Each path: every year is bad with probability `bad_prob` (so 0 bad years is possible), a bad year loses a
    random amount inside `bad_range`, and an ordinary year earns a level with `normal_sd` of spread. The
    ordinary level is set so the AVERAGE path, over all draws, grows at the scenario rate. Needs no asset data.
    """
    if years < 1:
        raise ValueError("years must be at least 1")
    lo, hi = sorted(bad_range)
    if not (-1 < lo and hi < 0 and 0 <= bad_prob < 1):
        raise ValueError("a bad year must lose between 0% and 100% (for example -0.01 to -0.5), "
                         "and the chance of one must be below 1")
    target = _scenario_monthly(log_returns, scenario) * 12  # yearly log growth
    mean_bad = float(np.mean(np.log1p(np.linspace(lo, hi, 101))))
    normal = (target - bad_prob * mean_bad) / (1 - bad_prob)  # E[year] = target
    rng = np.random.default_rng(seed)
    bad = rng.random((n_paths, years + 1)) < bad_prob
    size = np.log1p(rng.uniform(lo, hi, (n_paths, years + 1)))
    yearly = np.where(bad, size, normal + rng.normal(0.0, normal_sd, (n_paths, years + 1)))
    weights = _weights(years * 12, stub)
    year = ((np.cumsum(weights) - weights / 2) // 12).astype(int)
    path = yearly[:, year] * weights / 12
    return Market(path, f"bad_years+{scenario}", seed, method=f"bad_years_{scenario}",
                  normal_monthly=target / 12, ref_std=_history_std(log_returns), stub=stub, start_date=start_date)


def build_early_bad_years_market(log_returns: np.ndarray, years: int, *, scenario: str = "base", n_bad: int = 2,
                                 bad_size: float = BAD_YEAR_RANGE[0], seed: int = 7, stub: float = 0.0,
                                 start_date: str = "") -> Market:
    """One path: the first `n_bad` years each lose `bad_size`, then steady growth that still ends where the
    plain formula ends. Same average as the basic formula, worst possible timing for a retirement."""
    if years < 1 or not 0 <= n_bad < years:
        raise ValueError("n_bad must be at least 0 and below the number of years")
    if not -1 < bad_size < 0:
        raise ValueError("bad_size must be between -100% and 0%")
    target = _scenario_monthly(log_returns, scenario) * 12
    normal = (target * years - n_bad * np.log1p(bad_size)) / (years - n_bad)
    yearly = np.array([np.log1p(bad_size)] * n_bad + [normal] * (years - n_bad + 1))
    weights = _weights(years * 12, stub)
    year = ((np.cumsum(weights) - weights / 2) // 12).astype(int)
    path = (yearly[year] * weights / 12)[None, :]
    return Market(path, f"early_bad_years+{scenario}", seed, method=f"early_bad_years_{scenario}",
                  deterministic=True, normal_monthly=target / 12, ref_std=_history_std(log_returns),
                  stub=stub, start_date=start_date)


# ----------------------------- projection -----------------------------------
@dataclass(frozen=True)
class ProjectionResult:
    """Yearly nominal values, shape (n_paths, years + 1); column 0 is today's amount."""

    label: str
    amount: float
    paths: np.ndarray
    inflation: float
    notes: tuple[str, ...] = ()
    method: str = ""
    labels: tuple[str, ...] = ()
    offset: float = 0.0  # years added to every year point after today (the partial first step)
    basis: str = ""  # where the returns came from: own history, S&P proxy, placeholder, or an assumed rate
    real_deflators: np.ndarray | None = None
    real_note: str = ""

    @property
    def years(self) -> int:
        return self.paths.shape[1] - 1

    @property
    def elapsed(self) -> np.ndarray:
        """Years elapsed at each column: 0, then k + offset (year k is read after the stub plus k years)."""
        k = np.arange(self.years + 1)
        return k + self.offset * (k > 0)

    def extreme(self, which: str = "worst") -> tuple[str, float]:
        """Label and final value of the lowest or highest path (labels are start months for replays)."""
        final = self.paths[:, -1]
        i = int(final.argmin() if which == "worst" else final.argmax())
        return (self.labels[i] if self.labels else f"path {i}"), float(final[i])

    def nominal(self, q: float = 50) -> np.ndarray:
        return np.percentile(self.paths, q, axis=0)

    def real(self, q: float = 50) -> np.ndarray:
        """Percentile after deflating each path by its corresponding price change."""
        if self.real_deflators is not None:
            covered = np.isfinite(self.real_deflators).any(axis=0)
            values = np.full(self.years + 1, np.nan)
            values[covered] = np.nanpercentile(self.paths[:, covered] / self.real_deflators[:, covered], q, axis=0)
            return values
        return self.nominal(q) / (1 + self.inflation) ** self.elapsed

    def retirement(self, start_age: int = 70, end_age: int = 90, withdrawal_rate: float = 0.04) -> dict:
        """Chance the money lasts to end_age and the age it runs out (see retirement_outcome); uses self.inflation."""
        return retirement_outcome(self.paths, start_age, end_age, withdrawal_rate, self.inflation)

    def prob_below_start(self, year: int | None = None) -> float:
        year = self.years if year is None else year
        return float((self.paths[:, year] < self.amount).mean())

    def retirement_funding(self, current_age: int, retirement_age: int, annual_spending_gap: float) -> dict:
        """Apply annual withdrawals to each path so that it lasts to age 90, in today's dollars.

        The rule is core/retirement_rule.py: every withdrawal for an age before 90 is paid (a client already at 90 is
        tested for the current year)."""
        balance = self.paths[:, 0].astype(float)
        shortfall = np.full(balance.shape, np.nan)
        inflation_growth = (1 + self.inflation) ** np.diff(self.elapsed)
        for year, age in enumerate(range(current_age, last_funded_age(current_age) + 1), 1):
            previous = self.paths[:, year - 1]
            growth = np.divide(self.paths[:, year], previous, out=np.zeros_like(balance), where=previous > 0)
            balance *= growth / inflation_growth[year - 1]
            if age >= retirement_age:
                shortfall[np.isnan(shortfall) & (balance < annual_spending_gap)] = age
                balance = np.maximum(0.0, balance - annual_spending_gap)
        failed = shortfall[np.isfinite(shortfall)]
        return {
            "probability_through_age_90": 1.0 - failed.size / shortfall.size,
            "average_shortfall_age": float(failed.mean()) if failed.size else None,
        }

    def after_withdrawals(self, withdrawals: np.ndarray) -> np.ndarray:
        """Each path's value at every year end after that year's withdrawal (nominal), shape like `paths`.

        `withdrawals[k]` is the nominal amount taken at the end of year k (k = 1 .. years; index 0 is ignored), for
        example the retirement spending gap plus the tax on it. It is one amount per year for every path, or a
        (paths, years + 1) array when the amount differs by path (a tax on that path's own income). Each year the
        balance first grows by the path's own growth for that year (value at year end / value at year start, fees
        included), then the withdrawal comes out. A balance never goes below zero: once it is empty it stays empty."""
        withdrawals = np.asarray(withdrawals, dtype=float)
        if withdrawals.shape not in ((self.years + 1,), self.paths.shape):
            raise ValueError(f"withdrawals needs one amount per year, {self.years + 1} in all (or one row per path)")
        withdrawals = np.broadcast_to(withdrawals, self.paths.shape)
        out = np.empty(self.paths.shape, dtype=float)
        balance = self.paths[:, 0].astype(float)
        out[:, 0] = balance
        for year in range(1, self.years + 1):
            previous = self.paths[:, year - 1]
            growth = np.divide(self.paths[:, year], previous, out=np.zeros_like(balance), where=previous > 0)
            balance = np.maximum(0.0, balance * growth - withdrawals[:, year])
            out[:, year] = balance
        return out

    def rows(self) -> list[dict]:
        """One flat row per year, ready for a CSV."""
        return [{
            "label": self.label, "method": self.method, "year": y, "start_amount": self.amount,
            "nominal_p10": self.nominal(10)[y], "nominal_p50": self.nominal(50)[y],
            "nominal_p90": self.nominal(90)[y], "real_p10": self.real(10)[y],
            "real_p50": self.real(50)[y], "real_p90": self.real(90)[y],
            "prob_below_start": self.prob_below_start(y), "assumption": "; ".join(self.notes),
        } for y in range(self.years + 1)]


def retirement_outcome(levels: np.ndarray, start_age: int = 70, end_age: int = 90, withdrawal_rate: float = 0.04,
                       inflation: float = DEFAULT_INFLATION) -> dict:
    """Does the money last from start_age to end_age, and at what age does it run out?

    levels : (n_paths, years + 1) value at each year end (column 0 = start), before withdrawals.
    Each year the balance grows by that year's growth of `levels`, then pays a withdrawal of `withdrawal_rate` x the
    starting balance, raised by `inflation` every year.
    Run-out age = the age of the first year whose withdrawal cannot be paid in full (the rule in
    core/retirement_rule.py, shared with backtest/projection.py: ages start_age .. end_age - 1 are tested, so 70 to 90 is
    20 withdrawals). NaN = lasts to end_age.
    """
    n_years = end_age - start_age
    if levels.shape[1] - 1 < n_years:
        raise ValueError(f"need {n_years} years of projection, have {levels.shape[1] - 1}")
    growth = levels[:, 1:n_years + 1] / levels[:, :n_years]

    def run(g):
        wealth = np.ones(g.shape[0])
        out = np.full(g.shape[0], np.nan)
        for k in range(n_years):
            wealth = wealth * g[:, k] - withdrawal_rate * (1 + inflation) ** k
            out[np.isnan(out) & (wealth < 0)] = start_age + k
            wealth = np.maximum(wealth, 0.0)
        return out

    run_out = run(growth)
    median_path = np.median(levels[:, :n_years + 1], axis=0)
    median_run_out = run((median_path[1:] / median_path[:-1])[None, :])[0]
    failed = run_out[~np.isnan(run_out)]
    return {"prob_last_to_end_age": float(np.isnan(run_out).mean()),
            "median_run_out_age_if_fails": float(np.median(failed)) if len(failed) else float("nan"),
            "earliest_run_out_age": float(failed.min()) if len(failed) else float("nan"),
            "median_path_run_out_age": float(median_run_out), "run_out_age_by_path": run_out}


def _yearly(log_monthly: np.ndarray, stub_steps: int = 0) -> np.ndarray:
    """Cumulative growth factor at each year end from step log returns, with a leading 1.

    With a partial first step, year k is read after the stub plus 12 k whole months.
    """
    cum = np.exp(np.cumsum(log_monthly, axis=1))
    return np.hstack([np.ones((cum.shape[0], 1)), cum[:, 11 + stub_steps::12]])


def _model_for(asset_type: str, assumptions: dict | None) -> AssetModel:
    key = asset_type.upper()
    if key == "COMMODITY":
        return _COMMODITY_MODEL
    if key not in ASSET_MODELS:
        raise ValueError(f"Unknown asset type: {asset_type!r}")
    if not assumptions:
        return ASSET_MODELS[key]
    unknown = set(assumptions) - _OVERRIDABLE
    if unknown:
        raise ValueError(f"Cannot override {sorted(unknown)}; allowed: {sorted(_OVERRIDABLE)}")
    return replace(ASSET_MODELS[key], **assumptions)


def _stock_proxy(ticker: str | None, industry: str | None = None, size: str | None = None):
    """The Fama-French industry proxy for a ticker or the advisor's industry (cached data load), or ValueError."""
    return stock_proxy.build_proxy(ticker, industry=industry, size=size)


def project(market: Market, asset_type: str, amount: float, *, expense_ratio: float = 0.0,
            advisory_fee: float = 0.0, inflation: float = DEFAULT_INFLATION,
            assumptions: dict | None = None, ticker: str | None = None, industry: str | None = None,
            size: str | None = None, exit_charge: float = 0.0, commodity: str | None = None) -> ProjectionResult:
    """Project one holding. Fees (expense ratio, advisory fee, contract fee) reduce growth yearly.

    `exit_charge` is a one-time deduction (a fund's CDSC): every projected value after the start is shown net of it,
    that is, what the client would receive if the holding were sold then. It is taken once, not every year.

    An INDIVIDUAL_STOCK with a `ticker` (or an `industry` the advisor picked, which wins) is projected through its
    Fama-French industry (core/stock_proxy); `size` (large/mid/small) sets the concentration volatility. If the
    ticker cannot be mapped the placeholder single-stock assumption is used and the notes say why.
    """
    if not np.isfinite(amount) or amount < 0:
        raise ValueError("amount must be a finite, non-negative number")
    if not 0 <= expense_ratio < 1 or not 0 <= advisory_fee < 1:
        raise ValueError("fees must be decimal rates between 0 and 1, e.g. 0.0075")
    if not 0 <= exit_charge < 1:
        raise ValueError("exit_charge must be a decimal rate between 0 and 1, e.g. 0.05")
    if inflation <= -1:
        raise ValueError("inflation must be greater than -100%")
    key = asset_type.upper()
    model = _model_for(key, assumptions)
    if model.kind == "short_rate":  # an explicit rate, or no data file, makes it a plain fixed rate
        try:
            tbill.model()
            if assumptions and "median_cagr" in assumptions:
                raise ValueError
        except ValueError:
            model = replace(model, kind="fixed")
    n_paths, n_steps = market.equity_log.shape
    years = (n_steps - market.stub_steps) // 12
    total_fee = expense_ratio + advisory_fee + model.contract_fee
    if total_fee >= 1:
        raise ValueError("total fees must be below 100%")
    offset = market.stub / 12  # the partial first step, in years
    elapsed = np.arange(years + 1) + offset * (np.arange(years + 1) > 0)
    fee_growth = (1 - total_fee) ** elapsed  # fees accrue with elapsed time

    own = market.asset_log.get(key) if model.kind in HISTORY_KINDS else None
    if own is None and model.kind in HISTORY_KINDS and market.own_series:
        own = market.equity_log  # a replay of this holding's own history file
    if model.kind == "commodity":
        series_key = commodity_key(commodity)
        own = market.asset_log.get(series_key)
        if own is None:
            raise ValueError(f"No price history is available for {series_key.split(':', 1)[1]}.")
    coin = (ticker or "").strip().upper() if key == "CRYPTO" else ""
    if coin:  # a named coin moves on its own month-end history (see crypto_projection); none saved: the placeholder
        own = market.asset_log.get(crypto_key(coin))
    path = own if own is not None else market.equity_log
    proxy, proxy_note = None, ""
    if key == "INDIVIDUAL_STOCK" and ((ticker or "").strip() or (industry or "").strip()) and own is None:
        try:
            proxy = _stock_proxy(ticker, industry, size)
        except ValueError as error:
            proxy_note = f"{error}; placeholder single-stock assumption used instead"
    if proxy is not None:
        basis = f"industry proxy: {proxy.resolution.industry_tag} (Fama-French 49)"
    elif model.kind == "commodity":
        basis = f"World Bank Pink Sheet ({series_key.split(':', 1)[1]}, price only)"
    elif coin and own is not None:
        basis = f"{coin} daily closes (investing.com, month-end)"
    elif own is not None:
        basis = "FTSE Nareit REIT history (total return)" if key == "REAL_ESTATE" else "own history file"
    elif model.kind in ("equity", "variable", "indexed"):
        basis = "S&P 500 history (proxy)"
    elif model.kind == "fixed":
        basis = "assumed rate"
    elif model.kind == "short_rate":
        basis = tbill.BASIS
    else:
        basis = "placeholder assumption (no history file)"

    if proxy is not None:
        noisy = not (market.deterministic or market.method == "replay_history")
        rng = np.random.default_rng([market.seed, zlib.crc32(proxy.resolution.ticker.encode())]) if noisy else None
        steps = stock_proxy.stock_log_steps(proxy, market.equity_log, market.weights, market.normal_monthly,
                                            ASSET_MODELS["TREASURY"].median_cagr, rng)
        growth = _yearly(steps, market.stub_steps)
    elif model.kind in ("equity", "variable", "commodity") or (model.kind == "assumption" and own is not None):
        growth = _yearly(path, market.stub_steps)
    elif model.kind == "indexed":
        annual = _yearly(path, market.stub_steps)
        index_return = annual[:, 1:] / annual[:, :-1] - 1
        credited = np.clip(index_return * model.participation, model.floor, model.cap)
        growth = np.hstack([np.ones((n_paths, 1)), np.cumprod(1 + credited, axis=1)])
    elif model.kind == "fixed":
        growth = np.broadcast_to((1 + model.median_cagr) ** elapsed, (n_paths, years + 1))
    elif model.kind == "short_rate":
        noisy = not (market.deterministic or market.method == "replay_history")
        rng = np.random.default_rng([market.seed, zlib.crc32(b"TBILL")]) if noisy else None  # one rate path for all cash types
        steps = tbill.step_log_growth(market.weights, n_paths, rng)
        growth = np.broadcast_to(_yearly(steps, market.stub_steps), (n_paths, years + 1))
    elif model.kind == "assumption":
        eq = market.equity_log
        w = market.weights  # step lengths in months
        if market.deterministic or market.method == "replay_history":
            # Systematic part only: the asset moves by beta times the S&P's deviation from normal,
            # beta = correlation * (asset monthly vol / S&P monthly vol). No random noise.
            beta = (model.corr_equity * model.vol / np.sqrt(12) / market.ref_std) if market.ref_std > 0 else 0.0
            monthly = w * np.log1p(model.median_cagr) / 12 + beta * (eq - w * market.normal_monthly)
        else:
            whole = eq[:, market.stub_steps:]  # standardise on whole months only
            mu, sd = whole.mean(), whole.std()
            z_eq = (eq - w * mu) / (np.sqrt(w) * sd) if sd > 0 else np.zeros_like(eq)
            rng = np.random.default_rng([market.seed, zlib.crc32(key.encode())])
            z = model.corr_equity * z_eq + np.sqrt(1 - model.corr_equity ** 2) * rng.standard_normal(eq.shape)
            monthly = w * np.log1p(model.median_cagr) / 12 + np.sqrt(w) * model.vol / np.sqrt(12) * z
        growth = _yearly(monthly, market.stub_steps)
    else:  # pragma: no cover - guarded by ASSET_MODELS
        raise ValueError(f"Unknown model kind {model.kind!r}")

    if proxy is not None:
        f = proxy.fit
        betas = ", ".join(f"{k} {v:.2f}" for k, v in f.betas.items())
        where = f"SIC {proxy.resolution.sic}" if proxy.resolution.status == "mapped" else "industry chosen by the advisor"
        model_note = (f"{proxy.resolution.ticker or 'Stock'}: {where} -> {proxy.resolution.industry_tag}; "
                      f"regression {f.start} to {f.end} ({f.n} months): {betas}, alpha {f.alpha_annual:+.1%}/yr stored, used at "
                      f"{proxy.alpha_weight:.0%}, R2 {f.r2:.2f}. Own loadings for {proxy.explicit_years} years, then "
                      f"merged into the S&P 500 over {proxy.merge_years}. Concentration volatility "
                      f"{proxy.concentration_vol:.0%} a year added throughout"
                      + (f" ({proxy.size} company, an assumption)" if proxy.size else "")
                      + ("" if noisy else " (not simulated by this method: no random noise)"))
        if not f.excess:
            model_note += ". No factor file: market built from the 49 industries, no SMB/HML, alpha includes (1-beta) x RF"
    elif proxy_note:
        model_note = f"{model.note}; {proxy_note}"
    elif model.kind == "commodity":
        model_note = model.note
    elif coin and own is not None:
        target = crypto_target(market.scenario)
        level = (f"{coin}'s own historical growth" if target is None
                 else f"a median of {target:+.1%} a year (the {market.scenario} crypto rate)")
        model_note = (f"{coin}'s month-end prices set the shape (volatility, crashes, how it moves with the S&P 500); "
                      f"the growth level is {level}" + ("" if market.method != "replay_history"
                                                         else ". The replay repeats the coin's actual months"))
    elif own is not None:  # the placeholder text no longer applies: say what the file does and does not set
        level = (f"the assumed median growth of {model.median_cagr:.1%}" if model.kind == "assumption"
                 else "the scenario rate")
        model_note = (f"The history file sets the shape (volatility, crashes, how it moves with the S&P 500); "
                      f"the growth level is {level} unless the scenario is 'historical'")
    else:
        model_note = model.note
    notes = [model_note, f"method={market.method}, scenario={market.scenario} (price-only, nominal)",
             f"basis: {basis}"]
    sample_key = crypto_key(coin) if coin else key
    if own is not None and market.sample and sample_key in market.sample.get("own_range", {}):
        low, high = market.sample["own_range"][sample_key]
        notes.append(f"own history {low} to {high}; projected on the {market.sample['months']} months shared "
                     f"with the S&P 500 ({market.sample['start']} to {market.sample['end']})")
    if market.stub_steps:
        notes.append(("Starts from the " + market.start_date + " close. " if market.start_date else "")
                     + f"The first step covers the rest of the current month ({market.stub:.0%} of a month), "
                       "then each step is one whole calendar month.")
    if market.method == "replay_history":
        independent = max(1, (market.n_paths + n_steps - 1) // n_steps)
        notes.append(f"{market.n_paths} overlapping start months, about {independent} independent "
                     f"{years}-year window(s) of history")
    if (model.kind == "assumption" and proxy is None and not (coin and own is not None)
            and (market.deterministic or market.method == "replay_history")):
        notes.append("no history for this type: moves by beta x S&P deviation, no random noise")
    if model.kind in ("assumption", "fixed") and own is None and proxy is None:
        notes.append("scenario target applies to S&P-based types only")
        notes.append(f"median growth {model.median_cagr:.2%}, vol {model.vol:.0%}, corr to equities {model.corr_equity:.2f}")
    if model.kind == "short_rate":
        notes.append("yearly 1-year Treasury yield: mean-reverting AR(1) fitted to 1962-2026, started from the latest yield"
                     + ("" if noisy else "; no rate shocks in this method"))
    if model.kind == "indexed":
        notes.append(f"floor {model.floor:.1%}, cap {model.cap:.1%}, participation {model.participation:.0%}")
    if total_fee:
        notes.append(f"fees {total_fee:.2%} a year")
    paths = amount * growth * fee_growth
    if exit_charge:
        paths = paths.copy()
        paths[:, 1:] *= 1 - exit_charge  # one-time, not compounded: the same share is deducted at every later date
        notes.append(f"values are net of a one-time exit charge (CDSC) of {exit_charge:.2%}, what the client would "
                     "receive if the holding were sold on that date")
    return ProjectionResult(key, float(amount), paths, inflation,
                            tuple(n for n in notes if n), method=market.method, labels=market.labels,
                            offset=offset, basis=basis, real_deflators=market.real_deflators, real_note=market.real_note)


def project_portfolio(market: Market, holdings: list[dict], *, inflation: float = DEFAULT_INFLATION,
                      label: str = "PORTFOLIO") -> tuple[ProjectionResult, list[ProjectionResult]]:
    """Project each holding on the same market paths and add them path by path."""
    parts = [project(market, h["asset_type"], h["amount"], expense_ratio=h.get("expense_ratio", 0.0),
                     advisory_fee=h.get("advisory_fee", 0.0), inflation=inflation,
                     assumptions=h.get("assumptions"), ticker=h.get("ticker"), industry=h.get("industry"),
                     size=h.get("size"), exit_charge=h.get("exit_charge", 0.0),
                     commodity=h.get("commodity")) for h in holdings]
    if not parts:
        raise ValueError("At least one holding is required")
    total = sum(p.paths for p in parts)
    return ProjectionResult(label, sum(p.amount for p in parts), total, inflation,
                            (f"scenario={market.scenario}",), offset=market.stub / 12,
                            real_deflators=market.real_deflators, real_note=market.real_note), parts


# ----------------------------- many methods on one holding ------------------
@dataclass(frozen=True)
class ProjectionSet:
    """The same holding projected by several methods."""

    asset_type: str
    amount: float
    results: dict[str, ProjectionResult]
    skipped: dict[str, str]
    basis: str = ""  # where the bootstrap returns came from (own history, S&P proxy, placeholder)
    sample: dict = field(default_factory=dict)  # months shared with the S&P when an own history is used

    def rows(self) -> list[dict]:
        return [row for r in self.results.values() for row in r.rows()]

    def table(self, years: tuple[int, ...] = (5, 10, 20)) -> list[dict]:
        """One row per method: median nominal and real value at the chosen years, final range."""
        out = []
        for name, r in self.results.items():
            row = {"method": name, "paths": r.paths.shape[0], "basis": r.basis}
            for y in years:
                if y <= r.years:
                    row[f"median_y{y}"] = r.nominal(50)[y]
                    row[f"real_median_y{y}"] = r.real(50)[y]
            row["final_p10"], row["final_p90"] = r.nominal(10)[-1], r.nominal(90)[-1]
            row["prob_below_start"] = r.prob_below_start()
            out.append(row)
        return out


def project_all_methods(asset_type: str, amount: float, years: int, *,
                        log_returns: np.ndarray | None = None, months: list[str] | None = None,
                        n_paths: int = 2000, seed: int = 7, inflation: float = DEFAULT_INFLATION,
                        expense_ratio: float = 0.0, advisory_fee: float = 0.0, exit_charge: float = 0.0,
                        assumptions: dict | None = None, ticker: str | None = None,
                        industry: str | None = None, size: str | None = None, last_date: date | None = None,
                        history_dir: Path | str = HISTORY_DIR, registry: dict | None = None,
                        cpi_path: Path = SP500_CSV.with_name(CPI_FILE),
                        bad_range: tuple[float, float] = BAD_YEAR_RANGE, bad_prob: float = BAD_YEAR_PROB,
                        n_early_bad: int = 2) -> ProjectionSet:
    """Run fixed, bootstrap, replay and stress projections of one holding with identical inputs.

    `last_date` is the last data date. If the data ends mid-month, every method starts with a
    partial first step covering the rest of that month, then whole calendar months.
    If data/history has a file for this asset type, the bootstrap runs on the months it shares with
    the S&P 500 and the replay uses the file's own history; otherwise the S&P or a placeholder is used.
    """
    if log_returns is None or months is None:
        months, log_returns = load_sp500_monthly()
        last_date = last_date or load_sp500_last_date()
    timing = dict(stub=stub_fraction(last_date) if last_date else 0.0,
                  start_date=last_date.isoformat() if last_date else "")
    key = asset_type.upper()
    note = ""
    own = panel = None
    if registry is None:
        registry = load_registry(history_dir, known_types=set(ASSET_MODELS))
    if key in registry and key in ASSET_MODELS:
        if ASSET_MODELS[key].kind not in HISTORY_KINDS:
            note = f"{key} follows its contract or cash rate, so its history file is ignored"
        else:
            try:
                own = load_series(registry[key])
                panel = build_panel({"SP500": (months, log_returns), key: own})
            except ValueError as error:
                own = panel = None
                note = f"history file for {key} not used ({error}); placeholder assumption used instead"
    options = dict(expense_ratio=expense_ratio, advisory_fee=advisory_fee, inflation=inflation,
                   assumptions=assumptions, ticker=ticker, industry=industry, size=size, exit_charge=exit_charge)
    markets: dict[str, "Market | Exception"] = {}

    def build(name, make):
        try:
            markets[name] = make()
        except ValueError as error:
            markets[name] = error

    for scenario in SCENARIOS:
        build(f"fixed_{scenario}", lambda sc=scenario: build_fixed_market(
            log_returns, years, scenario=sc, seed=seed, **timing))
    for scenario in SCENARIOS:
        if panel is not None:
            build(f"bootstrap_{scenario}", lambda sc=scenario: build_panel_market(
                panel, years, scenario=sc, n_paths=n_paths, seed=seed, **timing))
        else:
            build(f"bootstrap_{scenario}", lambda sc=scenario: build_market(
                log_returns, years, scenario=sc, n_paths=n_paths, seed=seed, **timing))
    cpi = load_monthly_cpi(cpi_path)
    if own is not None:
        build("replay_history", lambda: build_replay_market(own[1], own[0], years, seed=seed, own_series=True, cpi=cpi, **timing))
    else:
        build("replay_history", lambda: build_replay_market(log_returns, months, years, seed=seed, cpi=cpi, **timing))
    for scenario in SCENARIOS:
        build(f"bad_years_{scenario}", lambda sc=scenario: build_bad_years_market(
            log_returns, years, scenario=sc, n_paths=n_paths, seed=seed,
            bad_range=bad_range, bad_prob=bad_prob, **timing))
    for scenario in SCENARIOS:
        build(f"early_bad_years_{scenario}", lambda sc=scenario: build_early_bad_years_market(
            log_returns, years, scenario=sc, seed=seed, n_bad=n_early_bad, bad_size=float(np.mean(bad_range)),
            **timing))
    for episode in STRESS_EPISODES:
        build(f"stress_{episode}", lambda e=episode: build_stress_market(
            log_returns, months, years, e, seed=seed, **timing))

    results, skipped = {}, {}
    for name, market in markets.items():
        if isinstance(market, Exception):
            skipped[name] = str(market)
        else:
            results[name] = project(market, asset_type, amount, **options)
    if note:
        skipped["history_file"] = note
    reference = results.get("bootstrap_base") or next(iter(results.values()), None)
    return ProjectionSet(key, float(amount), results, skipped, basis=reference.basis if reference else "",
                         sample=dict(panel.info) if panel is not None else {})


@dataclass(frozen=True)
class PortfolioRun:
    """Several portfolios projected on one shared set of market paths."""

    scenario: str
    market: Market
    results: dict[str, tuple[ProjectionResult, list[ProjectionResult]]]  # name -> (total, holdings)
    skipped: dict[str, str]  # asset type -> why its history file was not used
    sample: dict


def project_portfolios(portfolios: dict[str, list[dict]], years: int, *, scenario: str = "base",
                       n_paths: int = 2000, seed: int = 7, inflation: float = DEFAULT_INFLATION,
                       log_returns: np.ndarray | None = None, months: list[str] | None = None,
                       last_date: date | None = None, history_dir: Path | str = HISTORY_DIR,
                       registry: dict | None = None,
                       commodity_histories: dict[str, tuple[list[str], np.ndarray]] | None = None,
                       crypto_histories: dict[str, tuple[list[str], np.ndarray]] | None = None) -> PortfolioRun:
    """Project named portfolios (lists of {asset_type, amount, ...}) on the same paths.

    Every asset type that has a history file is bootstrapped together with the S&P 500 on their
    shared months, so correlations between holdings are the historical ones. Types without a file
    use the S&P or their placeholder; fixed-rate types keep their rate.
    """
    if not portfolios or any(not holdings for holdings in portfolios.values()):
        raise ValueError("Give at least one portfolio, each with at least one holding")
    types = {h["asset_type"].upper() for holdings in portfolios.values() for h in holdings}
    unknown = types - set(ASSET_MODELS) - {"COMMODITY"}
    if unknown:
        raise ValueError(f"Unknown asset type(s): {sorted(unknown)}")
    series: dict = {}
    if types != {"COMMODITY"}:
        if log_returns is None or months is None:
            months, log_returns = load_sp500_monthly()
            last_date = last_date or load_sp500_last_date()
        if registry is None:
            registry = load_registry(history_dir, known_types=set(ASSET_MODELS))
        series["SP500"] = (months, log_returns)
    skipped: dict[str, str] = {}
    for asset in sorted(types - {"COMMODITY"}):
        if asset not in registry:
            continue
        if ASSET_MODELS[asset].kind not in HISTORY_KINDS:
            skipped[asset] = "follows its contract or cash rate, so its history file is ignored"
            continue
        try:
            series[asset] = load_series(registry[asset])
        except ValueError as error:
            skipped[asset] = f"history file not used ({error}); placeholder assumption used instead"
    if "COMMODITY" in types:
        keys = {commodity_key(h.get("commodity")) for holdings in portfolios.values()
                for h in holdings if h["asset_type"].upper() == "COMMODITY"}
        for key in sorted(keys):
            if commodity_histories is None or key not in commodity_histories:
                raise ValueError(f"No price history is available for {key.split(':', 1)[1]}.")
            series[key] = commodity_histories[key]
    for key, history in sorted((crypto_histories or {}).items()):  # named coins with saved prices
        series[key] = history
    panel = build_panel(series)
    if "COMMODITY" in types:
        last_date = month_end(date.fromisoformat(panel.months[-1] + "-01"))
    market = build_panel_market(panel, years, scenario=scenario, n_paths=n_paths, seed=seed,
                                stub=stub_fraction(last_date) if last_date else 0.0,
                                start_date=last_date.isoformat() if last_date else "")
    results = {name: project_portfolio(market, holdings, inflation=inflation, label=name)
               for name, holdings in portfolios.items()}
    return PortfolioRun(scenario, market, results, skipped, dict(panel.info))


# ----------------------------- demo -----------------------------------------
def _demo(asset_type: str = "SP500_INDEX", amount: float = 50_000, years: int = 20) -> None:
    result = project_all_methods(asset_type, amount, years, expense_ratio=0.0075)
    shown = tuple(sorted({y for y in (5, 10, years) if y <= years}))
    print(f"{result.asset_type}  ${result.amount:,.0f}  {years} years  (price-only, nominal; "
          f"expense ratio 0.75%)\n")
    head = f"{'method':<22}{'paths':>6}" + "".join(f"{'yr ' + str(y):>10}" for y in shown) + \
           f"{'p10 final':>12}{'p90 final':>12}{'<start':>8}"
    print(head)
    for row in result.table(shown):
        cells = "".join(f"{row.get(f'median_y{y}', float('nan')):>10,.0f}" for y in shown)
        print(f"{row['method']:<22}{row['paths']:>6}{cells}{row['final_p10']:>12,.0f}"
              f"{row['final_p90']:>12,.0f}{row['prob_below_start']:>8.0%}")
    if "replay_history" in result.results:
        replay = result.results["replay_history"]
        worst, best = replay.extreme("worst"), replay.extreme("best")
        print(f"\nReplay: worst start {worst[0]} ends at ${worst[1]:,.0f}; best start {best[0]} "
              f"ends at ${best[1]:,.0f}.")
    for name, reason in result.skipped.items():
        print(f"Skipped {name}: {reason}")
    print("\nMedian shown per method; fixed and stress methods have a single path.")
    if years >= 20:
        print("\nRetirement check (age 70 to 90, withdraw 4% of the start balance a year, raised by inflation):")
        for name, res in result.results.items():
            o = res.retirement()
            runs = (f"median path runs out at age {o['median_path_run_out_age']:.0f}"
                    if o["median_path_run_out_age"] == o["median_path_run_out_age"] else "median path lasts past 90")
            fail = (f"; failing paths run out at median age {o['median_run_out_age_if_fails']:.0f}"
                    if o["median_run_out_age_if_fails"] == o["median_run_out_age_if_fails"] else "")
            print(f"  {name:<22} lasts to 90 in {o['prob_last_to_end_age']:.0%} of paths; {runs}{fail}")


if __name__ == "__main__":
    args = sys.argv[1:]
    _demo(args[0] if args else "EQUITY_MUTUAL_FUND", float(args[1]) if len(args) > 1 else 50_000,
          int(args[2]) if len(args) > 2 else 20)
