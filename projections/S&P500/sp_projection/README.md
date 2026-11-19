# sp_projection — S&P 500 (and multi-asset) block-bootstrap projection

Projects index levels N years ahead by resampling historical **monthly log returns** with a
stationary block bootstrap (Politis & Romano 1994), shifting the drift to a scenario target and
applying an **exact-median** correction so the median CAGR at the horizon equals the target.
It is a range of outcomes, not a forecast.

## Install and run

```
pip install -r requirements.txt                       # from the repository root

# from the repository root (the old entry point still works)
python "projections/S&P500/S&P_projection.py" --csv "data/S&P_500_Historical_Data.csv"

# or from projections/S&P500/
python -m sp_projection --csv "../../data/S&P_500_Historical_Data.csv" --horizon-years 30 --seed 7

python -m pytest "projections/S&P500/tests"                        # this package's tests
```

Useful flags (all optional except `--csv`; `python -m sp_projection --help` lists them):

| flag | meaning |
|---|---|
| `--config file.json` | JSON merged over the defaults in `config.py` (scenarios, assets, portfolio, ...) |
| `--out-dir DIR` | output folder (default `projections/S&P500/outputs`) |
| `--horizon-years N` | projection horizon; reporting horizons are every 5 years plus N |
| `--mean-block M` / `auto` | mean block length in months; `auto` = arch's recommendation |
| `--tr-csv FILE` + `--dividend-source TEXT --dividend-accessed DATE` | total-return index for dividends |
| `--target-basis price\|total` | whether scenario targets are price or total-return CAGRs |
| `--block-comparison` | Task 2 comparison of block lengths 12/24/36/arch over 5 seeds |
| `--calendar-backend` | `auto`, `exchange_calendars`, `pandas_market_calendars`, `fallback` |
| `--no-plots`, `--no-calibration` | skip charts / the walk-forward PIT check |

Sourced scenario alternative: `--config projections/S&P500/sp_projection/scenarios_recommended.json`.

## Method, step by step

1. **Months.** Last close of each calendar month. The last month is dropped only if an NYSE
   session remains after the last data date in that month (`trading_calendar.py`; exchange_calendars
   XNYS if installed, else pandas_market_calendars, else weekdays minus regular NYSE holidays).
   The first month is measured from the first daily close and is kept only if the series starts on
   the month's first session.
2. **Drift shift.** Returns are demeaned and given the target monthly log drift ln(1+g)/12
   (minus the mean dividend return when targets are total-return CAGRs).
3. **Bootstrap.** One set of stationary-bootstrap month indices is drawn and used for every asset
   and for price and dividend, so cross-asset correlation and price/dividend timing are preserved.
4. **Parameter uncertainty** (on by default): each path gets a drift offset ~ N(0, SE), SE =
   monthly sd / sqrt(months), correlated across assets.
5. **Exact median.** A constant per-step shift makes the median summed log return on the chosen
   basis equal n_months × ln(1+g)/12. With an odd number of paths the median CAGR equals the target
   to rounding; with an even number (default 10,000) the median averages two paths and differs by
   < 1e-6 (tested).

## Outputs (all CSVs state `target_basis`; projections also state `return_basis` and `dividend_source`)

| file | content |
|---|---|
| `projection_percentiles.csv` | per asset, basis, scenario, reporting horizon: p5-p95 levels, CAGR p5/p50/p95, P(below start), median max drawdown, 95th-pct worst drawdown |
| `<asset>_future_prices*.csv`, `<asset>_future_paths_<scenario>.csv` | monthly percentile paths (long / wide / median-wide) and 200 individual paths |
| `<asset>_future_totalreturn*.csv` | same on a total-return basis (only with a total-return CSV) |
| `scenarios.csv` | every scenario's targets and **source** |
| `historical_cagr_distribution.csv` | rolling 10/20-year (configurable) CAGR distribution + full sample |
| `block_length_arch.csv` | arch optimal block lengths (returns, squared, absolute) |
| `block_length_comparison*.csv`, `block_length_crosscheck_arch.csv`, `block_length_control_shuffled.csv`, `fig7_block_length_comparison.png` | Task 2 (with `--block-comparison`) |
| `calibration_check.csv`, `fig6_calibration_pit.png` | walk-forward 10-year PIT calibration |
| `sample_info.csv`, `correlation_check.csv`, `portfolio_*.csv`, `fig8_portfolio_fan.png` | multi-asset runs only |
| `dividend_history.csv` | monthly price / dividend / total log returns (only with a total-return CSV) |
| `fig1`-`fig5` | history/drawdown, risk profile, rolling CAGR, fan charts, terminal distribution |

