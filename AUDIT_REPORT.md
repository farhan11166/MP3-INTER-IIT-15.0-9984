# Advisor Investment Transition Solution: Quantitative and Fiduciary Audit Report

**Project:** Inter IIT Tech Meet 15.0, LPL Financial "Advisor Investment Transition" problem
**Scope:** Review of the existing codebase and backtest, first round of fixes, and a plan for the next stage
**Branch with fixes:** `backtest/p0-fixes` (one local commit, not pushed)
**Status of this document:** Findings are reproduced by running the code unless marked otherwise. Items marked "from memory" or "plan only" were not verified in this session.

---

## 1. Purpose

The team asked for a review of the current pipeline from the point of view of a principal quantitative architect and a fiduciary engineering reviewer. The request had four parts:

1. Audit the backtest and projection code for mathematical bugs, approximations and edge-case failures.
2. Plan the move to the `arch` library's block bootstrap, with 12, 24 and 36 month comparisons, total-return data with dividends, removal of hardcoded parameters, and a scale-up to 5,000 to 10,000 paths with CSV audit output.
3. Define a bounded investment universe, especially for bond mutual funds, equities, annuities, real estate and alternatives.
4. Rank novelty and robustness upgrades by impact and effort.

After the audit, the first group of defects (the "P0" list) was fixed and committed locally. This document records what was found, what was done, what remains, and what decisions the team needs to make.

## 2. The problem being solved

### 2.1 Business context (from the LPL problem statement)

LPL Financial is the largest independent broker-dealer in the United States. Its advisors regularly decide whether a client should stay in a Current Investment (CI) or move to a Proposed Investment (PI). Transitions can include brokerage to advisory accounts, retirement reallocations, rollovers, and replacing mutual funds or fixed-income products.

A proposal can look better because of a higher projected return, yet the transition can trigger capital gains tax, surrender charges, advisory fees, transaction costs, liquidity limits and retirement-income effects. The task is to build a tool that quantifies the true net benefit, surfaces hidden costs, models market and retirement scenarios, and gives an explainable recommendation with transparent calculations.

### 2.2 What the solution must do

- Back-test CI and PI over the same historical periods (configurable 1, 3, 5 and 10 years), reporting cumulative and annualised returns, volatility, downside performance, maximum drawdown, net performance after all costs, time to break even, and the effect on retirement income, portfolio longevity and ending wealth.
- Project outcomes at ages 60, 70, 80 and 90.
- Recommend a strategy, which may be a better one than the proposed one.
- Work for many client personas, not one hardcoded case. Teams define their own personas and assumptions.
- Apply current US federal tax rules and relevant state taxes, documenting year, assumptions and sources.
- Label any synthetic data clearly. Disclose AI-assisted work.
- Present historical results as evidence, not a guarantee.

### 2.3 Deliverables and weighting

| Deliverable | Requirement |
|---|---|
| Plan and solution design | PDF, up to 5 pages |
| Technical report | PDF, up to 10 pages |
| Source code | ZIP with code, configuration and dependency files |
| Dataset | Excel/CSV or open dataset link, downloadable without authentication |
| README | Setup and execution instructions |
| Results | CSV or JSON with a fixed schema across personas |
| Client proposal | Investor-ready PDF, up to 5 pages |
| Final presentation | PPTX or PDF, up to 12 slides, with a 5 minute demo |

| Evaluation dimension | Weight |
|---|---|
| Execution (working prototype, README, proposal PDF, presentation) | 35% |
| Research and financial rigor | 25% |
| Design | 20% |
| Responsible AI and data transparency | 10% |
| Presentation | 10% |

The brief lists "End Term Submission Date: 04/12/2026". The date format is ambiguous (4 December or 12 April). The roadmap in section 9 assumes 4 December and should be re-planned if it is the other date.

## 3. How the review was done

### 3.1 Material reviewed

- The two attached PDFs: the LPL problem statement, and the team's internal "Project Plan and Details" document (research notes, asset scope, decision rules).
- All Python in the repository: the backtest engine, runner, market-data loader and projection (`backtest/`), the transition cost calculator and the asset projection engine (`core/`), the S&P 500 projection script (`data/S&P_projection.py`), the local server (`server/`), the research diagnostics script, and the input page JavaScript.
- Sample inputs, the sample client CSV, the committed demo outputs, the tests, and the READMEs.

### 3.2 Things that were run

