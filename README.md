# MP3-INTER-IIT-15.0-9984

```powershell
python -m server
```

Open [the local dashboard](http://127.0.0.1:8000) for client intake. Use the backtest CLI for historical replay and equity factor analysis. Install `requirements.txt` for the S&P 500 scenario calculator and the test suite.

See the [backtest commands](backtest/README.md) and [local equity data setup](data/equity/README.md).

[Backtest verification](backtest/verification/README.md) · [Equity implementation plan](docs/plans/EQUITY_BACKTEST_PLAN.md) · [Audit report](docs/audits/AUDIT_REPORT.pdf)

## Adding asset histories

The projection has real history for the S&P 500 only. For every other asset type it uses a labelled
placeholder assumption until you add a file: put one price-history CSV per asset type in
[`data/history/`](data/history/README.md) (for example `BOND_FUND.csv`), record its source in
`assets.json`, and run `python -m core.history` to check it loaded. Assets with files are resampled
together with the S&P 500 on the months they share, so the results keep how they moved together, and
every result states which basis each holding used.