## Several assets

Put the assets in a config file (first = S&P 500). Each has its own CSV and column names; the
sample is the months all of them share (shorter histories truncate it; the common start is printed
and written to `sample_info.csv`). Scenario targets per asset go in `targets`:

```json
{
  "assets": [
    {"key": "sp500", "name": "S&P 500", "csv": "data/S&P_500_Historical_Data.csv"},
    {"key": "bonds", "name": "US bonds", "csv": "PATH/TO/YOUR_BOND_INDEX.csv",
     "date_col": "Date", "price_col": "Close", "date_format": "%Y-%m-%d", "thousands": null}
  ],
  "scenarios": [
    {"key": "low",  "label": "Low",  "target": 0.035, "targets": {"bonds": "YOUR VALUE"}, "source": "..."},
    {"key": "historical", "label": "Historical", "target": null}
  ],
  "portfolio": {"weights": {"sp500": 0.6, "bonds": 0.4}, "rebalance": "annual", "start_value": 100}
}
```

No bond (or other) data is included: the multi-asset tests use clearly labelled SYNTHETIC data.

## Scenario values (Task 6)

The defaults (3.5% / 5.5% price CAGR) are the original illustrative values. What the data and
published assumptions say:

* **History, 1990-01 to 2026-10 (price only):** full-sample 8.6%; rolling 20-year CAGR min 2.8%,
  median 6.5%, max 9.3% (only ~1.8 independent 20-year windows); rolling 10-year median 7.9%,
  range -5.1% to 16.8%. Total-return figures need a total-return CSV (not supplied).
* **Published 10-15 year US large-cap assumptions** (`capital_market_assumptions.csv`, with how
  each was verified): J.P. Morgan LTCMA 6.7% (2026 edition) and 7.5% (2027 edition, 19 Oct 2026);
  Schwab 5.9% (2026, secondary source); Vanguard about 4-5% (Dec 2025, secondary). BlackRock: not
  obtained (placeholder). Subtracting a ~1.1% dividend yield (S&P DJI: 1.12% at 30 Apr 2026,
  search snippet) gives price CAGRs of roughly 2.9% to 6.4%.
* **Recommendation** (`scenarios_recommended.json`): low 3.0%, base 5.0%, high 6.5% price CAGR.
  The institutional spread itself (~±1.5 pp around 5%) is the honest uncertainty band; the
  historical-drift scenario (8.6%) is above every institutional view and should be read as an
  optimistic stress, not a base case. Compound/geometric expected returns correspond to the
  *median* path, which is what the targets pin.

## Retirement check

The `retirement` block in `config.py` (`current_age` 70, `target_age` 90, `withdrawal_rate` 4%, `inflation` 3%) drives
`retirement_outcome()` in `reporting.py`. For each scenario the run prints the chance the money lasts to the target age and
the age it runs out, and writes `retirement_outcome.csv`. It is skipped if `horizon_years` is shorter than the age gap.

**How the probability is found.** `retirement_outcome()` tests every simulated path on its own.
1. Take the path's value at each year end from age 70 to age 90 (20 years); the starting balance is 1.
2. Each year the balance grows by that bootstrap path's price change for the year (level at year end / level at year start), then the withdrawal comes out: 4% of the starting balance in year 1, raised by `inflation` (3%) every year.
   Formula: `balance = balance x growth - withdrawal`.
3. If the balance goes below zero the withdrawal could not be paid in full; that year's age is the path's run-out age and the path counts as failed.
4. Probability the money lasts to 90 = paths that never ran out / all paths.
5. Run-out age is reported as the earliest age any path ran out, the median age among failed paths, and the age on the median path (blank if it never runs out).
