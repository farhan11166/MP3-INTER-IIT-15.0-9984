# VFIAX verification

Status: REVIEW: independent differences need finance sign-off; not full-period certification

- Independent daily window: 2025-05-16 to 2025-12-31; 158 valuations; no missing dates between sources.
- Engine ending value: $11,575.437369. Issuer reconstruction: $11,574.957573.
- Ending gap: $0.479796. Largest daily relative gap: -110.323424 bps on 2025-06-24.
- Engine vs same-cache formula maximum gap: $0.000000000002. This is an internal check only.
- Independent drawdown: 5.016107%; volatility: 10.989529%.

See annual_comparison.csv for year-end checks. Published returns are rounded to 0.01 percentage point; rounding alone allows +/-0.5 bp. Differences outside this band require explanation, not automatic approval.

Daily history before May 2025, other assets, fees, transition taxes, projections and dashboard integration are not certified by this run. Review reinvestment conventions and adjusted-close provider methodology before changing production code.

Source: https://advisors.vanguard.com/investments/products/vfiax/vanguard-500-index-fund-admiral-shares
Captured 2026-11-15. Raw observed tables are in sources; hashes in summary.json.
