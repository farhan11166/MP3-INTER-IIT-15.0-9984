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

## Annuities: fixed (FA) and fixed index (FIA), all terms typed in

The project covers two annuity types. Annuities have no central database, so every term is **entered by the
advisor from the contract; there are no defaults**. A row missing any term is refused with a message that names
what is missing (the page marks the fields required). Terms are listed in `backtest/annuity_terms.py`.

| Field | FA | FIA | Meaning and use |
|---|---|---|---|
| `annuity_issue_date` | yes | yes | sets the contract year today, which picks the surrender charge |
| `annuity_wrapper` | yes | yes | `non_qualified`, `qualified` (held in a traditional IRA) or `qualified_roth` (held in a Roth IRA) |
| `contract_status` | yes | yes | `accumulation` or `annuitised`; an annuitised contract is paying out and cannot be sold or reduced |
| `annuity_term_years` | yes | yes | accumulation term; the money is locked for it |
| `surrender_schedule` | yes | yes | charge for contract year 1, 2, 3, ... in percent, typed like `7, 6, 5, 4, 3, 2, 1` (enter `0` if none) |
| `free_withdrawal_pct` | yes | yes | share of the contract that can leave free of the surrender charge |
| `payout_rate` or `payout_amount`, `payout_frequency` | yes | yes | what it pays per payout once annuitised (a rate on the premium, or dollars) |
| `payout_start_date` | yes | yes | when payouts begin (stored; not yet used to time the income) |
| `fixed_rate` | yes | | guaranteed rate of compounding |
| `annuity_index`, `cap_rate`, `floor_rate`, `participation_rate` | | yes | index benchmark (SP500, DJIA, NASDAQ, RUSSELL2000), credit cap, guaranteed minimum, share of the index return |

**Surrender charge.** A sale today pays the schedule entry for the current contract year on the part of the contract
above the free withdrawal, for example year 3 at 5% with 10% free is 4.5% of the contract. The backtest charges it
on day one when the contract is sold (`day1_exit_surrender_cost`) and says so in its notes; the after-tax comparison
charges it through its own surrender logic.

**Credit rate and payout rate are different things.** The guaranteed rate (FA) or index credit (FIA) is how the
premium compounds during the term. The payout rate is what the annuity pays out after it is annuitized. The
payout rate is entered per payout, so 3% quarterly counts as 12% of the premium a year
(`payout_rate x payouts per year`); it feeds the guaranteed-income part of the retirement check.

**FIA credit** (once a year, on the contract anniversary, the first date of the replay):

```
credited = min( max( participation x index price return over the year, floor ), cap )
```

The value is multiplied by (1 + credited) on each anniversary and stays flat in between
(`providers/annuities/crediting.py`). Example, 10% cap, 2% floor, 100% participation: an index year of +30%
credits 10%, +5% credits 5%, and -20% credits 2%.

**FA** compounds at the guaranteed rate every month (`providers/annuities/fixed_annuity.py`, no market data). A
replay longer than the term assumes the contract renews at the same terms. Fees (contract fee, advisory fee) are
charged by the backtest engine on top of both.

Not covered: the payout stream itself (only the payout rate in the retirement check), surrender charge schedules,
and the variable annuity (it is listed on the page without a backtest). The after-tax comparison credits an FIA
with the Base equity rate (5.5%) through its cap, floor and participation, and an FA with its guaranteed rate.
