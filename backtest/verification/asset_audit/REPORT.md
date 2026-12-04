# Historical asset verification

**Verdict:** The asset-only backtest reproduced the cached adjusted prices, but the cached prices do not always reproduce published history. Two Vanguard mutual funds have a confirmed daily discrepancy on June 24, 2025. The annual checks alone would not have caught it.

## Universe and scope

The 11 tickers below come from the project's existing sample backtest. The project discussion says the completed listed equity universe is in the master document and that the Word tracker has further JSON links. Neither document nor those linked files are in the supplied export. The project discussion identifies separate mutual fund, ETF and annuity workflows, with the annuity workflow still in progress. The attached equity research files do not contain an individual ticker list or traded prices.

| Attachment | Contents |
|---|---|
| `F-F_Research_Data_Factors.csv` | Fama–French market excess return, size and value factors, and risk-free return. 1,203 monthly observations from July 1926 through September 2026, plus an annual section. |
| `49_Industry_Portfolios.csv` | Monthly and annual returns for 49 industry portfolios, weighted by market value and equally weighted, plus portfolio statistics. |
| `Siccodes49.txt` | SIC code ranges for classifying companies into 49 industries. All 49 labels match the industry return file. |
| `chat.txt`, `chat.md` | Chat exports describing the handoff. |

The checks isolate a single $10,000 holding and run the actual engine using offline adjusted closes, with zero added advisory fees, turnover drag or transaction costs. No proxy data is accepted. The fund expense is already reflected in fund performance. The main results use the upstream engine at `2ade777`. The same script also ran against the local engine at `90d1e77` using the same cache. The generated comparison CSVs match across both revisions.

## 2025 annual fund checkpoints

The period is the December 31, 2024 close through the December 31, 2025 close. All ten series contain the expected 251 closing observations, including the opening baseline, with no missing or extra dates. A published return rounded to two decimal places gives a rounding interval of ±0.5 basis points. That interval determines whether the displayed checkpoint is reproduced. One basis point is 0.01 percentage point.

| Ticker | Engine return | Published return | Engine minus reference (bp) | Reference basis |
|---|---:|---:|---:|---|
| FNCMX | 21.1068% | 21.11% | -0.317 | Fidelity fund NAV |
| GOVT | 3.7805% | 3.79% | -0.951 | iShares market close |
| QQQM | 20.8509% | 20.82% | +3.087 | Invesco closing bid/ask midpoint |
| SHY | 4.9503% | 4.95% | +0.029 | iShares market close |
| SPY | 17.7191% | 17.69% | +2.905 | State Street closing bid/ask midpoint with NAV reinvestment |
| VDIGX | 8.2818% | 8.30% | -1.821 | Vanguard fund NAV |
| VFIAX | 17.8324% | 17.83% | +0.239 | Vanguard fund NAV |
| VNQ | 3.2455% | 3.26% | -1.447 | Vanguard market price |
| VT | 22.4339% | 22.43% | +0.390 | Vanguard market price |
| VTI | 17.0983% | 17.10% | -0.173 | Vanguard market price |

Five of ten fund returns are inside the 2025 rounding interval. Across 22 annual checkpoints, including 2021–2024 for FNCMX, GOVT and SHY, 13 are inside it. Across all of those windows the engine ties exactly to the normalized cache in the same arithmetic. A closing bid/ask midpoint can differ from the actual closing trade, so the SPY and QQQM annual gaps need identical pricing conventions before attributing them to the dataset. The GOVT, VDIGX and VNQ gaps also need further data or reinvestment reconciliation. The annual results establish endpoint agreement only.

For AAPL, the backtest grew $100 into $233.90 from September 25, 2020 through the last trading close of Apple's fiscal year on September 26, 2025. Apple reports $234 to the nearest dollar on its dividend-reinvested chart. [Apple Form 10-K](https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/aapl-20250927.htm)

## Daily evidence

| Ticker | Matched dates | Largest daily wealth gap vs issuer reconstruction | Finding |
|---|---:|---:|---|
| VTI | 157, May 19–December 31, 2025 | 0.015 bp using the prior-close dividend adjustment | The same closes and dividends produce a maximum gap of 0.410 bp under ex-date closing-price reinvestment. |
| VDIGX | 157, May 19–December 31, 2025 | 83.285 bp on June 24 | Cached adjusted close repeats June 23 despite an increase in issuer NAV. |
| VFIAX | 158, May 16–December 31, 2025 | 110.323 bp on June 24 | Cached adjusted close repeats June 23 despite an increase in issuer NAV. |

| Ticker | June 23 issuer NAV | June 24 issuer NAV | Cached June 24 return | Issuer June 24 return |
|---|---:|---:|---:|---:|
| VDIGX | $35.72 | $36.02 | 0.0000% | +0.8399% |
| VFIAX | $557.58 | $563.80 | 0.0000% | +1.1155% |

Neither fund had a distribution on June 24, so the difference on that date is independent of the reinvestment convention. June 25 is closely aligned again. That identifies an incorrect date-level observation in the cached adjusted series; the reason the provider delivered that value is still unknown. It can affect volatility and drawdown even when annual returns agree. [Vanguard VDIGX NAV and distributions](https://advisors.vanguard.com/investments/products/vdigx/vanguard-dividend-growth), [Vanguard VFIAX NAV and distributions](https://advisors.vanguard.com/investments/products/vfiax/vanguard-500-index-fund-admiral-shares), [Vanguard VTI market prices and distributions](https://advisors.vanguard.com/investments/products/vti/vanguard-total-stock-market-etf)

## Reproduce and continue

```powershell
python backtest/verification/asset_audit/run_audit.py
```

This writes the results under `backtest/verification/asset_audit/results/`, including the engine revision, 22 fund checkpoints with source URLs, the Apple checkpoint, and the three date-level tables. It loads the original engine and market cache from `2ade777`. Supply `--engine-ref` for a different revision or `--cache-dir` for a separately saved data version.

To complete daily reconciliation, obtain matching date-level market closes and distributions for the remaining ETFs, NAV and reinvestment records for the remaining mutual fund, and corporate actions for Apple. Use the Word tracker and the linked ticker-level universe to extend the checks to the finalized listed equity universe. Annuities and individual bonds require their own contract or cash-flow inputs. The supplied equity factors and industry portfolios do not provide those inputs.
