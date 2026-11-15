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

