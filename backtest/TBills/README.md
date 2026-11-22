# CI → PI backtest with Treasury bills

This folder backtests a switch from the current investment (CI) to the proposed one (PI) when the portfolio holds Treasury bills. The script makes the switch with the projection's own code, then grows every T-bill holding with the real 1-year Treasury yield. It also checks how well the T-bill projection model would have predicted the yields that followed.

It works like the [mutual fund and ETF backtest](../mutual%20funds%20&%20ETF/README.md) and reuses that script, so the input formats, options and tables are the same. Only the way T-bill holdings grow is new.

| File | Contents |
|---|---|
| [Tbill_backtest.py](Tbill_backtest.py) | The backtest. |
| [tbill_case.json](tbill_case.json) | The default example CI and PI. Edit it or pass your own file with `--input`. |

## Run

Run from the repository root (a few seconds):

```powershell
python backtest/TBills/Tbill_backtest.py
python backtest/TBills/Tbill_backtest.py --input my_case.json
python backtest/TBills/Tbill_backtest.py --input my_case.json --start 2005-12-31 --scenario Bear
```

The options are those of the fund backtest:

| Option | Default | Meaning |
|---|---|---|
| `--input` | `backtest/TBills/tbill_case.json` | Projection input or intake form. |
| `--ticker ID=TICKER` | from the JSON | Fund for a mutual fund or ETF holding. |
| `--scenario` | `Base` | Projection scenario for holdings with no history. Section D compares its T-bill rate with the real yields. |
| `--start` / `--end` | `2015-12-31` / `2025-12-31` | Switch date and last date. Use December 31. |
| `--income-tax` | `0.24` | Tax rate used for the after-tax value on T-bill interest, Traditional IRA balances and annuity gains. |
| `--gain-tax` | `0.15` | Tax rate used for the after-tax value on fund gains in taxable accounts. |
| `--data` | the SEC fund data folder | Needed only when the input holds mutual funds or ETFs. |

## Data

`data/TBill.csv` holds the 1-year Treasury yield for each year from 1962 to 2026, in percent (FRED series `DGS1`, one value per year). The script reads it through the repo's existing `backtest/providers/rates/tbill.py`, the provider the main backtest uses for the `TREASURY` and `MONEY_MARKET` kinds.

- Each year's yield is compounded over that year's 12 months.
- $1 held through year Y grows to $1 × (1 + yield of Y) by December 31.
- The month ends in between follow the same rate.

## Input

These holdings are treated as T-bills:

- in a projection input: `asset_type` `TREASURY_BOND` or `MONEY_MARKET`;
- in an intake form: `asset_class` `TREASURY` or `MONEY_MARKET`, which `server/compare_intake.py` turns into those types.

The other holdings follow the fund backtest's rules: mutual funds and ETFs with a ticker use their real SEC returns, and everything else grows at the projection's scenario rate.

The default [tbill_case.json](tbill_case.json) uses the projection sample's client (age 50, married filing jointly, in California). Its portfolios:

| | 1-year Treasury bills | S&P 500 index ETF (VOO) | Total |
|---|---|---|---|
| CI | 30,000 | 10,000 (cost basis 8,000) | 40,000 |
| PI | 10,000 (kept) | 30,000 (kept 10,000 + 20,000 bought) | 40,000 |

The T-bill holding has `income_yield` 0.04, the default yield `server/compare_intake.py` gives a `TREASURY` holding. In the projection's Base scenario it therefore earns a fixed 4% a year.

## Method

