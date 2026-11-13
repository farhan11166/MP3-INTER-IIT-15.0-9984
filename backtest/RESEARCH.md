# Backtesting research on the sample portfolios

Ran locally in Python using the existing engine, transition calculator, seven sample clients, and cached prices through December 31, 2025. The experiments are separate from the standard runner and submission CSV. All 27 existing tests passed.

## Results

| Experiment | Comparison | Result |
| --- | --- | --- |
| Rolling starts | Full proposed portfolio (PI) versus current (CI), resetting transition costs at each quarterly start | 369 windows across 1, 3, and 5 years. See the breakdown below. |
| Walk-forward | Select the repo's recommendation using the prior three calendar years, then freeze the selected sleeves and compare with CI over the following calendar year | 29 client-year folds. The rule stayed with CI in 23. Of six transitions, three finished ahead and all six had a larger maximum drawdown. |
| Historical and cost stress | PI versus CI in the COVID crash, 2022, and 2023, plus full-history reruns with alternate costs | P003, P007, and P008 lagged CI by 22.16%, 18.16%, and 19.69% in 2022, respectively. Their 2023 relative outcomes were +32.80%, +27.88%, and +20.53%. |
| Paired stationary bootstrap | P001's VFIAX-to-FNCMX sleeve only, 36 months per path, one transition charge | Across three mean block lengths, the switch finished ahead in 69.7–71.6% of paths. The 5th-percentile outcome was 13.5–14.8% behind keeping VFIAX. |

Relative wealth is alternative ending wealth divided by current ending wealth minus one. Drawdown starts from the common pre-cost budget, so the initial transition debit counts. CI is the baseline in every test. PI and the frozen recommendation are different portfolios.

### Rolling three-year PI results

| Client | PI wins / windows | Median relative wealth |
| --- | ---: | ---: |
| P001 | 0 / 29 | −7.25% |
| P002 | 2 / 29 | −21.58% |
| P003 | 9 / 9 | +27.35% |
| P004 | 0 / 29 | −4.73% |
| P005 | 2 / 9 | −14.53% |
| P007 | 9 / 9 | +17.99% |
| P008 | 7 / 9 | +2.21% |

### Forward folds that traded

| Client | Test year | Relative wealth | CI drawdown | Transition drawdown |
| --- | ---: | ---: | ---: | ---: |
| P001 | 2021 | −0.55% | 5.47% | 5.52% |
| P001 | 2022 | −1.44% | 24.09% | 24.93% |
| P003 | 2024 | +16.70% | 2.25% | 11.49% |
| P003 | 2025 | +7.97% | 4.87% | 21.62% |
| P007 | 2024 | +8.70% | 8.18% | 13.59% |
| P007 | 2025 | −1.41% | 16.63% | 22.76% |

## What to carry into the project

- Use chronological decision testing as the default check on RI. The current baseline selects and scores on the same market window. These forward folds separate the two, while using today's sample holdings, costs, and ages at each hypothetical start. They test the decision rule under repeated historical conditions rather than reconstructing historical client accounts. The proposal list was already defined, so this does not validate how those assets were originally chosen. [Rolling forecast origin method](https://otexts.com/fpp3/tscv.html)
- Report actual dates and suppress or explicitly label partial 10-year figures. QQQM began on October 13, 2020 and limits the shared history for four clients. Each has only one eligible five-year rolling window, and none has an eligible COVID-crash comparison. The nine three-year windows overlap heavily. A longer Nasdaq-100 total-return or QQQ comparison could be useful as a separately labeled proxy test, with tracking differences documented. [Invesco fund history](https://www.invesco.com/us/en/financial-products/etfs/invesco-nasdaq-100-etf.html)
- Report the risk that changes with the allocation. P003 moves one sleeve from short Treasuries to Nasdaq-100 equities. Beating CI in growth periods can reflect greater equity exposure. Compare against a benchmark with similar equity and bond weights to test whether the chosen holdings add value beyond the allocation change.
- Audit which costs are already reflected in the series. P008's full-history PI edge moved from +4.54% to +2.39% under a modeled 25% capital gains and 35% conversion tax scenario, and to −0.01% when the extra input expense-ratio drag was removed on both sides. These are one-at-a-time sensitivities. Reconcile each input fee with the fund return series before deciding how to apply it.
- Keep resampling conditional on the observed market. The P001 result uses 119 paired monthly observations and 5,000 paths at each mean block length (3, 6, and 12 months). It keeps the two funds' monthly returns paired and preserves some temporal dependence. It does not estimate a forward probability or validate the full P001 proposal, which includes other sleeves and costs. [Politis and Romano, The Stationary Bootstrap](https://doi.org/10.1080/01621459.1994.10476870)
- Separate retirement validation from accumulation. The current age-90 output comes from one deterministic path. A retirement experiment should apply withdrawals and inflation to dated return sequences and report depletion under poor early returns. No retirement survival simulation was run in this pass.

## Reproduce from the repository root

The experiments use the local adjusted-close cache. For a fresh checkout, populate
it with the standard runner before running the offline commands:

```powershell
python -B -m backtest data/sample_clients.csv --start 2016-01-01 --end 2025-12-31 --output-dir backtest/outputs/research/baseline
```

Historical data revisions can affect the results. The research runner checks for
proxy and synthetic fallbacks. Fixed-rate holdings still use the modeled rates
in the sample inputs.

```powershell
python -B -m backtest data/sample_clients.csv --offline --start 2016-01-01 --end 2025-12-31 --output-dir backtest/outputs/research/baseline
python -B -m backtest.research
python -B -m pytest -q -p no:cacheprovider
```

The runner writes `rolling.csv`, `forward.csv`, `scenarios.csv`, and `bootstrap_p001.csv` to `backtest/outputs/research/`. Blank scenario values indicate insufficient historical coverage. Generated CSVs and the market cache are ignored by Git.
