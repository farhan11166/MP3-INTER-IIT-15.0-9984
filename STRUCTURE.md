# How the project is put together

An advisor-facing tool for the Inter IIT Tech Meet 15.0 LPL Financial case. It compares a client's current
investments (CI) with one or more proposed investments (PI), net of transition costs and taxes, and projects how
each would grow. The core is plain arithmetic: deterministic, explainable, no ML.

Run it: `python3 -m server`, then open http://127.0.0.1:8000 (`--port N` for another port, Ctrl+C to stop).
Tests: `python3 -m pytest tests -q` (203 pass without `arch`, 1 is skipped).

`arch` (optional): the system Python blocks `pip install`, so it lives in a project virtual environment,
`.venv` (git-ignored; made with `python3 -m venv --system-site-packages .venv` then `.venv/bin/pip install arch`).
Run with `.venv/bin/python -m pytest tests -q` (204 pass) or `.venv/bin/python -m server`. The app itself never needs it.

Contents: 1 engines · 2 request flow · 3 file map · 4 stock · 5 projection engine · 6 T-bill · 7 backtest window and
data · 8 assumptions · 9 known gaps · 10 cleanup log

---

## 1. The engines (do not mix them up; section 11 adds the after-tax comparison)

| Engine | Question it answers | Looks | Where | Feeds |
|---|---|---|---|---|
| **Backtest** | What would have happened with CI / PI / RI? | back | `backtest/engine.py`, `runner.py` | Summary + Backtest tabs, results CSV |
| **Retirement engine** | Does the money last, with withdrawals? | forward, one rate | `backtest/projection.py` | Survival and the utility score |
| **Projection engine** | What range of outcomes might each holding have? | forward, thousands of paths | `core/asset_projection.py` | Projection tab (fan charts) |

The projection engine (charts) is independent of the backtest and the retirement engine: it reads the S&P file,
`core/tbill.py` and `core/stock_proxy.py` directly. The backtest reads history only through the providers in section 7.

The retirement engine (`project_retirement`): from the client's current age the balance grows by one rate each year;
from retirement age a withdrawal that rises with inflation comes out. It returns wealth at each evaluation age and the
first age the money runs out (survival to 90). The portfolio rate is the amount-weighted rate of its holdings
(`engine._portfolio`, `projection_cagr`). It runs for every portfolio, any mix of S&P 500, funds,
industries, stocks and T-bills, with each holding growing at its own trailing 10-year rate after fees. That is a historical scenario, not a
forecast, and the response says so in a note. A recent strong decade makes it optimistic (for example 12.8% a year for the S&P 500, 17.2% for
the Hardware industry); the FF3 forecast (`python -m backtest forecast ...`) is the forward-looking alternative for industry and stock scenarios.

---

## 2. What happens when the advisor clicks "Run analysis"

```
input_page/app.js  runAnalysis()                      (all requests leave at once; each card draws when its answer lands)
   |-- POST /api/recommend_intake     -> recommend/api.py recommend_intake()   (lead verdict; generated moves vs the advisor's options)
   |     with no proposal given: the page waits for this one and uses its suggested_option as the proposal below
   |-- POST /api/compare_intake       -> service.compare_intake()              (after-tax CI vs PI: Bear/Base/Bull + history Monte Carlo)
   |-- POST /api/score_intake         -> scoring/api.py                        (portfolio score, holding ratings)
   |-- POST /api/withdrawal_intake    -> server/withdrawal.py                  (will the money last; sustainable spending)
   |-- POST /api/roth_intake          -> server/roth.py                        (only with a traditional IRA holding)
   |-- POST /api/switch_backtest      -> service.switch_backtest()             (the switch replayed on real history)
   |-- POST /api/analyze              -> service.analyze()                     (backtest + retirement engine)
   |-- POST /api/project_portfolios   -> service.project_portfolios()          (whole-portfolio fan chart)
   v
renderResults() -> renderLeadVerdict / renderComparison / renderWithdrawal / renderRoth / renderPortfolioChart /
                   renderScores / renderRecommendation / renderBacktestPanel / renderSwitchBacktest   (charts via charts.js)
   |-- "Generate client proposal" -> POST /api/client_proposal -> server/proposal_pdf.py (PDF from the run's results)
```

The page's asset list leads with the kinds that have a backtest history: S&P 500 index (`SP500_INDEX`), mutual fund (`MUTUAL_FUND`), ETF (`ETF`),
individual stock, US Treasury (`TREASURY`) and money market (`MONEY_MARKET`). The rest are marked "no history source yet". Older codes
(`EQUITY_MUTUAL_FUND`, `EQUITY_ETF`, `TARGET_DATE_FUND`) are still accepted from saved sessions and files. Funds take a ticker; a stock takes a
ticker (a ticker found in the listing snapshot is tested through its industry; one that is not found takes an industry pick). Required
fields that are still empty are listed under Run analysis and outlined in the form. When the backtest answers
`incomplete` the page lists each holding with its reason and still draws the projections.

Other calls from the page: `/api/stock_lookup` (ticker box), `/api/industries` (industry + size dropdowns, loaded once
when the page opens).

