# Fund backtesting

Run from the repository root.

~~~powershell
python -m backtest history MUTUAL_FUND VFIAX --start 2024-12-31 --end 2025-12-31
python -m backtest history MUTUAL_FUND VFIAX --longest
python -m backtest history MUTUAL_FUND VFIAX --frequency annual --longest
python -m backtest history ETF VOO --start 2020-12-31 --end 2025-12-31
python -m backtest history MUTUAL_FUND VFIAX --mode backcast --start 2015-12-31 --end 2025-12-31 --output backtest/outputs/vfiax.json
python -m backtest fund-review ETF GOVT --start 2023-12-31 --end 2025-12-31 --output backtest/outputs/govt_review.json
~~~

| Mode | Monthly input |
|---|---|
| `observed` (default) | Exact share-class returns from Form N-PORT. GLD uses issuer market closes. A missing month stops the replay. |
| `holdings_proxy` | The last available public holdings at the opening month-end, weighted building-block returns and the dated class expense. Money-market funds use Treasury bills. |
| `backcast` | Observed returns where available. Before the first reported month, the earliest holdings may be applied retrospectively. Each estimated month names its method. Gaps inside the reported history stop the replay. |

Standalone Historical replay supports `--longest` for a single fund with reported returns. It picks the longest consecutive range at the requested frequency. Use `--frequency annual` to compound the exact share class's prospectus returns at calendar year ends. With explicit annual dates, use December 31 for both endpoints. The dashboard exposes the same choices under **Historical replay**. Current and proposed portfolio comparisons continue to use monthly fund data.

`provider.py` connects these routes to the shared engine. `filings.py` resolves SEC identities, return cells, amendments and filing dates. `exposure.py` maps holdings and looks through underlying funds. `blocks.py` supplies monthly block returns. `prospectus.py` reads fee and annual-return disclosures. `wrapper.py` prices a trade. `review.py` exports the dated fund record and tracking calculations. Both fund kinds can be disabled independently in `backtest/providers.json`.

**Portfolio assumptions.** Standalone replay reinvests distributions. Fund operating expenses are embedded in reported returns and deducted once from modeled returns. The client intake applies advisory charges separately. For taxable accounts, supply either an effective annual turnover tax drag or a JSON object such as `"distribution_tax_by_year": {"2025": 0.002}` for the year-end tax as a fraction of account value. These are client inputs. For a taxable sale, supply basis, gain term or purchase date, applicable tax rate and effective NIIT. The existing CLI flags for those rates start with `--stock-`.

**Fee policy.** Reported front-load maxima apply unless a dated breakpoint schedule overrides them. A positive CDSC or redemption fee requires the applicable terms. ETF half-spread and commission default to zero and apply to each traded leg. Account-level extra charges are additive. Gross prospectus expense includes its components, including AFFE. The total expense is charged once. Fields absent from a fee table remain missing in the fund review. Unreported sales charges default to zero unless an override supplies them.

When the archive lacks a dated fee table or the terms for a charge, the portfolio replay applies known costs and marks the affected proposal **Costs need review**. Missing capital gains inputs for a fund sale are handled the same way. A transition with unresolved costs requires review before approval.

**Proxy assumptions.** US stock holdings use SIC industries, with uniquely matched issuer names when tickers are absent and a broad US market fallback for unmapped US common equity. The available issuer classification snapshot is retrospective. Foreign equity uses regional market proxies. Cash earns prior month-end Treasury yield times elapsed days / 365. Bond returns approximate carry minus modified duration times yield change. US Treasury maturities use 2, 5 and 10 years. USD corporate blocks use a Baa yield assumption. The 1% unclassified-exposure and NAV-residual limits are configurable. Material short positions, unsupported derivatives and missing block returns surface as unavailable. Nested funds use previously filed holdings. A historical target-date fund follows the holdings it reported over time.

**Risk review.** For each matched month, remove the class expense from the observed net return and compare that gross return with the gross holdings mix. Report mean residual and its sample standard deviation times the square root of 12. Use zero alpha for registered index funds and ETFs. Active and commodity fund alpha must clear a configurable t-statistic threshold of 2 with at least 12 matched months. These are historical diagnostics for the projection team. The return replay does not inject alpha or tracking-error noise.

[Local inputs and configuration](../../../data/funds/README.md) · [Verification](../../verification/funds/README.md)
