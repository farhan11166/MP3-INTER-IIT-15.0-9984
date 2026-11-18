# Equity backtesting implementation plan

November 17, 2026. Planning only.

## Scope for the first release

Retain the S&P 500 price index as the one existing benchmark. Remove the previous 11-ticker universe and its cached series from the active model, default mappings, demo inputs, and fixtures when implementing this plan. That includes both SPY and VFIAX. The S&P 500 price index gets its own explicit identifier and provider. Keep Git history as evidence of previous work.

Use Aarush's point 6 in **Project Plan & Details** (the November 17 copy), particularly pages 3–10 and the data inventory on pages 21–23. It defines the 49-industry proxy for stocks, the Fama–French fit, the concentration adjustment, the five-year explicit forecast, and the later fund look-through model. The Gemini screenshot adds the requirement that asset classes can be plugged in or removed independently and that the frontend calls the Python backend through a local API.

The first milestone covers the S&P 500 benchmark, the 49 US equity industries, and the mapping of an eligible stock ticker to one industry. An individual stock input initially returns a clearly labelled industry proxy. A real single-stock replay can be added as soon as approved ticker-level data arrives. Fund, bond fund, annuity and cash providers come later.

## Data inventory

| Input | Verified contents | Use now |
|---|---|---|
| `cik_ticker_sic.csv` | 10,404 ticker rows, 7,997 distinct CIKs. Includes 7,617 NYSE/Nasdaq rows. Of those, 7,107 match a SIC range, 472 have no numeric SIC, and 38 have a numeric SIC outside the ranges. This is a listing/classification snapshot and contains no dated prices. | Resolve a ticker to the issuer and industry. Exchange and SIC match alone do not establish common-stock eligibility. |
| `Siccodes49.txt` | 49 industry definitions with inclusive SIC ranges. No SIC code is assigned to two different industries in the supplied file. | Build the classification lookup. |
| `49_Industry_Portfolios.csv` | 49 industry columns, in the same order as the SIC definitions. Monthly value-weighted and equal-weighted returns from July 1926 to September 2026, calendar-year returns for 1927–2025, and other portfolio statistics. | Use the monthly value-weighted section for proxy replay and calibration. Keep the other tables distinct. |
| `F-F_Research_Data_Factors.csv` | 1,203 months from July 1926 to September 2026, with `Mkt-RF`, `SMB`, `HML`, and `RF`, plus an annual section. | Use the monthly table for regression. `RF` is a factor-model input and can serve as a labelled T-bill proxy if the team enables one. |
| `data/S&P_500_Historical_Data.csv` | Daily price index from January 2, 1990 to November 11, 2026. The earlier independent check matched 251 FRED closes from December 31, 2024 to December 31, 2025. | Retain as the price-only benchmark. Use the last trading close of each completed month for comparisons at monthly frequency. |
| Twelve-month fund performance, ETF returns, and local caches used in the previous audit | Prior validation material for the old universe. | Preserve the audit as evidence. The new universe does not use those tickers or their caches. |

For actual single-stock history, obtain an approved point-in-time price/total-return source for the chosen sample. It must account for splits, dividends and corporate actions. If we later evaluate historical stock selection or ranking, obtain historical universe membership and delisting returns as well. The current ticker file cannot identify the full historical investable universe.