### /api/analyze
```
service.analyze
  -> runner.clients_from_data        parse the page's JSON into Client / Sleeve / Holding
  -> runner.evaluate_client          one client
       -> engine.run_backtest        build CI, PI, RI portfolios
            -> engine.load_histories history per holding       -> Registry.history() -> one provider per asset kind
            -> engine._growth / _net_growth   history -> growth path (fee drag applied)
            -> engine._friction      day-1 costs per sleeve    -> core/transition.evaluate()
            -> engine._fund          fund the purchases from sale proceeds
            -> engine._portfolio     values, metrics, projection_cagr
            -> engine.metrics        CAGR 1-10y, drawdown, volatility, Sortino
            -> engine.breakeven_years / empirical_breakeven
       -> runner._project            -> projection.project_retirement()   wealth at eval ages, first unfunded age
       -> runner._result             one results row (32 columns) incl. utility score
  -> service._chart_series           month-end downsampling for the page
```
A holding whose kind has no provider, or whose history is missing, makes the response `status: "incomplete"` with the
reason per holding (`provider_disabled`, `data_missing`, `unknown_identifier`, `different_return_basis`, ...) instead of
a made-up number.

### /api/project_portfolios and /api/project
```
service.project_portfolios -> asset_projection.project_portfolios
    load_sp500_monthly -> build_panel_market (S&P + any history files, shared months)
    -> project_portfolio -> project  (one call per holding)
service.project -> asset_projection.project_all_methods   fixed / bootstrap / replay / stress methods
```

---

## 3. File map

### `input_page/`  (the front end, no build step)
| File | Role | Key functions |
|---|---|---|
| `index.html`, `styles.css` | layout and styling | |
| `app.js` | persona, holdings, proposals, results | see below |
| `charts.js` | SVG charts (log scale, band, tooltip, table view) | `Charts.line` |

`app.js` by area:
| Area | Functions |
|---|---|
| Import CSV/JSON | `parseCsv`, `groupsFromCsv`, `groupsFromJson`, `proposalsFromItem`, `draftFromGroup`, `loadGroup`, `handleImport` |
| Fields and holdings | `createField`, `addFields`, `addHolding`, `nextHoldingId`, `currentById` |
| Stock ticker box | `lookupTicker`, `tickerMessage`, `syncTicker`, `wireTicker`, `setField`, `fillIndustries`, `withStock` |
| Proposals (PI) | `createOption`, `addProposed`, `syncProposed`, `showProposed`, `panels`, `rowsOf` |
| Validation | `validate`, `applyAgeRules`, `personaValid`, `readValue`, `collectInputs` |
| Draft save/restore | `snapshot`, `saveDraft`, `applyDraft`, `isEmptyDraft` |
| Results | `runAnalysis`, `renderResults`, `renderStrategies`, `renderBacktestPanel`, `renderProjectionPanel`, `renderPortfolioChart`, `portfolioRequest`, `breakEven` |

### `server/`  (Python standard library only)
| File | Role |
|---|---|
| `app.py` | `Handler` (routes, static files, 1 MB body cap, 127.0.0.1), `ROUTES` table |
| `service.py` | one function per route: `analyze`, `project`, `project_portfolios`, `stock_lookup`, `industries`; input checks `_holdings`, `_choice`, `_number` |

### `backtest/`  (the looking-back engine and the retirement engine)
| File | Role | Key functions |
|---|---|---|
| `registry.py`, `contracts.py`, `providers.json` | loads one provider per asset kind; the `HistoricalSeries` every provider returns | `Registry.history`, `latest_date`, `capabilities` |
| `providers/` | the history sources, section 7 | `benchmarks/` (S&P 500), `equity/` (FF49, listed stocks), `funds/` (mutual funds, ETFs), `rates/` (T-bill) |
| `engine.py` | portfolios and metrics | `run_backtest`, `load_histories`, `_portfolio`, `_friction`, `metrics`, `breakeven_years` |
| `projection.py` | retirement projection | `project_retirement` |
| `runner.py` | parse input, evaluate, write CSVs | `clients_from_data`, `evaluate_client`, `_holding`, `_result`, `main` |
| `workflow.py`, `equity_workflow.py`, `commands.py`, `models/` | single-asset history, FF3 model and forecast commands (`python -m backtest ...`) | `historical_replay`, `model_report`, `equity_forecast` |
| `market_data.py`, `prototype.py` | the earlier price-series loader and a reference script, no longer on the analyze path (only the audit script and `test_backtest` use them) | |
| `outputs/` | demo and research outputs | |

### `core/`  (shared logic)
| File | Role | Key functions |
|---|---|---|
| `transition.py` | sell and buy charges on the before/after difference | `Position`, `evaluate` |
| `month_rules.py` | calendar-month rule | `month_is_complete`, `stub_fraction` |
| `history.py` | one price-history CSV per asset type | `load_registry`, `load_series`, `build_panel` |
| `asset_projection.py` | the projection engine | see section 5 |
| `industry_map.py` | ticker to one of 49 industries | `parse_definitions`, `build_lookup`, `map_row`, `build_map` |
| `stock_proxy.py` | stock to industry regression and forecast | see section 4 |
| `tbill.py` | T-bill rate model for Treasury and money market | see section 6 |

