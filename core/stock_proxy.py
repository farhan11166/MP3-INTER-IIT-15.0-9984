"""Project an individual stock through its Fama-French industry.

Pipeline (every step is plain arithmetic, no ML):

  ticker -> data/ticker_industry49.csv -> one of the 49 industries
         -> that industry's monthly value-weighted returns in data/49_Industry_Portfolios.csv
         -> OLS regression on the factors  R_i - RF = a + b_m (Mkt-RF) [+ b_s SMB + b_h HML] + e
         -> a forecast that uses the loadings for EXPLICIT_YEARS years, then merges into the S&P 500.

Which factors are used depends on what is in data/:
  * 49_Industry_Portfolios.csv holds industry returns, firm counts, average firm size and BE/ME. It does
    NOT hold Mkt-RF, SMB, HML or RF.
  * The market factor is therefore built from that file: the cap-weighted average of the industries'
    returns, weights = firms x average size of the month before. This is a total-return market proxy.
  * If data/F-F_Research_Data_Factors.csv or ff_factors.csv (the Fama-French 3-factor monthly file, percent, Date as YYYYMM) exists, it is
    used instead: Mkt-RF, SMB, HML and RF. Then the regression is the full three-factor one.
  Without a factor file there is no RF, so the regression runs on raw returns and alpha includes (1-b)RF.

What the forecast does (months counted from today, lam = blend weight):
  lam = 1 for the first EXPLICIT_YEARS years, falls straight-line to 0 over the next MERGE_YEARS, then 0.
  beta_t  = 1 + lam (b_m - 1)       market loading merges to 1, the S&P 500
  alpha_t = lam w a                 alpha merges to 0; w = ALPHA_WEIGHT (0: stored, not used)
  tilt_t  = lam (b_s E[SMB] + b_h E[HML])      only with a factor file
  stock step = S&P step + (beta_t - 1)(S&P step - normal) + w (alpha_t + (beta_t - 1) ERP + tilt_t)
               + concentration noise
  The concentration noise (annual volatility CONCENTRATION_VOL, plus the regression's own residual
  volatility) is added for the WHOLE forecast. It is not faded.

Check one ticker:   python -m core.stock_proxy AAPL
"""
from __future__ import annotations

import calendar
import csv
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
INDUSTRY_CSV = DATA_DIR / "49_Industry_Portfolios.csv"
MAP_CSV = DATA_DIR / "ticker_industry49.csv"
def _factor_path() -> Path:
    if os.environ.get("LPL_FACTOR_CSV"):
        return Path(os.environ["LPL_FACTOR_CSV"])
    for name in ("F-F_Research_Data_Factors.csv", "ff_factors.csv"):  # French's own file name first
        if (DATA_DIR / name).exists():
            return DATA_DIR / name
    return DATA_DIR / "F-F_Research_Data_Factors.csv"


FACTOR_CSV = _factor_path()

EXPLICIT_YEARS = 5  # years the stock keeps its own regression-based drift
MERGE_YEARS = 5  # years over which it then merges into the S&P 500 (assumption: the brief says "dynamically")
CONCENTRATION_VOL = 0.20  # annual idiosyncratic volatility added on top of the industry (assumption)
ALPHA_WEIGHT = 0.0  # share of the fitted alpha the forecast uses. Alpha is stored either way. Tested out of
# sample (49 industries, 16 cut-offs 1975-2021, next-5-year return): error 0.766 %/month at 0, 0.857 at 1.
# Concentration volatility by company size (assumptions, chosen by the advisor on the page).
SIZE_VOL = {"large": 0.20, "mid": 0.30, "small": 0.40}
WINDOW_MONTHS = 240  # regression window: the latest 20 years (assumption)
MIN_OBS = 60
MISSING = -99.0  # French's missing-data codes are -99.99 and -999
TITLE_VW = "Average Value Weighted Returns -- Monthly"
FACTOR_COLUMNS = ("Mkt-RF", "SMB", "HML", "RF")


# ----------------------------- ticker -> industry ----------------------------
def normalise_ticker(text: str) -> str:
    """Upper case, trimmed, share-class dots and slashes written the SEC way: 'brk.b' -> 'BRK-B'."""
    return re.sub(r"[.\s/]+", "-", str(text or "").strip().upper()).strip("-")


@dataclass(frozen=True)
class Resolution:
    ticker: str  # normalised
    status: str  # mapped | not_found | no_sic | sic_not_in_49
    name: str = ""
    cik: str = ""
    sic: str = ""
    sic_description: str = ""
    industry_no: int | None = None
    industry_tag: str = ""
    industry_name: str = ""
    csv_column: str = ""  # header exactly as in 49_Industry_Portfolios.csv
    exchange: str = ""
    note: str = ""

    @property
    def usable(self) -> bool:
        return self.status in ("mapped", "manual")


