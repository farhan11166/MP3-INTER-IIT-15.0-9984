# Verify the 1-, 3-, 5- and 10-year equity replays

Run from the repository root in the VS Code terminal.

```powershell
python backtest/verification/equity/verify_equity.py
```

For each of the 49 industries, the script starts a fresh $10,000 investment at the opening date of each window. It compounds the raw monthly returns with decimal arithmetic and checks every date and balance against the engine the dashboard uses. All four windows end December 31, 2025.

| Window | Opening date | Industries passed | Balances passed | Monthly returns matched to publisher |
|---|---|---:|---:|---:|
| 1 year | December 31, 2024 | 49/49 | 637/637 | 588/588 |
| 3 years | December 31, 2022 | 49/49 | 1,813/1,813 | 1,764/1,764 |
| 5 years | December 31, 2020 | 49/49 | 2,989/2,989 | 2,940/2,940 |
| 10 years | December 31, 2015 | 49/49 | 5,929/5,929 | 5,880/5,880 |

The longest window covers all 5,880 distinct source returns. The shorter windows reuse months from that period and reset the opening balance. The largest unrounded balance difference was under $0.00000000012. The check uses a tolerance of $0.000001 and separately records whether both values display the same cents.

Two half-cent balances display one cent apart. The 5-year Wholesale result on February 28, 2021 displays $10,257.98 in the decimal calculation and $10,257.97 in the engine. The 10-year Personal Services result on February 29, 2016 displays $8,821.84 and $8,821.85, respectively. In each case the unrounded balances differ by about $0.000000000001. Filter `displayed_cents_match` to `False` to see them.

- [horizon_summary.csv](outputs/horizon_summary.csv) shows the four window totals.
- [horizon_verdicts.csv](outputs/horizon_verdicts.csv) keeps the four window results together for each industry, in the publisher's industry order. Each row shows opening and ending balances and source matches.
- [horizon_monthly_comparison.csv](outputs/horizon_monthly_comparison.csv) groups the dated returns and balances by industry, then by window and month.
- [horizon_summary.json](outputs/horizon_summary.json) includes the precision tolerance, source hashes and publisher comparison totals.

## One-year walkthrough

The existing [one-year verdicts](outputs/industry_verdicts.csv) and PDF cover the 2025 example. Add `--refresh-2025-files` when running the script to regenerate the original one-year files. If a result CSV is open in Excel, close it or use `--output-dir` with another folder.

1. Open [monthly_comparison.csv](outputs/monthly_comparison.csv) and filter `industry` to `Softw`. January 2025 reports `5.22` in `source_return_pct`. The expected balance is `$10,000 × (1 + 5.22 / 100) = $10,522.00`. Compare the expected and engine columns for each date, through `$12,192.65` in December.
2. Filter to `Chips` for the NVDA proxy. The December balance is `$12,965.04`. Open [ticker_mapping.csv](outputs/ticker_mapping.csv) to see `MSFT → 7372 → Softw` and `NVDA → 3674 → Chips` with their CIKs and the matching SIC ranges.
3. Open [annual_comparison.csv](outputs/annual_comparison.csv) for the publisher's separate annual values. The monthly software path compounds to `21.926546%`; the annual table shows `21.90%` (a difference of `2.6546` basis points). The annual check is contextual because the monthly replay uses the displayed monthly returns as inputs.
4. Open [summary.json](outputs/summary.json) for the verdict and input hashes. The local replay passed all 637 valuations across 49 industries, with maximum absolute dollar error below `$0.000000000007`. Both ticker mappings and complete proxy paths passed.

## Compare with a fresh publisher file

Download the CSV ZIP under **49 Industry Portfolios** from the [French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html). Pass the download as an additional reference. ZIP and extracted CSV both work.

```powershell
python backtest/verification/equity/verify_equity.py --reference "C:\Users\Malank\Downloads\49_Industry_Portfolios_CSV.zip"
```

With `--reference`, `publisher_return_pct` and `source_minus_publisher_pct_points` show the date-by-date source comparison. The downloaded reference used here matched all 5,880 monthly values over 2016–2025. A different publisher vintage can contain revisions. The [source notes](sources/README.md) explain how to find each input.
