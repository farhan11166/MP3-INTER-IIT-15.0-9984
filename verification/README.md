# Verification

Run from the repository root (standard Python; no pandas required):

```powershell
python verification/run_verification.py
```

Open `verification_tutorial.pdf`, then `outputs/report.md`.

- `run_verification.py`: calls the existing backtest engine and independently rebuilds VFIAX from Vanguard NAV and distributions.
- `sources/`: saved issuer tables captured on 2026-11-15, not Yahoo cache copies.
- `outputs/daily_comparison.csv`: 158 daily valuations, May 16-Dec 31, 2025, including differences.
- `outputs/annual_comparison.csv`: published year-end checks, 2017-2025.
- `outputs/summary.json`: results, source URL, assumptions and input/code hashes.
- `images/`: actual Vanguard screenshots used in the tutorial.
- `build_tutorial.py`: rebuilds the PDF with reportlab (only needed to edit the tutorial).

Status: REVIEW. The June 24, 2025 cached path repeats June 23 while Vanguard NAV rises. The cause is not yet established. Preserve the evidence and resolve with the finance architect before replacing source data. No production code or cache was modified.

This verifies one asset over a limited daily window. Other assets and the earlier daily period remain unverified. Annual endpoint comparisons cannot certify a daily path. Fund expenses are embedded in NAV; extra fees, taxes, transitions and projections are excluded from this asset check.
