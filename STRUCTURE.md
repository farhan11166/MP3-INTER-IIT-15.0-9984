# How the project is put together

An advisor-facing tool for the Inter IIT Tech Meet 15.0 LPL Financial case. It compares a client's current
investments (CI) with one or more proposed investments (PI), net of transition costs and taxes, and projects how
each would grow. The core is plain arithmetic: deterministic, explainable, no ML.

Run it: `python3 -m server`, then open http://127.0.0.1:8000. Tests: `python3 -m pytest tests -q`.

---

## 1. The three engines (do not mix them up)

| Engine | Question it answers | Looks | Where | Feeds |
|---|---|---|---|---|
| **Backtest** | What would have happened with CI / PI / RI? | back | `backtest/engine.py`, `runner.py` | Summary + Backtest tabs, results CSV |
| **Retirement engine** | Does the money last, with withdrawals? | forward, one rate | `backtest/projection.py` | Survival and the utility score |
| **Projection engine** | What range of outcomes might each holding have? | forward, thousands of paths | `core/asset_projection.py` | Projection tab (fan charts) |

The only link between the projection engine and the retirement engine today is individual stocks: a mapped stock's
median growth from the projection engine (`stock_forward_cagr`) is used as its rate in the retirement engine.
Everything else in the retirement engine uses the trailing 10-year return of the holding's price history.

---

## 2. What happens when the advisor clicks "Run analysis"

```
input_page/app.js  runAnalysis()
   |-- POST /api/analyze              -> server/service.py analyze()            (backtest + retirement)
   |-- POST /api/project_portfolios   -> service.project_portfolios()           (whole-portfolio fan chart)
   |-- POST /api/project  (per holding)-> service.project()                     (per-holding methods)
   v
renderResults() -> renderStrategies / renderBacktestPanel / renderProjectionPanel (charts via charts.js)
```

Other calls from the page: `/api/stock_lookup` (ticker box), `/api/industries` (industry + size dropdowns).

### /api/analyze
```
service.analyze
  -> runner.clients_from_data        parse the page's JSON into Client / Sleeve / Holding
  -> runner.evaluate_client          one client
       -> engine.run_backtest        build CI, PI, RI portfolios
            -> engine._load          price series per holding  -> market_data.MarketData.series()
            -> engine._growth        series -> growth path (fee drag applied)
            -> engine._friction      day-1 costs per sleeve    -> core/transition.evaluate()
            -> engine._fund          fund the purchases from sale proceeds
            -> engine._portfolio     values, metrics, projection_cagr   (uses _forward_cagr for stocks)
            -> engine.metrics        CAGR 1-10y, drawdown, volatility, Sortino
            -> engine.breakeven_years / empirical_breakeven
       -> runner._project            -> projection.project_retirement()   wealth at eval ages, first unfunded age
       -> runner._result             one results row (32 columns) incl. utility score
  -> service._chart_series           month-end downsampling for the page
```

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
| `service.py` | one function per route: `analyze`, `project`, `project_portfolios`, `stock_lookup`, `industries`; input checks `_holdings`, `_ticker`, `_choice`, `_number` |

### `backtest/`  (the looking-back engine and the retirement engine)
| File | Role | Key functions |
|---|---|---|
| `market_data.py` | price history per holding | `MarketData.series` (cache, Yahoo if online, local S&P, fixed rate; mapped stocks use the industry), `ASSET_CLASS_PROXIES` |
| `engine.py` | portfolios and metrics | `run_backtest`, `_portfolio`, `_friction`, `_forward_cagr`, `metrics`, `breakeven_years` |
| `projection.py` | retirement projection | `project_retirement` |
| `runner.py` | parse input, evaluate, write CSVs | `clients_from_data`, `evaluate_client`, `_holding`, `_result`, `main` |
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

### `projections/`  (teammates' standalone scripts, not used by the app)
`S&P500/` is the original S&P projection package (its outputs are compared by `tests/test_projection_consistency.py`;
its CLI needs the `arch` library). `Individual Stocks/simulation.py` projects all 49 industries to 2050 from
historical factor means; it does not use the app's scenarios.

### `data/`
| File | What it is |
|---|---|
| `S&P_500_Historical_Data.csv` | daily S&P 500 (price only); the projection starts from its last date |
| `49_Industry_Portfolios.csv` | Fama-French 49-industry monthly returns, firm counts, average size |
| `F-F_Research_Data_Factors.csv` | Mkt-RF, SMB, HML, RF monthly |
| `cik_ticker_sic.csv`, `Siccodes49.txt` | SEC ticker list with SIC codes; SIC ranges per industry |
| `ticker_industry49.csv` | generated by `python -m core.industry_map` (10,404 tickers) |
| `history/` | optional one CSV per asset type (see its README) |
| `sample_inputs/` | five personas for testing the page |
| `2026-State-Individual-Income-Tax-Rates-Brackets.xlsx` | state tax rates (not used yet) |