### `projections/`  (teammates' standalone scripts, not used by the app)
| Folder | What it is | Overlap with the app |
|---|---|---|
| `S&P500/` | original S&P projection package (its CLI and 11 of its tests need `arch`; all pass in `.venv`) | `core/asset_projection.py` repeats its S&P loading and bootstrap on purpose, so the app runs without `arch`; `tests/test_projection_consistency.py` keeps the two in step |
| `Individual Stocks/simulation.py` | projects all 49 industries to 2050 from historical factor means | same regression idea as `stock_proxy`, but its return level is the 100-year mean (market about 12.7% a year), not the app's scenarios; it drops the regression noise and bootstraps months independently |
| `TBill/` | T-bill real-growth projection 2026-2050 | `core/tbill.py` uses the same AR(1); its no-shock path matches `tbill_projection.csv` to rounding error. The app uses only the nominal part and converts to real with each client's own inflation |

### `data/`
One copy of each file, in the place the code reads it. The equity files live in `data/equity/`, where the provider
registry (`backtest/providers.json`) and the funds code expect them; `core/` reads them from there too.

| File | What it is |
|---|---|
| `S&P_500_Historical_Data.csv` | daily S&P 500 (price only); the projection starts from its last date |
| `sp500-dividend-yield.csv` | monthly S&P 500 dividend yield in %, 1871-2026; adds the dividends back in `SP500_TR` (source not recorded yet) |
| `TBill.csv`, `Inflation rate.csv` | yearly 1-year Treasury yield (FRED DGS1) 1962-2026; yearly inflation 1914-2026 |
| `shiller-monthly.csv` | Shiller-style monthly return and CPI since 1871. Used for the monthly CPI behind the real (inflation-adjusted) backtest and replay (`core/inflation.py`). Its return column is only a cross-check: built from monthly average prices, so it is smoother than month-end data (source not recorded yet) |
| `equity/49_Industry_Portfolios.csv` | Fama-French 49-industry monthly returns (value-weighted is the first table), firm counts, average size |
| `equity/F-F_Research_Data_Factors.csv` | Mkt-RF, SMB, HML, RF monthly (market-wide, the same for every stock) |
| `equity/cik_ticker_sic.csv`, `equity/Siccodes49.txt` | SEC ticker list with SIC codes; SIC ranges per industry |
| `equity/ticker_industry49.csv` | generated by `python -m core.industry_map` from the three files above (10,404 tickers: 86% mapped, 1,390 no SIC, 44 SIC outside the 49) |
| `funds/`, `mf_etf_data/` (not installed here) | fund sources for the `MUTUAL_FUND` and `ETF` providers |
| `history/` | optional one CSV per asset type (see its README) |
| `sample_inputs/` | personas for testing the page |
| `2026-State-Individual-Income-Tax-Rates-Brackets.xlsx` | state tax rates (not used yet) |

### `tests/`
`test_stock_proxy.py`, `test_tbill.py`, `test_industry_map.py`, `test_asset_projection.py`, `test_history.py`,
`test_backtest.py`, `test_transition.py`, `test_server.py`, `test_sample_inputs.py`, `test_projection_consistency.py`.

---

## 4. The stock pipeline (ticker to forecast)

| Step | What happens | Function |
|---|---|---|
| 1 | Clean the ticker (`brk.b` becomes `BRK-B`) | `stock_proxy.normalise_ticker` |
| 2 | Look it up: ticker, SIC code, industry, or why not (`not_found`, `no_sic`, `sic_not_in_49`) | `resolve` |
| 3 | If the advisor picked an industry, that wins (also for a stock with no ticker) | `resolve_with` |
| 4 | Industry monthly returns and the market factor | `read_tables`, `load_universe` (cached by file time) |
| 5 | Mkt-RF, SMB, HML, RF | `load_factors` |
| 6 | Regress excess return on the factors over the latest 240 months: alpha, betas, R2 | `fit_industry` |
| 7 | Bundle the fit with the chosen settings | `build_proxy` -> `StockProxy` |
| 8 | Monthly forecast steps from the S&P steps | `stock_log_steps` |
| 9 | Used in the charts | `asset_projection.project` (`_stock_proxy`) |
| 10 | Backtest history for the stock | not here: the backtest's own `LISTED_EQUITY` provider (section 7). `stock_lookup` applies its rules (exchange, security type) so "mapped" means it will run |

What the forecast does each month (`stock_log_steps`):
`stock step = S&P step + (beta - 1) x (S&P surprise) + drift tilt + company-specific noise`

- "S&P surprise" is the S&P's move that month minus its normal monthly move. The S&P paths are the stand-in for the whole market, so every holding sees the same market shocks and they fall together.
- Years 1-5 use the stock's own loadings; years 5-10 fade straight into the S&P (`StockProxy.blend`: weight 1.0 through year 5, 0.8 in year 6, 0.4 in year 8, 0 from year 10); after year 10 it is the S&P plus the noise.
- The scenario sets the market's level, so the stock follows it. The stock has no growth rate of its own. The cash rate (3.5%, from `ASSET_MODELS["TREASURY"]`) sets the equity risk premium that scales the beta effect.
- Alpha is stored but not used (`ALPHA_WEIGHT = 0`).
- Company-specific noise stays for the whole forecast and does not move the median.

