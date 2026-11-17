# MP3-INTER-IIT-15.0-9984

See the [backtest documentation](backtest/README.md) for the portfolio comparison, retirement projections, and run commands.

## Run the app

```
pip install -r requirements.txt
python -m server          # then open http://127.0.0.1:8000
python -m pytest          # run the tests
```

The server serves the input page and a small JSON API (`/api/analyze`, `/api/project`). It listens on
127.0.0.1 only and stores nothing. Without the backend the page still works for data entry and
export, but "Run analysis" needs `python -m server`.

"Run analysis" opens a results area with three tabs: **Summary** (strategy comparison table),
**Backtest** (historical value, drawdown, and when a proposal's day-1 cost is recovered) and
**Projection** (a range-of-outcomes chart for each holding, with a real/nominal switch and a log
scale). Every chart has a table view and works with the keyboard (arrow keys read values).

## Adding asset histories

The projection has real history for the S&P 500 only. For every other asset type it uses a labelled
placeholder assumption until you add a file: put one price-history CSV per asset type in
[`data/history/`](data/history/README.md) (for example `BOND_FUND.csv`), record its source in
`assets.json`, and run `python -m core.history` to check it loaded. Assets with files are resampled
together with the S&P 500 on the months they share, so the results keep how they moved together, and
every result states which basis each holding used.

