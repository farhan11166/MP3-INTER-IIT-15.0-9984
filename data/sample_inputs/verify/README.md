# Verification clients

Seven fictional clients, each built to exercise one rule, with their results worked out twice: once by the engine and
once by hand rules that do not use the engine. Import any `v40x` file into the dashboard, run the analysis, and
compare what you see with `WORKINGS.md`.

| File | What it checks | Day-one cost to expect |
|---|---|---|
| `v401_taxable_partial_sale.json` | Capital gains tax (15% plus NIIT) on selling half a holding | $18,760.00 |
| `v402_annuity_surrender_under_60.json` | Surrender charge, tax on the gain as ordinary income, 10% early penalty | $22,404.00 (engine: $22,253.25, see below) |
| `v403_annuity_out_of_surrender_at_66.json` | Same contract past its schedule, age-65 deductions, no penalty | $10,075.00 |
| `v404_roth_conversion.json` | $300,000 traditional IRA to Roth, taxed through the 22% and 24% brackets | $67,028.00 |
| `v405_fee_cut_only.json` | Advisory fee 1.20% to 0.40%, nothing sold | $0.00 |
| `v406_underfunded_retiree.json` | Money runs out: during age 82 as held, age 76 in Treasuries | $0.00 |
| `v407_switch_recommended.json` | A switch the backtest recommends: Russell 2000 sold into the S&P 500, gain taxed at 15% | $4,335.00 |

```powershell
python data/sample_inputs/verify/cross_check.py
```

The script reruns both sides and rewrites:

| File | Contents |
|---|---|
| `WORKINGS.md` | The arithmetic for every client, step by step, to follow with a calculator |
| `expected_results.csv` | The hand-rule figures, one row per client and strategy (CI, PI) |
| `engine_results.csv` | The engine's figures (`server.service.analyze`) for the same columns |
| `comparison.csv` | Every figure side by side: expected, engine, difference, MATCH or DIFF |

It checks 28 figures per strategy: the day-one costs, money invested, fee drag, break-even, 1/3/5/10-year returns,
largest fall, wealth at 60/70/80/90 (nominal and in today's money), withdrawal rates, whether the money lasts to 90,
the age it runs out and the score. The hand side reads only the client file, the raw S&P 500, dividend-yield and
Treasury-yield files in `data/`, and the 2026 federal tax numbers typed into the script.

## Result on 2026-12-04

372 of 392 figures match. The 20 that do not are all V402's proposal and come from one figure: the tax on the
annuity's gain is $9,153.25 in the engine and $9,304.00 by hand ($150.75 less). The gain is $41,000 (the contract less
its $9,000 surrender charge, less the $150,000 basis). `server.service.analyze` measures the tax rate on a $32,000
gain instead, because it hands `switch_sales` the rows after `prepare_annuities` has filled in `exit_surrender_pct`,
and the after-tax engine then takes the surrender charge off twice (once from that field, once from the schedule).
The rate comes out at 22.325% instead of 22.693%. V403, where the surrender charge is zero, matches to the cent.

## Limits

- The hand rules cover states without an income tax, no Social Security in the year of the sale, one taxed sale per
  option, and S&P 500, Russell 2000, Treasury, money market and fixed annuity holdings. The script stops on anything else.
- An annuity's contract year depends on the date of the run. V402 stays in contract year 3 until 2027-03-01; after
  that its surrender charge drops to 4% and the expected figures change with it.
- The retirement figures use each holding's own 2015 to 2025 rate (14.8% a year for the S&P 500 with dividends), the
  engine's historical scenario. They check the arithmetic; they are not a forecast.

## Example proposal PDF

`v407_example_proposal.pdf` is the proposal the site produces for V407 (five pages: verdict, the client and the
trades, costs and the past record, the outlook, the decision).

To reproduce it on the site: import `v407_switch_recommended.json` (the form drops evaluation age 60, which is
below the retirement age of 65, and keeps 70, 80, 90), run the analysis, wait for it to finish, then press
**Generate proposal**.

To rebuild it without the browser, from the saved run (`v407_proposal_snapshot.json` is exactly what the page
sends to `/api/client_proposal`):

```
python -c "import json; from server.proposal_pdf import build_proposal; open('v407.pdf','wb').write(build_proposal(json.load(open('data/sample_inputs/verify/v407_proposal_snapshot.json'))))"
```
