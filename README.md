# MP3-INTER-IIT-15.0-9984

```powershell
python -m server
```

Open [the local dashboard](http://127.0.0.1:8000) for client intake. Use the backtest CLI for historical replay and equity factor analysis. Install `requirements.txt` for the S&P 500 scenario calculator and the test suite.

After **Run analysis**, select a proposal and click **Generate proposal**. The PDF uses the completed run and adds receipt pages when all proposal costs cannot fit on the Costs page. Install ReportLab from `requirements.txt` to enable PDF downloads.

See the [backtest commands](backtest/README.md) and [local equity data setup](data/equity/README.md).

For how the whole tool works, from the inputs to the analysis to the PDF, read the [technical guide](TECHNICAL_GUIDE.md).

The server runs the simulations in worker processes, one per core but one, so a full analysis takes seconds. `python -m server --workers 0` runs everything in one process instead; the answers are the same.

## Mutual fund and ETF data

The fund archive is separate from the repository. If you already have
`data/mf_etf_data/`, you can skip this step. Otherwise, run from the repo root
with Python 3.10 or later:

```powershell
python data/funds/download_public_drive.py
```

The script installs its Python download helper and copies the
[public Drive snapshot](https://drive.google.com/drive/folders/1RkFibaCs5ZnLWlq159zi9_BRJReNkdix)
into `data/mf_etf_data/`. It needs internet access and enough free disk space
for the roughly 63 GB archive. Google sign-in and rclone are unnecessary.
Listing the files can take several minutes. Rerun the same command if interrupted.

To try a small signed-out download first, run
`python data/funds/download_public_drive.py --smoke-test`. This checks the fund
directory JSON in a temporary folder without downloading the full archive.

[Backtest verification](backtest/verification/README.md) · [Equity implementation plan](docs/plans/EQUITY_BACKTEST_PLAN.md) · [Audit report](docs/audits/AUDIT_REPORT.pdf)

## Retirement check and accuracy tests

**Does the money last to 90?** The S&P 500, individual-stock and T-bill projections each report the chance the
money lasts from age 70 to age 90 and the age it runs out. Assumptions (all parameters): the client is 70, withdraws 4%
of the starting balance in year 1, and the withdrawal rises with inflation (3% for the S&P 500, the app's default for
stocks, none for T-bills because that projection is already in real terms). The run-out age is the age of the first
year whose withdrawal cannot be paid in full, the same rule as `backtest/projection.py`; paths that last past 90 have
no run-out age.

**How the probability is found.** Every projection simulates thousands of possible futures (paths); each is tested on its own.
1. Take one simulated path of the asset's value at each year end, from age 70 to age 90 (20 years). Write the starting
   balance as 1.
2. Each year: the balance grows by that path's growth for the year (value at year end / value at year start), then the
   withdrawal comes out. The withdrawal is 4% of the starting balance in year 1 and is multiplied by (1 + inflation) every
   year after that, so it buys the same amount. Formula: `balance = balance x growth - 4% x (1 + inflation)^(years since 70)`.
3. If the balance goes below zero, the withdrawal could not be paid in full. That year's age is the path's run-out age, and
   the path is counted as failed. A balance that is already empty stays at zero.
4. Probability the money lasts to 90 = paths that never ran out / all paths. For example 8,180 of 10,000 paths survive is 81.8%.
5. Run-out age is reported three ways: the earliest age any path ran out, the median age among the paths that failed, and
   the age on the median path (the path made of each year's median value). The median path may never run out, so
   that figure can be blank.

The result is a share of simulated paths, so it is only as good as the simulation behind it: S&P 500 uses a block bootstrap
of real monthly history with the scenario growth rate (3.5%, 5.5% or the historical rate); stocks use their industry
loadings plus extra single-stock volatility; T-bills use the mean-reverting rate model in real terms. A different
withdrawal rate or inflation changes the probability a lot, so treat it as a scenario, not a forecast.

```powershell
python "projections/S&P500/S&P_projection.py" --csv data/S&P_500_Historical_Data.csv   # prints it and writes outputs/retirement_outcome.csv
python -m core.asset_projection INDIVIDUAL_STOCK 50000 20                              # stocks: one line per method
python projections/TBill/simulation.py                                                 # T-bills
```

**How accurate are the projections?** One test file per projection in `tests/` fits on data up to 2025, projects 2026,
and compares it with the actual 2026 data. Run `python -m pytest tests/test_accuracy_*.py -q -s`, or run a file directly
to print its comparison table.

| File | Compares | Result |
|---|---|---|
| `tests/test_accuracy_sp500.py` | projected vs actual S&P 500 month-ends | median 4-6% off on average; actual inside the 5-95% band every month |
| `tests/test_accuracy_tbill.py` | projected vs actual 1-year rate, inflation, real growth | rate 4.01% vs 3.93%; inflation 3.26% vs 4.15% |
| `tests/test_accuracy_stocks.py` | projected vs actual return of the stock's industry (the repo holds no single-stock prices) | about 23 points average error, mostly from a few industries with extreme years |

## Adding asset histories

The projection has real history for the S&P 500 only. For every other asset type it uses a labelled
placeholder assumption until you add a file: put one price-history CSV per asset type in
[`data/history/`](data/history/README.md) (for example `BOND_FUND.csv`), record its source in
`assets.json`, and run `python -m core.history` to check it loaded. Assets with files are resampled
together with the S&P 500 on the months they share, so the results keep how they moved together, and
every result states which basis each holding used.

