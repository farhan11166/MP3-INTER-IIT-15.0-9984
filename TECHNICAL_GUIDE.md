# Technical guide: how the tool works, end to end

This file explains the whole project in one place: what goes in, what is computed, by which code, with which data and
which assumptions, and what comes out. It is written so that someone who has not read the code can write the
technical report from it. `STRUCTURE.md` is the longer developer log; where the two differ, this file is the newer one.

Contents

1. What the tool does
2. The flow in one picture
3. Step 1: what the advisor enters (client, CI, PI)
4. Step 2: what runs when "Run analysis" is pressed
5. The calculations, one by one
6. Step 3: how the results page is laid out
7. Step 4: the proposal PDF
8. Data sources
9. Assumptions and choices, with their values
10. How the numbers were checked
11. Known limits
12. How to run it and reproduce the outputs
13. Glossary
14. A suggested outline for the technical report

---

## 1. What the tool does

An advisor has a client with **current investments (CI)** and one or more **proposed investments (PI)**. The tool
answers, for that client:

- What does switching cost on day one (exit charges, purchase fees, taxes)?
- After those costs, fees and yearly taxes, is the client better off at ages 60, 70, 80 and 90?
- Does the retirement spending last to age 90, and how much could safely be spent?
- What did both portfolios actually do over the last 1, 3, 5 and 10 years?
- Is there a better change than the one proposed?

It then prints a five-page proposal PDF.

Design rules that hold everywhere:

- **Plain arithmetic, no machine learning.** Every figure can be traced to a formula and an input.
- **Nothing is stored.** Every request is computed afresh; the server binds to `127.0.0.1`.
- **Nothing is made up.** A holding with no price history is reported as such, with the reason, not estimated silently.
- **Evidence, not a guarantee.** Every results section and every PDF page says so.

Three-letter names used throughout: **CI** = current portfolio, **PI** = the full proposal, **RI** = the "selective"
version of a proposal (only the trades the backtest approves).

---

## 2. The flow in one picture

```
 ADVISOR                         BROWSER (input_page/)                    SERVER (python -m server)
 -------                         ---------------------                    -------------------------
 types or imports     ->   app.js builds one JSON "intake":
 client + CI + PI          { client, current_holdings,
                             proposed_options, current_advisory }
                                        |
 presses Run analysis  ->   runAnalysis() sends the same intake to eight endpoints at once
                                        |
                                        |--> /api/recommend_intake   best portfolio + the plain answer   recommend/
                                        |--> /api/compare_intake     after-tax CI vs PI, 3 market cases   projections/new + server/
                                        |--> /api/score_intake       0-100 score                          scoring/
                                        |--> /api/withdrawal_intake  will the money last, safe spending   server/withdrawal.py
                                        |--> /api/roth_intake        Roth conversion plans (IRA only)     server/roth.py
                                        |--> /api/analyze            backtest on real history             backtest/
                                        |--> /api/switch_backtest    the switch replayed year by year     backtest/switch.py
                                        |--> /api/project_portfolios simpler projection (cross-check)     core/asset_projection.py
                                        |
                            renderResults() draws each card as its answer arrives
                                        |
 presses Generate      ->   proposalDocument() packs the finished results
 proposal                   -> /api/client_proposal -> server/proposal_pdf.py -> PDF download
```

The server is the Python standard library's HTTP server (`server/app.py`). There is no database and no build step for
the page.

---

## 3. Step 1: what the advisor enters

The page is `input_page/index.html` with `app.js` (form and results), `ui.js` (header tiles, tooltips, layout) and
`charts.js` (SVG charts). Data can be typed, or imported from a JSON or CSV file (`handleImport`, `groupsFromJson`,
`groupsFromCsv`, `loadGroup`). A draft is kept in the browser's local storage.

### 3.1 The client