@lru_cache(maxsize=4)
def _map_rows(path: str, stamp: float) -> dict[str, dict]:
    with open(path, newline="", encoding="utf-8-sig") as stream:
        return {row["ticker"]: row for row in csv.DictReader(stream)}


def resolve(ticker: str, path: Path | str = MAP_CSV) -> Resolution:
    """Stage 1-4: the industry for a ticker, or why there is none."""
    path = Path(path)
    key = normalise_ticker(ticker)
    if not key:
        return Resolution("", "not_found", note="no ticker given")
    if not path.exists():
        raise ValueError(f"{path.name} not found; build it with: python -m core.industry_map")
    rows = _map_rows(str(path), path.stat().st_mtime)
    row = rows.get(key)
    if row is None:
        return Resolution(key, "not_found", note="not in the ticker file: delisted, a typo, a fund or not a US listing")
    return Resolution(
        key, row["status"], row["name"], row["cik"], row["sic"], row["sic_description"],
        int(row["industry_no"]) if row["industry_no"] else None, row["industry_tag"], row["industry_name"],
        row["csv_column"], row["exchange"], row["note"])


@lru_cache(maxsize=1)
def _industry_names(stamp: float) -> tuple[tuple[str, str, str], ...]:
    """(tag, name, padded csv column) for the 49 industries, in order."""
    from .industry_map import SIC_TXT, parse_definitions, read_return_columns
    industries, _ = parse_definitions(SIC_TXT.read_text(encoding="utf-8", errors="replace"))
    columns = read_return_columns(INDUSTRY_CSV)
    return tuple((industries[n].tag, industries[n].name, columns[n - 1]) for n in sorted(industries))


def industry_choices() -> list[tuple[str, str]]:
    """(tag, name) of the 49 industries, for a dropdown."""
    return [(tag, name) for tag, name, _ in _industry_names(INDUSTRY_CSV.stat().st_mtime)]


def resolve_with(ticker: str | None, industry: str | None = None) -> Resolution:
    """The ticker's own industry, or the advisor's pick, which wins when given (also for a stock with no ticker)."""
    if not (industry or "").strip():
        return resolve(ticker or "")
    tag = industry.strip().lower()
    found = next(((t, n, c) for t, n, c in _industry_names(INDUSTRY_CSV.stat().st_mtime) if t.lower() == tag), None)
    if found is None:
        raise ValueError(f"unknown industry {industry!r}; choose one of {[t for t, _, _ in _industry_names(INDUSTRY_CSV.stat().st_mtime)]}")
    base = resolve(ticker) if (ticker or "").strip() else Resolution(normalise_ticker(ticker or ""), "")
    return Resolution(base.ticker, "manual", base.name, base.cik, base.sic, base.sic_description, None,
                      found[0], found[1], found[2], base.exchange, "industry chosen by the advisor")


# ----------------------------- the 49-industry file -------------------------
@dataclass(frozen=True)
class Table:
    months: list[str]  # 'YYYY-MM'
    columns: list[str]  # headers exactly as written
    values: np.ndarray  # (months, columns), missing codes already NaN


def read_tables(path: Path | str = INDUSTRY_CSV) -> dict[str, Table]:
    """Every monthly table in the file, by its title. The first table has no title: it is value-weighted."""
    tables: dict[str, Table] = {}
    title, header, body = "", None, []

    def close():
        nonlocal header, body, title
        if header is not None and body:
            name = title.strip() or (TITLE_VW if not tables else "")
            ids = [r[0].strip() for r in body]
            if name and all(len(i) == 6 for i in ids):  # monthly tables only; annual ones have 4-digit ids
                vals = np.array([[float(c) if c.strip() else np.nan for c in r[1:len(header) + 1]] for r in body])
                vals[vals <= MISSING] = np.nan
                tables[name] = Table([f"{i[:4]}-{i[4:]}" for i in ids], header, vals)
        header, body, title = None, [], ""

    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.reader(stream):
            first = (row[0] if row else "").strip()
            if not any(c.strip() for c in row):
                close()
            elif len(row) > 1 and row[1].strip() == "Agric":
                header = row[1:50]
            elif header is not None and first.isdigit():
                body.append(row)
            elif header is None and len(row) >= 1:
                title = first if first != "id" else ""
        close()
    return tables


