# CI → PI backtest on real mutual fund and ETF data

The CI vs PI projection in `projections/new` shows what *could* happen after a client switches from the current investment (CI) to the proposed one (PI). This backtest shows what *would have* happened if the client had made the same switch in the past. The script makes the switch with the projection's own code, then grows every mutual fund and ETF with its real reported returns from the SEC fund data.

Everything is in one file, [backtest.py](backtest.py). It changes no other code in the repo.

## Run

Run from the repository root (about 10 seconds):

```powershell
# The CI and PI the projection uses now (projections/new/sample_input.json)
python "backtest/mutual funds & ETF/backtest.py"

# Any other projection input, or an intake form the app posts
python "backtest/mutual funds & ETF/backtest.py" --input my_case.json
python "backtest/mutual funds & ETF/backtest.py" --input data/sample_inputs/p102_mid_career.json --ticker h1=VFIAX --ticker h2=VOO --ticker "Move half of-new3=VOO"
```

| Option | Default | Meaning |
|---|---|---|
| `--input` | `projections/new/sample_input.json` | The CI and PI. Either a projection input (`client`, `current_portfolio`, `proposed_portfolio`, `scenarios`) or an intake form (`client`, `current_holdings`, `proposed_options`). |
| `--ticker ID=TICKER` | from the JSON | Which fund a holding is. Repeat it for several holdings. It overrides any ticker in the JSON. |
| `--scenario` | `Base` | Projection scenario whose rates grow holdings that have no fund data. |
| `--start` | `2015-12-31` | Switch date. Use December 31. |
| `--end` | `2025-12-31` | Last valuation date. Use December 31. |
| `--income-tax` | `0.24` | Tax rate used for the after-tax value on Traditional IRA balances and annuity gains. |
| `--gain-tax` | `0.15` | Tax rate used for the after-tax value on gains in taxable accounts. |
| `--data` | `D:/Documents & Studies/BTech/IITM 15.0/Mutual Funds data` | The SEC fund data folder. |

## Input: the CI and PI

The script reads the CI and PI from a JSON file, so nothing about the portfolio is hard-coded.

- **Projection input.** This is the format of `projections/new/sample_input.json` (see `projections/new/README.md`, section 2). Give each mutual fund or ETF holding a `"ticker"` so the script knows which fund it is. The script removes `ticker` before calling the projection, which doesn't accept the key.
- **Intake form.** This is the JSON the app posts to `/api/compare_intake`, as in the `data/sample_inputs/*.json` files. The script turns it into a projection input with `server/compare_intake.convert()`, as the server does. It takes tickers from each row's `ticker`, and each proposed option is backtested against the CI separately.
- **Holding ids.** `--ticker` uses holding ids. In an intake form, a new proposed holding gets the id `<first 12 characters of the option name>-new<row number>`, for example `Move half of-new3`. The script prints every id it uses.
- **Tickers for the projection sample.** `sample_input.json` names its funds but gives no tickers, so the script uses the closest funds in the SEC data: h1 "S&P 500 mutual fund" → VFIAX, h3 "Traditional IRA (index ETF)" → VOO, p1 "Nasdaq-oriented mutual fund" (1% fee) → RYOCX (Rydex NASDAQ-100), and p3 "Roth IRA (index ETF)" → VOO.
- **Kept holdings.** A proposed holding with `keep` uses the same fund as the CI holding it keeps.

Example projection input for a simple case, CI = $30k mutual fund + $10k ETF and PI = $20k + $20k:

