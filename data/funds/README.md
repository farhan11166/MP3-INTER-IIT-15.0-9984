# Offline fund data

The main archive lives at `data/mf_etf_data/`. Keep the SEC quarter and year subfolders intact.

## Set up the SEC snapshot

From the repository root, run this with Python 3.11 or newer and curl. Use your own contact details for SEC requests.

```powershell
python data/funds/setup_sec_data.py --user-agent "Your Name you@example.com"
python data/funds/setup_sec_data.py --check
```

The [snapshot manifest](sec_snapshot.json) pins the SEC download URLs and SHA-256 hashes of the filing tables and share-class directories used by the fund provider. Setup downloads one bundle at a time, extracts the selected tables, and verifies them before installation. It reuses matching local files on reruns and stops if an existing file or a newly published SEC download differs from the snapshot.

The setup covers SEC inputs for reported fund returns, fund classification, prospectus costs, and holdings. Modeled fund histories also need the applicable block and issuer inputs described below. Set those up separately for the modeled backtests you run.

| Folder | Inputs |
|---|---|
| `series_class/` | Annual SEC directories for class, series and registrant IDs. The historical year determines which ticker map is used. |
| `nport/` | Report dates, holdings, debt terms, identifiers and monthly class total returns. |
| `ncen/`, `n-mfp/` | Fund type flags and money-market identification. |
| `mfrr/` | Prospectus expenses, charges and published calendar-year returns. |
| `ticker_sic/`, `block_returns/` | SEC issuer snapshots, French industry returns, FRED yields and World Bank commodity prices. |

The stock classification step uses the prepared `data/equity/cik_ticker_sic.csv` when present. The raw SEC exchange and submissions files provide an alternate lookup. The SIC ranges and US market factors live in `data/equity/`.

This directory includes three supplemental source files. International blocks use the monthly market excess return plus the risk-free return from the [developed ex-US archive](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Developed_ex_US_3_Factors_CSV.zip) and the [emerging markets archive](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Emerging_5_Factors_CSV.zip). Keep their original filenames. For GLD, save the issuer's Historical Archive as `GLD_issuer_history.xlsx`. [SPDR Gold Shares](https://www.spdrgoldshares.com/usa/gld/)

For a new block, supply `data/funds/block_returns.csv` with columns `block,month,return_decimal,source`. Use ISO calendar month ends and decimal total returns. A configured block requires every requested month. Municipal, high-yield, mortgage-backed and foreign debt proxies need suitable source returns or an explicit mapping. The World Bank file contains monthly average spot prices. Commodity price timing and fund trading or roll costs can create tracking differences.

Optional `data/funds/policy.json` overrides the keys in [the default policy](../../backtest/providers/funds/policy.json). A `fund_overrides` entry keyed by Class ID can supply effective date, source, expense, waiver expiry, load breakpoints, a CDSC schedule and redemption days. Schedule entries are threshold/rate pairs. For an unlisted fund, use a ticker-keyed entry with `kind`, `effective`, `source`, `expense` and `default_category`. Provide its dated, sourced weights under `category_defaults`. A `security_blocks` entry keyed by CUSIP can provide a dated, sourced block assignment. The bulk archive at data/mf_etf_data is excluded from Git.