@dataclass(frozen=True)
class Universe:
    months: list[str]
    columns: list[str]
    returns: np.ndarray  # monthly simple returns, decimal, NaN where an industry is empty
    market: np.ndarray  # cap-weighted market total return, decimal


def load_universe(path: Path | str = INDUSTRY_CSV) -> Universe:
    tables = read_tables(path)
    for need in (TITLE_VW, "Number of Firms in Portfolios", "Average Firm Size"):
        if need not in tables:
            raise ValueError(f"{Path(path).name}: table {need!r} not found; found {sorted(tables)}")
    vw, firms, size = tables[TITLE_VW], tables["Number of Firms in Portfolios"], tables["Average Firm Size"]
    if not (vw.months == firms.months == size.months):
        raise ValueError(f"{Path(path).name}: the return, firm-count and size tables cover different months")
    cap = np.nan_to_num(firms.values * size.values)  # market value of each industry, same month
    lagged = np.vstack([np.full((1, cap.shape[1]), np.nan), cap[:-1]])  # weight by last month's value
    market = np.full(len(vw.months), np.nan)
    ret = vw.values / 100.0
    for t in range(1, len(market)):
        w = lagged[t]
        ok = ~np.isnan(ret[t]) & (w > 0)
        if ok.any():
            market[t] = np.sum(w[ok] * ret[t][ok]) / np.sum(w[ok])
    return Universe(vw.months, vw.columns, ret, market)


@lru_cache(maxsize=2)
def _cached_universe(stamp: float) -> Universe:
    return load_universe()


def industry_prices(ticker: str | None, start: date, end: date,
                    industry: str | None = None) -> tuple[dict[date, float], str] | None:
    """Weekday price index (1.0 at the start) of the ticker's industry, and its tag, for the backtest.

    Monthly returns are spread over the days of each month in log space, so month-ends match the data.
    Covers only the part of [start, end] the data reaches. None if the ticker has no usable industry.
    """
    res = resolve_with(ticker, industry)
    if not res.usable or not INDUSTRY_CSV.exists():
        return None
    u = _cached_universe(INDUSTRY_CSV.stat().st_mtime)
    ret = u.returns[:, [c.strip() for c in u.columns].index(res.csv_column.strip())]
    ends = [date(int(m[:4]), int(m[5:]), calendar.monthrange(int(m[:4]), int(m[5:]))[1]) for m in u.months]
    first = date(ends[0].year, ends[0].month, 1) - timedelta(days=1)  # the month before the data starts
    nodes = np.array([first.toordinal()] + [d.toordinal() for d in ends])
    level = np.concatenate([[0.0], np.cumsum(np.log1p(np.nan_to_num(ret)))])
    days = [d for d in (start + timedelta(i) for i in range((min(end, ends[-1]) - max(start, first)).days + 1))
            if d.weekday() < 5 and d >= first]
    if len(days) < 2 or np.isnan(ret[(nodes[1:] >= days[0].toordinal()) & (nodes[:-1] <= days[-1].toordinal())]).any():
        return None  # no overlap with the data, or an industry with no firms inside the window
    values = np.exp(np.interp([d.toordinal() for d in days], nodes, level))
    return {d: float(v / values[0]) for d, v in zip(days, values)}, res.industry_tag


def load_factors(path: Path | str = FACTOR_CSV) -> dict[str, np.ndarray] | None:
    """Mkt-RF, SMB, HML, RF (decimal) by month from a Fama-French factor file, or None if there is no file.

    Reads rows whose first cell is a 6-digit YYYYMM, under a header that names Mkt-RF, SMB, HML and RF,
    so the raw French download (with its text preamble and annual table) works as it is.
    """
    path = Path(path)
    if not path.exists():
        return None
    out: dict[str, dict[str, float]] = {c: {} for c in FACTOR_COLUMNS}
    header = None
    with open(path, newline="", encoding="utf-8-sig") as stream:
        for row in csv.reader(stream):
            cells = [c.strip() for c in row]
            if all(c in cells for c in FACTOR_COLUMNS):
                header = {c: cells.index(c) for c in FACTOR_COLUMNS}
            elif header and cells and re.fullmatch(r"\d{6}", cells[0]):
                month = f"{cells[0][:4]}-{cells[0][4:]}"
                for c, i in header.items():
                    try:
                        value = float(cells[i])
                    except (ValueError, IndexError):
                        raise ValueError(f"{path.name}: {cells[0]} {c} is not a number") from None
                    out[c][month] = np.nan if value <= MISSING else value / 100.0
    if header is None:
        raise ValueError(f"{path.name}: no header naming {', '.join(FACTOR_COLUMNS)}")
    months = sorted(out["Mkt-RF"])
    if not months:
        raise ValueError(f"{path.name}: no monthly rows")
    return {"months": months, **{c: np.array([out[c].get(m, np.nan) for m in months]) for c in FACTOR_COLUMNS}}


