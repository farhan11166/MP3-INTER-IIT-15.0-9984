"""Backtest a CI -> PI switch on the SEC mutual fund / ETF archive.

The CI and PI come from the same JSON the projection uses (default: projections/new/sample_input.json), or from
the intake form the app posts (current_holdings / proposed_options). The switch is made with the projection's
own day-1 code (build_portfolio and run in projections/new/projection.py), so exit fees, surrender charges,
purchase fees and day-1 taxes match the projection. Day-1 tax is paid from the portfolio, taxable money first.

After the switch, mutual fund and ETF holdings grow with the fund's real reported total returns:
  * every year end from SEC prospectus calendar-year returns (mfrr), 10 years by default;
  * every month end from SEC Form N-PORT share-class returns (late 2019 onward).
Other holdings (annuities, real estate, crypto, bonds, gold, cash) have no fund data and grow at the
projection's scenario rate (Base by default).

Run from the repository root:
    python "backtest/mutual funds & ETF/backtest.py"
    python "backtest/mutual funds & ETF/backtest.py" --input data/sample_inputs/p102_mid_career.json --ticker h1=VOO
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "projections" / "new")]  # the repo's `backtest` package, then projection

from assets import Position, grow, scenario_rate  # noqa: E402
from backtest.contracts import AssetRequest, HistoryUnavailable, month_end  # noqa: E402
from backtest.engine import cagr, max_drawdown  # noqa: E402
from backtest.providers.funds.provider import FundProvider  # noqa: E402
from projection import build_portfolio, run  # noqa: E402

SEC_DATA = Path(r"D:/Documents & Studies/BTech/IITM 15.0/Mutual Funds data")
SAMPLE = ROOT / "projections" / "new" / "sample_input.json"
# sample_input.json names its funds but gives no tickers; these are the closest share classes in the archive.
SAMPLE_TICKERS = {"h1": "VFIAX", "h3": "VOO", "p1": "RYOCX", "p3": "VOO"}
FUNDS = ("MUTUAL_FUND", "ETF")
NOT_FUNDS = {"SP500"}  # intake index proxies that are not share classes


def load(path: Path, overrides: dict):
    """(client, CI holdings, {option name: PI holdings}, scenarios, {holding id: ticker})."""
    data = json.loads(path.read_text(encoding="utf-8"))
    tickers = dict(SAMPLE_TICKERS) if path.resolve() == SAMPLE.resolve() else {}
    if "current_holdings" in data:  # intake form -> projection input, exactly as /api/compare_intake does
        from server.compare_intake import DEFAULT_SCENARIOS, convert
        client, current, options = convert(data)
        scenarios = DEFAULT_SCENARIOS
        for n, row in enumerate(data["current_holdings"], 1):
            tickers[row.get("holding_id") or f"h{n}"] = row.get("ticker")
        for name, option in zip(options, data.get("proposed_options") or []):
            for n, row in enumerate(option.get("holdings") or [], 1):
                tickers[f"{name[:12]}-new{n}"] = row.get("ticker")
    else:
        client, scenarios = data["client"], data["scenarios"]
        for row in data["current_portfolio"] + data["proposed_portfolio"]:
            if row.get("ticker"):
                tickers[row["id"]] = row["ticker"]
        strip = lambda rows: [{k: v for k, v in r.items() if k != "ticker"} for r in rows]  # noqa: E731
        current, options = strip(data["current_portfolio"]), {"PI": strip(data["proposed_portfolio"])}
    tickers.update(overrides)
    for plan in options.values():  # a kept holding keeps its fund
        for row in plan:
            if row.get("keep") and row["id"] not in overrides:
                tickers[row["id"]] = tickers.get(row["keep"])
    return client, current, options, scenarios, tickers


def pay(positions, amount):
    """Take day-1 tax from the portfolio: taxable liquid holdings first, then all liquid holdings, pro rata."""
    for group in ([p for p in positions if p.liquid and p.pool == "TAXABLE"], [p for p in positions if p.liquid]):
        total = sum(p.value for p in group)
        paid = min(amount, total)
        for p in group:
            p.basis *= 1 - paid / total if total else 1
            p.value *= 1 - paid / total if total else 1
        amount -= paid


class Rates:
    """Growth factor of each holding for each period."""

    def __init__(self, provider, tickers, scenario):
        self.provider, self.tickers, self.scenario, self.cache = provider, tickers, scenario, {}

    def fund(self, ticker, kind, start, end, frequency):
        key = (ticker, start, end, frequency)
        if key not in self.cache:
            for k in (kind, "ETF" if kind == "MUTUAL_FUND" else "MUTUAL_FUND"):  # trust the archive's fund type
                try:
                    pts = self.provider.history(AssetRequest(k, ticker), start, end, frequency).points
                    break
                except HistoryUnavailable as error:
                    if error.code != "wrong_fund_type":
                        raise
            self.cache[key] = {d: v / pts[i - 1][1] for i, (d, v) in enumerate(pts) if i}
        return self.cache[key]

    def source(self, p):
        ticker = self.tickers.get(p.spec["id"])
        if p.kind in FUNDS:
            if not ticker or ticker.upper() in NOT_FUNDS:
                raise SystemExit(f"{p.spec['id']} ({p.spec.get('name') or p.kind}) needs a fund ticker: "
                                 f"--ticker {p.spec['id']}=TICKER")
            return ticker.upper()
        return None

    def factors(self, p, start, end, frequency):
        ticker = self.source(p)
        if ticker:
            fee = p.spec["advisory_fee"] / (1 if frequency == "annual" else 12)  # fund expenses are in the NAV
            return {d: f * (1 - fee) for d, f in self.fund(ticker, p.kind, start, end, frequency).items()}
        unit = Position(dict(p.spec), 1.0, 1.0, p.contract_year)
        grow(unit, scenario_rate(p.spec, self.scenario), gross=False)  # the projection's own yearly formula
        return defaultdict(lambda: unit.value if frequency == "annual" else unit.value ** (1 / 12))


def after_tax(p, value, income_tax, gain_tax):
    """Value if cashed out: Traditional IRA fully taxed, taxable and contract gains taxed, Roth tax-free."""
    if not p.liquid:
        return 0.0
    if p.pool == "TRAD_IRA":
        return value * (1 - income_tax)
    if p.pool == "ROTH_IRA":
        return value
    return value - max(0.0, value - p.basis) * (gain_tax if p.pool == "TAXABLE" else income_tax)


def replay(positions, rates, start, end, frequency, taxes):
    """[(day, market value, after-tax value)] at the start and at every common period end."""
    facs = [rates.factors(p, start, end, frequency) for p in positions]
    fund_days = [set(f) for f in facs if not isinstance(f, defaultdict)]
    if fund_days:
        days = sorted(set.intersection(*fund_days))
    elif frequency == "annual":
        days = [date(y, 12, 31) for y in range(start.year + 1, end.year + 1)]
    else:
        days, d = [], start
        while (d := month_end(date(d.year + d.month // 12, d.month % 12 + 1, 1))) <= end:
            days.append(d)
    values = [p.value for p in positions]
    rows = []
    for day in [start, *days]:
        if day != start:
            values = [v * f[day] for v, f in zip(values, facs)]
        rows.append((day, sum(v for p, v in zip(positions, values) if p.liquid),
                     sum(after_tax(p, v, *taxes) for p, v in zip(positions, values))))
    return rows


def summary(ci, pi, unit):
    days = [r[0] for r in ci]
    for name, rows in (("CI", ci), ("PI", pi)):
        vals = [r[1] for r in rows]
        worst = min(b / a - 1 for a, b in zip(vals, vals[1:]))
        print(f"  {name}: value {vals[-1]:,.0f}  after tax {rows[-1][2]:,.0f}  CAGR {cagr(days, vals):.2%}  "
              f"max drawdown {max_drawdown(vals):.2%}  worst {unit} {worst:.2%}")
    ahead = sum(p[2] > c[2] for c, p in zip(ci[1:], pi[1:]))
    print(f"  PI ahead of CI after tax at {ahead} of {len(days) - 1} {unit} ends")


def describe(label, positions, rates):
    print(f"  {label}:")
    for p in positions:
        if p.value > 0.5:
            print(f"    {p.spec['id']:<16}{(p.spec.get('name') or p.kind)[:34]:<36}{p.pool:<10}{p.value:>12,.0f}"
                  f"   {rates.source(p) or 'projection rate'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=Path, default=SAMPLE, help="projection input or intake form JSON")
    ap.add_argument("--ticker", action="append", default=[], metavar="ID=TICKER",
                    help="fund for a holding id (repeatable); overrides the JSON")
    ap.add_argument("--scenario", default="Base", help="projection scenario for holdings without fund data")
    ap.add_argument("--start", type=date.fromisoformat, default=date(2015, 12, 31), help="switch date (Dec 31)")
    ap.add_argument("--end", type=date.fromisoformat, default=date(2025, 12, 31), help="last date (Dec 31)")
    ap.add_argument("--income-tax", type=float, default=0.24, help="rate on Traditional IRA / annuity gains cashed out")
    ap.add_argument("--gain-tax", type=float, default=0.15, help="rate on taxable gains cashed out")
    ap.add_argument("--data", type=Path, default=SEC_DATA, help="SEC mutual fund / ETF data folder")
    a = ap.parse_args()

    client, current, options, scenarios, tickers = load(a.input, dict(t.split("=", 1) for t in a.ticker))
    scenario = next((s for s in scenarios if s.get("name") == a.scenario), scenarios[0])
    provider = FundProvider(ROOT / "data")
    provider.root = a.data  # the SEC archive lives outside the repo
    rates, taxes, age = Rates(provider, tickers, scenario), (a.income_tax, a.gain_tax), int(client["current_age"])
    m_start = max(a.start, date(2019, 12, 31))  # N-PORT monthly returns start in late 2019
    print(f"Input {a.input}  |  switch {a.start}  |  non-fund holdings: {scenario.get('name')} scenario rate  |  "
          f"cash-out tax: income {a.income_tax:.0%}, gains {a.gain_tax:.0%}")

    for name, plan in options.items():
        ci, _ = build_portfolio(current, None, age, gross=False)
        pi, day1 = build_portfolio(current, plan, age, gross=False)
        charges = run(client, current, plan, [scenario])["scenarios"][0]["strategies"]["PI"]["day1_charges"]
        pay(pi, charges.get("tax_total", 0.0))
        print(f"\n=== {name} ===")
        describe("CI", ci, rates)
        describe("PI after day 1", pi, rates)
        print(f"  Day-1 costs (projection): exit/surrender {charges['exit_and_surrender']:,.0f}, purchase fees "
              f"{charges['purchase_fees']:,.0f}, tax {charges.get('tax_total', 0.0):,.0f}")
        for note in day1.notes:
            print(f"  Note: {note}")

        # A) Switch on the start date, every year end (prospectus calendar-year returns).
        try:
            ci_y = replay(ci, rates, a.start, a.end, "annual", taxes)
            pi_y = replay(pi, rates, a.start, a.end, "annual", taxes)
        except HistoryUnavailable as error:
            print(f"  Yearly backtest unavailable: {error}")
            continue
        print(f"\n  A. Switch on {a.start}, value at each year end")
        print(f"  {'date':<12}{'CI':>12}{'PI':>12}{'PI - CI':>11}{'CI after tax':>15}{'PI after tax':>15}{'PI - CI':>11}")
        for (d, cv, ct), (_, pv, pt) in zip(ci_y, pi_y):
            print(f"  {d.isoformat():<12}{cv:>12,.0f}{pv:>12,.0f}{pv - cv:>+11,.0f}{ct:>15,.0f}{pt:>15,.0f}{pt - ct:>+11,.0f}")
        summary(ci_y, pi_y, "year")

        # B) The same switch made at a later year end, valued on the end date.
        print(f"\n  B. Switch made at a later year end, value on {a.end} after tax")
        print(f"  {'switch on':<12}{'CI':>12}{'PI':>12}{'PI - CI':>11}")
        for d, *_ in ci_y[:-1]:
            c, p = replay(ci, rates, d, a.end, "annual", taxes)[-1][2], replay(pi, rates, d, a.end, "annual", taxes)[-1][2]
            print(f"  {d.isoformat():<12}{c:>12,.0f}{p:>12,.0f}{p - c:>+11,.0f}")

        # C) Every month end where N-PORT reports class returns.
        try:
            print(f"\n  C. Switch on {m_start}, every month end (Form N-PORT returns)")
            summary(replay(ci, rates, m_start, a.end, None, taxes), replay(pi, rates, m_start, a.end, None, taxes),
                    "month")
        except HistoryUnavailable as error:
            print(f"  Monthly backtest unavailable: {error}")


if __name__ == "__main__":
    main()