| Field | Meaning |
|---|---|
| `persona_id`, `persona_name` | reference and label |
| `current_age`, `retirement_age` | ages; a retirement age at or below the current age means the client is already retired |
| `eval_ages` | ages at which wealth is reported, e.g. 60, 70, 80, 90. Ages below the retirement age (or below today's age, for a retired client) are dropped by the form |
| `risk_tolerance` | 1 (very cautious) to 10 (very aggressive) |
| `state_code`, `filing_status` | used for state and federal tax |
| `current_earned_income` | salary until retirement |
| `other_retire_income`, `social_security_income`, `social_security_start_age` | guaranteed income in retirement |
| retirement spending | one box: a dollar amount per year, **or** a percentage of the balance at retirement (`spending_input` says which) |
| `min_liquidity_buffer` | cash the client wants reachable on day one |
| `inflation_assumption` | default 2.5% a year |
| `withdrawal_strategy`, `spending_rule`, `cash_reserve` | how money is taken out in retirement (order of accounts, fixed or guardrail spending, cash held back) |

Empty optional fields get defaults (`CLIENT_DEFAULTS`): spending is 80% of salary, the reserve is half a year of
spending, the evaluation ages are the retirement age, 70, 80 and 90.

### 3.2 Current holdings (CI)

Each holding has a type, a value, an account and the details that type needs (`CONTRACT_KINDS` in `app.js`).

| Type on the page | Extra details |
|---|---|
| Mutual fund, ETF, REIT | ticker, expense ratio, exit charge (CDSC), cost basis, purchase date |
| Individual stock, crypto coin | ticker, cost basis, purchase date |
| Commodity benchmark | which commodity, product type and tax treatment |
| Money market / cash | rate |
| Fixed annuity (FA) | guaranteed rate, issue date, surrender schedule, free withdrawal, wrapper, payout terms |
| Fixed index annuity (FIA) | index, cap, floor, participation rate, plus the annuity terms above |
| S&P 500, Dow Jones, Nasdaq, Russell 2000 index | cost basis (these arrive from imported files) |

The account (`account_tax_wrapper`) is taxable, traditional IRA, Roth IRA or an annuity contract. It decides how
every sale, yearly income and withdrawal is taxed. Annuity terms have no defaults: a row that lacks one is refused
(`backtest/annuity_terms.py`).

The advisory fee is entered for the whole portfolio (`current_advisory`): a yearly percentage of assets, a fixed
retainer, or a percentage plus a performance share (`backtest/advisory.py`).

### 3.3 Proposals (PI)

A proposal is a list of rows. Each row either **replaces** a current holding (`replaces: "h2"`) with a new type and
value, or is a **new purchase**. A proposal can also move IRA money into a Roth (a conversion). Several proposals can
be entered; each is analysed on its own against CI.

If no proposal is entered, the page waits for the recommender and uses its suggestion as the proposal.

### 3.4 Validation, then one payload

`validate()` checks required fields, unique holding IDs and the age rules. `collectInputs()` then builds the intake
JSON that every endpoint receives:

```json
{ "client": { ... }, "current_holdings": [ ... ], "current_advisory": { ... },
  "proposed_options": [ { "option_id": "pi1", "option_name": "...", "holdings": [ ... ] } ] }
```

Sample files are in `data/sample_inputs/` (personas `p101` to `p105`, demos `d301` to `d305`, verification clients
`v401` to `v407`).

---

## 4. Step 2: what runs when "Run analysis" is pressed

`runAnalysis()` in `app.js` sends the intake to all endpoints at once. Each card on the page appears when its answer
arrives, so the fast ones show first.

| Endpoint | Code | Question |
|---|---|---|
| `/api/analyze` | `server/service.py` `analyze` → `backtest/` | What happened on real history? Day-one cost, break-even |
| `/api/switch_backtest` | `service.switch_backtest` → `backtest/switch.py` | The switch made on a past date, value every year end |
| `/api/compare_intake` | `service.compare_intake` → `projections/new/` + `server/history_mc.py` | After tax, is PI ahead of CI in Bear, Base and Bull? |
| `/api/score_intake` | `scoring/api.py` | 0–100 score per holding and portfolio |
| `/api/recommend_intake` | `recommend/api.py` | Best portfolio among the advisor's proposals and generated changes; the plain answer |
| `/api/withdrawal_intake` | `server/withdrawal.py` | Does the money last? What spending is safe? |
| `/api/roth_intake` | `server/roth.py` | Convert an IRA at once or bracket by bracket? (only with a traditional IRA) |
| `/api/project_portfolios` | `core/asset_projection.py` | A simpler price-only projection, kept as a cross-check |

**How long it takes.** On a 16-core machine a client with one proposal is fully analysed in about 7 seconds, and
one with three proposals and twelve holdings in about 16 seconds the first time and 14 after that (the first run
loads the funds' price history). The slowest cards are the recommendation and the spending check.

**Why it is that fast** (`server/parallel.py`). Python threads take turns on one core, so the server starts one worker
process per core but one and gives them the heavy arithmetic:

- the simulated markets of a comparison, score, recommendation or Roth run are drawn first, in order, then projected
  in up to 8 workers at once, and the results are added up in the original order;
- the spending check gives each plan (the current portfolio, each proposal, each what-if) its own worker, and runs a
  plan's two searches side by side;
- a spending check of one plan projects only that plan, only after costs, and stops as soon as the answer is certain
  (for "lasts in 90 of 100", 11 failures or 90 successes settle it).

None of this changes a figure: the same functions run on the same inputs, and the answers were compared byte for
byte with the single-process ones. `python -m server --workers 0` turns the workers off.

**One set of simulated markets.** The comparison, score, recommendation, spending and Roth cards all run 100
simulated markets with the same random seed (`compareSettings()` in `app.js` sends `seed: 8`, which is the seed of the
recommender's final contest). That is why "the money lasts in 77 of 100" is the same number in every card.

---

## 5. The calculations, one by one

### 5.1 Day-one cost of switching

This is what the client pays on the day of the switch. It has up to six parts:

| Part | When it applies |
|---|---|
| Capital gains tax | a taxable holding is sold above its cost basis |
| Roth conversion tax | IRA money is moved to a Roth (taxed as ordinary income) |
| Tax on money taken out of accounts | IRA or annuity money is withdrawn |
| 10% early-withdrawal penalty | such money is taken before age 59½ |
| Exit and surrender charges | a fund's CDSC or an annuity's surrender charge |
| Purchase fees | a front load or trading cost on what is bought |

How the gain is worked out (`core/transition.py`, average-cost basis):

```
proceeds  = amount sold × (1 − exit charge)
gain      = (value × (1 − exit charge) − cost basis) × (amount sold / value)      never below zero
```

Losses are not harvested. A missing cost basis is treated as no gain and the verdict becomes "Needs cost basis".

**Annuity surrender charge** (`backtest/annuity_terms.py`): the schedule entry for the current contract year, charged
on the part of the contract above the free-withdrawal allowance. The contract year is counted from the issue date to
today, so this figure changes as time passes. A proposal that sells an annuitised contract is refused.

**Tax rates** (`projections/new/taxes.py`, `server/tax_rates.py`): 2026 federal brackets, the 0/15/20% long-term
capital gains bands stacked on top of ordinary income, the 3.8% net investment income tax above its threshold, the
standard deduction including the extra deduction at 65, taxable Social Security, and the state's own brackets. The
tables are read from the three workbooks in `data/`; built-in IRS constants are the fallback. A rate is always "the
extra tax the sale adds, divided by the sale".

Two engines compute this cost and can differ by a little:

- The **backtest** taxes the sale on top of the client's salary alone.
- The **after-tax simulation** works out the whole first-year tax return with and without the switch, so the year's
  dividends and interest are counted too. This is the fuller figure; the page says so when the two differ.

### 5.2 The backtest: looking back (`backtest/`)

**Question:** if the client had held CI, PI or RI over real history, what would have happened?

1. **History per holding.** `backtest/registry.py` gives one provider per asset type (`backtest/providers/`): index
   price files, SEC fund returns, the 1-year Treasury yield for cash, Fama-French industry returns as a stand-in for a
   stock without its own prices, annuity crediting rules applied to the index (`min(max(participation × index return,
   floor), cap)`, credited once a year), and a fixed annuity's guaranteed rate.
2. **Window.** The end is the earlier of yesterday and the last date every holding has; the start is about 11 years
   earlier. All holdings are replayed over the dates they share.
3. **One return basis.** The S&P 500 file is price-only. Alone it is replayed daily on price. Beside interest-paying
   or total-return holdings it is replayed monthly with dividends added (`price change + last month's dividend
   yield / 12`). Beside other price-only indexes it stays on price, and the page notes the understatement.
4. **Three portfolios.** CI as it is; PI after paying the day-one cost; RI with only the approved trades.
5. **Metrics** (`engine.metrics`): yearly return over 1, 3, 5 and 10 years after fees, volatility, worst fall (maximum
   drawdown), Sortino ratio, and break-even (years until PI's extra growth has paid back its day-one cost). Every
   window's return is net of the day-one cost: it is measured as if the switch were made at that window's start,
   whatever the length of the replay (the default replay is 11 years, a year longer than the longest window).
6. **Approval rule, per trade** (`backtest/engine.py`). A trade is approved only if all three hold:
   - its cost is earned back, and stays earned back, before the planning age (default 90);
   - its worst fall is not larger than the current holding's (the day-one cost counts as a fall);
   - its Sortino ratio is not lower.

   A consequence worth stating in the report: this rule never approves a move into a holding that fell further, nor a
   costly exit from a holding that never fell (such as a fixed annuity).
7. **Verdict per portfolio:** `RECOMMENDED`, `RETAIN_CURRENT`, or a review flag when history is a stand-in or a cost
   could not be priced.
8. **Retirement values** (`backtest/projection.py`): each holding keeps growing at its trailing 10-year rate and the
   yearly spending is taken out. This is a historical scenario, so it is optimistic after a strong decade.

The output row per portfolio has the fixed schema in `backtest/runner.py` (`RESULT_FIELDS`): the day-one cost parts,
net invested principal, fee drag, break-even, 1/3/5/10-year net returns, 10-year drawdown and Sortino, wealth at each
evaluation age in nominal and real dollars, the implied withdrawal rate, survival to 90, a composite utility score
and the verdict. This is the project's **results CSV**.

### 5.3 The switch backtest (`backtest/switch.py`)

The same switch, made on a past date with the after-tax engine's own day-one code, then followed on real history:

- **A:** value at every year end after the switch, before and after tax if cashed out.
- **B:** the same switch made at each later year end instead, valued on the last date.
- **C:** every month end from 2019-12-31 (where monthly fund returns begin).
- **D:** for cash holdings, the T-bill rate model.

A holding with no history grows at the Base rate in both portfolios.

### 5.4 The after-tax projection: looking forward (`projections/new/`)

**Question:** from today to age 90, after every cost and tax, which portfolio leaves more, and does the money last?

`server/compare_intake.py` `convert()` turns the intake into this engine's input. A fund entered as "ETF" or "Mutual
fund" is projected by what it holds, not by that label (`server/fund_class.py`): a bond fund as bonds, a money market
fund as cash, a gold trust as gold. What it holds comes from its latest SEC holdings report (the larger of stocks, or
bonds plus cash; a fund of funds is looked through), and the results say which funds were classed this way. The
history backtest is not affected: it replays each fund's own returns. For each portfolio and each market case the
engine runs one loop per year (`projection.py`):

1. **Day one:** sell, pay charges and tax, buy. Tax is paid from taxable money first.
2. **Each year, for each holding:** grow by its rate; add its income (dividends, interest, annuity payout); take off
   its fees and the portfolio's advisory fee.
3. **Before retirement:** salary pays the tax on the year's taxable income.
4. **From retirement:** take out the spending (raised by inflation), less guaranteed income (pension, Social Security
   from its start age). Order: required minimum distributions first; then taxable accounts, then traditional IRAs and
   annuities, then Roth; within an account, cash first, then whichever of stocks or bonds is above the age target.
5. **Tax for the year** (`taxes.py`): ordinary income, capital gains, taxable Social Security, the penalty if under
   59½, state tax. Brackets are raised with inflation after 2026.
6. **Record:** wealth, after-tax wealth (what is left if everything were cashed out), spending shortfall if any.

Three **market cases** set the yearly rates (`DEFAULT_SCENARIOS` in `server/compare_intake.py`). Base is the long-run
historical average of each asset class, rounded to half a percent; Bear and Bull are fixed distances from it.

| Class (price change a year) | Bear | Base | Bull |
|---|---|---|---|
| Stocks, funds, ETFs | 4.5% | 8.0% | 11.0% |
| Bonds (price only; the coupon is the holding's own yield) | −1.0% | −0.5% | 0.0% |
| Cash (interest rate) | 4.0% | 5.0% | 5.5% |
| Real estate | 5.0% | 7.0% | 9.0% |
| Gold | 5.5% | 7.5% | 8.5% |
| Crypto (a cautious assumption: 13 years of data) | −10% | 4.0% | 10.0% |

The steady path gives the charts in the comparison card and the PDF's outlook page.

### 5.5 Simulated markets drawn from real history (`server/history_mc.py`, `projections/new/scenarios.py`)

A single steady path hides crashes. So each portfolio is also run through **100 simulated markets**:

- Each simulated market is a run of **real calendar years** from 1972 to 2025, drawn in **blocks of about 3 years**, so
  runs of bad years (1973–74, 2000–02, 2008) stay together.
- **The same years are used for every asset**, so stocks, REITs, bonds and gold fall together as they did.
- Each asset keeps its own volatility, skew and worst years from its own data.
- Its average is its historical average, weighted by how precisely its history measures it. A short history leans
  toward the market-case rate; a 154-year history carries about 93% weight.
- **CI and every proposal are run on the same simulated markets** (paired), so a difference comes from the holdings,
  not from luck.

From these runs: how often the money lasts to 90, how often PI is ahead of CI at each evaluation age, the middle
(median) difference, and the 10th and 90th percentile wealth.

**The money "lasts to 90"** when every withdrawal for an age before 90 is paid in full
(`core/retirement_rule.py`). The same rule is used by every engine.

### 5.6 The switch verdict (`server/compare_intake.py` `verdict`, `overall_verdict`)

Per market case, from the simulated markets:

| Share of simulated markets in which PI is ahead (average of the ages checked) | Verdict | Page wording |
|---|---|---|
| 65% or more, and the money lasts at least as often as with CI (within 2 points) | Switch | Switch |
| more than 50% | Leans switch | Probably switch |
| 35% to 50%, or the money runs out more often | Leans keep | Probably don't switch |
| 35% or less | Keep | Don't switch |
| would be Switch, but a sold holding has no cost basis | Needs cost basis | Needs cost basis |

Across the three cases: the shared verdict if they agree, otherwise Base's, softened to a "probably".

### 5.7 The score (`scoring/`)

One number, 0 to 100, to rank portfolios. It is **half holdings, half simulation**.

**Each holding** gets points in six parts (`scoring/asset_score.py`, values in `scoring/config.py`):

| Part | Points | Full marks | No marks |
|---|---|---|---|
| Return before costs | 25 | 12% a year | 2% a year |
| Risk: volatility | 12.5 | 10% a year | 40% a year |
| Risk: worst fall | 12.5 | none | a 60% fall |
| Cost and tax drag | 15 | none | 2% a year |
| Access to the money | 15 | sellable any time | locked 7 years or more |
| Cost to leave | 10 | free | 10% of its value |
| Concentration | 10 | 10% of the portfolio or a diversified fund | 50% in one stock or coin |

Risk tolerance moves up to 10 points between return and risk: a cautious client's holdings are judged mostly on risk.
A holding is Strong at 70 or more, Weak under 50. The holdings half is the value-weighted average.

**The simulation half** (`scoring/portfolio.py`): 40% how long the money lasts, 20% spare income at retirement, 40%
after-tax wealth at the last age. A plan whose money runs out loses those points; there is no separate cap.

The draws are split into 5 groups to show how steady the score is ("range across test groups").

### 5.8 The recommender (`recommend/`)

**Question:** is there a better portfolio than both CI and the advisor's proposals?

1. **Generate candidate changes** (`moves.py`). Each sells some or all of one holding and buys a plain low-cost index
   fund in the same account. Nothing exotic is invented:
   - **Cheaper copy:** a holding costing more than 0.4% a year is swapped for a low-cost fund of the same class.
   - **Trim:** a single stock or coin above 25% of the portfolio is cut to 15%.
   - **Rebalance:** move the stock/bond mix toward the age target (110 minus age, tilted by risk tolerance).
   - **Roth conversion:** fill the 12%, 22% or 24% federal bracket each year.
2. **Screen** every change on its own on 40 simulated markets.
3. **Final contest:** the survivors and the advisor's proposals on 100 fresh simulated markets (`select.py`).
4. **Guards.** A change is recommended only if it:
   - keeps the money lasting at least as often as today (within 2 points);
   - leaves at least $1,000 and 1% more after-tax wealth at the last age on average;
   - does not score lower than CI;
   - wins in at least 4 of the 5 draw groups.

   Otherwise the answer is "keep the current portfolio".
5. **One suggestion per goal:** most money, safest income, lowest tax, lowest fees and switching costs, best all-round.

**The plain answer at the top of the page** (`verdict.py` `plain_summary`) is built from this run:

- the headline ("We suggest: …" or "We suggest keeping the current portfolio");
- the reasons, in today's money: extra after-tax wealth at the last age, fee change, the one-off switching cost;
- a line when the switch does not change how often the money lasts and the plan is short of safe ("the bigger risk is
  the yearly spending, not the choice of investments");
- **Will the money last?** graded by the share of simulated markets in which it does: 90 or more of 100 is "Yes, very
  likely"; 75 to 89 is "Probably, but with little margin"; 50 to 74 is "At risk"; when even the steady path runs out,
  "Not at average returns" or "Probably not", with the spending that would last;
- a line on the stock and bond mix when it is well off the age guide.

Two other checks (the scenario verdict and the backtest) are shown as support and set a confidence level; they never
flip the headline.

### 5.9 Spending: will the money last, and how much is safe (`server/withdrawal.py`)

For CI and each proposal, on the same simulated markets:

- how often the money lasts to the last age, and the age it runs out on the Base path;
- **safe spending:** the highest yearly amount (today's dollars) that lasts in at least 90% of the simulated markets,
  found by search, and the share of the portfolio that means in the first retirement year;
- the extra capital that would make the planned spending last that often;
- **why it runs out:** spending against guaranteed income, the withdrawal share against the safe one, fees and taxes,
  and whether the failing runs met bad markets early in retirement (sequence risk);
- **what-if rows for CI:** taking IRA money first up to a bracket, cutting spending 10% when withdrawals drift 20%
  above plan (guardrails), holding a cash reserve for years stocks fall.

The well-known 4% rule is not used; the safe share is worked out for this client and this portfolio.

### 5.10 Roth conversion plans (`server/roth.py`)

Shown only when CI holds a traditional IRA. It compares converting everything at once (jumping into higher brackets)
with converting over the years inside one bracket, each run through the after-tax projection and the simulated
markets, paired with no conversion.

### 5.11 The simpler projection (`core/asset_projection.py`)

An earlier engine: a block bootstrap of monthly S&P 500 price returns (12-month blocks), with each holding projected
by its type. It is price-only (no dividends) and uses the S&P 500 as a stand-in for an index without a long history,
so it is more pessimistic than section 5.4. It still supplies the "cash available on day one" check and is otherwise
folded away on the page as a cross-check.

---

## 6. Step 3: how the results page is laid out

`renderResults()` in `app.js` builds the page in this order.

| Order | Section | Function | Source |
|---|---|---|---|
| 1 | Header tiles: day-one cost, break-even, 10-year return, worst fall, with "Why these figures" | `renderScore` in `ui.js` | backtest |
| 2 | **Our answer:** suggestion, reasons, what changes, each proposal, will the money last, the mix | `renderPlainSummary` | recommender |
| 3 | Looking forward: is the client better off (verdict per market case, table, value-by-age chart) | `renderComparison`, `renderScenarioChart` | after-tax engine |
| 4 | What the switch costs on day one (only the kinds of cost that are not $0; each sale and purchase) | `renderDayOneCosts` | after-tax engine |
| 5 | Will the money last, and how much can safely be spent | `renderWithdrawal` | spending |
| 6 | Roth conversion plans (IRA only) | `renderRoth` | Roth |
| 7 | Recommended portfolio, everything tried, best portfolio per goal | `renderRecommendation`, `renderSuggestions` | recommender |
| 8 | Portfolio score and how each holding was rated | `renderScores` | score |
| 9 | Cash on day one; cross-check projection (folded) | `renderPortfolioChart` | simpler projection |
| 10 | Looking back: strategy table, value chart, falls chart, proposal minus current | `renderStrategies`, `renderBacktestPanel` | backtest |
| 11 | Switch backtest tables A to D | `renderSwitchBacktest` | switch backtest |
| 12 | Analysis of each asset (folded) | `renderProjectionPanel`, `assetBacktest` | backtest |

Sections 3 onward sit under "See the full analysis", so the advisor reads the answer first. Method notes are folded
behind one line each.

---

## 7. Step 4: the proposal PDF

**Trigger:** "Generate proposal" on the results page, enabled once the comparison and the switch backtest have
arrived and the inputs have not changed since the run.

**What is sent** (`proposalDocument()` in `app.js`): the client, the current holdings, the chosen proposal, every
proposal's costs and outcomes, the backtest series, the comparison (steady paths and simulated-market results for all
three cases) and the switch backtest summary.

**What the server does** (`server/proposal_pdf.py`, ReportLab): it formats those results. **Nothing is recalculated**,
so the PDF always matches the page it came from.

| Page | Title | Content |
|---|---|---|
| 1 | Verdict | The answer in one line; a bar per proposal for the after-tax difference at the last age; four figures (cost to switch, chance the money lasts, yearly spending, when the switch pays for itself); three facts (poor-market risk, day-one cost, past record) |
| 2 | The client | Client facts; the portfolio by account type with the changed holdings outlined; the proposed trades |
| 3 | Costs | The day-one cost itemised; what to check before switching; wealth before and after fees and tax; the past record over 1, 3, 5, 10 years |
| 4 | Outlook | Bear, Base and Bull value-by-age charts with after-tax wealth at each age; how often the money lasts in 100 simulated markets; from what age the proposal is ahead |
| 5 | Decision | The recommendation with its reasons; next steps; how the result changes with market growth; method, sources and limits; signature lines |

The PDF is always five pages: when more than two proposals were compared, the Costs page lists the other proposals' day-one costs in one box.

An example made from a real run is `data/sample_inputs/verify/v407_example_proposal.pdf`.

---

## 8. Data sources

All files are in `data/`. Nothing is fetched while the tool runs.

| Data | File | Used for |
|---|---|---|
| S&P 500 daily price | `S&P_500_Historical_Data.csv` | backtest, cross-check projection |
| S&P 500 dividend yield, monthly since 1871 | `sp500-dividend-yield.csv` | adding dividends back in the backtest |
| US stock total return and CPI, monthly since 1871 (Shiller) | `shiller-monthly.csv` | simulated markets for stocks and funds; inflation-adjusted backtest |
| Dow Jones, Nasdaq Composite, Russell 2000 prices | `dow_jones_DJA_monthly.csv`, `NASDAQXCMP.csv`, `US Small Cap 2000 Historical Data.csv` | index holdings and index annuities |
| 1-year Treasury yield since 1962 (FRED DGS1) | `TBill.csv` | cash and money market |
| 10-year Treasury yield (FRED DGS10) | `DGS10.csv` | bond price changes in the simulated markets |
| Inflation since 1914 | `Inflation rate.csv` | real values |
| Fama-French 49 industries and factors | `equity/` | stand-in history for a stock; factor models |
| SEC ticker list with industry codes | `equity/cik_ticker_sic.csv` | mapping a ticker to an industry |
| REIT total return (FTSE Nareit) | `history/REAL_ESTATE.csv` | REIT holdings |
| Gold and other commodity prices | `commodities/` | commodity holdings |
| Saved stock and coin prices | `stocks/`, `crypto/` | a holding's own history |
| SEC fund returns (large, kept outside the repository) | `mf_etf_data/` | mutual funds and ETFs |
| 2026 federal brackets, capital gains limits, state brackets (Tax Foundation) | the three `.xlsx` files | every tax figure |

For the report's data-transparency section: record the licence and download date of each source. Two are flagged in
`STRUCTURE.md` as "source not recorded yet" (the dividend-yield file and the Shiller-style file), and the Nasdaq file's
2015 level should be checked against the public close.

---

## 9. Assumptions and choices, with their values

These are choices, not facts. Each lives in one place so it can be changed and defended.

| Choice | Value | Where |
|---|---|---|
| Planning horizon | to age 90, or the oldest evaluation age if later | `core/retirement_rule.py`, `projections/new/scenarios.py` |
| Inflation | the client's entry, default 2.5% | client field |
| Market cases | table in 5.4 | `server/compare_intake.py` |
| Simulated markets per run | 100 (page setting, 20 to 500), seed 8 | `app.js` `compareSettings` |
| Years drawn from | 1972 to 2025, in blocks of about 3 years | `server/history_mc.py` |
| Switch verdict thresholds | 65% / 50% / 35% | `server/compare_intake.py` |
| "Money lasts" grades | 90% very likely, 75% little margin, below that at risk | `recommend/verdict.py` |
| Safe-spending target | lasts in 90% of simulated markets | `server/withdrawal.py` |
| Score weights | table in 5.7 | `scoring/config.py` |
| Recommendation guards | $1,000 and 1% more wealth; 4 of 5 groups; lasting within 2 points | `recommend/config.py` |
| High-cost threshold; trim rule | 0.4% a year; above 25% cut to 15% | `recommend/config.py` |
| Stock share guide | 110 minus age, ±2 points per risk-tolerance step, kept between 30% and 80% | `projections/new/assets.py` |
| Backtest window | about 11 years back from the latest shared date | `server/service.py` |
| Backtest approval | cost earned back by age 90, no deeper fall, no lower Sortino | `backtest/engine.py` |
| Tax year | 2026 rules, indexed by inflation afterwards | `projections/new/taxes.py` |
| Cost basis method | average cost; losses not harvested | `core/transition.py` |

---

## 10. How the numbers were checked

- **Independent recomputation.** `data/sample_inputs/verify/cross_check.py` recomputes seven verification clients
  (`v401` to `v407`) from the raw data files with its own tax constants, without calling the engine: 28 figures per
  portfolio, 392 in all. **392 of 392 match.** The workings are written out in `WORKINGS.md`; the cases cover a
  partial taxable sale, an annuity surrendered before 59½, an annuity out of its surrender period, a Roth conversion,
  a fee-only change, an underfunded retiree and a switch that is recommended.
- **A bug it found.** The first run matched 372 of 392: an annuity's surrender charge was deducted twice when the tax
  rate was measured ($150.75 on one client). It is fixed.
- **Automated tests.** 42 test files in `tests/`: the engines, tax rules, annuity terms, the retirement rule, the
  page (rendered in a simulated browser from a saved run) and the PDF. Run with `python -m pytest tests -q`.
- **Consistency between engines.** One survival rule (`tests/test_retirement_rule.py`); one seed for the forward
  cards; one day-one cost code shared by the after-tax engine and the switch backtest.

---

## 11. Known limits

State these in the report; an examiner will look for them.

- **Two day-one cost figures.** The backtest taxes the sale on salary alone; the simulation counts the whole year.
  They differ slightly (for example $4,335 against $4,500), and the page explains which is which.
- **The backtest window is recent.** The last 10 years favoured large US stocks, so the look-back, and the return part
  of a holding's score, can flatter them.
- **Dollars.** The plain answer is in today's money; the charts, the recommendation table and the PDF are in future
  dollars unless marked.
- **No savings before retirement** are added to the portfolio.
- **One person, to age 90.** No spouse, no planning past the oldest evaluation age.
- **Stand-in histories.** A stock without saved prices uses its industry; the cross-check projection uses the S&P 500
  for other indexes; some index files are price-only (understated by their dividend yield).
- **Annuities.** Only fixed and fixed-index contracts; every term must be typed in.
- **Tax.** 2026 rules; no loss harvesting, no alternative minimum tax, no estate tax; married filing separately uses
  built-in constants.
- **The backtest and the forward verdict can disagree.** They answer different questions; the headline follows the
  recommender, and the other two are shown as support.
- **Funds the archive cannot class.** A balanced fund is projected as the larger of its two sides. A leveraged,
  inverse or futures-based fund, and any fund when the SEC archive is not installed, is projected as a stock fund.
- **Clients aged 90 or over.** The projection ends at the last evaluation age, so no further withdrawal is tested
  for them and "the money lasts" says nothing.
- **An annuity that is already paying out** is modelled as one still accumulating (a cash value that can be
  withdrawn), not as an income stream.
- **Capital losses.** A long-term loss is not set against a short-term gain of the same year; it offsets long-term
  gains and then $3,000 of income.
- **A proposal that splits one holding** (sell part of it, buy a new row) is judged row by row by the backtest's
  approval rule, so its selective version (RI) can come out equal to the current portfolio.
- **"Sell and rebuy the same holding"** cannot be entered on the page: a proposed row with the same type and ticker
  as the holding it replaces is that holding kept (with the new fee, if one is entered).
- **A backtest start date on a day the market was closed** starts the daily S&P 500 replay at the next close.

---

## 12. How to run it and reproduce the outputs

```
pip install -r requirements.txt
python -m server                       # then open http://127.0.0.1:8000  (--workers 0: no worker processes)
python -m pytest tests -q              # the tests
python data/sample_inputs/verify/cross_check.py      # the independent check (prints "392 of 392")
python -m backtest.runner data/sample_inputs/all_personas.json --output-dir backtest/outputs   # the results CSVs
```

On the page: import a file from `data/sample_inputs/`, press **Run analysis**, wait for the cards, then
**Generate proposal** for the PDF.

Mutual funds and ETFs need the SEC fund archive (`python data/funds/download_public_drive.py`; about 68 GB on disk in `data/mf_etf_data/`, which git ignores); without
it those holdings come back with the reason `data_missing`.

Deliverables and where they come from:

| Deliverable | Source |
|---|---|
| Results `.csv` with a fixed schema | `backtest/runner.py` (`RESULT_FIELDS`, one row per persona and strategy) |
| Client proposal PDF | "Generate proposal" on the page |
| Dataset | `data/` plus the public fund archive link in `README.md` |
| README | `README.md` (setup and run) |
| Verification evidence | `data/sample_inputs/verify/` |

---

## 13. Glossary

| Term | Meaning |
|---|---|
| CI, PI, RI | current portfolio, the full proposal, the proposal with only the approved trades |
| Day-one cost | charges and tax paid on the day of the switch |
| Break-even | time until the proposal's extra growth has paid back its day-one cost |
| Cost basis | what was paid for a holding; the gain is the value above it |
| Surrender charge, CDSC | a charge for leaving an annuity or fund early |
| Worst fall (maximum drawdown) | the largest drop from a previous high |
| Volatility | how much yearly returns swing |
| Sortino ratio | return per unit of downside swing |
| Simulated market | one possible future, built from real past years |
| Bear, Base, Bull | slow, average and fast market growth |
| Middle (median) | the outcome with half of the simulated markets above and half below |
| Worst 1 in 10 (10th percentile) | the outcome only one simulated market in ten falls below |
| Safe spending | the most that can be spent each year with the money lasting in 9 of 10 simulated markets |
| Sequence risk | the damage done by bad markets in the first years of retirement |
| RMD | required minimum distribution from a traditional IRA, from age 73 or 75 |
| NIIT | the 3.8% net investment income tax |
| Today's money | adjusted for inflation; future dollars are not |

---

## 14. A suggested outline for the technical report (10 pages)

| Report section | Take it from |
|---|---|
| 1. Problem and what "best overall outcome" means here | 1, 5.8 (the guards define it) |
| 2. System design and data flow | 2, 4 |
| 3. Inputs and personas | 3 |
| 4. Day-one cost and tax method | 5.1 |
| 5. Backtest: method, metrics, approval rule | 5.2, 5.3 |
| 6. Forward projection and simulated markets | 5.4, 5.5, 5.6 |
| 7. Score and recommendation | 5.7, 5.8 |
| 8. Retirement income: lasting and safe spending | 5.9, 5.10 |
| 9. Data, assumptions and responsible use | 8, 9, 11 |
| 10. Verification and results | 10, plus a worked client from `data/sample_inputs/verify/WORKINGS.md` |

A worked example that fits one page: client V407 sells $200,000 of a Russell 2000 holding (basis $170,000) into the
S&P 500. Day-one cost $4,335 to $4,500 in capital gains tax; the proposal is ahead in 59% of simulated markets with a
middle after-tax difference of about $33,000; the money lasts in 77 of 100 simulated markets either way, so the answer
is "probably switch, but the spending plan is the bigger risk". The matching PDF is in the `verify` folder.
