# Reference inputs

| Input | Where to find it |
|---|---|
| `49_Industry_Portfolios.csv` | Supplied copy in `data/equity`. Use **Average Value Weighted Returns — Monthly** for the replay and the corresponding annual table for the annual cross-check. [French Data Library and construction notes](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_49_ind_port.html) |
| `cik_ticker_sic.csv` | The project's ticker, CIK and SIC snapshot in `data/equity`. Filter the `ticker` column to `MSFT` or `NVDA`. |
| `Siccodes49.txt` | Supplied copy in `data/equity`. Look for `7370-7372` under `Softw` and `3670-3679` under `Chips`. |

The script records the hashes of the local source copies in `outputs/summary.json` and compares against a separate publisher download when you pass `--reference`.
