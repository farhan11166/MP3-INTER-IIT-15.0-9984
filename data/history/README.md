# Asset histories for the projection

Drop one price-history CSV per asset type in this folder and the projection uses it instead of that
type's placeholder assumption. Nothing else needs to change.

Check what loaded (and why a file was rejected): `python -m core.history`

## 1. Name the file after the asset type

`BOND_FUND.csv`, `REAL_ESTATE.csv`, `GOLD_COMMODITIES.csv`, `CRYPTO.csv`, `INDIVIDUAL_STOCK.csv`, ...
Names are not case-sensitive. A CSV whose name is not an asset type is ignored.

Asset types a file can drive: `EQUITY_MUTUAL_FUND`, `EQUITY_ETF`, `INDIVIDUAL_STOCK`, `TARGET_DATE_FUND`,
`BOND_FUND`, `CORPORATE_BOND`, `MUNICIPAL_BOND`, `REAL_ESTATE`, `GOLD_COMMODITIES`, `CRYPTO`, `OTHER`,
`VARIABLE_ANNUITY`, `INDEXED_ANNUITY`.
Fixed-rate types (`FIXED_ANNUITY`, `CD`, `MONEY_MARKET`, `TREASURY`) keep their contract or cash rate and
ignore a file. Use `BOND_FUND` for a bond or Treasury fund history.

## 2. Use one of two layouts

**Price levels** (default). A date column and a price or index level. Daily rows or one row per month both
work, as long as the date is the day the level was observed (a month-end for monthly data).

```
"Date","Price"
"01/31/2020","3,225.52"
"02/28/2020","2,954.22"
```

**Monthly returns in percent** (the Fama-French layout, `"kind": "return_pct"` in assets.json).

```
Date,Gold
202001,1.92
202002,-0.34
```

Defaults: columns `Date` and `Price`, dates `%m/%d/%Y`, a `,` thousands separator. Anything else goes in
`assets.json` (see `assets.example.json`): `file`, `kind`, `date_col`, `value_col`, `date_format`,
`thousands`, `missing`, and the `source`, `accessed` and `license` fields. **Record the source of every
file there.** The checker flags files with no source.

## 3. What the loader requires

- At least 24 months of returns, and consecutive months (a missing month is an error, not interpolated).
- Positive prices, parseable dates, no repeated dates or months.
- The latest month is dropped if it is unfinished. For monthly price files, the first month has no earlier
  close and is dropped; for daily files it is measured from its first price.
- In a `return_pct` file, missing-data codes (`-99.99`, `-999`) are skipped at the start and end only.

## 4. How a file is used

- The S&P 500 file is always the base. Every asset with a history is resampled together with it on the
  **months they all share**, in the same blocks, so how the assets moved together is preserved.
  The shared period is the shortest history: the results name which asset sets the start.
- The file sets the **shape**: volatility, crashes, and how the asset moved with the S&P 500.
  The **growth level** is still the scenario rate (equity-like types) or the asset's assumed median growth
  (bonds 3.5%, real estate 5.5%, gold 3%, ...). The `historical` scenario uses the file's own average.
- A holding without a file falls back to the S&P 500 (equity types) or its labelled placeholder, and every
  result shows which basis each holding used.
- A file that cannot be read never breaks a projection: the holding uses its placeholder and the reason is
  shown.

The folder can be moved with the environment variable `LPL_HISTORY_DIR`.