### `tests/`
`test_stock_proxy.py`, `test_industry_map.py`, `test_asset_projection.py`, `test_history.py`, `test_backtest.py`,
`test_transition.py`, `test_server.py`, `test_sample_inputs.py`, `test_projection_consistency.py`.

---

## 4. The stock pipeline (ticker to forecast)

| Step | What happens | Function |
|---|---|---|
| 1 | Clean the ticker (`brk.b` becomes `BRK-B`) | `stock_proxy.normalise_ticker` |
| 2 | Look it up: ticker, SIC code, industry, or why not (`not_found`, `no_sic`, `sic_not_in_49`) | `resolve` |
| 3 | If the advisor picked an industry, that wins | `resolve_with` |
| 4 | Industry monthly returns and the market factor | `read_tables`, `load_universe` |
| 5 | Mkt-RF, SMB, HML, RF | `load_factors` |
| 6 | Regress excess return on the factors over the latest 240 months: alpha, betas, R2 | `fit_industry` |
| 7 | Bundle the fit with the chosen settings | `build_proxy` -> `StockProxy` |
| 8 | Monthly forecast steps from the S&P steps | `stock_log_steps` |
| 9 | Used in the charts | `asset_projection.project` (`_stock_proxy`) |
| 10 | Backtest history for the stock | `stock_proxy.industry_prices`, called from `MarketData.series` |
| 11 | Growth rate for the retirement engine | `asset_projection.stock_forward_cagr`, called from `engine._forward_cagr` |

What the forecast does each month (`stock_log_steps`):
`stock step = S&P step + (beta - 1) x (S&P surprise) + drift tilt + company-specific noise`

- Years 1-5 use the stock's own loadings; years 5-10 fade straight into the S&P (`StockProxy.blend`); after year 10 it is the S&P plus the noise.
- Alpha is stored but not used (`ALPHA_WEIGHT = 0`); tested out of sample, using it made the forecast worse.
- Company-specific noise stays for the whole forecast: large 20%, mid 30%, small 40% a year (`SIZE_VOL`). It does not move the median.
- Size and industry choices appear on the page only when the ticker is not found.
- The scenario sets the market's level, so the stock follows it (section 5).

---

## 5. The projection engine (`core/asset_projection.py`)

1. `load_sp500_monthly` turns the daily file into monthly log returns (close of month / close of previous month).
2. A market is built from those returns, pinned to a scenario (`SCENARIOS`: low 3.5%, base 5.5%, historical).
3. `project` runs one holding on those paths according to its type (`ASSET_MODELS`).
4. `project_portfolio` adds holdings path by path, so they move together.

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
| fixed | contract or cash rate |
| assumption | placeholder median, volatility and correlation, or the asset's own history file |
| stock with industry | S&P path plus the industry tilt (section 4) |

Value of a holding at year k: `amount x growth x (1 - fees)^elapsed`; real value divides by `(1 + inflation)^elapsed`.
A partial first month (data ends mid-month) is a "stub" step (`stub_fraction`).

---

## 6. Where the assumptions live

| Assumption | Value | Place |
|---|---|---|
| Scenario median growth | low 3.5%, base 5.5% | `asset_projection.SCENARIOS` |
| Placeholder growth, volatility, correlation per type | various | `asset_projection.ASSET_MODELS` (marked PLACEHOLDER) |
| Bootstrap block length | 12 months | `asset_projection.MEAN_BLOCK` |
| Stock regression window | 240 months | `stock_proxy.WINDOW_MONTHS` |
| Stock explicit period / merge | 5 / 5 years | `stock_proxy.EXPLICIT_YEARS`, `MERGE_YEARS` |
| Alpha weight | 0 | `stock_proxy.ALPHA_WEIGHT` |
| Company-specific volatility by size | 20 / 30 / 40% | `stock_proxy.SIZE_VOL` |
| Cash rate for the equity premium | 3.5% | `ASSET_MODELS["TREASURY"]` |
| Stock growth horizon for the retirement engine | 20 years | `asset_projection.stock_forward_cagr` |
| Capital gains / conversion tax | 15% / 24% flat | `service.analyze` options, `engine._friction` |
| Utility score | `100 x (survival + w x CAGR - (1-w) x drawdown)` | `runner._result` |

The scenario numbers and placeholders are mine, not sourced. The case suggests 3.0 / 5.0 / 6.5 for scenarios.

---

## 7. Known gaps

- The retirement engine uses one growth rate, so the simulated range (and the stock's company-specific volatility) never reaches the survival score.
- Costs show $0 because the page does not collect cost basis, account type, exit charge or fees.
- Real tax brackets and state tax are not implemented; NIIT is not modelled.
- Bond fund, corporate, municipal, gold and crypto have no cached price history, so the backtest uses a constant rate for them (zero drawdown).
- Everything is price-only (no dividends) and nominal unless labelled real.
- No suggested strategy when the advisor gives no proposal.
- Deliverables still to produce: results CSV/JSON from the final run, client proposal PDF, technical report, 12-slide deck.