1. **Day 1:** switch from CI to PI with `build_portfolio()` and `run()` from `projections/new/projection.py`, including fees and day-1 tax, as in the fund backtest. Selling T-bills that are held at cost creates no gain and no tax.
2. **Growth after day 1:**
   - **T-bill holdings** earn the historical 1-year yield, less any `expense_ratio` and `advisory_fee` (for example, a money-market fund's fee).
   - **Funds** use SEC returns.
   - **Everything else** grows at the projection's scenario rate.
3. **After-tax value:** T-bill interest is taxed as ordinary income, so its gain over cost is taxed at `--income-tax`. The other holdings follow the fund backtest's rules: Traditional IRA balances are taxed in full, taxable fund gains at `--gain-tax`, and Roth money is tax-free.
4. **Output:**
   - **A.** Value at each year end from the switch date.
   - **B.** Switch made at a later year end, valued on the end date.
   - **C.** Month ends from 2019-12-31. This is the earliest month with SEC monthly fund returns; T-bill months follow their year's rate.
   - **D. T-bill projection model check:**
     - The AR(1) model from `core/tbill.py` is fitted only on the yields known at the switch date (1962 to the switch year). As in that file, its path starts at the latest known yield and moves toward the long-run mean.
     - Its yearly path is printed next to the actual yields and next to the fixed rate `projections/new` gives each T-bill holding in the chosen scenario.
     - The script then prints what $1 grew to under each, and the model's average error.

## Results for the default case

The switch is made on 2015-12-31.

**A. Value at each year end**

| Date | CI | PI | CI after tax | PI after tax | PI − CI after tax |
|---|---|---|---|---|---|
| 2015-12-31 | 40,000 | 40,000 | 39,700 | 39,700 | 0 |
| 2018-12-31 | 44,285 | 49,504 | 43,229 | 47,741 | +4,511 |
| 2020-12-31 | 52,286 | 71,482 | 49,961 | 66,399 | +16,438 |
| 2022-12-31 | 54,291 | 75,019 | 51,582 | 69,378 | +17,796 |
| 2025-12-31 | 77,349 | 131,622 | 70,757 | 117,349 | **+46,592** |

| | CAGR | Max drawdown | Worst year |
|---|---|---|---|
| CI (mostly T-bills) | 6.82% | 6.60% | −6.60% |
| PI (mostly equity) | 12.65% | 15.63% | −15.63% |

- Moving T-bill money into the S&P 500 ETF was ahead after tax at all 10 year ends.
- The cost was a deeper fall: on month-end values PI dropped 19.2% at worst, against 6.6% for CI (section C).
- **B.** Switching at any year end from 2015 to 2024 still left PI ahead on 2025-12-31, by between $2,438 and $46,592.

**D. T-bill model check.** The model is fitted on 1962–2015 (long-run mean 4.75%, persistence 0.93).

| Year | Actual yield | AR(1) model | Fixed rate (projection Base) |
|---|---|---|---|
| 2016 | 0.61% | 0.32% | 4.00% |
| 2018 | 2.33% | 0.95% | 4.00% |
| 2021 | 0.10% | 1.73% | 4.00% |
| 2023 | 5.08% | 2.16% | 4.00% |
| 2025 | 3.91% | 2.52% | 4.00% |
| **$1 over 2016–2025** | **$1.255 (2.30% a year)** | $1.164 (1.53% a year) | $1.480 (4.00% a year) |

- **The fixed rate was too high.** The projection's fixed 4% overstated the decade's T-bill return by 1.7 points a year, because yields stayed near zero for most of 2016–2021.
- **The AR(1) model was too low.** It understated the return by 0.8 points a year. It did not foresee the 2022–2023 rate rises, and its mean absolute error was 1.33 points a year.

## Limits

- **Yearly data only.** `TBill.csv` has one yield per year, so the backtest cannot show changes in yield within a year. A T-bill holding never loses value here.
- **One yield for everything.** Treasury bills, Treasury bonds and money-market holdings all earn the 1-year yield. A longer Treasury bond would also gain or lose price as rates move, which is not modelled.
- **Taxes are approximate.** Interest is taxed when the after-tax value is worked out, not each year as it is earned, and Treasury interest is not taxed by states.
- **Fund limits carry over.** The fund backtest's limits apply to any mutual fund or ETF in the input (see its README).
