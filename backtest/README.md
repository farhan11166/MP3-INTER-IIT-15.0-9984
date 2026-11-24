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
