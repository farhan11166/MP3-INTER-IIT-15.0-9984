"""Forward projection of one holding: pick an asset type and an amount, get its value by year.

PROTOTYPE. The only market data is the repo's S&P 500 price history, so:

* equity-like types resample real S&P months (stationary block bootstrap);
* annuity types are built on top of the same S&P paths or on a contract rate;
* every other type uses a labelled PLACEHOLDER assumption (median growth, volatility,
  correlation with equities) that must be replaced with sourced data.

Everything is price-only (no dividends) and nominal; real values deflate by a fixed inflation.
All holdings share one Market, so a current and a proposed portfolio see identical shocks.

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
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

SP500_CSV = Path(__file__).resolve().parent.parent / "data" / "S&P_500_Historical_Data.csv"
MEAN_BLOCK = 12  # mean bootstrap block length, months
# Target MEDIAN price CAGR of the S&P paths; None keeps history's own drift.
SCENARIOS: dict[str, float | None] = {"low": 0.035, "base": 0.055, "historical": None}


@dataclass(frozen=True)
class AssetModel:
    """How one asset type is projected. median_cagr/vol/corr are used by 'assumption' and 'fixed'."""

    kind: str  # equity | variable | indexed | fixed | assumption
    median_cagr: float = 0.0
    vol: float = 0.0
    corr_equity: float = 0.0
    contract_fee: float = 0.0  # extra annual fee taken inside the product
    floor: float = 0.0  # indexed annuity: lowest credited annual return
    cap: float = 0.06  # indexed annuity: highest credited annual return
    participation: float = 1.0  # indexed annuity: share of the index return credited
    note: str = ""


_PLACEHOLDER = "PLACEHOLDER assumption, replace with sourced data"
# Growth rates mirror backtest/market_data.ASSET_CLASS_PROXIES fallback rates.
ASSET_MODELS: dict[str, AssetModel] = {
    "EQUITY_MUTUAL_FUND": AssetModel("equity", note="S&P 500 history as proxy"),
    "EQUITY_ETF": AssetModel("equity", note="S&P 500 history as proxy"),
    "INDIVIDUAL_STOCK": AssetModel("assumption", 0.07, 0.28, 0.65, note=_PLACEHOLDER + " (single-stock risk)"),
    "TARGET_DATE_FUND": AssetModel("assumption", 0.06, 0.12, 0.95, note=_PLACEHOLDER),
    "BOND_FUND": AssetModel("assumption", 0.035, 0.05, 0.10, note=_PLACEHOLDER),
    "TREASURY": AssetModel("fixed", 0.035, note="Fixed yield held to maturity; " + _PLACEHOLDER),
    "CORPORATE_BOND": AssetModel("assumption", 0.045, 0.07, 0.40, note=_PLACEHOLDER),
    "MUNICIPAL_BOND": AssetModel("assumption", 0.03, 0.05, 0.20, note=_PLACEHOLDER),
    "FIXED_ANNUITY": AssetModel("fixed", 0.0325, note="Contract rate; override with the contract's rate"),
    "VARIABLE_ANNUITY": AssetModel("variable", contract_fee=0.0225, note="S&P paths minus contract fees"),
    "INDEXED_ANNUITY": AssetModel("indexed", floor=0.0, cap=0.06, participation=1.0,
                                  note="S&P annual return, floored and capped; cap/floor illustrative"),
    "MONEY_MARKET": AssetModel("fixed", 0.04, note="Cash rate; " + _PLACEHOLDER),
    "CD": AssetModel("fixed", 0.042, note="Stated CD rate; " + _PLACEHOLDER),
    "REAL_ESTATE": AssetModel("assumption", 0.055, 0.17, 0.70, note=_PLACEHOLDER),
    "GOLD_COMMODITIES": AssetModel("assumption", 0.03, 0.15, 0.0, note=_PLACEHOLDER),
    "CRYPTO": AssetModel("assumption", 0.0, 0.60, 0.30, note=_PLACEHOLDER + " (history too short)"),
    "OTHER": AssetModel("equity", note="S&P 500 history as proxy; " + _PLACEHOLDER),
}
_OVERRIDABLE = {"median_cagr", "vol", "corr_equity", "contract_fee", "floor", "cap", "participation"}


# ----------------------------- market data ----------------------------------
def load_sp500_monthly(path: Path | str = SP500_CSV) -> tuple[list[str], np.ndarray]:
    """Month labels ('YYYY-MM') and month-end log returns from the daily S&P CSV.

    A partial final month is dropped; the first month is measured from the first daily price.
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
    last_day = month_end[keys[-1]][0]
    if (last_day + timedelta(days=3)).month == last_day.month:  # month not finished yet
        keys.pop()
    prices = [month_end[k][1] for k in keys]
    returns = [np.log(prices[0] / rows[0][1])]  # first month measured from the first daily price
    returns += [np.log(b / a) for a, b in zip(prices, prices[1:])]
    return [f"{y}-{m:02d}" for y, m in keys], np.array(returns)