- The full test suite (103 tests passed before the changes).
- The command-line backtest on the sample clients, compared byte for byte against the committed demo and pipeline outputs. They matched exactly, which confirmed the outputs are reproducible.
- Targeted experiments that isolate each suspected defect (section 5).
- A block-length and path-scaling experiment on the repository's own S&P 500 monthly history (section 6).

### 3.3 Limits of the review

- **`arch` could not be imported on the review machine.** A Windows Application Control policy blocks pandas' compiled extension, so `arch` (which depends on pandas) and `data/S&P_projection.py` cannot run there. The block-length figures in this report come from a line-for-line numpy port of `arch` version 9.0.0's estimator, read from its source. The arch-based sampler design in section 7 is therefore written against the source but untested.
- **Licensing statements** about Yahoo, Investing.com, FRED and S&P are from memory of each provider's terms and must be confirmed on the terms pages before submission.
- **The block-length results** use 100% S&P 500, price-only returns, so they show sensitivity to the sampler and not a client result.
- **No other browser, network or live-data checks** were made. The backtest runs offline against a cached ten-year price window.

## 4. How the system actually works today

The team's description of the baseline (input, tax conversion, two engines, scoring, PDF) differs from the code in several ways. These differences matter for how the work is described in the submission.

| Described baseline | What the code does |
|---|---|
| Dual engines: backtest and a Monte Carlo prediction engine | The backtester is deterministic and daily. The Monte Carlo code exists (`core/asset_projection.py`, `data/S&P_projection.py`) but feeds only the chart endpoint. The CI, PI and RI scoring uses a deterministic projection that compounds one fixed rate to age 90. |
| Solves exact break-even horizons from the projection | Break-even is solved from the realised CAGR gap over a single ten-year window. |
| Block bootstrap of 200 paths | The S&P script already simulates 10,000 paths. Only 200 are saved to CSV. Nothing downstream reads them. |
| Tax and friction conversion includes Roth bracket impacts | A flat 24% rate is applied to the converted amount. Brackets, filing status, state and income are collected but never read by any Python module. |
| PDF proposal generation | No proposal PDF generator exists in tracked code. The only PDF builder is the verification tutorial. |
| Optimised hybrid strategy (RI) | RI is a greedy selection of independently approved sleeves, not an optimisation. |

### 3.1 Data flow in the code

1. Input is read from the page's JSON export or a row-per-sleeve CSV and converted to clients, proposals and sleeves.
2. For each sleeve the transition cost calculator computes the day-one cost: capital gains tax on the share sold, surrender charge, Roth conversion tax, early withdrawal penalty and transaction cost.
3. Adjusted-close prices are loaded for each holding (cache first, then Yahoo, then the local S&P file, then a modelled fixed rate). Annual fee drag is applied as a smooth decay on top.
4. CI, PI and RI value paths are built on shared trading dates. Each sleeve is tested against rules: guarantee kept, real price history, enough shared history, break-even by the deadline, drawdown limit, Sortino ratio, liquidity buffer and funding.
5. A retirement projection to age 90 compounds the trailing ten-year net CAGR and subtracts inflation-indexed withdrawals.
6. A composite utility score picks the recommended option.

## 5. Audit findings

### 5.1 Defects that change today's numbers or verdicts

Each item below was reproduced by running the code.

**1. The age-90 projection extrapolates one trailing return for up to 55 years.**
The projection compounds the last ten years' realised CAGR as a single fixed rate. The committed outputs show P003's proposed portfolio growing from $448,000 to $908 million at age 90, and P005's current portfolio from $1.25 million to $374 million. These come from compounding a 2016 to 2025 bull-market return for 45 to 55 years. This is the most serious modelling problem, and it is not yet fixed.

**2. "Survival probability" is a yes/no flag carrying most of the utility score.**
The age-90 survival value is 0 or 1 from one deterministic path, and it contributes about 100 points to a utility score where the return and drawdown terms contribute a few points. As a result P003's recommended portfolio has survival of 0 and is still marked RECOMMENDED. This is not yet fixed.

**3. A lifetime annuity was counted twice.**
One input field fed both the annuity's growth rate and its payout, and the payout was never taken out of the balance. For P004 (a $500,000 4.2% lifetime annuity) the projection grew the balance to $1,048,550 at 90 while also paying $21,000 a year in income. Fixed (section 8).

