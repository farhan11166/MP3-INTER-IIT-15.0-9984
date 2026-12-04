# CI vs PI projection

A deterministic projection that compares a client's **Current Investment (CI)** with a **Proposed Investment
(PI)** after fees, transition costs and US taxes. It needs no market data: every holding grows at a rate the user
chooses for each market scenario.

It answers the four questions in the brief:

1. Does PI beat CI at age 60 after fees, costs and taxes?
2. Does it still beat CI at 70, 80 and 90? This covers income sustainability, how long the money lasts and
   ending wealth.
3. What happens in each market scenario? A scenario is a set of yearly rates the user gives.
4. What are the gross projected returns (no fees, no taxes) next to the net returns?

Volatility and risk are **not** modelled yet. Every year uses the scenario rate exactly.

---

## 1. Files and running it

| File | Contents |
|---|---|
| `projection.py` | day-1 transition, the year-by-year loop, `run()` and the CI vs PI comparison |
| `assets.py` | asset types, accounts, holding variables, the formula per asset, withdrawals |
| `taxes.py` | 2026 federal and state tax rules for one year |
| `report.py` | writes `results.json` and `results.csv` |
| `sample_input.json` | the PS §2.3 example input |

Run the example (writes `results.json` and `results.csv` in this folder):

```powershell
python projections/new/projection.py
```

From Python (for example, the server). The files import each other by name, so put this folder on `sys.path`:

```python
import sys; sys.path.insert(0, "projections/new")
from projection import run, run_file
from report import write_outputs
result = run(client, current_portfolio, proposed_portfolio, scenarios)   # dicts / lists, as in section 2
result = run_file("my_input.json")                                       # or a JSON file with the same keys
write_outputs(result)                                                    # optional: results.json + results.csv
```

**Requirements:** Python 3.10+ and `openpyxl`, which reads the state tax workbook (`pip install openpyxl`).
State tax uses `data/2026-State-Individual-Income-Tax-Rates-Brackets.xlsx`.

**Output:** `run()` returns a dict. `write_outputs` saves it as:
- `results.json`: everything, including the inputs echoed back, the assumptions, day-1 costs, every
  evaluation age and a year-by-year path.
- `results.csv`: fixed columns, one row per scenario × strategy × evaluation age (see section 8).

A JSON input has four keys (see `sample_input.json`):

```json
{ "client": {...}, "current_portfolio": [...], "proposed_portfolio": [...], "scenarios": [...] }
```

---

## 2. Inputs (the frontend fills these)

### 2.1 `client`

| Key | Meaning | Default |
|---|---|---|
| `current_age` | age today | **required** |
| `retirement_age` | salary stops, spending from the portfolio starts | **required** |
| `annual_income_need` | yearly spending in retirement, today's $, after tax; raised by inflation each year. The intake form (`server/compare_intake.py`) fills it when blank: 80% of `current_earned_income`, else `withdrawal_rate_rule` × the balance at the start of retirement on the Base path | **required** |
| `filing_status` | `SINGLE`, `MFJ`, `MFS`, `HOH` | `SINGLE` |
| `state` | two-letter code (`CA`, `TX`, …); `""` = no state tax | `""` |
| `earned_income` | wages per year until retirement, today's $ | 0 |
| `inflation` | yearly, decimal (a scenario can override it) | 0.025 |
| `social_security`, `social_security_start_age` | yearly benefit in today's $, rises with inflation | 0, 67 |
| `pension`, `pension_start_age`, `pension_cola` | yearly pension, fully taxable | 0, 65, 0 |
| `eval_ages` | ages to compare at | `[60, 70, 80, 90]` |

The projection always runs to at least age 90.

### 2.2 Holdings (`current_portfolio`, `proposed_portfolio`)

Each holding is a dict. Only `id`, `asset_type` and `value` are required; every other key falls back to
`HOLDING_DEFAULTS` in `assets.py`. An unknown key is an error, so a typo such as `expected_retun` is caught.