```json
{
  "client": {"current_age": 50, "retirement_age": 60, "annual_income_need": 40000, "filing_status": "MFJ", "state": "CA"},
  "current_portfolio": [
    {"id": "h1", "name": "S&P 500 mutual fund", "ticker": "VFIAX", "asset_type": "MUTUAL_FUND", "value": 30000, "cost_basis": 20000, "exit_fee_pct": 0.01},
    {"id": "h2", "name": "Index ETF", "ticker": "VOO", "asset_type": "ETF", "value": 10000}
  ],
  "proposed_portfolio": [
    {"id": "p1", "keep": "h1", "value": 20000},
    {"id": "p2", "name": "Index ETF", "ticker": "VOO", "asset_type": "ETF", "value": 20000}
  ],
  "scenarios": [{"name": "Base", "rates": {"EQUITY": 0.055}}]
}
```

## Method

1. **Day 1: switch from CI to PI** using `build_portfolio()` from `projections/new/projection.py`, the code the projection itself runs.
   - It covers exit fees, surrender charges, purchase fees and moves between accounts, such as a Roth conversion.
   - If costs leave less money than the proposed purchases need, the purchases are scaled down, and the script prints the projection's note saying so.
2. **Day-1 tax** comes from the projection's `run()`: capital gains, Roth conversion tax and early-withdrawal penalties, under the 2026 federal and state rules for the client. As in the projection, this tax is paid from the portfolio, taxable holdings first.
3. **Growth after day 1:**
   - **Mutual funds and ETFs** grow with the fund's real total return. The fund's expenses are already taken out of these returns and dividends are reinvested, so `expense_ratio` is not charged again. An `advisory_fee` is charged on top, because it is not part of the fund's returns.
   - **Holdings with no fund data** (fixed annuities, real estate, crypto, bonds, gold, cash) grow each year at the projection's own rate for the chosen scenario, after fees (`assets.grow` with `scenario_rate`). A holding that both portfolios keep therefore grows the same way in CI and PI.
4. **Value on each date:**
   - **Market value:** the sum of all holdings that can be cashed in.
   - **After-tax value:** what the client would keep after cashing everything out. Traditional IRA money is taxed in full at `--income-tax`. Gains in taxable accounts are taxed at `--gain-tax`, and annuity gains at `--income-tax`. Roth money is tax-free.
   - Compare the two portfolios on the after-tax value. A Roth conversion, for example, pays its tax on day 1, while the CI's Traditional IRA still owes that tax later.
5. **Output, for each proposed option:**
   - **A. Switch on the start date, value at every year end.** The yearly table shows CI, PI and PI − CI, at market value and after tax. Below it, the script prints each portfolio's CAGR, maximum drawdown and worst year, and how often PI was ahead after tax.
   - **B. Switch at a later year end.** The same switch is made at each year end from the start date onward, with both choices valued after tax on the end date. This shows whether the result depends on when the client switches.
   - **C. Every month end** from 2019-12-31, or the start date if later, to the end date, using monthly returns. This catches falls within a year that year-end values miss, such as March 2020.

The backtest uses the projection's own existing code (`backtest/providers/funds/provider.py` for fund returns, `backtest/engine.py` for `cagr` and `max_drawdown`, and `projections/new` for day 1 and non-fund growth).

## Data

The script reads the 66 GB SEC fund data folder in place and copies nothing. It only uses the parts it needs:

| Folder | Used for |
|---|---|
| `series_class/` | Finding the fund behind a ticker. |
| `ncen/` | Telling an ETF apart from a mutual fund. If a holding is labelled with the wrong type, the script uses the type the SEC data gives. |
| `mfrr/` | Yearly returns: the calendar-year total returns each fund publishes in its prospectus. One prospectus shows up to 10 years. |
| `nport/` | Monthly returns: each share class's monthly total returns from Form N-PORT, available from late 2019. |

## Results: the projection's current CI and PI

Client from `sample_input.json`, age 50, married filing jointly, in California. The switch is made on 2015-12-31, and all holdings without fund data grow at the Base scenario rates.