**4. Retired clients could never be approved for a transition.**
The break-even deadline was retirement age minus current age. For a client at or past retirement age the deadline was zero years. A test case at age 72 that cut a fee from 1.5% to 0.03% on the same index, with a $10 ticket, was rejected for "break-even exceeds limit" even though it pays back in days. Fixed.

**5. Linked sell-and-buy legs could not be approved.**
Each sleeve was judged alone against idle 0% cash. When a proposal sold part of one holding and bought something else, the sale leg looked like a pure loss and the purchase leg had no funding source. In the sample file `with_cost_details_example.json`, option 2 failed on both legs for unrelated reasons. Fixed.

**6. Roth conversion modelling is weak.**
The code uses a flat 24% on the converted amount, adds a hard-coded 0.45% annual return "bonus" to Roth balances, and treats pre-tax IRA dollars as equal to after-tax Roth dollars. In a test converting identical VTI holdings, the break-even was 61 years, driven by tax paid with no offsetting value. Entering the fund's purchase cost as `cost_basis` cuts the tax from $48,000 to $4,800, which shows the field is ambiguous for IRA assets. Not yet fixed.

**7. The Sortino ratio mixed calendar-day and trading-day conventions.**
Fixed-rate series accrue over calendar days, but the downside hurdle was set per 252 trading days. A riskless series earning 4.2% scored a Sortino of 20.3, one earning 4.3% scored 26.1, and one earning 3.25% scored −3.4, and a 6% series scored "undefined". Fixed.

### 5.2 Biases and approximations (not yet addressed)

- **In-sample return chasing.** The price cache covers only 4 January 2016 to 31 December 2025. There is no 2008 crisis in the backtester at all. QQQM starts on 13 October 2020, so any persona holding it is tested on about five years.
- **Expense ratio counted twice.** With the default setting, a fund priced from its own ticker already has its fee in the price and then pays it again. For VDIGX this understated ten-year ending value by 2.66%. The correct drag is the product fee minus the proxy's fee.
- **Price-only projection against a total-return backtest.** SPY's adjusted close beat the S&P 500 price index by 1.86% a year over 2016 to 2025. Compounded, price-only projection understates terminal wealth by 28% at 20 years, 39% at 30 years and 48% at 40 years.
- **Capital gains tax treated as a pure loss.** A flat 15% is charged with no long-term or short-term split, no brackets, no net investment income tax and no state tax. The embedded tax liability on the current holding is ignored, which biases toward "retain".
- **Partial switches on one row.** A row that changes the asset and lowers the value sells 100% and parks the remainder in 0% cash. Selling 100,000 of VFIAX for a 60,000 holding of FNCMX realises the full $50,000 gain and leaves $40,000 idle.
- **Proxy mapping.** AAPL stands in for any individual stock, VT for target-date and "balanced" funds, SHY for money market. P003's only approved sleeve was a VT versus VTI artefact.
- **Placeholder projection models.** Random noise is seeded by asset type, so two funds of the same class differ only by fees in the projection. VFIAX and FNCMX look different in the backtest but identical in the projection.
- **Mislabelled statistics.** The block-length function in the S&P script is described as the Politis and White estimator but is a simplified heuristic. The "Bayes-Stein" shrinkage is a fixed 50/50 blend with a 5.5% prior.
- **Zero default drawdown allowance.** The default blocks every cash-to-equity or bond-to-equity move regardless of the client's risk tolerance. P003 is aggressive and 35 years old and is still blocked.

### 5.3 Edge cases and hygiene

- Month-end detection can drop a complete final month when the last trading day is not the calendar month-end.
- `n_paths` in the projection API was unbounded. Now capped (section 8).
- The server defaults to offline mode, so "1-year" results mean calendar 2025, not the latest year. This is not disclosed in the output.
- Custom evaluation ages are dropped. The results file is fixed to ages 60, 70, 80 and 90, so P002's age 65, P004's ages 72 and 75, and P008's ages 40 and 50 never appear.
- Blank inflation becomes 0%. Withdrawals are taken at year end. There are no contributions and no required minimum distributions.
- Three bootstrap implementations exist, plus a full copy of the engine under `sites/lpl-transition-dashboard/dist/python`.
- Tests pin two of the defective behaviours (the Sortino sentinel and the Roth return adjustment).
- Intake fields collected but never used: filing status, state, earned income, tax payment source, holding period type, withdrawal rate rule. The state tax bracket workbook in `data/` is also unused.

### 5.4 Hardcoded parameters to move into one schema

