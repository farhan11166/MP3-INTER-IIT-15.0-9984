# Annuity index backtest

Backtests a CI → PI switch that involves the indexes annuities credit against: **S&P 500, Dow Jones, Nasdaq
Composite and Russell 2000**. It works like the [fund](../mutual%20funds%20%26%20ETF/README.md) and
[T-bill](../TBills/README.md) backtests and reuses the fund script: same input, same day-1 code from
`projections/new`, same tables.

```powershell
python backtest/Annuities/Annuity_backtest.py
python backtest/Annuities/Annuity_backtest.py --input my_case.json --start 2010-12-31 --end 2025-12-31
```

## What it does

| Part | What |
|---|---|
| Input | an intake form (`current_holdings`, `proposed_options`) or a projection input; the default is `annuity_case.json` |
| Index holdings | asset class `SP500_INDEX`, `DJIA_INDEX`, `NASDAQ_INDEX` or `RUSSELL2000_INDEX` (or `--ticker h1=NASDAQ`) grows with that index's real month-end price levels |
| Day 1 | exit fees, surrender charges, purchase fees and day-1 tax from the projection's own code, paid from the portfolio |
| Output | A: every year end · B: the same switch at later year ends · C: every month end (the last 72 months by default) |

## Data

| Index | Provider | File | Frequency |
|---|---|---|---|
| S&P 500 | `backtest/providers/benchmarks/sp500_index.py` | `data/S&P_500_Historical_Data.csv` | daily |
| Dow Jones | `backtest/providers/annuities/dow_jones_index.py` | `data/dow_jones_DJA_monthly.csv` | month end |
| Nasdaq Composite | `backtest/providers/annuities/nasdaq_index.py` | `data/NASDAQXCMP.csv` | daily |
| Russell 2000 | `backtest/providers/annuities/russell2000_index.py` | `data/US Small Cap 2000 Historical Data.csv` | month end |

An unfinished last month is dropped. The app uses the same providers for its own backtest
(`/api/analyze`).

## Limits

- **Price only.** These files have no dividends, so each return is understated by the index's yield. The
  backtest says so rather than inventing a yield.
- **This script does not apply contract terms.** Its index holdings grow with the full index price return less
  fees. The app's backtest (`/api/analyze`) does apply them to an `INDEXED_ANNUITY` holding, see below.
- Other holdings (bonds, cash, real estate) grow at the projection's scenario rate, as in the fund script.

## Indexed annuity: cap, floor and participation (in the app's backtest)

An `INDEXED_ANNUITY` holding is credited once a year, on the contract anniversary (the first date of the replay):

```
credited = min( max( participation x index price return over the year, floor ), cap )
```

The value is multiplied by (1 + credited) on each anniversary and stays flat in between (`providers/annuities/crediting.py`).
Fees (contract fee, advisory fee) are charged by the backtest engine on top. The intake row takes
`annuity_index` (SP500, DJIA, NASDAQ or RUSSELL2000), `cap_rate`, `floor_rate` and `participation_rate`; when a
row gives none of them the terms are the S&P 500 with a 6% cap, 0% floor and 100% participation, and the analysis
says so in its notes. On the page, an indexed annuity row shows four fields (index, cap, floor, participation) and a proposal row keeps its own; an imported JSON or CSV can carry them too.

Example, 6% cap, 0% floor, 100% participation: an index year of +30% credits 6%, +4% credits 4%, -20% credits 0%.