For later asset providers, obtain share-class IDs, holdings and monthly return histories for mutual funds and ETFs, applicable fee and distribution data, and benchmark returns for bond fund sleeves. A bond yield series needs a separately labelled return model. Annuities require actual contract terms and applicable historical inputs. See [French industry construction](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_49_ind_port.html), [factor definitions](https://mba.tuck.dartmouth.edu/pages/faculty/Ken.French/Data_Library/f-f_factors.html), [FRED price index](https://fred.stlouisfed.org/series/SP500), [SEC Series and Class](https://www.sec.gov/data-research/sec-markets-data/investment-company-series-class-information), [SEC N-PORT](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets), [SEC N-CEN](https://www.sec.gov/data-research/sec-markets-data/form-n-cen-data-sets), and [SEC prospectus data](https://www.sec.gov/data-research/sec-markets-data/mutual-fund-prospectus-riskreturn-summary-data-sets).

## Plug-in architecture

| Component | Responsibility |
|---|---|
| `backtest/contracts.py` | Defines an asset request, historical return series, mapping and provenance, forecast capabilities, and clear unavailable results. The history contract includes frequency, units, return basis, coverage, source ID, and observation dates. |
| `backtest/providers/` | Holds independent providers such as `sp500_index`, `ff49_industry`, and `listed_equity`. The last resolves the ticker and asks for either approved actuals or an explicitly requested industry proxy. Future mutual fund, ETF, bond fund, annuity and cash providers use the same contracts. |
| `backtest/models/` | Owns FF3 fitting, forecast blending, and simulated concentration risk. These models take return series and fitted parameters as inputs. |
| `backtest/engine.py` and `core/transition.py` | Apply common cash flows, compounding, risk metrics, CI/PI/RI comparisons and break-even. The transition module receives validated client and tax inputs. It should not resolve market data or assume the fund's own fees are an extra charge on reported returns. |
| `backtest/runner.py` and `server/service.py` | Use the same engine entry point for CLI and dashboard. Keep the local Python API between the frontend and the engine. The dashboard reads the enabled capabilities and shows the series' source, return basis and status. |

An explicit configuration names each enabled provider and its import path. Load only enabled providers. The shared engine must have no direct imports from optional provider packages and no hardcoded table of asset or ticker defaults. Declare dependencies in configuration, so disabling the industry provider leaves the S&P 500 available and makes listed-stock proxy mode report why it is unavailable. Disabling or physically removing an optional provider must leave the CLI and backend working for the rest.

The current `backtest/market_data.py` can silently substitute S&P 500 or a fixed synthetic path if ticker history is missing. The engine and runner also depend on its shared proxy dictionary. Refactor that coupling first, then replace old demo inputs. If a source or plugin is missing, the requested holding returns a visible status. A CI/PI comparison whose result depends on that holding should remain incomplete. Never silently drop it and change the portfolio weights.

## Execution sequence and acceptance checks

### 1. Establish the historical baseline and provider interface

- Snapshot the supplied files with source and import metadata. A download or import date is different from a historical effective date.
- Parse each CSV by section heading and schema. Normalize months and convert percentage points to decimal returns once. Treat `-99.99` and `-999` as missing. Reject duplicate dates and do not fill gaps with zero.
- Add a strict provider mode for historical runs. Use a small config that enables only S&P 500, FF49 and listed-stock mapping. Replace mixed legacy fixtures with stock-proxy and benchmark examples. Keep a test where an unsupported asset returns a useful status.
- Reconcile the known S&P 500 window at the level of matched dates and closing values. Keep daily output where useful, and aggregate to completed month ends when comparing with monthly industries. A dividend-inclusive comparison needs a matching total-return benchmark. Until then, label the S&P 500 series as price-only beside a total-return series and avoid calling the spread outperformance.

### 2. Map stocks to industries and replay observed returns

- Trim and uppercase the ticker; normalize supported share-class variants. Look up ticker → CIK → SIC → FF49 industry. Keep the CIK as a 10-character identifier and SIC as a 4-character identifier. Keep share classes distinct even when they share a CIK.
- Start with verified US common stocks on NYSE and Nasdaq, consistent with the workflow diagram. Flag OTC, uncertain security types, ADRs and foreign issuers until the team sets scope. A valid operating SIC outside the ranges may map to `Other` under Aarush's rule, with a source flag. Blanks and non-operating codes require a separate status.
- Verify examples against the source files. MSFT → `0000789019` → `7372` → `Softw`; NVDA → `0001045810` → `3674` → `Chips`. Verify all 49 industry headers after trimming and assert that a SIC cannot map to two industries.
- Replay $10,000 from the prior month-end by multiplying the balance by `1 + return` each month. Produce dated balances and source metadata. As a fixed check, `Softw` starts with +5.22% for January 2025 and compounds to $12,192.65 by December using the monthly returns as supplied. A ticker mapped to software uses that research portfolio as its proxy. It cannot be presented as that company's realized wealth.
- Compute drawdown from the monthly observations and annualize monthly volatility with the square root of 12. Label the observation frequency because a monthly path misses losses and recoveries within the month.
- Once genuine ticker data is supplied, reconcile dates, split and dividend handling, daily or monthly returns, and the wealth path against an independent source with the same reinvestment convention. Report the largest gap and offending dates along with the ending value. Exact tie-out is the goal when using identical observations and conventions. The fitted model and proxy each need their own error measures.

### 3. Fit and evaluate the model

- Join industry returns to the factor table by month. For each industry fit `industry_return - RF = alpha + beta_mkt * (Mkt-RF) + beta_smb * SMB + beta_hml * HML + residual`. Record as-of date, sample range, observations, coefficients, R² and residual volatility.
- As a proposed starting point, use an expanding training window with an initial minimum of 120 aligned months, and evaluate later months in order. For a genuine forecast test, fit coefficients and estimate future factor behavior using only data known at each cutoff. A reconstruction using factors realized later can explain past returns, but measure its performance separately from an out-of-sample forecast.
- Evaluate the model against future realized industry returns with monthly error, cumulative wealth error and drawdown. Once actual stock returns exist, measure the difference between the stock and its chosen industry on overlapping months. Full-sample snapshots and current SIC mappings should never be presented as histories known at earlier dates.

### 4. Add the five-year forecast and longer retirement horizons

- Use the FF3 factor model for months 1–60. Simulate correlated factors with a documented, reproducible method using only the calibration period. Feed CI and PI the same market scenarios so their comparison reflects differing holdings.
- Store estimated alpha for diagnostics. The screenshot sets alpha to zero from the first forecast month, while Aarush's written plan says it converges to zero after the explicit forecast period. Use zero forward as the proposed first-release choice and confirm it with Aarush before developing a taper.
- After month 60, blend the equity return component toward the agreed long-run S&P 500 benchmark over a configured horizon. Agree on the taper length and the benchmark's dividend basis before producing retirement forecasts to ages 70, 80 and 90.
- Keep the single-stock concentration penalty as added volatility throughout the projected horizon. Calibrate the extra volatility to stock versus industry residuals when actual data arrives. Until then, any assumed value must be visible and configurable. Keep the synthetic shock out of realized replay and use a documented convention that controls its effect on expected returns.

### 5. Restore the CI → PI → RI and break-even workflow

- Test two explicit, supported inputs over the same dates and return basis. Start with frictionless results to validate the historical path. Add upfront transition costs afterward, and report gross and net paths alongside each other.
- Read cost basis, holding period, account type and the approved tax-year assumptions. Apply the stock capital-gain and NIIT logic only where relevant. Check when PI first overtakes CI and whether it remains ahead. Carry the same rule into the recommended portfolio comparison.
- Wire the CLI and dashboard through the shared runner. Demonstrate a working S&P-only configuration, an equity proxy configuration, and an expected unsupported-asset response. Confirm the API still starts and runs the benchmark when an optional provider is removed.
- Keep the repo private. Implement on a feature branch and review the code, data evidence and integration through a pull request before merging.

### 6. Enable the later asset providers when their data is ready

- Funds and ETFs: identify the exact share class and use its reported return where available. For the proxy route, use the most recent holdings available as of the analysis date and map them into US industries, international equity, bond categories and cash. Use look-through for a fund-of-funds. Flag an incomplete allocation or any period modelled from holdings rather than observed fund returns.
- Use the prospectus and applicable share class for expenses and entry/exit fees. Keep observed net returns distinct from modelled gross returns to prevent charging the expense ratio twice. Compare reported fund performance with the weighted block model to estimate tracking error. Apply the plan's zero-alpha rule to index funds.
- Bond funds: use observed fund returns where possible. If yield-based approximations are introduced, separate the return estimate from the yield level and label the approximation. For money market funds, use the dedicated [SEC N-MFP dataset](https://www.sec.gov/data-research/sec-markets-data/dera-form-n-mfp-data-sets) when available.
- Annuities and retirement accounts: take the terms, balances and account rules through separate components. Treat an account as a tax wrapper around holdings, and an annuity as a contract with its own cash flows.

## What we can deliver first

An offline demo that takes an explicitly selected industry, a confirmed ticker mapped to an industry, or the S&P 500 benchmark, then shows the historical $10,000 path with its sources and date coverage. A separate result shows model calibration and historical holdout errors. Actual single-stock, fund, bond and annuity results depend on their own data and providers.