| Group | Current hardcoding | Target |
|---|---|---|
| Horizons and ages | Windows of 1, 3, 5, 10 years; field names ending `_10yr`; age 90; result columns for ages 60, 70, 80, 90 | Configurable horizons and planning end age; a long-format results table by age |
| Rates | 3.5% risk-free; 15% gains; 24% conversion; 0.45% Roth bonus; Sortino sentinel of 5.0 | Per-persona tax profile; risk-free from the FRED 3-month series |
| Simulation | Mean block 12 months; seed 7; 2,000, 1,000 and 200 paths in different places; scenarios of 3.5% and 5.5% | A `simulation` block with paths, seed, block settings and method; sourced scenarios |
| Universe | Asset class proxy table; asset model table; ticker-to-class table; sample-specific labels such as `VANG_ANN_30` | One universe table (section 7.2) |
| Policy | Composite utility; zero drawdown allowance; stress windows | A `policy` block holding the plan's 85%, 7-year and 3% thresholds |

Every value should carry a source, an as-of date and a synthetic flag, so the proposal's assumption ledger is generated and not typed by hand.

### 5.5 Data licensing and computational scope

The request was to confirm that all market data is free to redistribute. That cannot be confirmed as stated:

- **Yahoo Finance.** The loader calls Yahoo's chart endpoint directly with a browser-style User-Agent, not the `yfinance` package. Yahoo's terms limit the data to personal use, and the `yfinance` project says the same in its own README.
- **Committed price cache.** Eleven Yahoo cache files are tracked in git even though the ignore file lists the folder.
- **S&P 500 CSV.** The file is an Investing.com export. The index level is S&P's property, which is why FRED carries only ten years of it.
- **FRED.** It is an aggregator. Treasury yields and CPI are public domain, but S&P, Nasdaq, ICE and Moody's series carry their own licences.

There is no combinatorial bottleneck. The engine is linear in sleeves and days and does no search. That should be preserved by looking up prices only for positions actually held or proposed.

## 6. Experiments on the S&P 500 history

All experiments use the repository's 442 monthly log returns (January 1990 to October 2026), with a mean of 8.28% a year and annualised volatility of 14.8%.

### 6.1 Serial dependence and the optimal block length

| Series | Lag-1 autocorrelation | `arch` optimal stationary block (months) |
|---|---|---|
| Returns | +0.001 | 0.08 |
| Absolute returns | +0.196 | 13.7 |
| Squared returns | +0.244 | 12.3 |

Returns themselves show no autocorrelation, so the algorithmic optimum for returns is essentially one month, which is plain resampling. Volatility clustering is strong, and a block of about 12 to 14 months is the optimum for that. The team's existing choice of 12 months is therefore defensible, but only on the volatility-persistence argument. Choosing the block length by selection on absolute returns, with a floor of 12 months, matches the data.

The repository's own heuristic gave 12.5 months, close to the proper estimator for squared returns.

### 6.2 Sensitivity of results to the block length

10,000 paths of 480 months, historical drift, price-only, a 4% inflation-indexed withdrawal over 30 years, same seed for each setting:

| Sampler | Block | 10-year CAGR (5th / 50th / 95th) | 30-year success | Median max drawdown | Paths with drawdown worse than −50% | Time |
|---|---|---|---|---|---|---|
| Stationary | 0.08 | 0.6% / 8.7% / 17.2% | 91.0% | −34.8% | 8.1% | 0.32 s |
| Stationary | 12 | −0.4% / 9.0% / 16.9% | 89.0% | −46.3% | 37.4% | 0.24 s |
| Stationary | 24 | −0.3% / 9.0% / 16.5% | 89.3% | −48.2% | 47.2% | 0.23 s |
| Stationary | 36 | −0.1% / 9.2% / 16.1% | 89.7% | −50.9% | 51.5% | 0.26 s |
| Circular | 12 | −0.2% / 9.1% / 17.0% | 89.3% | −43.0% | 26.2% | 0.18 s |
| Circular | 24 | −0.8% / 9.2% / 17.0% | 88.5% | −47.5% | 41.8% | 0.21 s |
| Circular | 36 | −0.5% / 9.2% / 16.9% | 88.4% | −49.7% | 49.1% | 0.18 s |

What this shows:

