# Equity source files

This directory includes the four supplied inputs for offline equity analysis. The benchmark uses the S&P 500 file one directory above.

| File | Source and coverage | SHA-256 of the supplied copy |
|---|---|---|
| `49_Industry_Portfolios.csv` | [Kenneth R. French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_49_ind_port.html), September 2026 CRSP vintage. Monthly value-weighted industry returns from July 1926 through September 2026. | `640989fa068160bacc8f85523165f7ab9ef6b796a11a27a2b518d0db84dc3996` |
| `F-F_Research_Data_Factors.csv` | [Fama–French factor series](https://mba.tuck.dartmouth.edu/pages/faculty/Ken.French/Data_Library/f-f_factors.html), same vintage and monthly coverage. | `a3894d74d553cab812eabbe706bdbf443c97eb20b24b05e3e5f3ce47e46b90bb` |
| `Siccodes49.txt` | Industry definitions linked on the [49 industry methodology page](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_49_ind_port.html). | `5d0c29b0325078ac3a51829840569af2d12eaed537328f979b6c56447c24827f` |
| `cik_ticker_sic.csv` | Team-supplied ticker, issuer, CIK, exchange and SIC snapshot. Imported November 17, 2026. The effective date of the underlying listings is unspecified. [SEC company identifiers and EDGAR data](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data). | `bdbaf3383998d43bd6edaa9459a054c274a5f1bc404e2633412d6b6d94f408ed` |

`ticker_industry49.csv` is generated from the other files by `python -m core.industry_map` (the projection charts use it; the backtest classifies directly from the SIC ranges).

The stock provider automatically accepts a ticker that passes the snapshot's exchange and SIC checks. An unmatched ticker prompts the advisor to confirm the security type and choose an industry. An explicit industry choice runs a replay of that industry. The snapshot records the listing and SIC. Security type, issuer domicile, historical membership and stock returns require separate sources. The provider flags an operating SIC outside the French ranges as an `Other` proxy and rejects missing SIC, unsupported exchanges, and [known out-of-scope SEC classifications](https://www.sec.gov/search-filings/standard-industrial-classification-sic-code-list).

Industry replay uses reported monthly total returns and starts at a calendar month end. Supply December 31, 2024 through December 31, 2025 to include all 12 returns for 2025. Factor and industry percentages are converted to decimal returns once. Missing data codes leave gaps in replay and are excluded from factor fits.

## Ticker-level total returns

For actual US stock replay, supply `data/equity/stock_total_returns/<TICKER>.csv` with `date,total_return_level` columns. Use ISO calendar month ends and positive levels from a series that includes reinvested dividends and accounts for splits. The first row is the starting valuation, so a calendar-year replay also needs the previous December's level. Keep the original provider and methodology with your input data. Select **Ticker-level returns** in the dashboard or pass `--mode actual` on the CLI.