| Group | Keys |
|---|---|
| Identity | `id`, `name`, `asset_type`, `account` |
| Money | `value`, `cost_basis` (after-tax money put in; empty = no gain) |
| Growth | `expected_return` (price change or credited rate), `return_adjustment` (added to the scenario rate), `income_yield` (dividend / coupon / APY / rent), `qualified_dividends` |
| Yearly fees | `expense_ratio`, `advisory_fee`, `contract_fee` (annuity M&E + riders) |
| Selling | `exit_fee_pct`, `surrender_schedule` (list by contract year), `contract_year`, `free_withdrawal_pct`, `short_term_gain` |
| Buying | `purchase_fee_pct`, `transaction_fee` ($ per trade) |
| CD | `maturity_years`, `early_withdrawal_months` |
| Municipal bond | `muni_in_state` |
| Income annuity | `payout_rate`, `payout_start_age`, `cola`, `exclusion_years` |
| Life insurance | `annual_premium`, `premium_years`, `cost_of_insurance`, `death_benefit`, `term_years` |
| PI only | `keep`, `funded_from` (see section 4), `roth_conversion` on a kept traditional IRA holding: `{"years": N, "bracket": 0.22}` converts each year up to the top of that federal bracket after the year's other income (after the RMD), `{"years": 1, "bracket": null}` converts everything in year 1; the money moves to a Roth twin of the holding and the amount is ordinary income that year |

All percentages are decimals: 1% = `0.01`.

**`asset_type`** (and the scenario class it belongs to):

| Class | Asset types |
|---|---|
| `EQUITY` | `STOCK`, `MUTUAL_FUND`, `ETF`, `VARIABLE_ANNUITY` |
| `CASH` | `CHECKING`, `SAVINGS`, `MONEY_MARKET` |
| `CD` | `CD` |
| `BOND` | `TREASURY_BOND`, `CORPORATE_BOND`, `MUNICIPAL_BOND`, `BOND_FUND` |
| `FIXED_ANNUITY` | `FIXED_ANNUITY` |
| `INCOME_ANNUITY` | `INCOME_ANNUITY` |
| `INSURANCE` | `WHOLE_LIFE` |
| `TERM_LIFE` | `TERM_LIFE` |
| own class | `REAL_ESTATE`, `GOLD`, `CRYPTO`, `OTHER` |

**`account`:**

| Treatment | Accepted names |
|---|---|
| `TAXABLE` | `TAXABLE`, `BROKERAGE`, `BANK` |
| `TRAD_IRA` | `TRAD_IRA`, `TRADITIONAL_IRA`, `401K`, `403B`, `457B`, `SEP_IRA`, `SIMPLE_IRA`, `ROLLOVER_IRA` |
| `ROTH_IRA` | `ROTH_IRA`, `ROTH_401K` |

### 2.3 `scenarios`

```python
{"name": "Base", "inflation": 0.025,
 "rates": {"EQUITY": 0.055, "BOND": 0.0, "CASH": 0.03, "REAL_ESTATE": 0.03, "GOLD": 0.03, "CRYPTO": 0.04}}
```

`rates` can be keyed by **holding id**, **asset_type** or **class**. The most specific key wins:

```
holding id  >  asset_type (+ return_adjustment)  >  class (+ return_adjustment)  >  holding's own rate
```

What the rate means depends on the class:

| Class | Rate means |
|---|---|
| `EQUITY`, `BOND`, `REAL_ESTATE`, `GOLD`, `CRYPTO`, `OTHER` | yearly price change (the income yield is added separately) |
| `CASH` | interest rate (APY) |
| `FIXED_ANNUITY`, `INSURANCE` | credited rate |
| `CD`, `INCOME_ANNUITY`, `TERM_LIFE` | contract terms: the class rate is **not** applied (only an id or asset_type key changes them) |

Example: a Nasdaq fund that should grow 1% a year faster than equities in every scenario uses
`"return_adjustment": 0.01`.

---

## 3. One formula per asset (`grow` in `assets.py`)

`V` = value at the start of the year, `r` = scenario rate, `y` = `income_yield`,
`fees` = `expense_ratio + advisory_fee + contract_fee`.

| Asset | Value next year | Taxed each year (taxable account only) |
|---|---|---|
| Stock, mutual fund, ETF, variable annuity | `V (1 + r + y − fees)` | dividends: 0/15/20% if qualified, else ordinary |
| Bonds | `V (1 + r + y − fees)` (`y` = coupon, `r` = price change) | Treasury: federal only · corporate / bond fund: federal + state · muni: none (state only if out-of-state) |
| Checking, savings, money market, CD | `V (1 + r − fees)` (`r` = APY) | interest as ordinary income |
| Fixed annuity | `V (1 + r − fees)` (`r` = credited rate) | none (tax-deferred) |
| Real estate | `V (1 + r + y − fees)` (`y` = net rent) | rent as ordinary income |
| Gold, crypto, other | `V (1 + r + y − fees)` | none until sold |
| Whole life | `(V + premium)(1 + r) − cost_of_insurance` | none |
| Income annuity | no balance; pays `premium × payout_rate × (1 + cola)^years` | the part above the exclusion ratio is ordinary income |
| Term life | no balance; premiums only, death benefit while the term lasts | none |

