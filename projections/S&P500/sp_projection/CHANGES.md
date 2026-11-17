# CHANGES

Baseline = the unchanged `data/S&P_projection.py` run on 2026-11-16 (outputs and stdout saved in
`data/baseline/`). Note: the CSVs that were committed in `data/outputs/` came from an older version
of the script (before the mean-uncertainty term) and did **not** match the script's own output;
the baseline is what the script actually produced.

## Before / after (S&P 500, seed 7, 10,000 paths, default settings)

| metric | baseline | after all tasks | why |
|---|---|---|---|
| monthly returns used | 442 (1990-01 to 2026-10) | 442 (1990-01 to 2026-10) | data ends Wed 11 Nov 2026: November is genuinely incomplete under both rules |
| mean block (months) | 12 (hand estimate "~12.5") | 12 (arch: 12.30 on squared returns) | default kept; 12 vs 12.3 is indistinguishable (Task 2) |
| low 20y p5 / p50 / p95 | 3,490 / 15,161 / 57,317 | 3,490 / 15,161 / 57,317 | identical |
| base 20y p5 / p50 / p95 | 5,117 / 22,232 / 84,047 | 5,117 / 22,232 / 84,047 | identical |
| historical 20y p5 / p50 / p95 | 9,178 / 39,874 / 150,746 | 9,178 / 39,874 / 150,746 | identical |
| base 20y P(below start) | 10.9% | 10.9% | identical |
| base 20y median max drawdown | -43.3% | -43.3% | identical |
| calibration, shrunk + uncertainty, 5-95% coverage | 90% | 90% | identical |

Every value in `projection_percentiles.csv`, the future-price files, the paths file and
`calibration_check.csv` is identical to the baseline (checked by `test_single_asset_regression_against_baseline`
and by byte comparison after Tasks 1 and 2). What changed in the files is **added columns**
(`asset`, `target_basis`, `return_basis`, `dividend_source`) and new files. No number moved,
because none of the tasks changes the result for this dataset with default settings:
the partial-month fix only matters when data ends on a non-month-end last session; the default
block length is unchanged; dividends need a total-return file you have not supplied; the
horizon default is still 20; scenario defaults were left at 3.5% / 5.5% pending your choice.

## Step 0 — refactor (no numeric change)

* Script split into the package `data/sp_projection/` (config, marketdata, trading_calendar,
  simulation, reporting, calibration, plots, block_length, multiasset, history_stats, cli).
  `data/S&P_projection.py` is now a thin wrapper.
* One config block (`config.py: DEFAULTS`) + `--config` JSON + CLI flags. CSV path is an argument.
* Byte-identical CSVs to the baseline.

## Task 1 — partial-month check

* Old rule: drop if last date is not the calendar month-end → dropped complete months such as
  October 2026 when data ends Fri 30 Oct.
* New rule (`trading_calendar.py`): drop only if an NYSE session remains in the month after the
  last data date. Backends: exchange_calendars XNYS → pandas_market_calendars → fallback (weekdays
  minus regular NYSE holidays). The fallback misses one-off closures; over 1990-2027 it differs from
  XNYS on exactly 11 days (9/11, Sandy, days of mourning, 1994-04-27, 2007-01-02), tested.
* All six requested cases pass on both the XNYS and fallback backends. Every CSV date is an XNYS
  session and no session is missing from the CSV.
* First month (Jan 1990) still measured from the first daily close (2 Jan 1990), tested. See open
  question 2.
* Numbers: unchanged (11 Nov 2026 → November incomplete either way).

## Task 2 — block length

* `estimate_ppw_block_length` removed. arch 9.0.0 `optimal_block_length` returns a
  `pandas.DataFrame` with columns `stationary`, `circular`; the `stationary` value is used.
* Stationary block length: returns **0.08** (no serial correlation → effectively 1), squared
  demeaned returns **12.30**, absolute demeaned **15.23**. Volatility clustering is what blocks must
  preserve, so the squared-return value is the relevant one (`--mean-block auto` uses it).
* Cross-check vs `arch.bootstrap.StationaryBootstrap`: realised mean block 12.04 vs 12.03 (target
  12), 24.07 vs 24.05, 36.01 vs 36.07; 240-month sums: KS p-values 0.50-0.82, sd 0.690 vs 0.690
  at block 12. Same algorithm.
* Comparison: 4 block lengths × 5 seeds × 3 scenarios, same seeds (common random numbers, so
  differences are paired), plus a 50-permutation "no dependence" control.

