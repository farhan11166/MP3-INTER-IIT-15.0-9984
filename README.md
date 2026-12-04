# MP3-INTER-IIT-15.0-9984

An advisor-facing tool for the Inter IIT Tech Meet 15.0 LPL Financial case. An advisor enters a client's current
investments and one or more proposed portfolios. The tool compares them after transition costs, fees and taxes. It
replays them on real market history, projects them forward to age 90, and produces a client proposal PDF.

Everything runs locally: a small Python web server and a browser page. No accounts or API keys are needed.

**AI Usage:** Claude Opus 5.5, for code, tests, pdf, research etc.

**Contents**

1. [Quick start](#1-quick-start)
2. [Install Python and the packages](#2-install-python-and-the-packages)
3. [Set up the data](#3-set-up-the-data)
4. [Start the server](#4-start-the-server)
5. [Run the tests](#5-run-the-tests)
6. [Project structure](#6-project-structure)
7. [Troubleshooting](#7-troubleshooting)
8. [Reference: retirement check, accuracy tests, adding asset histories](#8-reference)

---

## 1. Quick start

Run all commands from the **repository root**, the folder that contains this README.

```powershell
pip install -r requirements.txt                # 1. packages (section 2)
# 2. extract the data zip into data/           (section 3.1)
python data/funds/download_public_drive.py     # 3. mutual fund and ETF archive, about 63 GB (section 3.2)
python -m server                               # 4. start the server (section 4)
```

Then open <http://127.0.0.1:8000> in a browser.

---

## 2. Install Python and the packages

1. Install **Python 3.11 or later** from <https://www.python.org/downloads/>. The project is tested with Python 3.14.
   On Windows, tick **"Add python.exe to PATH"** in the installer.
2. Check it in a new terminal:

   ```powershell
   python --version
   ```

   On macOS or Linux, use `python3` wherever this README says `python`.
3. *(Recommended)* Create a virtual environment so the packages stay inside the project:

   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1          # Windows PowerShell
   # source .venv/bin/activate         # macOS / Linux
   ```

   If PowerShell refuses to run the activate script, run
   `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again.
4. Install the packages:

   ```powershell
   pip install -r requirements.txt
   ```

   The server needs `numpy`, `openpyxl` (tax tables) and `reportlab` (the PDF). The rest are for the tests, the
   standalone S&P 500 model and the data download scripts.

---

## 3. Set up the data

The repository already contains the small data files: S&P 500, T-bills, inflation, tax tables, Fama-French
industries and sample clients. Two larger sets are not in git and have to be added by hand.

| What | Size | Where it must end up | How you get it |
|---|---|---|---|
| Stock and crypto price histories | about 700 MB | `data/stocks/` and `data/crypto/` | The **data zip** we share separately (3.1) |
| Mutual fund and ETF archive (SEC filings) | about 63 GB | `data/mf_etf_data/` | The **download script** (3.2) |

Both folders are git-ignored, so they will never be committed or pushed.

### 3.1 Paste the data zip

1. Download the data zip from the link we share with you.
2. Extract it. You should get two folders: `stocks` (about 6,300 CSV files) and `crypto` (about 60 CSV files).
3. Move or paste both folders **into the repository's `data/` folder**. When done, these files must exist:

   ```
   data/stocks/_index.csv
   data/stocks/AAPL.csv
   data/crypto/_index.csv
   data/crypto/BTC.csv
   ```

   Do not leave an extra folder level in between. `data/stocks/stocks/AAPL.csv` or `data/<zip name>/stocks/AAPL.csv`
   will not be found.
4. Check from the repository root:

   ```powershell
   Test-Path data/stocks/AAPL.csv, data/crypto/BTC.csv           # Windows: both lines must say True
   # ls data/stocks/AAPL.csv data/crypto/BTC.csv                 # macOS / Linux
   ```

What it is used for: individual-stock and crypto backtests, the history-based Monte Carlo, and the stock and coin
search box. Without it, those holdings are reported as "data missing" and the rest of the app still works.

### 3.2 Download the mutual fund and ETF archive (about 63 GB)

The script [`data/funds/download_public_drive.py`](data/funds/download_public_drive.py) copies the archive from a
[public Google Drive folder](https://drive.google.com/drive/folders/1RkFibaCs5ZnLWlq159zi9_BRJReNkdix) into
`data/mf_etf_data/`. You don't need a Google account, and the script installs its own download helper (`gdown`).

**Before you start:**

- Free at least **70 GB** on the drive that holds the repository.
- Use a stable connection. The download takes hours.

**Steps (from the repository root):**

1. Optional check before committing to the full download. It lists the Drive folder (several minutes), then
   downloads one small file into a temporary folder and deletes it:

   ```powershell
   python data/funds/download_public_drive.py --smoke-test
   ```

   It should end with `Signed-out test passed`.
2. Start the full download:

   ```powershell
   python data/funds/download_public_drive.py
   ```

   It first lists the Drive folder, which can take **several minutes** with no progress shown. Then it downloads
   file by file.
3. When it prints `Fund data ready at ...\data\mf_etf_data`, check:

   ```powershell
   Test-Path data/mf_etf_data/series_class/company_tickers_mf.json   # must say True
   ```

**If it stops** (connection lost, Ctrl+C, laptop asleep), run the same command again. Files already downloaded are
kept, and it carries on from where it stopped.

**If it says "Could not download ..."**, Google Drive has hit its download limit for that file. Wait a few hours and
run it again.

**Already have the archive somewhere else** (for example on an external drive)? Skip the download and point the app
at it before starting the server:

```powershell
$env:MP3_SEC_DATA = "E:\Mutual Funds data"         # Windows PowerShell, this terminal only
# export MP3_SEC_DATA="/Volumes/Drive/mf_etf_data"   # macOS / Linux
```

What it is used for: mutual fund and ETF backtests. Without it, fund holdings are reported as "data missing" and
the rest of the app still works.

---

## 4. Start the server

1. From the repository root (with the virtual environment activated, if you made one):

   ```powershell
   python -m server
   ```

2. Wait for `Serving http://127.0.0.1:8000 ...`. Before that it prints `Loading market history and tax tables…`
   and takes a few seconds.
3. Open <http://127.0.0.1:8000> in a browser.
4. To stop it, press **Ctrl+C** in the terminal.

**Using the page:**

1. Fill in the client details and the current holdings, or click **Import** and choose a file from
   [`data/sample_inputs/`](data/sample_inputs/) (for example `demos/d301_funded_pre_retiree.json`).
2. Add one or more proposed portfolios.
3. Required fields that are still empty are listed next to **Run analysis** and highlighted in the form. Fill them in.
4. Click **Run analysis**. Each result card appears as soon as its calculation finishes.
5. Choose a proposal and click **Generate proposal** to download the five-page PDF from that run.

**Options:**

| Command | What it does |
|---|---|
| `python -m server --port 8080` | Use another port if 8000 is busy |
| `python -m server --workers 0` | Run everything in one process (slower, same results; useful for debugging) |
| `python -m server --workers 4` | Use 4 worker processes (default: one per CPU core, minus one) |
| `python -m server --no-preload` | Start listening at once; data is loaded by the first analysis instead |

The server only listens on your own machine (`127.0.0.1`) and stores nothing. Every request is computed afresh.

---

## 4b. The results file (`results/results.csv` and `results/results.json`)

The submission's results file holds the solution's outputs for every sample persona, in one fixed schema (99 columns,
the same for every persona and for both file types; a blank means "not available"). It is written by the same
analyses the dashboard runs:

```bash
python -m server.results                                   # all sample personas -> results/results.csv and results.json
python -m server.results my_clients.json --out-dir out     # your own intake file(s): one persona, or a list of them
```

One row per persona and proposal. A persona with no proposal gets the one the recommender suggests
(`option_source` = `generated`). The columns, in order:

| Group | Columns |
|---|---|
| Who | `persona_id`, `persona_name`, `input_file`, `input_data` (all sample personas are synthetic), `option_id`, `option_name`, `option_source`, `status` (`ok`, `refused`, `no_proposal`, `error`), `note` |
| Client | `current_age`, `retirement_age`, `filing_status`, `state`, `annual_income_need`, `portfolio_value` |
| Recommendation (per persona) | `recommendation` (Switch or Keep), `recommended_option`, `is_recommended`, `recommendation_confidence`, `recommendation_headline`, `recommendation_reason` |
| Verdict on this proposal | `overall_verdict`, `verdict_bear/base/bull`, `prob_ahead_bear/base/bull` (share of simulated markets where the proposal ends ahead after tax), `prob_money_lasts_current_base`, `prob_money_lasts_proposed_base`, `typical_after_tax_gain_base`, `break_even_age_base` |
| Day-one cost | `day1_exit_and_surrender`, `day1_purchase_fees`, `day1_tax`, `day1_total_cost` |
| CI vs PI at 60, 70, 80, 90 | `ci_after_tax_wealth_<age>`, `pi_after_tax_wealth_<age>`, `pi_minus_ci_after_tax_<age>`, `ci_money_lasts_<age>`, `pi_money_lasts_<age>` (Base market; blank for an age below the client's age) |
| Fees and tax to age 90 | `ci_fees_and_charges_to_90`, `pi_fees_and_charges_to_90`, `ci_taxes_to_90`, `pi_taxes_to_90` |
| History backtest | `backtest_start`, `backtest_end`, `backtest_return_basis`, `backtest_breakeven_years`, `ci/pi_annual_fee_drag_bps`, and for 1, 3, 5 and 10 years `ci/pi_cagr_<n>yr`, `_volatility_`, `_max_drawdown_`, `_ending_value_` (blank when the shared history is shorter than the window) |
| Disclosure | `disclaimer`: results are evidence, not a guarantee |

Money is in US dollars, rates are decimals, and the tax year is 2026. Regenerate the file after any change to the
engine: the numbers in it come from the code, not from a saved copy.

## 5. Run the tests

```powershell
python -m pytest tests -q                 # everything
python -m pytest tests -q -m "not slow"   # skip the slow backtests and simulations
python -m pytest tests -q -n auto         # run on every CPU core (needs pytest-xdist)
```

Tests that need data you haven't installed (the fund archive, or Chrome/Edge for the page tests) are skipped, not
failed.

---

## 6. Project structure

Folders marked *(not in git)* are created by you (section 3) or by the tools themselves.

```
MP3-INTER-IIT-15.0-9984/
├── README.md                    this file: setup, running, structure
├── STRUCTURE.md                 deeper design notes: engines, request flow, assumptions, known gaps
├── TECHNICAL_GUIDE.md           how the whole tool works, from the inputs to the analysis to the PDF
├── requirements.txt             Python packages
├── pytest.ini                   test settings (test folder, "slow" marker)
├── .gitignore
│
├── input_page/                  THE FRONT END: plain HTML/CSS/JS served by the server, no build step
│   ├── index.html               page layout
│   ├── styles.css               styling
│   ├── app.js                   intake form, validation, import/export, calls to the API, result cards
│   ├── ui.js                    help texts and small interface helpers
│   ├── charts.js                SVG charts (fan charts, lines, tooltips, table view)
│   ├── fonts/                   bundled fonts and their OFL licence files
│   ├── tested_csv/              an example intake file (not served by the server)
│   └── README.md
│
├── server/                      THE WEB SERVER: `python -m server`
│   ├── __main__.py              entry point
│   ├── app.py                   HTTP server, routes (/api/...), static files, command-line options
│   ├── service.py               one function per route: analyze, project, compare, switch backtest, ...
│   ├── compare_intake.py        turns the intake form into the after-tax engine's input; Switch/Keep verdict
│   ├── withdrawal.py            "will the money last" and sustainable spending
│   ├── roth.py                  Roth conversion analysis (traditional IRA holdings)
│   ├── history_mc.py            Monte Carlo that draws whole calendar years from real history
│   ├── tax_rates.py             client's capital-gains and ordinary rates from the tax tables
│   ├── proposal_pdf.py          the downloadable client proposal PDF
│   ├── stock_search.py          ticker and coin search box
│   ├── parallel.py              worker processes for the slow calculations
│   ├── cache.py                 caches answers by request
│   └── warmup.py                loads data before the server starts listening
│
├── projections/
│   ├── new/                     AFTER-TAX ENGINE: current vs proposed, year by year to age 90
│   │   ├── projection.py        day-1 sales and taxes, yearly withdrawals, RMDs, Roth conversions
│   │   ├── assets.py            growth, income and sale rules per asset type
│   │   ├── taxes.py             federal + state brackets, capital gains, NIIT, Social Security, RMD table
│   │   ├── scenarios.py         Bear / Base / Bull and history draws
│   │   ├── report.py            text report
│   │   ├── sample_input.json, results.csv, results.json   example input and its output
│   │   └── README.md
│   ├── S&P500/                  original standalone S&P 500 model (the app uses core/asset_projection.py)
│   │   ├── S&P_projection.py    command-line wrapper
│   │   ├── sp_projection/       the package: block bootstrap, calibration, scenarios, plots, CLI
│   │   ├── tests/               its own tests (need `arch`)
│   │   ├── baseline/            reference outputs used by tests/test_projection_consistency.py
│   │   ├── outputs/             outputs of the last run (rewritten on every run)
│   │   └── sp500_future_prices.csv
│   └── TBill/                   standalone T-bill model
│       ├── simulation.py        writes tbill_projection.csv
│       ├── tbill_projection.csv
│       └── README.md
│
├── core/                        SHARED MODELS used by the server
│   ├── asset_projection.py      forward projection engine: thousands of paths per holding (fan charts)
│   ├── stock_proxy.py           stock -> Fama-French industry regression and forecast
│   ├── tbill.py                 T-bill rate model (Treasury, money market)
│   ├── crypto_projection.py     coin projection from its saved prices
│   ├── commodity_projection.py  commodity projection
│   ├── transition.py            sell and buy costs of moving from current to proposed
│   ├── retirement_rule.py       the one "money lasts to 90" rule all engines share
│   ├── history.py               optional price histories in data/history/
│   ├── industry_map.py          ticker -> one of 49 industries
│   ├── inflation.py             monthly CPI for real (inflation-adjusted) results
│   └── month_rules.py           calendar-month rules
│
├── backtest/                    HISTORICAL REPLAY: what would have happened (`python -m backtest ...`)
│   ├── engine.py                builds current / proposed portfolios, costs, metrics, break-even
│   ├── runner.py                reads input, evaluates a client, writes result CSVs
│   ├── switch.py                current -> proposed switch replay (shared by the three scripts below)
│   ├── projection.py            single-rate retirement projection
│   ├── registry.py              loads one history provider per asset type; finds the fund archive
│   ├── providers.json           which provider serves which asset type, and its data files
│   ├── contracts.py             data types every provider returns
│   ├── annuity_terms.py         annuity contract terms and checks
│   ├── advisory.py              advisory fee plans
│   ├── units.py                 catches percents typed where decimals are expected
│   ├── workflow.py, equity_workflow.py, commands.py, market_data.py, __main__.py   command-line tools
│   ├── models/                  Fama-French 3-factor model and forecast
│   ├── sources/                 Fama-French data reader
│   ├── providers/               HISTORY SOURCES, one folder per family
│   │   ├── benchmarks/          S&P 500 (price and total return), REIT index, commodities
│   │   ├── equity/              49 industries, listed stocks
│   │   ├── funds/               mutual funds and ETFs from the SEC archive (needs data/mf_etf_data)
│   │   ├── annuities/           fixed and indexed annuities; Dow, Nasdaq, Russell 2000 indexes
│   │   ├── rates/               T-bills
│   │   └── crypto/              coins (needs data/crypto)
│   ├── Annuities/, TBills/, mutual funds & ETF/   standalone switch-backtest scripts with example cases
│   ├── verification/            accuracy evidence: audits against issuer data, reports (PDF/MD), outputs
│   ├── market_cache/            (not in git) downloaded disclosure cache, recreated when needed
│   └── README.md                backtest commands
│
├── recommend/                   SUGGESTED MOVES and the lead verdict shown first on the results page
│   ├── api.py, moves.py, select.py, verdict.py, intake_format.py, config.py
│
├── scoring/                     PORTFOLIO SCORE and per-holding ratings
│   ├── api.py, asset_score.py, asset_stats.py, portfolio.py, rates.py, config.py
│
├── investing_data/              scripts that built data/stocks and data/crypto (you don't need to run them)
│   ├── download.py, crypto.py, download_commodities.py, client.py, local.py, returns.py, store.py
│   └── README.md
│
├── data/
│   ├── S&P_500_Historical_Data.csv          daily S&P 500 (price index)
│   ├── sp500-dividend-yield.csv             monthly S&P 500 dividend yield
│   ├── shiller-monthly.csv                  monthly CPI and returns since 1871
│   ├── TBill.csv, DGS10.csv                 1-year and 10-year Treasury yields
│   ├── Inflation rate.csv                   yearly inflation
│   ├── dow_jones_DJA_monthly.csv, NASDAQXCMP.csv, US Small Cap 2000 Historical Data.csv   index histories
│   ├── 2026 Tax Brackets and Federal Income Tax Rates  Tax Foundation.xlsx   federal brackets
│   ├── LTCG Tax Rates 2026.xlsx             capital gains brackets
│   ├── 2026-State-Individual-Income-Tax-Rates-Brackets.xlsx                 state brackets
│   ├── sample_clients.csv                   sample clients for the backtest CLI
│   ├── equity/                  Fama-French industries and factors, SEC ticker list, ticker -> industry map
│   ├── funds/                   fund setup scripts and small supplemental files
│   │   ├── download_public_drive.py   downloads data/mf_etf_data (section 3.2)
│   │   ├── setup_sec_data.py          alternative: rebuild the archive straight from the SEC
│   │   └── sec_snapshot.json, *.zip, GLD_issuer_history.xlsx, README.md
│   ├── commodities/             monthly commodity prices
│   ├── history/                 optional extra price histories, one CSV per asset type
│   ├── sample_inputs/           client files to import into the page
│   │   ├── p101 ... p105        personas
│   │   ├── demos/               demo clients (funded, retired with annuity, underfunded, Roth question, ...)
│   │   └── verify/              hand-checked cases with expected results and workings
│   ├── stocks/                  (not in git, from the data zip) one CSV of prices per stock ticker
│   ├── crypto/                  (not in git, from the data zip) one CSV of prices per coin
│   └── mf_etf_data/             (not in git, from the download script) SEC mutual fund and ETF archive
│
└── tests/                       pytest suite: one test_*.py per area
    ├── test_server.py, test_compare.py, test_withdrawal.py, test_roth.py, ...   engines and API
    ├── test_accuracy_*.py       projected vs actual 2026 (S&P 500, stocks, T-bills)
    ├── test_page_*.py           the page itself, run in headless Chrome or Edge
    ├── page/                    browser test harness
    └── fixtures/                test inputs
```

Not in git and safe to delete at any time: `__pycache__/`, `.pytest_cache/`, `.venv/`.

For how the parts fit together (request flow, engines, assumptions), read [STRUCTURE.md](STRUCTURE.md) and the
[technical guide](TECHNICAL_GUIDE.md). Other guides: [backtest commands](backtest/README.md),
[equity data](data/equity/README.md), [fund data](data/funds/README.md),
[sample inputs](data/sample_inputs/README.md), [backtest verification](backtest/verification/README.md).

---

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| `python` is not recognised | Reinstall Python with "Add python.exe to PATH" ticked, or use `py` on Windows / `python3` on macOS and Linux |
| `ModuleNotFoundError: No module named ...` | Activate the virtual environment, then run `pip install -r requirements.txt` |
| `No module named server` | You are not in the repository root. `cd` into the folder that contains this README |
| Port 8000 already in use | `python -m server --port 8080`, then open <http://127.0.0.1:8080> |
| A stock or coin says "data missing" | `data/stocks` or `data/crypto` is missing or has an extra folder level (section 3.1) |
| A mutual fund or ETF says "data missing" (mentions `mf_etf_data`) | The fund archive isn't installed, or is incomplete (section 3.2). Rerun the download script |
| Fund download stops with "Could not download" | Google Drive's daily limit. Wait a few hours and run the same command again |
| "Generate proposal" fails | `pip install reportlab` |
| The page looks out of date after pulling changes | Hard-refresh the browser: Ctrl+F5 (Cmd+Shift+R on macOS) |

---

## 8. Reference

### Retirement check and accuracy tests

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

### Adding asset histories

The projection has real history for the S&P 500 only. For every other asset type it uses a labelled
placeholder assumption until you add a file: put one price-history CSV per asset type in
[`data/history/`](data/history/README.md) (for example `BOND_FUND.csv`), record its source in
`assets.json`, and run `python -m core.history` to check it loaded. Assets with files are resampled
together with the S&P 500 on the months they share, so the results keep how they moved together, and
every result states which basis each holding used.
