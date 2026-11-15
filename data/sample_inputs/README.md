# Sample inputs (S&P 500 holdings only)

Intake files in the same format the input page exports (`schema_version` 3). Every holding is an
equity mutual fund or equity ETF, so each is projected from the repo's S&P 500 history.

| File | Persona | What it shows |
|---|---|---|
| `p101_early_accumulator.json` | Age 35, retires at 65, risk 8 | Consolidating a fund into an ETF (sell 50k, buy 50k) |
| `p102_mid_career.json` | Age 50, retires at 60, risk 5 | Two proposals: full swap, and moving half of the fund |
| `p103_pre_retiree.json` | Age 58, retires at 62, Florida, married | Moving everything into one ETF |
| `p104_retiring_soon_current_only.json` | Age 66, retires at 67 | No proposal: current portfolio only |
| `p105_cautious_partial_sale.json` | Age 62, retires at 65, risk 2 | Selling half and keeping cash |
| `all_personas.json` | All five in one list | Import offers a chooser |
| `with_cost_details_example.json` | P102 plus costs | `cost_basis`, `expense_ratio`, `exit_surrender_pct` per holding |

## Use them
- **Page:** *Import CSV / JSON*, choose a file, then continue to the proposals and *Run analysis*.
- **Backend:** `POST /api/analyze` with the file's contents as the request body.
- **Command line:** `python -m backtest data/sample_inputs/p102_mid_career.json --offline`

## Notes
- These are invented personas for testing, not real clients.
- Files without cost details have day-1 costs of $0, because no cost basis, exit charge or fee is
  given. Use `with_cost_details_example.json` to see costs. The page ignores the extra fields on
  import, so it only reflects them when the file is sent to the backend or command line directly.