**Conclusion (5 lines)**
1. The exact-median fix pins the 20-year p50 for every block length and seed (to 1e-6); what varies is the spread, P(below start) and drawdowns.
2. 12 vs arch's 12.3: no metric differs beyond seed noise except a 0.1 pp deeper median drawdown — use either.
3. 12 → 36 months: base 20y p95 83.0k → 79.6k (t = -4.3), p5 5.2k → 5.4k (t = 3.1), p95/p5 15.9 → 14.7 (t = -4.4, identical in all scenarios because they differ only by a constant drift), P(below start) 10.9% → 10.4%; median max drawdown -43.5% → -49.1% (t = -51); 95th-pct worst drawdown unchanged (-69.3% vs -69.5%, within noise).
4. Seed noise (sd ~1% of p95, 0.1 pp of drawdown) is far smaller than these shifts, but the permutation control shows the history itself is the bigger uncertainty: with 36-month blocks the 20y spread varies ±0.12 (vs ±0.01 at 1 month) across equally plausible orderings, and the real ordering is not unusual (|z| ≤ 1.1, drawdown z ≈ -1.1 driven by replaying 2000-2009).
5. Keep 12 months (≈ arch); report 24/36 as a sensitivity for drawdown-sensitive uses, not as a better estimate.

## Task 3 — dividends

* Your choice: total-return index CSV, dividends resampled as-is.
* `--tr-csv` (same layout, configurable columns) → monthly dividend log return = TR log return −
  price log return on common complete months. Same month index for price and dividends.
* `target_basis` = `price` (default) or `total`; the exact median is applied on that basis
  (shift applied to the price component; dividends unshifted). Stated in every output file and
  in scenario names ("5.5% total CAGR").
* Price and total-return percentile files, paths and fan chart (`fig4b`).
* Walk-forward calibration stays on price returns (prior converted when targets are total).
* Numbers: unchanged; **no total-return file is in the repo**, so the real run is price-only and
  says so (`dividend_source = none: price-only input`). Tested on SYNTHETIC data.

## Task 4 — multiple assets

* `assets` list (S&P first), per-asset CSV/columns/date format, NYSE-complete months, inner join;
  common start and truncating asset reported (`sample_info.csv`).
* One index for all assets → (paths × time × assets) arrays; per-asset targets and exact median;
  parameter uncertainty correlated across assets.
* Portfolio weights, rebalancing monthly/quarterly/annual/none, portfolio percentiles; uses
  total-return levels where available (stated per asset).
* Tests on SYNTHETIC data: simulated vs historical correlations within 0.05; hand-checked
  portfolio arithmetic; mid-month start truncates correctly.
* Numbers: unchanged for the single-asset run (regression test against the baseline).

## Task 5 — horizon

* `--horizon-years`; no hardcoded 20/240/2046/2026 left in logic, labels or file names (only the
  config default 20). Dates and titles derive from the last data date + horizon; first-figure y
  ticks derive from the data; reporting horizons = every 5 years + horizon.
* Tested at 5, 10, 20, 30 (and 3, 7): row counts, dates, start column, quantile order, median vs
  P0(1+g)^years, no year in any file name.

## Task 6 — scenario values

* `historical_cagr_distribution.csv`; `source` field on every scenario, written to `scenarios.csv`;
  `capital_market_assumptions.csv` with how each figure was verified; `scenarios_recommended.json`
  (low 3.0% / base 5.0% / high 6.5% price CAGR). Defaults NOT changed (your call).

## Testing

* 161 tests pass (`python -m pytest`), 58 of them new for this package (6 files `tests/test_sp_*.py`).
* End-to-end in fresh processes: seed 7 full run (charts, calibration, block comparison), seed 8,
  seed 7 again under `python -X dev`: all exit 0; repeated seed byte-identical; seed 8 differs.
* Warnings: none from pandas 3.0.3, numpy 2.4.6 or arch 9.0.0 with `-W default` and `-X dev`.
  (The old `safe_resample_last` fallback to "M"/"Y" aliases was removed; "ME"/"YE" need pandas ≥ 2.2.)

## Open questions and assumptions

1. **Dividend data**: please supply the S&P 500 total-return CSV (e.g. SPXTR) with source and
   download date; until then total-return outputs are not produced.
2. **January 1990** is measured from the 2 Jan 1990 close, so the 2 Jan daily move (+1.78%) is
   missing. The CSV's 2 Jan Open (353.40) equals the 29 Dec 1989 close; using it would make January
   complete. Kept as in the original — change?
3. `core/asset_projection.py` (used by the server) has its own partial-month rule
   (`last_day + 3 days` in the same month) that gets the Memorial Day case wrong (drops May when
   data ends Fri 28 May 2027). Not changed (out of scope) — fix it the same way?
4. Scenario defaults left at 3.5% / 5.5%; adopt `scenarios_recommended.json`? Several sources in
   `capital_market_assumptions.csv` are secondary and marked VERIFY; BlackRock is a placeholder.
5. Dividends resampled as-is (your choice) imply ~2% a year historically vs ~1.1% today, so total
   return will likely be overstated by ~1 pp.
6. Multi-asset projections start every asset at its own last daily close but use the first asset's
   last date for the future date axis.
7. Rolling CAGRs now use complete months only (the 20y median prints 6.6% from the old all-month
   series in the console and 6.5% in the CSV); the console line kept the original calculation.
8. `data/outputs/sp500_projection_2026_2046.csv` is a stale file from an older version; nothing
   produces or reads it. Delete?
9. arch and exchange_calendars were installed into the global Python 3.14 environment.