Income is reinvested. In a taxable account, reinvested income adds to the cost basis because it was already
taxed. The **gross** run uses the same formulas with `fees = 0` and no taxes.

### 3.1 Proposed formula for each asset (yearly, deterministic)

Every formula is computed twice: **gross** (no fees, no taxes) and **net** (after fees and taxes).
`r` = scenario rate, `y` = dividend yield, `c` = coupon yield, `Δp` = bond price change, `g` = credited rate,
`ER` = expense ratio, `adv` = advisory fee, `t_div` / `t_ord` = tax rate on dividends / ordinary income.

| Asset | Gross | Net (each year) | At withdrawal / exit |
|---|---|---|---|
| **Equities / MF / ETF, taxable** | `V·(1+r+y)` | `V·(1+r+y·(1−t_div) − ER − adv)` | gain over cost basis taxed at LTCG 0/15/20% + NIIT |
| **Traditional IRA / 401(k)** | `V·(1+r)` | `V·(1+r − ER − adv)`, no tax while growing | withdrawal taxed as ordinary income, +10% before 59½, RMD from 73 = `V / IRS divisor` |
| **Roth IRA / 401(k)** | `V·(1+r)` | `V·(1+r − ER − adv)` | tax-free; a conversion pays ordinary tax upfront |
| **Bank: checking / savings / money market** | `V·(1+APY)` | `V·(1+APY·(1−t_ord))` | none |
| **CD** | `V·(1+APY)` until maturity | interest taxed every year | early exit = penalty of N months of interest |
| **Bonds (Treasury / corporate / muni)** | `V·(1+c+Δp)` | coupon taxed: corporate federal + state, Treasury federal only, muni tax-free | price gain → capital gains |
| **Fixed / deferred annuity** | `V·(1+g)` | `V·(1+g − fees)`, tax-deferred | gains taxed as ordinary income, +10% before 59½, surrender % by year |
| **Variable annuity** | `V·(1+r)` | `V·(1+r − M&E − rider)` | same as fixed |
| **Income annuity (lifetime)** | pays `premium × payout%` every year (optional COLA) | only the part above the exclusion ratio is taxed | no lump sum left |
| **Whole life insurance** | cash value `CV·(1+credited)` | minus cost of insurance and premiums paid | surrender gain taxed as ordinary income; death benefit tax-free (reported separately) |
| **Real estate** | `V·(1+r+rent yield)` | rent taxed as ordinary income, minus expenses | gain → LTCG |
| **Gold / crypto / other** | `V·(1+r)` | `V·(1+r − fees)` | gold at 28% collectibles rate, crypto at LTCG |

How the code applies this table:
- The balance grows by `V·(1+r+y−fees)`. The tax on `y` (the `t_div` / `t_ord` part) is worked out with that
  year's real brackets and then paid by withdrawing it from the portfolio. That has the same effect as the
  `y·(1−t)` form above, but uses the client's actual rate.
- "Before 59½" is applied as before age 60, because the projection uses whole ages.
- Gold gains are taxed at ordinary rates capped at 28%.
- Expenses (`ER`, `adv`, M&E + rider in `contract_fee`) are whatever the holding gives.

---

## 4. Day 1: moving from CI to PI (`build_portfolio`, `move` in `projection.py`)

Money sits in four **pools**, by tax treatment:

| Pool | Holdings |
|---|---|
| `TAXABLE` | anything in a taxable account except annuities and insurance |
| `TRAD_IRA` | anything in a Traditional IRA / 401(k) |
| `ROTH_IRA` | anything in a Roth IRA / 401(k) |
| `CONTRACT` | annuities and life insurance held outside an IRA |

The steps:

1. **Keep:** a PI holding with `"keep": "h4"` keeps CI holding `h4` with its basis and contract year. It may
   override fees (for example, a new advisory fee). A smaller `value` keeps part of it; the rest is sold.
