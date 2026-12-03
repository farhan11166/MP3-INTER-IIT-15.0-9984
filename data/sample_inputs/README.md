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
| `demos/d301_funded_pre_retiree.json` | Well funded ($1.4M, a $60,000 gap before Social Security); an advisory-fee cut and a move into Treasuries |
| `demos/d302_retired_with_annuity.json` | Retired and funded; a fixed annuity in contract year 7, surrendered into Treasuries |
| `demos/d303_early_retiree_annuity_penalty.json` | Retired at 57; moving the annuity pays income tax plus the 10% early-withdrawal penalty |
| `demos/d304_underfunded_on_purpose.json` | $200,000 against a $30,000 yearly gap, so the money runs out in most runs and the score warns |
| `demos/d305_traditional_ira_roth_question.json` | $600,000 in a traditional IRA: convert to a Roth all at once, or a bracket at a time? Two proposals and the Roth card |
| `equity_proxy.json` | $10,000 in the Software versus Chips industry proxies, mapped from MSFT and NVDA |
| `verify/v40x_*.json` | Seven clients that each test one rule (capital gains, annuity surrender, Roth conversion, fees, running out, a recommended switch), with hand-worked results in [verify](verify/README.md) |

Run the benchmark inputs with the existing S&P 500 price series. Install the supplied French and ticker files in [data/equity](../equity/README.md) for the equity proxy example.

```powershell
python -m backtest data/sample_clients.csv --start 2015-12-31 --end 2025-12-31
python -m backtest data/sample_inputs/equity_proxy.json --start 2024-12-31 --end 2025-12-31
```

The dashboard can import individual persona files. The backend also accepts a single persona as the body of `POST /api/analyze`. The equity example uses monthly industry total returns. The S&P 500 examples use price returns.

The five `p10x` benchmark personas are left as they are. Several of them draw more than the portfolio can sustain, so they lose most of the simulation half of the score. The `demos/d30x` files are funded so that scores spread out, plus one that is underfunded on purpose.