| Holding | CI | PI after day 1 | Grown with |
|---|---|---|---|
| S&P 500 mutual fund → Nasdaq-oriented mutual fund | 50,000 | 40,001 | VFIAX → RYOCX |
| Traditional IRA → Roth IRA (index ETF) | 200,000 | 200,000 | VOO |
| Vanguard → Fidelity fixed annuity | 100,000 | 98,500 | projection rate |
| Real estate, crypto, corporate bonds, gold (kept) | 350,000 | 282,833 | projection rate |
| **Total** | **700,000** | **621,333** | |

On day 1 the PI pays $2,000 in exit and surrender charges and $76,667 in tax, mostly on the Roth conversion. The tax comes out of the taxable holdings.

**A. Switch on 2015-12-31, value at each year end**

| Date | CI | PI | CI after tax | PI after tax | PI − CI after tax |
|---|---|---|---|---|---|
| 2015-12-31 | 700,000 | 621,333 | 629,950 | 607,802 | −22,148 |
| 2017-12-31 | 832,832 | 745,116 | 735,774 | 723,324 | −12,449 |
| 2019-12-31 | 966,472 | 873,942 | 842,493 | 842,691 | +198 |
| 2020-12-31 | 1,069,885 | 993,048 | 924,433 | 953,032 | +28,599 |
| 2022-12-31 | 1,150,137 | 1,041,852 | 990,075 | 997,056 | +6,982 |
| 2025-12-31 | 1,698,957 | 1,603,732 | 1,422,527 | 1,528,569 | **+106,042** |

| | Market value 2025 | After tax 2025 | CAGR | Max drawdown |
|---|---|---|---|---|
| CI | 1,698,957 | 1,422,527 | 9.27% | 7.33% |
| PI | 1,603,732 | 1,528,569 | 9.94% | 10.18% |

- PI was ahead after tax at 7 of 10 year ends. It caught up with CI at the end of 2019 and stayed ahead.
- PI has a lower market value all along because it paid the conversion tax on day 1. It is ahead after tax because the Roth money is tax-free and the Nasdaq-100 fund did better than the S&P 500 fund.
- PI swings more: its maximum drawdown is 10.18% against 7.33%, and its worst year was 2022.

**B. Switch at a later year end, after-tax value on 2025-12-31**

| Switch on | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 |
|---|---|---|---|---|---|---|---|---|---|---|
| PI − CI | +106,042 | +97,872 | +57,995 | +64,355 | +28,151 | −779 | −13,278 | +17,549 | −8,544 | −17,239 |

Switching paid off when the client had six years or more for the Roth and the Nasdaq fund to make up the day-1 tax. A switch made in 2020 or later was mostly still behind on 2025-12-31.

**C. Month ends, switch on 2019-12-31:** CI CAGR 8.91% and maximum drawdown 8.50%; PI CAGR 9.56% and maximum drawdown 10.44%. PI was ahead after tax at 28 of 72 month ends. The after-tax values on 2025-12-31 match the yearly results for the same switch date (1,002,696 against 1,002,711 for CI), so the two data sources agree.

## Limits

- **Some ETFs and indexes are not in the data.** SPY and QQQ are unit investment trusts, a fund type that isn't in this SEC data. The intake's `SP500` index is not a fund either. Give these holdings a fund such as VOO, IVV or VTI with `--ticker`.
- **Some funds lack full history.** A fund needs a prospectus return for every year in the window; for example, SPIAX has no 2025 return and AGTHX has none for 2020. The script then stops with the reason. Pick another fund or shorten `--start`/`--end`.
- **Monthly returns start in late 2019.** If a fund has a gap in its monthly returns, the script skips section C and prints why.
- **Non-fund holdings follow the scenario, not history.** They grow at the projection's scenario rate, not at what they really earned.
- **Day 1 is taken from today's inputs.** It uses the input's current values, the client's current age and 2026 tax rules, applied at the past switch date.
- **The after-tax value uses flat rates.** It does not use tax brackets, and it ignores surrender charges still in force when cashing out. Yearly tax on fund dividends in taxable accounts and front-end loads not given as `purchase_fee_pct` are not modelled.
