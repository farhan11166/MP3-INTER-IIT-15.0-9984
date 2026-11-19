# T-Bill Real Growth Projection (2026–2050)

Projects the real value of a 1-year Treasury Bill investment from 2026 to 2050, using inflation-adjusted growth.

## Files

| File | Purpose |
|------|---------|
| `simulation.py` | Loads data, fits the rate model, runs the projection and simulation, writes the CSV |
| `tbill_projection.csv` | Output (regenerated each run) |
| `../../data/TBill.csv` | Annual 1Y T-Bill rate (`DGS1`, %), 1962–2026 |
| `../../data/Inflation rate.csv` | Annual inflation rate (%), 1914–2026 |

Run from the repo root:

```bash
python projections/TBill/simulation.py
```

Requires `numpy` and `pandas`.

## Method

### 1. Core formula

```
real growth rate = (nominal growth rate − inflation rate) / (1 + inflation rate)
```

The price index starts at **100** in 2026 and compounds each year:

```
price[t] = price[t−1] × (1 + real[t])
```

### 2. Inflation (constant)

The mean of all annual values in `Inflation rate.csv` (≈ **3.27%**) is used for every year from 2026 to 2050.

### 3. Nominal rate (varies by year)

The nominal rate is modelled as an **AR(1) mean-reverting process**, fitted by OLS on the T-Bill history:

```
r[t+1] = μ + φ·(r[t] − μ) + ε,   ε ~ N(0, σ)
```

Fitted values: long-run mean μ ≈ 5.03%, persistence φ ≈ 0.911, shock volatility σ ≈ 1.37%.
The path starts from the latest observed rate (3.93%, the 2026 row). Simulated rates are floored at 0.

### 4. Two outputs

- **Deterministic path** – shocks set to zero; the rate drifts smoothly from 3.93% toward μ.
- **Monte Carlo** – 1,000 random paths (seed 42, so runs are repeatable). The 10th percentile, median and 90th percentile of the price are reported.

## Output columns (`tbill_projection.csv`)

| Column | Meaning |
|--------|---------|
| `year` | 2026–2050 |
| `nominal_rate_%` | Deterministic nominal rate |
| `inflation_rate_%` | Constant average inflation |
| `real_growth_rate_%` | Real growth from the formula |
| `projected_price` | Deterministic price index (2026 = 100) |
| `sim_price_p10` / `sim_price_median` / `sim_price_p90` | Price percentiles across simulated paths |
| `sim_nominal_median_%` | Median simulated nominal rate |

## Headline results

- Nominal rate: 3.93% (2026) → 4.92% (2050); real growth: 0.64% → 1.60% per year.
- Price index in 2050: **136.4** (deterministic); **137.5** median, with an 84.9–244.9 range (10th–90th percentile).

## Assumptions and limitations

- Using the full 1914–2026 inflation history gives a mean that includes extreme early years, which raises the average.
- The long-run T-Bill mean (5.03%) comes from 1962–2026 and includes the high-rate 1970s–80s, so the model may pull rates upward more than current conditions suggest.
- Annual data and independent shocks are a simplification; the rate wide range at 2050 reflects shocks compounding over 25 years.
- The price is an index (base 100), not a dollar amount; change `BASE_PRICE` in `simulation.py` to rescale it.
- Tunable constants at the top of `simulation.py`: `START_YEAR`, `END_YEAR`, `BASE_PRICE`, `N_PATHS`, `SEED`.

## Retirement check

After the projection, `simulation.py` prints the chance the money lasts from age 70 (in `START_YEAR`) to age 90 and the
age it runs out, using a constant real withdrawal of 4% of the starting balance each year over the simulated paths
(`retirement_outcome()`). Result: lasts to 90 in 99% of the 1,000 paths; the median path never runs out; the earliest
run-out is at age 88.

**How the probability is found.** `retirement_outcome()` tests every simulated path on its own.
1. Take the path's value at each year end from age 70 to age 90 (20 years); the starting balance is 1.
2. Each year the balance grows by that path's real price-index change for the year (price at year end / price at year start), then the withdrawal comes out: 4% of the starting balance in year 1 (constant in real terms, because the price index is already inflation-adjusted).
   Formula: `balance = balance x growth - withdrawal`.
3. If the balance goes below zero the withdrawal could not be paid in full; that year's age is the path's run-out age and the path counts as failed.
4. Probability the money lasts to 90 = paths that never ran out / all paths.
5. Run-out age is reported as the earliest age any path ran out, the median age among failed paths, and the age on the median path (blank if it never runs out).
