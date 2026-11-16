# S&P 500 price index verification

Source: [FRED SP500 daily closes (S&P Dow Jones Indices)](https://fred.stlouisfed.org/data/SP500).
Window: 2024-12-31 through 2025-12-31. The first close is the baseline for calendar-year 2025.
Compared the repo CSV through backtest.market_data.load_local_sp500_csv with published close levels at two decimal places. Excluded FRED holiday rows with no closing level.

- Matched dates: 251 of 251 published closes.
- Closing level mismatches: 0.
- Missing dates: 0. Extra dates: 0.
- Year-end levels: 5,881.63 and 6,845.50.
- 2025 price return: repo 16.3878%, FRED 16.3878%.

Scope: Index closing levels and price return. Dividend-inclusive fund returns, portfolio logic, and history outside this window need separate checks.