- **Success probability is stable** across block lengths of 12 to 36 months (88.4% to 89.7%), so a decision based on it would not flip.
- **Drawdown tails are not stable.** The share of paths with a drawdown worse than 50% runs from 26% to 52% depending on the setting. Drawdown figures should be quoted as a range and never used as a single hard gate.
- **The 2008 crisis months are sampled at their historical share** (about 3.6% of draws) under every setting, so no regime is being over- or under-weighted by the sampler.
- A block near one month understates drawdowns badly (8% versus 37% of paths), which is the reason the block length needs to be justified and not left at a default.
- Historical maximum drawdown on this monthly series is −52.6%, and the worst 12-month return is −44.8%.

### 6.3 Why 10,000 paths and not 200

The 30-year success rate, run with 20 different seeds at each size:

| Paths | Mean | Standard deviation across seeds | Range |
|---|---|---|---|
| 200 | 88.8% | 2.23% | 84.5% to 92.5% |
| 1,000 | 89.4% | 1.03% | 87.6% to 91.3% |
| 5,000 | 89.0% | 0.52% | 87.9% to 90.0% |
| 10,000 | 89.1% | 0.32% | 88.5% to 89.6% |

With 200 paths the answer can land on either side of the plan's 85% qualification threshold purely from the seed. At 10,000 paths the noise is small enough that threshold comparisons mean something.

### 6.4 Total return versus price-only

