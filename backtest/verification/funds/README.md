# Verify fund backtesting

[Open the verification PDF](<Fund Backtest Verification.pdf>).

~~~powershell
python backtest/verification/funds/verify_funds.py
python backtest/verification/funds/verify_funds.py --fund ETF GOVT --output-dir backtest/outputs/govt_check
python -m backtest backtest/verification/funds/sample_client.json --start 2020-12-31 --end 2025-12-31 --output-dir backtest/outputs/fund_client
~~~

The first command checks seven examples across 1, 3, 5 and 10 calendar years ending December 2025. It also checks a VFIAX ten-year backcast. The third command compares keeping VFIAX with switching to VOO in a Roth IRA.

- [Monthly source checks](outputs/reported_months.csv) join each verified N-PORT observation to its original accession, report date, series, class and month column. Decimal arithmetic tolerance is 1e-12.
- [Annual checks](outputs/annual_checks.csv) compare compounded months with separately filed prospectus calendar returns. GLD uses year-end issuer market closes from the same workbook. The annual tolerance for prospectus returns is 0.005 percentage points.
- [Horizon checks](outputs/horizons.csv) compare a $10,000 balance with the compounded annual reference and its rounding interval. Each row gives the number of observed and modeled months. A proxy comparison measures its error wherever the reference is available.
- [GOVT fund record](outputs/GOVT_library.json) and [VDIGX fund record](outputs/VDIGX_library.json) include the fee disclosure, holdings recipe, residuals and tracking error known at the review date. Later public amendments can appear in a retrospective observed replay.

The raw reconciliation exit status indicates whether any reported month failed to match. Inspect the annual and horizon verdicts separately. An unavailable month or a published-return difference stays visible in the CSV.