2. **Sell:** every CI holding that isn't kept is sold. The sale pays the exit fee, surrender charge, CD
   penalty and transaction fee. A gain in the `TAXABLE` pool is taxed: long-term gains at 0/15/20%, gold at
   up to 28%, short-term gains as ordinary income. The proceeds stay in their pool.
3. **Buy:** each new PI holding is paid from the pool in `funded_from` (default: its own pool). If costs
   left less money than the PI asks for, every purchase from that pool is scaled down, and a note says so.
4. **Moving between pools** is taxed as follows:

| From → to | Treatment |
|---|---|
| same pool | no tax (a sale inside an IRA, or a 1035 exchange between contracts) |
| `TRAD_IRA` → `ROTH_IRA` | Roth conversion: the amount is ordinary income |
| `TRAD_IRA` → `TAXABLE` / `CONTRACT` | distribution: ordinary income, plus 10% penalty before age 60 |
| `ROTH_IRA` → `TAXABLE` / `CONTRACT` | earnings above basis taxed and penalised before age 60 |
| `CONTRACT` → `TAXABLE` | surrender: the gain is ordinary income, plus 10% penalty before age 60 |
| `TAXABLE` → `CONTRACT` | buying an annuity: no tax |
| `TAXABLE` → `TRAD_IRA` / `ROTH_IRA` | IRA contribution, no tax: at most $7,500 a year below age 50, $8,600 from 50 (traditional and Roth together; all of day 1 is one year). No Roth contribution at gross income of $168,000 or more (single, head of household), $252,000 (married filing jointly), $10,000 (married filing separately). Over a limit the option is **refused** with the reason |
| anything else into an IRA | **refused** (an annuity's money or Roth money into a traditional IRA) |

5. **Leftover money** that the PI doesn't allocate is held as money-market cash in its own pool. Leftover
   contract money is surrendered to taxable cash.
6. **Refusals:** an annuitized income annuity can't be sold, so it must be kept. Term life that isn't kept
   is dropped.

Day-1 taxes are added to year 0's income and paid from the portfolio in year 0. `day_one_taxes` splits them
into capital gains tax, Roth conversion tax, distribution tax and early-withdrawal penalty for the report.

---

## 5. Year by year (`simulate` in `projection.py`)

The projection runs from the current age to the last evaluation age (at least 90). **Each year:**

1. **Snapshot:** if the age is an evaluation age, record the wealth figures (section 7) at the start of the
   year.
2. **Outside income:**
   - salary before retirement
   - Social Security and pension once they start
   - income annuity payments
   - in year 0, day-1 taxable items
3. **Growth:** every holding applies its formula (section 3). Taxable investment income is recorded.
   Insurance premiums come from salary before retirement and from the cash flow after it.
4. **RMDs:** from age 73 (75 if born 1960 or later), Traditional IRA balance ÷ IRS Uniform Lifetime divisor.
5. **Cash needed:**
   - before retirement, only the tax the portfolio causes (salary pays living costs and its own tax);
   - in retirement, `annual_income_need × (1 + inflation)^t` plus all tax.
6. **Withdraw** (`take` in `assets.py`) until the cash covers the need and the tax on the withdrawals
   themselves. This repeats, because each withdrawal adds tax. The order (`withdrawal_order`) is the
   conventional one, with a rebalance built in:
   1. Taxable accounts
   2. Tax-deferred: Traditional IRAs and non-qualified annuity contracts
   3. Roth IRA
   4. Life-insurance cash value last of all

   Inside each tier: cash, then CDs, then whichever side of the stock/bond mix is **overweight** against the
   age target (`target_equity_share`: 110 − age in stocks, tilted 2 points per step of `risk_tolerance` from 5,
   kept between 30% and 80%, with a band of `MIX_BAND` = 15 points; stocks = equity, gold, crypto, real estate,
   other; bonds = bonds, cash, CDs, fixed annuities), then an annuity's charge-free yearly allowance (from the
   penalty-free age, while a surrender charge is in force), then the other side, then annuities. Selling the
   overweight side first rebalances with the money the client has to draw anyway; inside the band bonds go before
   stocks, so the growth assets keep compounding. RMDs (step 4) are taken before any of this, wherever they apply.

   Client settings that change this (`CLIENT_DEFAULTS`):
   - `withdrawal_strategy = "bracket_fill"`: from the penalty-free age, the traditional IRA is drawn first, up to
     the top of the federal bracket `withdrawal_bracket` (default 12%) and no more than the year's cash need, so
     the low brackets are used before RMDs begin; the conventional order covers the rest.
   - `spending_rule = "guardrails"`: when the draw from the portfolio (spending less guaranteed income, over the
     year's starting wealth) drifts `GUARDRAIL_BAND` (20%) above the first retirement year's rate, real spending is
     cut by `GUARDRAIL_CUT` (10%), except inside the last `GUARDRAIL_LAST_YEARS` (15) of the projection; it is
     restored, never above the plan, when the rate drifts 20% below. The run reports `spending_cuts` (years
     reduced, lowest real spending).
   - `liquidity_buffer` (today's $): cash up to this amount is held back in years the stock side did not fall,
     so it is spent in a down year instead of selling stocks low. A second, uncapped pass runs when the rest of the
     portfolio cannot cover the year.

   Each withdrawal is taxed by its pool:
   - Taxable: the gain share of the sale.
   - Traditional IRA: the full amount is ordinary income.
   - Roth: tax-free after 60.
   - Annuity: gains come out first.
   - Whole life: basis comes out first.
   - Surrender charges apply above the free-withdrawal amount.
7. **Shortfall:** if every account is empty and the need still isn't met, the year is recorded as a
   shortfall. The first such age is when "the money runs out".
8. **Surplus** (for example, RMDs larger than spending) is reinvested in taxable cash.

The **gross** run repeats all of this with no fees, no taxes and no transition costs.

---

## 6. Taxes (`taxes.py`)

| Tax | Rule (2026 values, indexed by inflation after 2026) |
|---|---|
| Federal income | 2026 brackets for `SINGLE`, `MFJ`, `HOH`, `MFS` (IRS Rev. Proc. 2025-32); standard deduction; extra deduction at 65+; $6,000 senior deduction per person 65+ in 2025–2028, phased out above $75k / $150k |
| Long-term gains, qualified dividends | 0 / 15 / 20%, stacked on top of ordinary income |
| Gold (collectibles) | ordinary rates, at most 28% |
| NIIT | 3.8% on investment income above $200k / $250k MFJ / $125k MFS (not indexed) |
| Early-withdrawal penalty | 10% before age 60 (59½ rounded up) |
| Social Security | the IRS provisional-income formula: nothing taxable below $25k ($32k MFJ) of half the benefit plus other income, up to 50% above that, up to 85% above $34k ($44k MFJ); state-taxed only in CO, CT, MN, MT, NM, RI, UT, VT |
| Capital losses | a sale below its cost basis is a loss: it cancels the year's gains (long-term, gold), then offsets up to $3,000 ($1,500 MFS) of ordinary income, and the rest is carried to later years. Short-term losses are treated as long-term. Wash-sale rules and losses on annuities are not modelled |
| State | brackets, standard deduction and personal exemption from the workbook's `2026` sheet; MFJ uses the couple columns, every other status uses single. Washington taxes capital gains only (7% on gains above the $278k deduction, 9% above $1M) |

`tax_breakdown(income, ctx)` returns federal tax, NIIT, penalty, state tax and the total for one year.
`Income` holds that year's income split by tax treatment: ordinary, qualified dividends, long-term gains,
collectibles, Social Security, NIIT base, state-exempt, state-only, penalty base.

---

## 7. What is compared (`run`, `_compare`, `_tax_still_owed` in `projection.py`)

At each evaluation age, for CI and PI:

| Figure | Meaning |
|---|---|
| `gross_wealth` | value with no fees, no taxes and no transition costs (from the gross run) |
| `net_wealth` | value after fees, day-1 costs and every tax actually paid |
| `after_tax_wealth` | `net_wealth` minus surrender charges still in force, minus tax still owed on Traditional IRA balances and on unrealised gains. That tax is estimated as if the money came out evenly through the last age, on top of a yearly income equal to the spending need |
| `gross_annualised_return`, `net_annualised_return` | yearly return before fees and taxes vs after fees and the tax on investment income, from today to that age |
| `cumulative_income_need`, `cumulative_income_funded`, `funded_ratio` | income sustainability |
| `guaranteed_income_this_year` | Social Security + pension + annuity payments |
| `money_lasts`, `first_shortfall_age`, `shortfall_years` | portfolio longevity |
| `cumulative_taxes`, `cumulative_fees_and_charges` | total cost so far |
| `death_benefit` | reported separately, never added to wealth |

**PI beats CI** at an age when its `after_tax_wealth` is higher (by more than $1). If both have run out,
the one that lasted longer wins; otherwise it is a `TIE`. `break_even_age` is the first evaluation age from
which PI stays ahead at every later age.

---

## 8. `results.csv` columns (`to_rows` in `report.py`)

`scenario, strategy, age, gross_wealth, net_wealth, after_tax_wealth, gross_annualised_return,
net_annualised_return, cumulative_income_need, cumulative_income_funded, funded_ratio,
guaranteed_income_this_year, cumulative_taxes, cumulative_fees_and_charges, shortfall_years, money_lasts,
first_shortfall_age, death_benefit, day1_total_cost, winner, pi_beats_ci, break_even_age`

---

## 9. Code map

| File | Functions / names | Role |
|---|---|---|
| `sample_input.json` | `client`, `current_portfolio`, `proposed_portfolio`, `scenarios` | the PS §2.3 example; the frontend sends the same shape |
| `taxes.py` | `FED_BRACKETS` and other constants, `state_tax_table`, `tax_breakdown`, `total_tax`, `Income`, `TaxContext` | federal and state tax for one year |
| `assets.py` | `ASSET_TYPES`, `ACCOUNTS`, `POOLS`, `HOLDING_DEFAULTS`, `normalise`, `pool_of`, `Position`, `scenario_rate`, `grow`, `take`, `withdrawal_order` | allowed values and defaults; validate a holding, grow it one year, withdraw from it |
| `projection.py`, day 1 | `DayOne`, `build_portfolio`, `move`, `day_one_taxes` | CI → PI transition and its costs |
| `projection.py`, yearly loop | `simulate`, `_tax_still_owed`, `_annuity_payment`, `_reinvest`, `_annualise` | the yearly loop and the after-tax value at each age |
| `projection.py`, comparison | `check_client`, `run`, `run_file`, `_compare`, `_break_even` | CI vs PI per scenario |
| `report.py` | `to_rows`, `write_outputs` | results files |

`run()` builds CI (`proposed=None`) and PI for every scenario, simulates each twice (net and gross), and
merges the results.

---

## 10. Example: the PS §2.3 client (`sample_input.json`)

The client is 50, retires at 60, files MFJ in California, earns $150k and needs $80k a year. The PI:
- swaps the S&P fund for a Nasdaq fund,
- moves the Vanguard annuity to a Fidelity annuity through a 1035 exchange,
- converts the $200k Traditional IRA to a Roth,
- keeps real estate, crypto, bonds and gold.

| Scenario | Age 60 after-tax CI / PI | Winner at 60 / 70 / 80 / 90 | Money runs out (CI / PI) |
|---|---|---|---|
| Bear | $834,618 / $782,764 | CI / CI / CI / CI | 69 / 68 |
| Base | $1,064,082 / $998,006 | CI / CI / CI / CI | 80 / 78 |
| Bull | $1,313,934 / $1,241,173 | CI / CI / PI / PI | never / never |

The main reason is about **$77k of day-1 tax**. Converting $200k at age 50 on top of a $150k California
salary lands in high brackets. The same conversion in a low-income year (tested: age 62, Texas, $60k
converted) costs about $3.1k, and the PI then wins at every age.

---

## 11. Assumptions and limits

- Deterministic: no volatility or sequence risk yet (planned next).
- No yearly contributions to any account.
- Penalty age is 60, not 59½. The Roth 5-year rule isn't modelled. Withdrawals from a Roth before 60 tax only
  the earnings above basis.
- For `MFJ`, both spouses are assumed to be the client's age. Survivor rules aren't modelled.
- State tax ignores credits, local taxes and retirement-income exclusions (for example, Illinois and
  Pennsylvania exempt IRA withdrawals).
- Tax-exempt interest is not counted in the Social Security provisional income.
- A loss only offsets ordinary income up to the amount that is taxable after the deduction, as on the IRS carryover worksheet.
- Income-annuity exclusion period defaults to `85 − start age` years (at least 5) when `exclusion_years`
  is empty.
- Federal 2026 figures should be checked against IRS Rev. Proc. 2025-32 before they are quoted in the report.
- `ASSUMPTIONS` in `projection.py` holds this list; it is copied into `results.json` so every output carries it.