Over 2016 to 2025 the SPY adjusted close compounded at 14.89% a year against 13.04% for the S&P 500 price index, a gap of 1.86% a year (dividends net of the ETF's fee). Compounding the gap, price-only returns understate terminal wealth by 28% at 20 years, 39% at 30 years and 48% at 40 years. Using price-only paths in a long retirement projection materially understates the client's outcome, and it is inconsistent with the adjusted-close (total-return) backtest.

### 6.5 Cost and size of path generation

- The existing sampler produces 10,000 paths of 480 months in about 0.26 seconds, using 38 MB for the float results plus transient index arrays of about 38 MB each.
- An `arch`-style per-path sampler in pure Python takes about 0.28 milliseconds per path, around 3 seconds for 10,000, if neither numba nor `arch`'s compiled sampler is active.
- Audit file sizes for 10,000 paths of 480 months: the index file (which regenerates every asset's path) is 18.0 MB as CSV, 1.6 MB compressed and 9.6 MB as a binary array. A full float-path CSV for one asset is 45 MB.

## 7. Plan for the next stage

This section is a plan only. None of it is implemented.

### 7.1 One bootstrap engine backed by `arch`

- Create a single module for sampling and delete the three existing copies.
- Draw row indices into the history and apply them to every asset at once. Every asset's path then comes from the same sampled calendar months, which preserves how assets behaved together in 2008 and 2022.
- Select the block length algorithmically using `arch`'s optimal block length on absolute returns, with a floor of 12 months, taking the longest across assets.
- Run 12, 24 and 36 month blocks as robustness settings and write the comparison to a sensitivity file.
- Use fixed seeds and record them in a run manifest.
- **Acceptance gates:** the recommendation must be identical across block settings, and the success-probability spread must stay within 2 percentage points. The sampler must reproduce its own paths from the stored index file.

### 7.2 Total return and dividends

- Store price return and income return separately per asset class.
- Equity and variable-annuity models use the sum.
- The indexed-annuity model must keep using price return only, because that is what those contracts credit.
- Restate the 3.5% and 5.5% scenarios as total-return targets, with a source for each.
- Use the planned `dividend_policy` input (reinvest or spend) to route income, and compute taxable-account drag as yield times the tax rate, replacing the hand-entered turnover field.

### 7.3 Scaling to 10,000 paths safely

- Hold indices as 16-bit integers (9.6 MB for 10,000 by 480).
- Gather returns in single precision in chunks of about 2,000 paths, and reduce to annual factors immediately.
- Write an audit set: a run manifest, the history return table, a compressed index file, and a one-row-per-path summary. Full float paths should be an optional flag because of their size.
- Keep a hard server-side limit on paths (already added, section 8).

### 7.4 Replace the deterministic age-90 projection

Replace the scalar compounding loop with a path-wise recursion across all simulated paths. Survival to age 90 then becomes a real frequency with a standard error, which removes defects 1 and 2 above and lets the plan's "85% probability of lasting to 90" rule be applied properly.

## 8. Investment universe definition and rules

### 8.1 Proposed universe

| Class | Modelling approach | Redistributable history | Runtime proxy (not shipped) |
|---|---|---|---|
| Cash and money market | Treasury bill accrual | FRED 3-month bill | BIL, SGOV |
| Treasury funds (short, intermediate, long) | Constant-duration fund built from yields: carry minus duration times yield change, plus convexity | FRED 2, 5, 10 and 30 year yields | SHY, IEF, TLT |
| Core and corporate bond funds | Treasury leg plus spread carry and spread duration | Treasury HQM corporate curve (1984 onward) | BND, LQD |
| Municipal and high yield | Runtime proxy only, flagged | No clean free source | MUB, HYG |
| US equity | Bootstrapped total return, price return kept separately | Ken French market return (1926 onward) | VTI, SPY |
| Growth, small, value, international | Factor loadings plus resampled residual | Ken French portfolios | QQQM, VXUS |
| Target-date and balanced | Glide-path blend of the classes above | Derived | The fund's own ticker |
| Listed real estate and gold | Total-return bootstrap | Runtime only | VNQ, GLD |
| Single stock | Own history if at least ten years, otherwise equity path plus idiosyncratic volatility | Not applicable | The ticker |

### 8.2 Bond mutual funds

Model a fund as a constant-duration portfolio and not as individual bonds with shifting yields. Bootstrap yield changes and rebuild returns from today's yield, so the fund's expected return is anchored on the current yield and not on the past decade's falling-rate windfall. Validate the synthetic series against SHY, IEF and TLT over the period where both exist.

### 8.3 Annuities are contract models, not market proxies

- **Fixed and multi-year guaranteed:** contract rate for the guarantee term, then renewal at a spread to the 5-year Treasury, with a declining surrender schedule and a free-withdrawal corridor.
- **Indexed:** price-return crediting with a cap, participation rate, floor and rider fee.
- **Variable:** a mapped sub-account return minus all fee layers, with any income-rider benefit base kept separate from account value.
- **Income annuity:** an income stream only, never also an account balance.

### 8.4 Rules

1. One asset class per holding, with the ticker optional.
2. Proxy ladder: the holding's own ticker, then the class series, then a synthetic series. Synthetic sources cannot approve a transition (the engine already enforces this).
3. Fee drag is the product fee minus the proxy's fee.
4. Short-history funds get alpha set to minus the fee gap, so a new fund cannot look good from a short sample.
5. The optimiser searches only per-sleeve fractions of 0, 25, 50, 75 and 100% across at most twelve building blocks, which keeps it fast.

### 8.5 Scope

The team's plan already treats alternatives such as hedge funds, private placements, art and exotic commodities as out of scope, supported by SEC data showing 5.8% of accredited investors, equal to about 0.82% of the US population, own private-market securities. Crypto is contingent. The recommendation is to include it at most as a capped, flagged satellite holding. Direct property, hedge funds, private equity and derivatives stay out of scope.

## 9. Prioritised roadmap

| # | Upgrade | Type | Impact | Effort |
|---|---|---|---|---|
| 1 | Fix the remaining quick defects (expense double count, `n_paths` cap done); untrack the Yahoo cache; replace the Investing.com CSV | Robustness | High | Hours |
| 2 | Wire the path engine into scoring (sections 7.1, 7.3, 7.4) | Robustness | Very high | Medium |
| 3 | Paired-path transition analytics: probability the proposal beats the current holding, a break-even distribution, and 5th-percentile regret | Novelty | Very high | Small after 2 |
| 4 | Fee-neutral hurdle: the extra return the proposal must earn to justify its costs, plus lifetime cost in dollars | Novelty | High | Small |
| 5 | After-tax valuation by account wrapper, with federal brackets, gains stacking, NIIT and state tax from fields already collected | Both | Very high | Medium to large |
| 6 | Joint multi-asset bootstrap with total return and yield-built bond funds (7.2 and section 8) | Robustness | High | Medium |
| 7 | Replace the composite utility with the team's own qualification rule, using a statistical hurdle in place of a fixed 3% | Robustness | High | Small to medium |
| 8 | Recommendation optimiser: fractional and multi-year staged transitions, Roth bracket-fill, surrender-schedule timing | Novelty | Very high | Large |
| 9 | Decumulation realism: required minimum distributions, withdrawal order, Social Security age, contributions, guardrail spending | Both | High | Medium |
| 10 | Forward-looking anchoring and a "what would flip the decision" sensitivity table | Both | High | Medium |
| 11 | Longevity-weighted outcomes from SSA life tables | Novelty | Medium | Small |
| 12 | Assumption ledger, run manifest and decision trace in the proposal PDF | Robustness | Medium | Small |

If the deadline is 4 December, items 1 to 7 are the realistic cut, with a simplified item 8 (a staged Roth conversion only) as the differentiator. Items 3, 4 and 8 are what separate this from a standard comparison tool, because they turn a before-and-after comparison into a decision with quantified uncertainty and an explicit, tax-aware plan.

The team's qualification rule (at least 85% probability of lasting to 90, 90% for conservative and 80% for aggressive clients; break-even within 7 years; enough liquid assets for 6, 12 or 24 months of income; rank by after-tax wealth at 90; recommend a change only if it beats the current holdings by at least 3%; ties within 1% broken by the 5th-percentile outcome) is a sound decision framework. The plan itself notes the thresholds are tentative and hardcoded. They should live in the policy block and be justified by sensitivity analysis.

## 10. Fixes made in this session

One local commit, `06a9e38`, on branch `backtest/p0-fixes`, cut from `main`. Nothing was pushed and no pull request was opened.

### 10.1 What changed

| Area | Before | After |
|---|---|---|
| Retiree deadline | Age 72, $10 ticket, rejected for slow break-even | Approved. A retired client's deadline is the rest of the planning horizon (age 90 or the last evaluation age, if later). |
| Guaranteed income | P004's current portfolio reached $1,048,550 at 90 with zero withdrawals | $866,135, with a withdrawal rate of about 1.0% to 1.1%. Income is drawn from the contract's value while it lasts, and the insurer pays only after that. |
| Sortino ratio | Riskless 4.2% scored 20.3, 3.25% scored −3.4 | Above the hurdle is undefined (5.0 if guaranteed). Below it is negative, with a constant value of about −13.6 for any riskless rate under 3.5%. |
| Linked sleeves | Sale leg failed for "no analytical break-even", purchase leg for "drawdown limit" | Sleeves that release and take up money are judged and approved together. The example option now fails as a whole for "break-even exceeds limit" at 46.5 years to recover $3,250 of costs. |
| Projection API | `n_paths` unbounded | Must be a finite number from 1 to 10,000. |

A new column, `evaluated_with`, was added to the sleeve decisions file and the analysis API. It lists the sleeves judged together and is blank for a sleeve judged alone.

### 10.2 Effect on the sample personas

- **No verdict and no sleeve approval changed** across the seven sample personas. None of them has linked sleeves or an approvable retiree sleeve.
- Wealth figures moved only where a lifetime annuity or its projection interacts: P004 (as above), and P001's current portfolio at age 90 (from $17.68 million to $17.29 million).
- Sortino ratios for real funds moved by at most 0.002.
- The committed demo and pipeline output folders were regenerated and are identical to each other. The research diagnostics folder was left as committed.

### 10.3 Verification

- The test suite grew from 103 to 111 tests, and all pass. The eight new tests cover each fix.
- Before-and-after runs of the command-line backtest were compared cell by cell. Only the columns expected to change did change.
- The earlier defect experiments were re-run: the retiree case is now approved, and the Sortino series behaves correctly.

### 10.4 Behaviours worth knowing

- **Linked groups are all-or-nothing.** Every sleeve whose value changes in a proposal joins one group, because the input does not say which sale funds which purchase.
- **Constant Sortino below the hurdle.** Any riskless rate below 3.5% now scores about −13.6, whatever the rate. That is the true ratio for a constant shortfall, so only its sign and ordering carry meaning.
- **The pre-retirement rule is unchanged.** A 64-year-old retiring at 65 still gets one year to break even, while a 65-year-old gets 25. The plan's 7-year cap would remove that jump, but it is a policy choice and was left alone.

## 11. Corrections to assumptions in the original request

These premises should be corrected before the team builds on them:

1. **The bootstrap engine is not connected to the CI, PI and RI decision.** Scoring uses a deterministic projection.
2. **`arch`'s optimal block length for monthly S&P returns is about 0.1 months.** The 12 month block is justified by volatility clustering, not by serial correlation in returns.
3. **Yahoo and Investing.com data are not free to redistribute**, and both are committed in the repository.
4. **"200 paths" is only the number saved to CSV.** The script already simulates 10,000.
5. **The team's code does not call `yfinance`.** It calls Yahoo's endpoint directly.
6. **A proposal PDF generator does not exist** in the tracked code.

## 12. Open items and decisions needed

### 12.1 Not fixed

- The age-90 extrapolation and the yes/no survival flag (need the path engine).
- Roth conversion tax, the 0.45% Roth bonus and the `cost_basis` ambiguity (need the tax engine).
- The zero default drawdown allowance (a policy setting).
- Expense ratio double counting for funds priced from their own ticker.
- Licensing cleanup, which removes data the offline mode relies on.
- `backtest/outputs/research/forward.csv`, which was already out of date relative to the code before any change.
- The separate copy of the engine under `sites/lpl-transition-dashboard/dist/python`, which does not have these fixes.

### 12.2 Decisions for the team and management

1. Confirm the submission deadline (4 December or 12 April) so the roadmap can be scoped.
2. Decide whether to push `backtest/p0-fixes` and open a pull request for review.
3. Decide how to handle licensing: untrack the Yahoo cache, and replace or re-source the S&P CSV, accepting that offline demos depend on that data today.
4. Confirm the drawdown policy (zero default or a risk-tolerance-based allowance) and the break-even deadline policy (retirement date or the plan's 7 years).
5. Approve the order of work from section 9, in particular whether the path-engine integration comes before the tax engine.
6. Decide which dataset will be shipped as the downloadable, no-authentication dataset required by the brief.

## 13. Risks

| Risk | Consequence | Mitigation |
|---|---|---|
| The age-90 projection is still extrapolated from one window | A recommendation can rest on a result such as $908 million | Prioritise the path engine (roadmap item 2) |
| Licensed data is committed to the repository | Licensing and responsible-data scoring risk, and possible takedown | Replace with FRED and Ken French sources and untrack the cache |
| Tax inputs are collected but unused | The tax rigor score and client-facing numbers are weak | Roadmap item 5 |
| `arch` could not be run on the review machine | The planned sampler is untested | Install and run it on a machine without the policy block before relying on it |
| Short price history (ten years, no 2008) | Backtest looks better than long-run reality | Extend history with long total-return sources and add stress windows |
| Tentative hardcoded decision thresholds | Decisions can look arbitrary | Move to a policy block and show sensitivity |
| Duplicate engine copy in the dashboard site | Fixes diverge between copies | Build the dashboard from the main source |

## 14. Appendix

### 14.1 Files referenced

| Area | Files |
|---|---|
| Backtest engine | `backtest/engine.py`, `backtest/runner.py`, `backtest/market_data.py`, `backtest/projection.py`, `backtest/prototype.py` |
| Cost and projection core | `core/transition.py`, `core/asset_projection.py` |
| S&P 500 projection | `data/S&P_projection.py`, `data/S&P_500_Historical_Data.csv` |
| Server | `server/app.py`, `server/service.py` |
| Input page | `input_page/` |
| Sample inputs | `data/sample_clients.csv`, `data/sample_inputs/` |
| Outputs | `backtest/outputs/demo/`, `backtest/outputs/pipeline/`, `backtest/outputs/research/` |
| Tests | `tests/` |
| Verification work | `verification/` |

### 14.2 The sample personas

Seven invented personas in the sample file (there is no P006), used for testing: P001 (the section 2.3 reference client, age 50, California), P002 (a Texas couple, age 62, conservative), P003 (a young tech accumulator, age 35, New York, aggressive), P004 (a Florida retiree, age 72, conservative, in a lifetime annuity), P005 (a high-net-worth tech executive, age 45, Washington), P007 (a Colorado accumulator, age 38), and P008 (a content creator, age 30, North Carolina). They are not real clients.

### 14.3 Glossary

- **CI, PI, RI:** current investment, proposed investment, and the recommended (selectively transitioned) mix.
- **Sleeve:** one holding or account slice that can be kept or changed.
- **Break-even:** the time for the proposal's gains to recover its day-one costs.
- **Sortino ratio:** return above a hurdle divided by downside volatility.
- **Stationary and circular block bootstrap:** resampling methods that draw whole runs of consecutive months to preserve serial dependence.
- **Optimal block length:** the data-driven run length chosen by the Politis and White method as corrected by Patton, Politis and White.
- **RMD:** required minimum distribution from retirement accounts.
- **MYGA:** multi-year guaranteed annuity.
- **NIIT:** the 3.8% net investment income tax.
- **Total return:** price change plus dividends and distributions.

### 14.4 Responsible-AI note

The brief requires AI-assisted work to be disclosed in the README or the technical report. This audit and the fixes were produced with AI assistance and should be listed there, with the date and tools used, as the team's plan document already requires for each contributor's work.