def load_sp500_monthly_log_returns(path: Path | str = SP500_CSV) -> np.ndarray:
    """Month-end log returns only (see load_sp500_monthly)."""
    return load_sp500_monthly(path)[1]


def stationary_bootstrap(r: np.ndarray, n_paths: int, n_steps: int, mean_block: int,
                         rng: np.random.Generator) -> np.ndarray:
    """Politis & Romano (1994) stationary block bootstrap with circular wrap-around."""
    n = len(r)
    idx = np.empty((n_paths, n_steps), dtype=int)
    idx[:, 0] = rng.integers(0, n, n_paths)
    restart = rng.random((n_paths, n_steps)) < 1.0 / mean_block
    fresh = rng.integers(0, n, (n_paths, n_steps))
    for t in range(1, n_steps):
        idx[:, t] = np.where(restart[:, t], fresh[:, t], (idx[:, t - 1] + 1) % n)
    return r[idx]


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

    @property
    def n_paths(self) -> int:
        return self.equity_log.shape[0]

    @property
    def years(self) -> int:
        return self.equity_log.shape[1] // 12


def build_market(log_returns: np.ndarray, years: int, *, scenario: str = "base", n_paths: int = 2000,
                 seed: int = 7, mean_uncertainty: bool = True) -> Market:
    """Bootstrap S&P months, set the median growth to the scenario target, add mean uncertainty."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario {scenario!r}; choose from {sorted(SCENARIOS)}")
    if years < 1 or n_paths < 1:
        raise ValueError("years and n_paths must be at least 1")
    n_steps = years * 12
    rng = np.random.default_rng(seed)
    target = SCENARIOS[scenario]
    target_monthly = np.log1p(target) / 12 if target is not None else float(log_returns.mean())
    shifted = log_returns - log_returns.mean() + target_monthly
    samp = stationary_bootstrap(shifted, n_paths, n_steps, MEAN_BLOCK, rng)
    se = mean_standard_error(log_returns) if mean_uncertainty else 0.0
    if se > 0:
        samp = samp + rng.normal(0.0, se, size=(n_paths, 1))
    # Skewed blocks pull the median above the mean; recentre so the horizon median hits the target.
    samp = samp + (target_monthly * n_steps - np.median(samp.sum(axis=1))) / n_steps
    return Market(samp, scenario, seed, method=f"bootstrap_{scenario}", normal_monthly=target_monthly,
                  ref_std=_history_std(log_returns))


def _history_std(log_returns: np.ndarray) -> float:
    return float(np.std(log_returns, ddof=1)) if len(log_returns) > 1 else 0.0


def _scenario_monthly(log_returns: np.ndarray, scenario: str) -> float:
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario {scenario!r}; choose from {sorted(SCENARIOS)}")
    target = SCENARIOS[scenario]
    return float(np.log1p(target) / 12) if target is not None else float(log_returns.mean())


def build_fixed_market(log_returns: np.ndarray, years: int, *, scenario: str = "base",
                       seed: int = 7) -> Market:
    """One path that grows by the same amount every month. No randomness."""
    if years < 1:
        raise ValueError("years must be at least 1")
    monthly = _scenario_monthly(log_returns, scenario)
    return Market(np.full((1, years * 12), monthly), scenario, seed, method=f"fixed_{scenario}",
                  deterministic=True, normal_monthly=monthly, ref_std=_history_std(log_returns))


def build_replay_market(log_returns: np.ndarray, months: list[str], years: int, *,
                        seed: int = 7) -> Market:
    """Every actual start month in the history, replayed for the horizon (overlapping windows)."""
    n_steps = years * 12
    if years < 1:
        raise ValueError("years must be at least 1")
    if len(log_returns) < n_steps:
        raise ValueError(f"Only {len(log_returns)} months of history; {n_steps} are needed for a "
                         f"{years}-year replay")
    starts = range(len(log_returns) - n_steps + 1)
    windows = np.stack([log_returns[i:i + n_steps] for i in starts])
    return Market(windows, "history", seed, method="replay_history", labels=tuple(months[i] for i in starts),
                  normal_monthly=float(log_returns.mean()), ref_std=_history_std(log_returns))


STRESS_EPISODES: dict[str, tuple[str, str]] = {
    # Approximate month-end ranges of the four episodes the repo already annotates.
    "dotcom": ("2000-04", "2002-10"),
    "gfc": ("2007-11", "2009-03"),
    "covid": ("2020-02", "2020-03"),
    "rates2022": ("2022-01", "2022-10"),
}


def build_stress_market(log_returns: np.ndarray, months: list[str], years: int, episode: str, *,
                        scenario: str = "base", seed: int = 7) -> Market:
    """One path: the real months of a crash first, then steady growth at the scenario rate."""
    if episode not in STRESS_EPISODES:
        raise ValueError(f"Unknown stress episode {episode!r}; choose from {sorted(STRESS_EPISODES)}")
    first, last = STRESS_EPISODES[episode]
    crash = np.array([r for m, r in zip(months, log_returns) if first <= m <= last])
    n_steps = years * 12
    if len(crash) == 0:
        raise ValueError(f"No history for stress episode {episode!r} ({first} to {last})")
    if len(crash) > n_steps:
        raise ValueError(f"The {episode} episode lasts {len(crash)} months; use at least "
                         f"{-(-len(crash) // 12)} years")
    normal = _scenario_monthly(log_returns, scenario)
    path = np.concatenate([crash, np.full(n_steps - len(crash), normal)])
    return Market(path[None, :], f"{episode}+{scenario}", seed, method=f"stress_{episode}",
                  deterministic=True, normal_monthly=normal, ref_std=_history_std(log_returns))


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

    @property
    def years(self) -> int:
        return self.paths.shape[1] - 1

    def extreme(self, which: str = "worst") -> tuple[str, float]:
        """Label and final value of the lowest or highest path (labels are start months for replays)."""
        final = self.paths[:, -1]
        i = int(final.argmin() if which == "worst" else final.argmax())
        return (self.labels[i] if self.labels else f"path {i}"), float(final[i])

    def nominal(self, q: float = 50) -> np.ndarray:
        return np.percentile(self.paths, q, axis=0)

    def real(self, q: float = 50) -> np.ndarray:
        """Percentile in today's dollars: nominal / (1 + inflation) ** year."""
        return self.nominal(q) / (1 + self.inflation) ** np.arange(self.years + 1)

    def prob_below_start(self, year: int | None = None) -> float:
        year = self.years if year is None else year
        return float((self.paths[:, year] < self.amount).mean())

    def rows(self) -> list[dict]:
        """One flat row per year, ready for a CSV."""
        return [{
            "label": self.label, "method": self.method, "year": y, "start_amount": self.amount,
            "nominal_p10": self.nominal(10)[y], "nominal_p50": self.nominal(50)[y],
            "nominal_p90": self.nominal(90)[y], "real_p10": self.real(10)[y],
            "real_p50": self.real(50)[y], "real_p90": self.real(90)[y],
            "prob_below_start": self.prob_below_start(y), "assumption": "; ".join(self.notes),
        } for y in range(self.years + 1)]


