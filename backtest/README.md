# Portfolio backtest

Run the backtest from the repository root in the VS Code terminal with Python 3.10 or newer. The runner uses the standard library.

```powershell
python -m backtest data/sample_clients.csv --start 2016-01-01 --end 2025-12-31 --output-dir backtest/outputs/sample
python -m backtest input_page/tested_csv/client-intake.json --offline --output-dir backtest/outputs/intake
python -m pytest
```

The runner reads the client inputs, then calls the engine, which uses the market data loader and the shared [transition calculator](../core/transition.py). The runner calls the retirement projection module and writes the CSVs. Run `python -m backtest.prototype` for the original P001 reference comparison.

`results.csv` contains one current portfolio (CI) per client and a full proposal (PI) and selectively transitioned portfolio (RI) per option. The checked-in legacy intake has no proposal, so it produces CI only. `sleeve_decisions.csv` links each option to its strategy rows by CSV row number (header is row 1) and records approval reasons, history sources and dates, sleeve risk metrics, both empirical break-even dates, and wealth at all requested ages. The submission file has 32 fixed columns. For each of the four standard ages (60, 70, 80, 90) it reports `net_wealth_age_X_nominal` (dollars of that year), `net_wealth_age_X_real` (the same balance in today's dollars, divided by `(1 + inflation) ** (age - current_age)`) and `implied_withdrawal_rate_age_X` (that year's planned withdrawal divided by the opening balance; zero before retirement). An unrequested age, or a zero balance for the rate, is blank.

- Yahoo Finance adjusted closes are cached in `backtest/market_cache/`. The runner defaults to `backtest/outputs/` for generated CSVs. Both directories are ignored by Git. `--offline` uses the cache, the local S&P 500 **price** index for eligible equities, or deterministic benchmark assumptions. The actual shared date range can be shorter than the requested range. The CAGR fields annualize the available part of each trailing window. Synthetic and index substitute histories are scenario inputs.
- The model uses gross allocations before costs and keeps unallocated money as zero-return cash. If a proposal allocates more than the current portfolio, every option and CI get the same assumed opening funding budget, equal to the largest allocation. The model debits costs from that budget, applies slippage in basis points, and applies the supplied fee and tax drag to the chosen price series. The prototype retains its original fee assumptions.
- The default day-one rates are 15% for gains and 24% on the modeled taxable Roth conversion amount. They are configurable with `--gain-tax-rate` and `--conversion-tax-rate`. Early penalties use an explicit `early_penalty_rate` if supplied. The simulation uses flat rates and modeled fees, with annuity cash flows and lockups driven by the input assumptions.
- Projection balances are opening balances at each requested age. The age-90 survival field is 1 if the deterministic path funds modeled spending through age 90 and 0 otherwise. With `w = (risk score - 1) / 9`, utility is `100 × (survival + w × CAGR - (1 - w) × drawdown)`. The runner selects the highest-scoring RI with approved sleeves when its score exceeds CI. Break-even value 99 represents the model's cap or a transition that does not catch up analytically.
