# Backtesting

## Layout

| Folder | Role |
|---|---|
| `backtest/providers/benchmarks/` | Benchmark histories, including S&P 500. |
| `backtest/providers/equity/` | Fama–French industries, listed-stock mapping and equity input readers. |
| `backtest/providers/annuities/` | Dow Jones, Nasdaq Composite and Russell 2000 price indexes (the S&P 500 is the fourth index annuities credit against; its provider is in `benchmarks`), the `INDEXED_ANNUITY` provider that credits one of them once a year with a cap, floor and participation rate (`crediting.py`), and the `FIXED_ANNUITY` provider (guaranteed rate). CI→PI script: [Annuities](Annuities/README.md). |
| `backtest/providers/rates/` | T-bill yield history. CI→PI script: [TBills](TBills/README.md). |
| `backtest/providers/funds/` | Mutual fund and ETF share-class histories, holdings proxies and fees. |
| `backtest/contracts.py`, `backtest/registry.py`, `backtest/workflow.py`, `backtest/engine.py` | Shared interfaces, provider loading, replay and portfolio calculations. |
| `data/`, `backtest/verification/` | Source files and verification evidence, organized by asset family. |

To add another asset family, create its package under `backtest/providers/`, implement `build(data_dir, dependencies)` and the provider history contract, then register the module and its inputs in `backtest/providers.json`. Add the corresponding input and verification folders as needed. Each provider returns a `HistoricalSeries` with dated levels, frequency, return basis and source.

## Run

Run these from the repository root in VS Code.

```powershell
python -m backtest history MUTUAL_FUND VFIAX --start 2024-12-31 --end 2025-12-31
python -m backtest history SP500_INDEX SP500 --start 2024-12-31 --end 2025-12-31
python -m backtest history FF49_INDUSTRY Softw --start 2024-12-31 --end 2025-12-31 --compare-sp500
python -m backtest history LISTED_EQUITY MSFT --mode industry_proxy --confirm-us-common-stock --start 2024-12-31 --end 2025-12-31
python -m backtest model FF49_INDUSTRY Softw --as-of 2025-12-31
python -m backtest forecast FF49_INDUSTRY Softw --as-of 2025-12-31 --years 5
python -m backtest data/sample_clients.csv --start 2015-12-31 --end 2025-12-31 --output-dir backtest/outputs/sample
```

History, model and forecast commands accept `--output` for full JSON results. The intake command writes strategy, sleeve and window CSVs and `unavailable_holdings.json`.

- S&P 500 is a price index. FF49 uses monthly value-weighted industry total returns. A stock proxy uses its mapped industry's returns. Stock actuals need an approved ticker-level source.
- Copy the four [equity inputs](../data/equity/README.md) into `data/equity/`. Historical mode is offline. Set `enabled: false` for a module in `providers.json` to disable it. Use `--config` or `MP3_PROVIDER_CONFIG` for a separate configuration.
- The FF3 forecast sets projected alpha to zero. Forecasts beyond five years require `--benchmark-annual-return`, `--benchmark-basis` and `--taper-months`. Single-stock concentration is an explicit volatility input. Pass `--current-age` for the age 70, 80 and 90 balances within the horizon. For a second equity, `--comparison-json` takes an asset object with `kind`, `identifier` and optional `mode` and `confirmed_us_common_stock`. Both assets use shared factor scenarios.
- The intake compares CI, PI and RI on a common return basis. An unavailable holding makes the comparison incomplete. A stock transition requires actual return history to qualify for approval. Set a taxable stock sale's basis and `gain_term` (`short` or `long`) and supply applicable `--stock-short-term-rate` or `--stock-long-term-rate` and `--stock-effective-niit`. The S&P 500 intake uses a historical CAGR retirement scenario. Run the separate FF3 forecast for industry or stock proxy scenarios.

[Fund methods](providers/funds/README.md) and [fund verification](verification/funds/README.md). Run `python -m pytest` to verify the workflow.

## Choosing the backtest period (rolling windows)

By default the backtest reports the standard 1, 3, 5 and 10-year windows ending on the last date, plus the whole shared history.
To test a period of your own, pass `options.backtest_years` (a whole number from 1 to 50) to `/api/analyze`, or type the years into
the "Backtest period" box on the page. With more history than the period, the backtest **slides the window** across all of it
and averages the results:

- `options.rolling_step_months` (1 to 60, default 12) is how far the window moves each time. A 1-year test on 10 years of
  history with the default step gives 10 yearly windows; a 1-month step gives about 109 overlapping ones. More than 240 windows are thinned evenly.
- Every window is a complete CI / PI / RI comparison: the switch and its day-1 costs are charged at that window's start, and the
  approvals are decided inside it.
- The result (`series[i].rolling`) has the mean, median, worst and best ending value, annualized return, volatility and maximum
  drawdown of CI, PI and RI over the windows, PI minus CI, the share of windows in which PI (and RI) beat CI, the average share of
  changes approved, and every window.
- Windows overlap when the step is shorter than the period, so they are not independent observations: the result says how many do
  not overlap (`independent`). If the history is shorter than the period, the result says so instead of failing.
- Python: `run_backtest(..., rolling_years=3, rolling_step_months=12)` returns it in `Backtest.rolling`.

## How the day-one tax is worked out

The backtest taxes only the sale a switch makes on day one. Growth after it is not taxed, apart from a yearly
`turnover_tax` drag if you supply one. That sale is charged at the client's own rate, not a flat 15% / 24%:

- `projections/new/taxes.py` (the same rules as the after-tax comparison) works out the rate from the client's income,
  filing status and state, **on the dollars each option really sells**, so a large sale is taxed through the brackets it
  fills (`server/tax_rates.py`: `switch_sales`, `client_tax_rates`).
- Each option gets its own rate. A taxable annuity's gain is taxed at the ordinary rate (plus the 3.8% investment-income
  tax), stock and fund gains at the capital-gains rate by holding term.
- The gain is what is received after the exit or surrender charge, less the cost basis, as in the projection engine.
- The rate is **one flat rate for the size of the sale**, not a full year-by-year tax calculation. The projection engine
  also stacks the year's other investment income, so the two day-one figures agree to within a few percent
  (`tests/test_tax_consistency.py`), not to the dollar.
- Rates given in the request (`gain_tax_rate`, `conversion_tax_rate`, the stock rates) still override all of this.
- A non-qualified annuity's gain sold before age 60 also pays the 10% early-withdrawal penalty (59 1/2 rounded up, as in
  the projection engine). A sleeve's own `early_penalty_rate` replaces it. The penalty is not charged for other holdings,
  for an IRA, or for a 1035 exchange (which is not a sale).