### 4.1 Worked example: AAPL
- SIC 3571 gives Hardw (Computers). Regression on 2006-10 to 2026-09 (240 months): Mkt-RF 1.18, SMB -0.06, HML -0.15, alpha +2.7% a year (stored, t about 0.8, not used), regression noise 14% a year, R2 0.64.
- Projection (base scenario): median growth about 5.4% a year, a little under the 5.5% market.
- Backtest: Hardw's actual returns over the last 10 years, 22.6% a year with a 33% worst drawdown. This is far above the forward 5.4% because it covers an unusually strong stretch for tech. The two numbers answer different questions and the report should say which one is meant.

### 4.2 Company size and the industry pick (page and API)
- The industry dropdown and the company-size dropdown appear only when the ticker is not found (`not_found`, `no_sic`, `sic_not_in_49`). For a found ticker they are hidden and cleared.
- An industry the advisor picks wins over the ticker map. An unknown industry name falls back to the generic single-stock assumption with a note saying why.
- Size sets the company-specific volatility only: large 20%, mid 30%, small 40% a year (`SIZE_VOL`, assumptions). Example, $100,000 in Drugs for 15 years:

| Size | 10th | Median | 90th | Chance below the start |
|---|---|---|---|---|
| Large | $52k | $205k | $785k | 26% |
| Mid | $35k | $207k | $1.17M | 31% |
| Small | $22k | $206k | $1.81M | 34% |

- Size does not change the industry loadings, the backtest, or the retirement growth (the median is unchanged).

### 4.3 If the ticker is not found
- No industry picked: the generic single-stock placeholder (7% median growth, 28% volatility, 0.65 correlation to the S&P). This covers about 14% of tickers (foreign ADRs, funds, shells, odd tickers).
- A stock that is not in the S&P 500 is treated the same as one that is: only the ticker lookup matters. Small and OTC stocks get their industry's loadings, which are dominated by large companies, so their size exposure is understated; the size choice above is the correction.

### 4.4 Why these choices (tests run on the data)
- **Alpha off.** For 49 industries and 16 cut-off dates (1975-2021), predicting the next 5 years of excess return: error 0.766 %/month with no alpha, 0.857 with the full alpha; shrinking by t2/(t2+4) gave 0.790 and "only if |t| > 2" gave 0.808. Using alpha made the forecast worse at every window.
- **Window 240 months.** Betas only: 60 months 0.780, 120 0.776, 240 0.766, 360 0.775, 600 0.780, all history 0.788; assuming every industry moves like the market gave 0.785. Alpha estimates move a lot with the window (Hardw: +14.0% a year at 60 months, +2.7% at 240, +3.9% over all history).
- **Dividends.** Everything is price-only, for the stock and for ETFs alike, so stock-versus-ETF comparisons stay consistent. Adding dividends would be one change for all equity types together (about 2% a year).

---

## 5. The projection engine (`core/asset_projection.py`)

1. `load_sp500_monthly` turns the daily file into monthly log returns (close of month / close of previous month; an unfinished last month is dropped).
2. A market is built from those returns, pinned to a scenario (`SCENARIOS`: low 3.5%, base 5.5%, historical).
3. `project` runs one holding on those paths according to its type (`ASSET_MODELS`).
4. `project_portfolio` adds holdings path by path, so they move together.

Bootstrap block length: `build_market` and `build_panel_market` take `mean_block` (months). The default is 12
(`MEAN_BLOCK`). `mean_block="auto"` asks `optimal_mean_block`, which uses `arch` (Politis-White with the
Patton-Politis-White correction, on squared demeaned returns): about 12.3 months for the S&P 500 file, which supports
the default. "auto" without `arch` installed raises a clear error. The page and API do not expose it.

| Market builder | Method |
|---|---|
| `build_market` / `build_panel_market` | block bootstrap (mean block 12 months), joint across assets with a history file |
| `build_fixed_market` | one deterministic path |
| `build_replay_market` | each historical window replayed |
| `build_stress_market` | dotcom, gfc, covid, rates2022 |

| Asset kind | Projected as |
|---|---|
| equity | S&P path |
| variable | S&P path less the contract fee |
| indexed | clipped annual S&P return |
| fixed | contract or cash rate (CD, fixed annuity) |
| short_rate | T-bill rate model (Treasury, money market), section 6 |
| assumption | placeholder median, volatility and correlation, or the asset's own history file |
| stock with industry | S&P path plus the industry tilt (section 4) |

Value of a holding at year k: `amount x growth x (1 - fees)^elapsed`; real value divides by `(1 + inflation)^elapsed`.
A partial first month (data ends mid-month) is a "stub" step (`stub_fraction`). The projection starts from the S&P
file's last date, not from today.