# ----------------------------- regression -----------------------------------
@dataclass(frozen=True)
class Fit:
    industry: str
    factors: tuple[str, ...]  # regressors used, e.g. ('Mkt',) or ('Mkt-RF', 'SMB', 'HML')
    alpha_monthly: float
    betas: dict[str, float]
    r2: float
    resid_vol_monthly: float
    n: int
    start: str
    end: str
    factor_means: dict[str, float]  # long-run monthly mean of each non-market factor
    excess: bool  # True: returns were measured over RF
    stderr: dict[str, float] = field(default_factory=dict)
    source: str = ""

    @property
    def alpha_annual(self) -> float:
        return float(self.alpha_monthly * 12)

    @property
    def beta_market(self) -> float:
        return float(self.betas[self.factors[0]])


def _ols(y: np.ndarray, x: np.ndarray):
    design = np.column_stack([np.ones(len(y)), x])
    coef, *_ = np.linalg.lstsq(design, y, rcond=None)
    resid = y - design @ coef
    dof = len(y) - design.shape[1]
    sigma2 = float(resid @ resid / dof)
    cov = sigma2 * np.linalg.inv(design.T @ design)
    total = float(((y - y.mean()) ** 2).sum())
    return coef, np.sqrt(np.diag(cov)), 1 - float(resid @ resid) / total if total > 0 else 0.0, np.sqrt(sigma2)


def fit_industry(column: str, universe: Universe | None = None, factors: dict | None = "auto",
                 window: int = WINDOW_MONTHS) -> Fit:
    """Regress one industry's returns on the factors over the latest `window` months."""
    universe = universe or _cached_universe(INDUSTRY_CSV.stat().st_mtime)
    if factors == "auto":
        factors = load_factors()
    names = [c.strip() for c in universe.columns]
    if column.strip() not in names:
        raise ValueError(f"industry column {column!r} is not in the returns file")
    y_all = universe.returns[:, names.index(column.strip())]
    index = {m: i for i, m in enumerate(universe.months)}
    if factors is None:
        regressors, y, x = ("Mkt",), y_all, universe.market[:, None]
        months, excess, source = universe.months, False, "market built from the 49 industries (no factor file)"
        means: dict[str, float] = {}
    else:
        common = [m for m in factors["months"] if m in index]
        fi = {m: i for i, m in enumerate(factors["months"])}
        rf = np.array([factors["RF"][fi[m]] for m in common])
        y = np.array([y_all[index[m]] for m in common]) - rf
        x = np.column_stack([[factors[c][fi[m]] for m in common] for c in ("Mkt-RF", "SMB", "HML")])
        regressors, months, excess = ("Mkt-RF", "SMB", "HML"), common, True
        means = {c: float(np.nanmean(factors[c])) for c in ("SMB", "HML")}
        source = "Fama-French 3-factor file"
    ok = ~np.isnan(y) & ~np.isnan(x).any(axis=1)
    pos = np.flatnonzero(ok)[-window:]
    if len(pos) < MIN_OBS:
        raise ValueError(f"only {len(pos)} usable months for {column.strip()}; at least {MIN_OBS} are needed")
    coef, se, r2, sigma = _ols(y[pos], x[pos])
    betas = dict(zip(regressors, (float(b) for b in coef[1:])))
    stderr = {"alpha": float(se[0]), **dict(zip(regressors, (float(s) for s in se[1:])))}
    return Fit(column.strip(), regressors, float(coef[0]), betas, float(r2), float(sigma), len(pos),
               months[pos[0]], months[pos[-1]], means, excess, stderr, source)


