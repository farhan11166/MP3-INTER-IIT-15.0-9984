# Individual Stocks – Industry-Based Projection

`simulation.py` projects monthly returns for the 49 Fama-French industries from 2026-10 to 2050-12. Each industry return is the stock-level proxy for any ticker whose SIC code maps to that industry (the ticker → CIK → SIC → industry mapping is done upstream and is not part of this folder).

Run from anywhere:

```
python simulation.py
```

## Inputs (`/data`)

| File | Used for |
|---|---|
| `49_Industry_Portfolios.csv` | Monthly value-weighted returns (%) of the 49 industries since 1926. Only the first block ("Average Value Weighted Returns -- Monthly") is used. `-99.99` / `-999` are treated as missing. |
| `F-F_Research_Data_Factors.csv` | Monthly `Mkt-RF`, `SMB`, `HML`, `RF` (%). Only the monthly rows are used (annual table is ignored). |

Both files are aligned on the common months (1926-07 to 2026-09, 1,203 months).

## Method

### 1. Three-factor regression (per industry)

For each industry *i*, ordinary least squares on the full history:

```
Ri − Rf = αi + βi,M·(Rm − Rf) + βi,SMB·SMB + βi,HML·HML
```

The error term is ignored in the projection. `αi` is the unexplained excess return; it is stored, not discarded. Months where the industry return is missing are dropped for that industry only. Results are saved to `industry_regression.csv` (alpha, three betas, R², number of observations).

### 2. Explicit forecast period (5 years)

For the first `EXPLICIT_MONTHS = 60` months (2026-10 to 2031-09) the expected monthly return is:

```
Ri = RF + αi + βi,M·μMkt + βi,SMB·μSMB + βi,HML·μHML
```

- `μ` for each factor is its long-run historical monthly mean (≈ 0.69 / 0.16 / 0.35 % per month).
- `RF` is the average of the last `RF_WINDOW = 12` months.

### 3. Alpha fades to zero

After the explicit period alpha is multiplied by a weight that falls linearly from 1 to 0 over `ALPHA_FADE_MONTHS = 60`. From 2036-09 onward alpha is exactly 0.

### 4. Merge with the market (S&P 500 proxy)

After the explicit period the industry return blends into the market return:

```
R = (1 − w)·R_industry + w·R_market ,   R_market = RF + μMkt
```

`w` rises linearly from 0 to 1 over `MERGE_MONTHS = 60`. From 2036-09 every industry earns the market return. The S&P 500 is proxied by the Fama-French market (`RF + Mkt-RF`) so the projection can run to 2050 (the separate S&P 500 projection ends in 2046 and is price-only).

### 5. Concentration penalty (synthetic volatility)

A single stock is less diversified than an industry portfolio. To reflect this, the simulation adds an idiosyncratic shock `N(0, CONC_VOL_ANNUAL/√12)` every month (default 20 % annual vol). The shock has the same size for the entire forecast – it does **not** fade or merge away.

Simulation (`N_SIMS = 1000`, fixed seed):
- Factor returns for each future month are drawn by bootstrapping actual historical months (all three factors from the same month, so their correlation is preserved).
- Each path is: industry return (steps 2–4) computed from the drawn factors + the concentration shock.
- Paths are compounded into an index starting at 100.

## Outputs

| File | Content |
|---|---|
| `industry_projection.csv` | **Expected** monthly return (%) per industry, 2026-10 to 2050-12 (no randomness: factors at their means, alpha fade and market merge applied). |
| `industry_price_index.csv` | Simulated stock-proxy index (start = 100) per industry and month: `p5`, `p50`, `p95`, `mean` across the 1,000 paths. |
| `industry_regression.csv` | Alpha, betas, R², observations per industry. |

All returns are in **percent** (e.g. `1.02` = 1.02 % per month).

## Timeline

| Months from start | Dates | Alpha weight | Market weight |
|---|---|---|---|
| 1–60 | 2026-10 → 2031-09 | 1 | 0 |
| 61–120 | 2031-10 → 2036-09 | 1 → 0 | 0 → 1 |
| 121+ | 2036-10 → 2050-12 | 0 | 1 |

## Parameters (top of `simulation.py`)

`END`, `EXPLICIT_MONTHS`, `ALPHA_FADE_MONTHS`, `MERGE_MONTHS`, `RF_WINDOW`, `CONC_VOL_ANNUAL`, `N_SIMS`, `SEED`.

## Notes and limitations

- The expected-return file is flat by construction (factors held at their means); the variability lives in `industry_price_index.csv`.
- The regression uses the full 1926–2026 sample with equal weights; industries with short histories (e.g. Soda) have fewer observations.
- `CONC_VOL_ANNUAL`, the 60-month fade and the 60-month merge are modelling choices, not estimated from data.
- Not included here: ticker → industry mapping, CI-to-PI comparison, break-even and transition-tax (capital gains / NIIT) calculations.
