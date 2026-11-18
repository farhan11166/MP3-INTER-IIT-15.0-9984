# Sample inputs

These fictional personas use the same schema as the dashboard's portfolio input.

| File | What it shows |
|---|---|
| `p101_early_accumulator.json` | Consolidating two modeled S&P 500 exposures |
| `p102_mid_career.json` | Comparing fee changes on a full or partial allocation |
| `p103_pre_retiree.json` | Consolidating the entire benchmark allocation |
| `p104_retiring_soon_current_only.json` | A current portfolio without a proposal |
| `p105_cautious_partial_sale.json` | Reducing the benchmark allocation by half |
| `all_personas.json` | The five benchmark personas in one file |
| `with_cost_details_example.json` | Applying a modeled basis, exit charge and advisory fees to the benchmark exposures |
| `equity_proxy.json` | $10,000 in the Software versus Chips industry proxies, mapped from MSFT and NVDA |

Run the benchmark inputs with the existing S&P 500 price series. Install the supplied French and ticker files in [data/equity](../equity/README.md) for the equity proxy example.

```powershell
python -m backtest data/sample_clients.csv --start 2015-12-31 --end 2025-12-31
python -m backtest data/sample_inputs/equity_proxy.json --start 2024-12-31 --end 2025-12-31
```

The dashboard can import individual persona files. The backend also accepts a single persona as the body of `POST /api/analyze`. The equity example uses monthly industry total returns. The S&P 500 examples use price returns.