**Retirement check (individual stocks and every other asset type).** `ProjectionResult.retirement()` calls `retirement_outcome()`: the chance the money lasts from age 70 to 90 (4% of the starting balance withdrawn in year 1, raised by the projection's inflation) and the age it runs out. `python -m core.asset_projection INDIVIDUAL_STOCK 50000 20` prints it for every method.

**How the probability is found.** `retirement_outcome()` tests every simulated path on its own.
1. Take the path's value at each year end from age 70 to age 90 (20 years); the starting balance is 1.
2. Each year the balance grows by that path's value change for the year (value at year end / value at year start, fees included), then the withdrawal comes out: 4% of the starting balance in year 1, raised by the projection's inflation (2.5% default) every year.
   Formula: `balance = balance x growth - withdrawal`.
3. If the balance goes below zero the withdrawal could not be paid in full; that year's age is the path's run-out age and the path counts as failed.
4. Probability the money lasts to 90 = paths that never ran out / all paths.
5. Run-out age is reported as the earliest age any path ran out, the median age among failed paths, and the age on the median path (blank if it never runs out).


---

## 6. T-bill: backtest and projection (`core/tbill.py`)

Both use the yearly 1-year Treasury yield in `data/TBill.csv`. Applies to `TREASURY` and `MONEY_MARKET`.

### Backtest (looking back): `backtest/providers/rates/tbill.py`
- Registered in `providers.json` as the kinds `TREASURY` and `MONEY_MARKET` (file `data/TBill.csv`, monthly, total return).
- Each year's actual yield compounds smoothly over that year's twelve months, so the December level is the product of (1 + yield).
- Example, yields 2016-2025: 0.61, 1.20, 2.33, 2.05, 0.37, 0.10, 2.80, 5.08, 4.69, 3.91%. Over those ten years the series grows 2.30% a year. No drawdown or volatility.
- It takes no ticker: a holding of these kinds with a fund ticker (for example SHY) is refused with `unknown_identifier`; name a fund as Mutual fund or ETF instead. Daily history and dates outside 1962-2026 are refused (`unsupported_frequency`, `partial_coverage`).
- It is total return, so it replays beside funds, industries and stocks. Beside an S&P 500 holding the engine swaps the S&P to its total-return proxy (section 7).
- It reads the file through `core.tbill.model`, so the backtest and the projection share one parser.

### Projection (looking forward): `rate_paths`, `step_log_growth`, called from `asset_projection.project`
- The yearly yield follows a mean-reverting AR(1) fitted to 1962-2026: `r[next] = mu + phi (r - mu) + shock`, with mu 5.03%, phi 0.911, shock size 1.37%, started at the latest yield, 3.93%. Rates are floored at 0.
- No shocks (fixed, replay and stress methods): 3.93, 4.03, 4.12, 4.20, 4.27, 4.34, 4.40% (2027 check: 5.03 + 0.911 x (3.93 - 5.03) = 4.03).
- With shocks (bootstrap): a random amount is added each year, so rates wander, for example 3.93, 2.93, 1.31, 1.30, 2.21, 4.01, 4.25%.
- Each month earns its year's rate divided by 12 (log). Treasury and money market share one set of rate paths. They are independent of the equity paths.
- $100,000 over 20 years: about $241,600 with no shocks (4.51% a year); with shocks about $159k to $396k (10th to 90th), median about $244k.

### Fallbacks
In the projection, an explicit contract rate from the advisor wins and gives a plain fixed rate. If `TBill.csv` is missing, Treasury and money market use their old fixed rates (3.5% and 4%).

---

## 7. Backtest history: providers, window and data

The backtest reads history only through `backtest/registry.py`: one provider per asset kind, listed in
`backtest/providers.json`, each returning a `HistoricalSeries` (dated levels, frequency, return basis, source).

| Kind (`asset_class`) | Provider | Basis, frequency | Source file (in `data/`) |
|---|---|---|---|
| `SP500_INDEX` | `providers/benchmarks/sp500_index.py` | price return, daily or monthly | `S&P_500_Historical_Data.csv` |
| `SP500_TR` (not chosen by the advisor; the engine swaps it in, below) | `providers/benchmarks/sp500_total_return.py` | total return, monthly: the Fama-French market return (Mkt-RF + RF), a proxy for the S&P 500 | `equity/F-F_Research_Data_Factors.csv` |
| `FF49_INDUSTRY` | `providers/equity/ff49_industry.py` | total return, monthly | `equity/49_Industry_Portfolios.csv`, `equity/Siccodes49.txt` |
| `LISTED_EQUITY` (a stock; the page's `INDIVIDUAL_STOCK` maps here, or to `FF49_INDUSTRY` when an industry is picked) | `providers/equity/listed_equity.py` | total return, monthly; industry proxy or actual | `equity/cik_ticker_sic.csv` |
| `MUTUAL_FUND`, `ETF` | `providers/funds/provider.py` | total return, monthly; observed, backcast or holdings proxy | `mf_etf_data/...` |
| `TREASURY`, `MONEY_MARKET` | `providers/rates/tbill.py` (section 6) | total return, monthly | `TBill.csv` |

To add a kind: write a provider with `build(data_dir, dependencies)`, then list it in `providers.json`.

### How the window and frequency are chosen (`service.analyze`, `engine.load_histories`)
- `end` is the earlier of yesterday and the latest date the held kinds' providers cover (`Registry.latest_date`); `start` is `end` minus 11 years (`DEFAULT_WINDOW_YEARS`). The page sends no options. The API accepts `options.start` and `options.end`; `backtest/runner.py` takes `--start` and `--end`.
- The frequency is monthly if any held kind is monthly, otherwise daily. Monthly history is replayed over the longest run of month ends every holding shares (`_shared_monthly_range`), and the response notes the range used when it is shorter than requested.
- Every holding must share one return basis. The S&P 500 file is a price index (no dividends, about 2% a year below total return); funds, industries and T-bills are total return. When an `SP500_INDEX` holding sits beside total-return holdings, `engine.load_histories` replays it on `SP500_TR` instead and the response says so in a note. The proxy is the Fama-French market, correlation 0.99 with the S&P 500 price index since 1990, 2.1% a year higher. If `SP500_TR` is disabled or cannot cover the range, the portfolio is `incomplete` with `different_return_basis`. An S&P-only portfolio stays on the price index and still gets retirement values.
- A holding whose kind has no provider, whose source file is missing, or whose history does not cover the range, makes the response `status: "incomplete"` with a reason per holding. Nothing is estimated silently.
- The projection charts are independent of all this: they read the S&P file, `core/tbill.py` and `core/stock_proxy.py`, and start at the S&P file's last date.

---

## 8. Where the assumptions live

| Assumption | Value | Place |
|---|---|---|
| Scenario median growth | low 3.5%, base 5.5% | `asset_projection.SCENARIOS` |
| Placeholder growth, volatility, correlation per type | various | `asset_projection.ASSET_MODELS` (marked PLACEHOLDER) |
| Bootstrap block length | 12 months (arch suggests 12.3) | `asset_projection.MEAN_BLOCK`, `mean_block="auto"` |
| Stock regression window | 240 months | `stock_proxy.WINDOW_MONTHS` |
| Stock explicit period / merge | 5 / 5 years | `stock_proxy.EXPLICIT_YEARS`, `MERGE_YEARS` |
| Alpha weight | 0 | `stock_proxy.ALPHA_WEIGHT` |
| Company-specific volatility by size | 20 / 30 / 40% | `stock_proxy.SIZE_VOL` |
| Cash rate for the equity premium | 3.5% | `ASSET_MODELS["TREASURY"].median_cagr` |
| T-bill long-run mean | fitted, about 5.0% (includes 1970s-80s) | `tbill.LONG_RUN_MEAN` (None = fitted) |
| Backtest window | 11 years back from the earlier of yesterday and the data's end | `service.DEFAULT_WINDOW_YEARS`, `Registry.latest_date` |
| Capital gains / conversion tax | 15% / 24% flat | `service.analyze` options, `engine._friction` |
| Utility score | `100 x (survival + w x CAGR - (1-w) x drawdown)` | `runner._result` |

The scenario numbers and placeholders are mine, not sourced. The case suggests 3.0 / 5.0 / 6.5 for scenarios.

---

## 9. Known gaps

- The retirement engine uses one growth rate, so the simulated range (and the stock's company-specific volatility) never reaches the survival score. Its rate is each holding's trailing 10-year return, so it is a historical scenario and can be optimistic after a strong decade.
- Costs show $0 because the page does not collect cost basis, account type, exit charge or fees.
- Real tax brackets and state tax are not implemented; NIIT is not modelled.
- The T-bill model's long-run mean (about 5.0%) includes the 1970s-80s; the last 10 years averaged 2.65%, so the projected rate rises toward 4.9% by 2050, above the old 3.5% placeholder. Its rates are independent of the equity paths.
- The backtest has no provider for bond funds, corporate, municipal, gold, crypto, CDs and annuities, so a portfolio holding them comes back `incomplete` (the page says why and still shows projections). Mutual funds and ETFs need `data/mf_etf_data/...`, which is not in this checkout, so they are `incomplete` with reason `data_missing` until it is installed.
- A stock the backtest refuses (OTC, shells, non-operating codes) can still be projected and backtested through an industry the advisor picks.
- The projection charts are price-only for the S&P-based types (no dividends) while the T-bill model is all interest, so equities look about 2% a year weaker next to cash than on a total-return basis. The backtest no longer has this problem (section 7). Everything is nominal unless labelled real.
- A small or off-index stock gets its industry's loadings; only the volatility choice reflects its size.
- No suggested strategy when the advisor gives no proposal.
- Deliverables still to produce: results CSV/JSON from the final run, client proposal PDF, technical report, 12-slide deck.

---

## 10. Cleanup log

Removed as redundant: `stationary_bootstrap` (unused wrapper, `core/asset_projection.py`), `load_sp500_monthly_log_returns`
(one-line wrapper; tests use `load_sp500_monthly()[1]`), `_ticker` in `service.py` (same as `_choice`), and the second
cached industry loader in `asset_projection.py` (`stock_proxy._cached_universe` is the only one).

Also removed: the stock hook in `market_data.py`, `stock_proxy.industry_prices`, `asset_projection.stock_forward_cagr` and
`engine._forward_cagr` (the retirement values they fed are no longer computed for these portfolios), the duplicate equity data files in
`data/` (one copy now, in `data/equity/`), and the T-bill provider's invented future months. `tbill.LONG_RUN_MEAN` now takes effect at run time.

Still open: `resolve` plus `resolve_with` could be one function; `backtest/prototype.py` and the unused
`adjusted_prices` / `_default_market` in `market_data.py`; the bootstrap index function exists in both
`core/asset_projection.py` (`bootstrap_indices`) and the teammate's `sp_projection/simulation.py`
(`stationary_bootstrap_indices`), kept in step by `test_projection_consistency.py`.

---

## 11. After-tax comparison, bad years and the index backtests (added later)

**Engine 2: `projections/new/` (Fenil's CI vs PI engine) behind `/api/compare` and `/api/compare_intake`.** It needs
no market data. `server/compare_intake.py` turns the intake form into its input (`convert`), and turns the Monte
Carlo into Switch / Leans switch / Leans keep / Keep (`verdict`: switch if ahead in at least 65% of simulations and
the money lasts at least as often; leans switch if ahead in more than 50%; leans keep if ahead in 35-50% or the money
runs out more often; keep if ahead in at most 35%; a missing cost basis turns a Switch into Needs cost basis). Across
scenarios (`overall_verdict`): the shared verdict when they agree, otherwise Base's, softened to a lean.

| Piece | File |
|---|---|
| Day-1 sell, keep, buy, taxes and costs; year-by-year to age 90 | `projections/new/projection.py`, `assets.py`, `taxes.py` |
| Monte Carlo on paths drawn from real history (current and every option on the same paths), ranking | `projections/new/scenarios.py`, `server/history_mc.py` |
| A scenario may carry a yearly rate path (`paths`), which is how a history draw is applied | `projections/new/assets.py` (`scenario_rate`) |
| Service and routes | `server/service.py` (`compare`, `compare_intake`), `server/app.py` |
| Page: assumptions block and the verdict card | `input_page/index.html`, `app.js` (`compareSettings`, `renderComparison`) |

**Bad years.** Engine 2 (the after-tax comparison, the score, the recommender) draws whole calendar years from real
history (`server/history_mc.py`), so bad years come with their real frequency, depth and clustering and the same
years hit every asset. Engine 1 (`core/asset_projection.py`, the research package) keeps its parametric rule:
`build_bad_years_market` (random) and `build_early_bad_years_market` (first N years bad).

**Index backtests.** `backtest/providers/annuities/` holds the Dow Jones, Nasdaq Composite and Russell 2000 price
providers (registered as `DJIA_INDEX`, `NASDAQ_INDEX`, `RUSSELL2000_INDEX`); the S&P 500 stays in `benchmarks`. The
CI→PI script is `backtest/Annuities/Annuity_backtest.py`, built on the fund script like the T-bill one (price only,
no contract terms). The app's backtest has two annuity providers: `INDEXED_ANNUITY` (`providers/annuities/indexed_annuity.py`,
`crediting.py`: credits an index once a year, min(max(participation x index return, floor), cap), flat between
anniversaries) and `FIXED_ANNUITY` (`fixed_annuity.py`: compounds at the guaranteed rate). Annuity terms are
manual inputs with no defaults, listed in `backtest/annuity_terms.py` (`ANNUITY_REQUIRED`): issue date, tax wrapper
(qualified or non-qualified), contract status (accumulation or annuitised), accumulation term, surrender schedule,
free withdrawal, payout rate or amount with its frequency, payout start date, plus the guaranteed rate (FA) or the
index benchmark, cap, floor and participation (FIA). A row that lacks any is refused. `prepare_rows` turns the
surrender schedule and issue date into the exit charge a sale today would pay, and refuses a proposal that sells an
annuitised contract. The after-tax comparison passes the wrapper, schedule, free withdrawal and contract year to
engine 2. Mutual funds and ETFs carry an expense ratio (a yearly cost) and a CDSC (a one-time charge when sold:
`exit_surrender_pct` in the backtest, `exit_charge` in the projection, which shows values net of it). The holdings
dropdown offers mutual fund, ETF, individual stock, money market, corporate bond, other, FA and FIA; index, T-bill,
bond fund, municipal bond, CD, REIT, crypto, commodity and variable annuity are no longer offered (an older file
that holds one still opens). The Dow, Nasdaq and Russell series are allowed beside total-return holdings
(`PRICE_ONLY_ALLOWED` in `backtest/engine.py`) with a note that they are understated by their yield.

**Switch backtest API.** The three CI→PI scripts (funds & ETF, T-bills, annuity indexes) share one engine,
`backtest/switch.py` (`run_switch` returns data, `report` prints the scripts' tables A-D); each script is a thin
command line over it. The server serves it as `POST /api/switch_backtest` (every history source at once: indexes,
then T-bills, then funds, then the scenario rate) and `/api/switch_backtest/funds | tbills | annuities` (one script's
sources). The body is the intake form or a projection input, plus an optional `backtest` object: `start`, `end`,
`scenario`, `income_tax`, `gain_tax`, `tickers` {holding id: ticker}. Per option it returns the holdings with what
each grows with, the day-1 costs, `yearly` (A), `later_switch` (B), `monthly` (C) and, with T-bills, `tbill_model` (D).
The SEC fund archive is read from `MP3_SEC_DATA` (default: the folder beside the repo); tests: `test_switch_backtest.py`.
The page calls it from `runAnalysis()` with the same intake payload and draws it with `renderSwitchBacktest()` in
`input_page/app.js` (a "Switch backtest" block after the Backtest charts; it fills in when its answer arrives, since
fund lookups take a few seconds). `test_page_switch_backtest.py` runs that page code in headless Chrome or Edge
against the real server (skipped when neither is installed).

**Open:** the backtest's "Recommended / Retain current" and the comparison's verdict come from different engines
and can disagree; the after-tax comparison takes about 4 seconds per 100 draws per option; growth rates per scenario
are fixed in `server/compare_intake.py` (no per-holding rate field on the page); the Nasdaq file's 2015-12-31 level
(5,622.56) differs from the public Composite close (about 5,007), so check its source.

**Income tax: federal + state, from the provided data.** `projections/new/taxes.py` now reads the federal brackets
(single, married filing jointly, head of household) and the long-term capital gains limits (all four statuses) from
`data/2026 Tax Brackets and Federal Income Tax Rates  Tax Foundation.xlsx` and `data/LTCG Tax Rates 2026.xlsx`, and
the state brackets from `data/2026-State-Individual-Income-Tax-Rates-Brackets.xlsx`; `FEDERAL_SOURCE` says whether the
files or the built-in IRS constants were used (the constants are the fallback, and married filing separately keeps
them because the file has no table for it). Brackets are built from each row's lower limit, so the typo in the file's
married-filing-jointly upper limit (758,700) cannot shift a threshold. `server/tax_rates.py` turns a client's filing
status, state and income into the backtest's two rates (capital gains: federal 0/15/20% plus the 3.8% net investment
income tax plus state; ordinary income: federal brackets plus state), measured on the actual unrealised gain. They
replace the flat 15% and 24% in `/api/analyze` and `/api/switch_backtest` unless the request gives a rate; a form with
no income falls back to the flat rates and says so. The after-tax comparison already used these rules.

**Approval deadline: the planning horizon, not retirement.** In `backtest/engine.py` a proposed change is approved only
if its cost is paid back (break-even, and a sustained lead over the keep-current path) within `planning_age -
current_age` years. `planning_age` defaults to 90 (`DEFAULT_PLANNING_AGE`); a request can set it
(`options.planning_age`) and a client can carry its own (`planning_age` on the client row, which wins). It used to be
`retirement_age - current_age`, which is 0 for a client who is already retired, so no switch with any cost could be
approved for a retiree. The reason code for a missing sustained lead is now `no_sustained_break_even_within_horizon`
(it was `..._before_retirement`). A working-age client's deadline is now to age 90 rather than to retirement.

**Purchase date: judged on the date of the switch, not the replay's first date.** The backtest replays history from
years ago, but a holding's age matters on the day the client really switches. `run_backtest(..., decision_date=...)`
(default today; the service passes today) is the date a purchase date is compared with: it sets short or long term for a
stock's capital gain (more than one year held is long term) and the CDSC step and redemption window of a fund
(`held_on` in `providers/funds/wrapper.py`). Before, the comparison was with the replay's first date, so any holding bought
in the last ten years was reported as "Purchase date follows the trade date", and for a listed stock that stopped the whole
analysis. A purchase date after the decision date is still refused, with a message that says so.

**One survival rule: the money "lasts to age 90" when every withdrawal for an age before 90 is paid.** Defined once in
`core/retirement_rule.py` (`last_funded_age`, `withdrawals_tested`): each year the balance grows and then pays that year's
withdrawal, so ages 70..89 are 20 withdrawals and the balance at the start of age 90 (the "wealth at age 90" shown
everywhere) is not negative. A shortfall in the year of age 90 itself is outside the horizon (it is still reported as
`first_unfunded_age`). A client already at 90 or older is tested for the current year. Used by the backtest
(`backtest/projection.py`, `survival_prob_age_90`), the Monte Carlo (`retirement_outcome` in `core/asset_projection.py`
and its copies in `projections/S&P500` and `projections/TBill`), the portfolio funding card (`retirement_funding`) and
the after-tax comparison (`projections/new/projection.py` tests ages up to 89). Before, the backtest and the funding
card also needed the withdrawal at age 90 (21 withdrawals), so with no growth and 4.9% a year withdrawn the Monte Carlo
said the money lasted and the backtest said it failed at 90. `tests/test_retirement_rule.py` keeps the engines agreeing.
A client who first withdraws at age 90 or later has nothing to fund before the horizon, so the rule reports that the
money lasts.
