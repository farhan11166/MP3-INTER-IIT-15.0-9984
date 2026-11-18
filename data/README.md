# Data

`S&P_500_Historical_Data.csv` contains the S&P 500 price index. The [equity input guide](equity/README.md) describes the French portfolio, factor and ticker classification snapshots. The [fund data guide](funds/README.md) describes the supplied SEC fund archive, monthly return sources and optional building blocks. [Sample intake files](sample_inputs/README.md) demonstrate the supported providers.

## ticker_industry49.csv

Maps every ticker in `cik_ticker_sic.csv` to one of the 49 industries in `49_Industry_Portfolios.csv`,
through its SIC code and the ranges in `Siccodes49.txt`. Regenerate it with `python -m core.industry_map`.

- `industry_tag` is the industry tag without padding; `csv_column` is the column header exactly as it is in
  `49_Industry_Portfolios.csv` (for example `"Oil  "` with its trailing spaces), so a join on the raw header works.
- `status`: `mapped` (8,970 tickers), `no_sic` (1,390, mostly foreign ADRs, OTC names and funds with no SIC code),
  `sic_not_in_49` (44, including the placeholder SIC `0000`). Fama-French leave such stocks out of the 49
  portfolios, and so does this file: nothing is forced into `Other`.
- The SIC code is the company's **current** one. Fama-French reassign it every June, so a stock's industry in the
  past can differ.
- Record the data terms for the Fama-French returns and the SEC ticker file (sources and download dates) before
  they are cited in the report.


## Individual stocks: ticker -> industry -> regression (core/stock_proxy.py)

An INDIVIDUAL_STOCK holding with a ticker is projected through its Fama-French industry:
`ticker_industry49.csv` gives the industry, `49_Industry_Portfolios.csv` gives its monthly returns,
an OLS regression gives the loadings, and the forecast uses them for 5 years, then merges into the
S&P 500 over the next 5 (alpha goes to 0). A concentration volatility (20% a year) is added for the
whole forecast. A ticker that cannot be mapped falls back to the generic single-stock assumption, and
the notes say why. Check one: `python -m core.stock_proxy AAPL`.

`49_Industry_Portfolios.csv` holds industry returns, firm counts, average firm size and BE/ME. It has
no Mkt-RF, SMB, HML or RF, so by default the market factor is built from the file (cap-weighted
industries, last month's value as weight; it reproduces Fama-French's 2008-10 market return of about
-17.2%) and the regression has one factor. To get the full three-factor regression, add the monthly
Fama-French factors as `data/ff_factors.csv` (the raw French download works: header `Mkt-RF,SMB,HML,RF`,
percent, Date as YYYYMM; set LPL_FACTOR_CSV for another path).
