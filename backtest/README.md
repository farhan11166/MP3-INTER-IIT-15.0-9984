# Portfolio backtest

From the repository root in VS Code, with Python 3.10+:

```powershell
python -m backtest data/sample_clients.csv --start 2016-01-01 --end 2025-12-31 --output-dir backtest/outputs/sample
python -m pytest
```

The same command accepts an intake JSON. Add `--offline` to use the local price cache and configured fallback series.

- `results.csv` reports the current (CI), full proposal (PI), and selective transition (RI), with day-one costs and retirement projections through age 90.
- `sleeve_decisions.csv` reports approval reasons, price sources, analytical break-even, and first and sustained historical crossover dates.
- `backtest_windows.csv` compares the same market dates across strategies for 1, 3, 5, and 10 years, the 2020 crash, and 2022. Missing horizons are blank. Stress rows report period returns.
- `performance_disclosure.txt` provides the historical performance note for the client report.

The window file slices the same buy-and-hold paths. It shows returns before and after modeled account drag, using the same capital after day-one costs. Set `expense_in_price` in JSON or `ci_expense_in_price` / `pi_expense_in_price` in CSV when the adjusted-close series already includes the input expense ratio. A proxy can still carry the modeled expenses of the product it represents.

RI keeps a sleeve if it loses a guarantee, relies on an index or synthetic fallback, lacks a year of shared data, misses break-even by retirement, worsens downside risk, or fails funding and liquidity checks. The default permits zero extra drawdown. Set `--max-drawdown-increase 0.05` to allow five percentage points, or set `max_drawdown_increase` per client. `--risk-free-rate` sets the annual Sortino hurdle (default 3.5%). The age-90 result is a deterministic spending check.

- **Retired clients.** Before retirement a transition must break even by the retirement date. For a client who has already retired it must break even within the rest of the planning horizon (age 90, or the last evaluation age if later).
- **Linked sleeves.** When a proposal shrinks some sleeves and grows others, the money moves between them, so those sleeves are judged and approved together as one reallocation. `evaluated_with` in `sleeve_decisions.csv` lists the sleeves judged together and is blank for a sleeve judged alone.
- **Sortino hurdle.** The hurdle accrues over the calendar days each return spans, so a fixed-rate holding above the hurdle never counts as falling short of it.
- **Guaranteed income.** Income from a lifetime-guaranteed contract is drawn from that contract's value while it lasts. Only after the contract is spent does the income count as money from the insurer.