def _yearly(log_monthly: np.ndarray) -> np.ndarray:
    """Cumulative growth factor at each year end from monthly log returns, with a leading 1."""
    cum = np.exp(np.cumsum(log_monthly, axis=1))
    return np.hstack([np.ones((cum.shape[0], 1)), cum[:, 11::12]])


def _model_for(asset_type: str, assumptions: dict | None) -> AssetModel:
    key = asset_type.upper()
    if key not in ASSET_MODELS:
        raise ValueError(f"Unknown asset type: {asset_type!r}")
    if not assumptions:
        return ASSET_MODELS[key]
    unknown = set(assumptions) - _OVERRIDABLE
    if unknown:
        raise ValueError(f"Cannot override {sorted(unknown)}; allowed: {sorted(_OVERRIDABLE)}")
    return replace(ASSET_MODELS[key], **assumptions)


def project(market: Market, asset_type: str, amount: float, *, expense_ratio: float = 0.0,
            advisory_fee: float = 0.0, inflation: float = 0.025,
            assumptions: dict | None = None) -> ProjectionResult:
    """Project one holding. Fees (expense ratio, advisory fee, contract fee) reduce growth yearly."""
    if not np.isfinite(amount) or amount < 0:
        raise ValueError("amount must be a finite, non-negative number")
    if not 0 <= expense_ratio < 1 or not 0 <= advisory_fee < 1:
        raise ValueError("fees must be decimal rates between 0 and 1, e.g. 0.0075")
    if inflation <= -1:
        raise ValueError("inflation must be greater than -100%")
    key = asset_type.upper()
    model = _model_for(key, assumptions)
    n_paths, n_steps = market.equity_log.shape
    years = n_steps // 12
    total_fee = expense_ratio + advisory_fee + model.contract_fee
    if total_fee >= 1:
        raise ValueError("total fees must be below 100%")
    fee_growth = (1 - total_fee) ** np.arange(years + 1)  # applied once per year

    if model.kind in ("equity", "variable"):
        growth = _yearly(market.equity_log)
    elif model.kind == "indexed":
        annual = _yearly(market.equity_log)
        index_return = annual[:, 1:] / annual[:, :-1] - 1
        credited = np.clip(index_return * model.participation, model.floor, model.cap)
        growth = np.hstack([np.ones((n_paths, 1)), np.cumprod(1 + credited, axis=1)])
    elif model.kind == "fixed":
        growth = np.broadcast_to((1 + model.median_cagr) ** np.arange(years + 1), (n_paths, years + 1))
    elif model.kind == "assumption":
        eq = market.equity_log
        if market.deterministic or market.method == "replay_history":
            # Systematic part only: the asset moves by beta times the S&P's deviation from normal,
            # beta = correlation * (asset monthly vol / S&P monthly vol). No random noise.
            beta = (model.corr_equity * model.vol / np.sqrt(12) / market.ref_std) if market.ref_std > 0 else 0.0
            monthly = np.log1p(model.median_cagr) / 12 + beta * (eq - market.normal_monthly)
        else:
            z_eq = (eq - eq.mean()) / eq.std() if eq.std() > 0 else np.zeros_like(eq)
            rng = np.random.default_rng([market.seed, zlib.crc32(key.encode())])
            z = model.corr_equity * z_eq + np.sqrt(1 - model.corr_equity ** 2) * rng.standard_normal(eq.shape)
            monthly = np.log1p(model.median_cagr) / 12 + model.vol / np.sqrt(12) * z
        growth = _yearly(monthly)
    else:  # pragma: no cover - guarded by ASSET_MODELS
        raise ValueError(f"Unknown model kind {model.kind!r}")

    notes = [model.note, f"method={market.method}, scenario={market.scenario} (price-only, nominal)"]
    if market.method == "replay_history":
        independent = max(1, (market.n_paths + n_steps - 1) // n_steps)
        notes.append(f"{market.n_paths} overlapping start months, about {independent} independent "
                     f"{years}-year window(s) of history")
    if model.kind == "assumption" and (market.deterministic or market.method == "replay_history"):
        notes.append("no history for this type: moves by beta x S&P deviation, no random noise")
    if model.kind in ("assumption", "fixed"):
        notes.append("scenario target applies to S&P-based types only")
    if model.kind in ("assumption", "fixed"):
        notes.append(f"median growth {model.median_cagr:.2%}, vol {model.vol:.0%}, corr to equities {model.corr_equity:.2f}")
    if model.kind == "indexed":
        notes.append(f"floor {model.floor:.1%}, cap {model.cap:.1%}, participation {model.participation:.0%}")
    if total_fee:
        notes.append(f"fees {total_fee:.2%} a year")
    return ProjectionResult(key, float(amount), amount * growth * fee_growth, inflation,
                            tuple(n for n in notes if n), method=market.method, labels=market.labels)


def project_portfolio(market: Market, holdings: list[dict], *, inflation: float = 0.025,
                      label: str = "PORTFOLIO") -> tuple[ProjectionResult, list[ProjectionResult]]:
    """Project each holding on the same market paths and add them path by path."""
    parts = [project(market, h["asset_type"], h["amount"], expense_ratio=h.get("expense_ratio", 0.0),
                     advisory_fee=h.get("advisory_fee", 0.0), inflation=inflation,
                     assumptions=h.get("assumptions")) for h in holdings]
    if not parts:
        raise ValueError("At least one holding is required")
    total = sum(p.paths for p in parts)
    return ProjectionResult(label, sum(p.amount for p in parts), total, inflation,
                            (f"scenario={market.scenario}",)), parts


# ----------------------------- many methods on one holding ------------------
@dataclass(frozen=True)
class ProjectionSet:
    """The same holding projected by several methods."""

    asset_type: str
    amount: float
    results: dict[str, ProjectionResult]
    skipped: dict[str, str]

    def rows(self) -> list[dict]:
        return [row for r in self.results.values() for row in r.rows()]

    def table(self, years: tuple[int, ...] = (5, 10, 20)) -> list[dict]:
        """One row per method: median nominal and real value at the chosen years, final range."""
        out = []
        for name, r in self.results.items():
            row = {"method": name, "paths": r.paths.shape[0]}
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
                        n_paths: int = 2000, seed: int = 7, inflation: float = 0.025,
                        expense_ratio: float = 0.0, advisory_fee: float = 0.0,
                        assumptions: dict | None = None) -> ProjectionSet:
    """Run fixed, bootstrap, replay and stress projections of one holding with identical inputs."""
    if log_returns is None or months is None:
        months, log_returns = load_sp500_monthly()
    options = dict(expense_ratio=expense_ratio, advisory_fee=advisory_fee, inflation=inflation,
                   assumptions=assumptions)
    markets: dict[str, "Market | Exception"] = {}

    def build(name, make):
        try:
            markets[name] = make()
        except ValueError as error:
            markets[name] = error

    for scenario in SCENARIOS:
        build(f"fixed_{scenario}", lambda sc=scenario: build_fixed_market(log_returns, years, scenario=sc, seed=seed))
    for scenario in SCENARIOS:
        build(f"bootstrap_{scenario}", lambda sc=scenario: build_market(
            log_returns, years, scenario=sc, n_paths=n_paths, seed=seed))
    build("replay_history", lambda: build_replay_market(log_returns, months, years, seed=seed))
    for episode in STRESS_EPISODES:
        build(f"stress_{episode}", lambda e=episode: build_stress_market(log_returns, months, years, e, seed=seed))

    results, skipped = {}, {}
    for name, market in markets.items():
        if isinstance(market, Exception):
            skipped[name] = str(market)
        else:
            results[name] = project(market, asset_type, amount, **options)
    return ProjectionSet(asset_type.upper(), float(amount), results, skipped)


# ----------------------------- demo -----------------------------------------
def _demo(asset_type: str = "EQUITY_MUTUAL_FUND", amount: float = 50_000, years: int = 20) -> None:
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


if __name__ == "__main__":
    args = sys.argv[1:]
    _demo(args[0] if args else "EQUITY_MUTUAL_FUND", float(args[1]) if len(args) > 1 else 50_000,
          int(args[2]) if len(args) > 2 else 20)
