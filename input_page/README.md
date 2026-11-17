# LPL Transition Workspace

From the repository root run `python -m server`, then open [the local dashboard](http://127.0.0.1:8000).

## Historical replay

1. Pick a series, starting balance and date range. The default replays $10,000 in the S&P 500 price index during 2025. The ending value is $11,638.78 before any fees or taxes.
2. Select a Fama–French industry portfolio to replay monthly returns. The 2025 software example (`Softw`) ends at $12,192.65.
3. For a stock proxy, enter a ticker and confirm its eligibility. The result shows its CIK, SIC and mapped industry. The balance path uses historical industry returns.
4. Use **Add comparison** to request a second series for the same dates. A spread requires matching dates and the same return basis. Use **Show every observation** to see each dated balance and return.
5. Choose an industry or stock proxy and open **Industry model and forecast** to fit the three-factor model, evaluate past forecasts, or simulate a future balance. Forecasts beyond five years require a benchmark return, return basis, and taper length.

## Client intake

Enter a client reference, label and age. Add current holdings, then create one or more proposals. Proposals start as copies of the current holdings and use the `replaces` field to link each proposed row to the corresponding current holding. Import a JSON file to supply account and transaction details, approved tax rates and backtest dates. Amounts are in USD and exported rates are decimals. The local API analyzes enabled types and reports any unavailable holding when a complete comparison cannot be made.