# ----------------------------- the forecast ---------------------------------
@dataclass(frozen=True)
class StockProxy:
    """Everything the projection needs to simulate one stock, plus what to show the advisor."""

    resolution: Resolution
    fit: Fit
    concentration_vol: float = CONCENTRATION_VOL
    explicit_years: int = EXPLICIT_YEARS
    merge_years: int = MERGE_YEARS
    alpha_weight: float = ALPHA_WEIGHT
    size: str = ""

    def blend(self, month: np.ndarray) -> np.ndarray:
        """lam at each elapsed month: 1 through the explicit period, then straight down to 0."""
        start = self.explicit_years * 12
        span = max(self.merge_years * 12, 1)
        return np.clip(1 - (np.asarray(month, float) - start) / span, 0.0, 1.0)

    def describe(self) -> dict:
        f = self.fit
        return {
            "ticker": self.resolution.ticker, "name": self.resolution.name, "sic": self.resolution.sic,
            "industry": f"{self.resolution.industry_tag} ({self.resolution.industry_name})",
            "regression": {"factors": list(f.factors), "betas": f.betas, "alpha_annual": f.alpha_annual,
                           "r2": f.r2, "resid_vol_annual": f.resid_vol_monthly * np.sqrt(12), "months": f.n,
                           "window": f"{f.start} to {f.end}", "source": f.source},
            "concentration_vol": self.concentration_vol, "explicit_years": self.explicit_years,
            "merge_years": self.merge_years, "alpha_weight": self.alpha_weight, "size": self.size}


def build_proxy(ticker: str | None, *, industry: str | None = None, size: str | None = None, universe: Universe | None = None, factors="auto", window: int = WINDOW_MONTHS,
                concentration_vol: float = CONCENTRATION_VOL, explicit_years: int = EXPLICIT_YEARS,
                merge_years: int = MERGE_YEARS, alpha_weight: float = ALPHA_WEIGHT, map_path: Path | str = MAP_CSV) -> StockProxy:
    """Resolve the ticker and fit its industry. Raises ValueError with the reason if either fails."""
    if concentration_vol < 0 or explicit_years < 0 or merge_years < 0:
        raise ValueError("concentration_vol, explicit_years and merge_years cannot be negative")
    if size and size not in SIZE_VOL:
        raise ValueError(f"size must be one of {sorted(SIZE_VOL)}")
    res = resolve_with(ticker, industry) if (industry or "").strip() else resolve(ticker or "", map_path)
    if not res.usable:
        raise ValueError(f"{res.ticker or ticker!r}: {res.status}" + (f" ({res.note})" if res.note else ""))
    fit = fit_industry(res.csv_column, universe, factors, window)
    return StockProxy(res, fit, SIZE_VOL[size] if size else concentration_vol, explicit_years, merge_years,
                      alpha_weight, size or "")


def stock_log_steps(proxy: StockProxy, eq: np.ndarray, weights: np.ndarray, normal_monthly: float,
                    risk_free: float, rng: np.random.Generator | None) -> np.ndarray:
    """Monthly log steps of the stock, shape of `eq` (paths, steps), from the S&P steps `eq`.

    weights   months covered by each step (the first may be a partial month)
    normal_monthly   the S&P log step that counts as "no shock"
    risk_free  annual rate used for the equity risk premium
    rng        None for no noise (fixed, replay and stress methods)
    """
    fit = proxy.fit
    end_month = np.cumsum(weights)
    lam = proxy.blend(end_month - weights / 2)  # blend at the middle of each step
    beta = 1 + lam * (fit.beta_market - 1)
    erp = normal_monthly - np.log1p(risk_free) / 12  # S&P drift over cash, per month
    tilt = lam * sum(fit.betas[c] * fit.factor_means.get(c, 0.0) for c in fit.factors[1:])
    drift = weights * (lam * fit.alpha_monthly * proxy.alpha_weight + (beta - 1) * erp + tilt)
    steps = eq + (beta - 1) * (eq - weights * normal_monthly) + drift
    if rng is not None:
        sd = np.sqrt(fit.resid_vol_monthly ** 2 + proxy.concentration_vol ** 2 / 12)
        steps = steps + np.sqrt(weights) * sd * rng.standard_normal(eq.shape)
    return steps


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: python -m core.stock_proxy TICKER [TICKER ...]")
        return 2
    factors = load_factors()
    print("factors:", "Fama-French file" if factors else "none: market built from the 49 industries")
    universe = load_universe()
    status = 0
    for t in argv:
        res = resolve(t)
        if not res.usable:
            print(f"{res.ticker or t}: {res.status}. {res.note}")
            status = 1
            continue
        try:
            f = fit_industry(res.csv_column, universe, factors)
        except ValueError as error:
            print(f"{res.ticker}: {error}")
            status = 1
            continue
        betas = ", ".join(f"{k} {v:.2f}" for k, v in f.betas.items())
        print(f"{res.ticker} {res.name}: SIC {res.sic} -> {res.industry_tag} ({res.industry_name}); "
              f"{betas}; alpha {f.alpha_annual:+.1%}/yr (t {f.alpha_monthly / f.stderr['alpha']:+.1f}); "
              f"R2 {f.r2:.2f}; {f.n} months {f.start} to {f.end}")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
