# Verification clients: the arithmetic, step by step

Written by `cross_check.py` on 2026-12-04 (annuity contract years as of 2026-12-04). Every figure here is worked out from the client file and the raw data files, without the engine; `comparison.csv` sets them beside the engine's.

## V401: Taxable sale: half the S&P 500 into Treasuries

Check: capital gains tax on a partial sale. Sells $200,000 of a $400,000 holding with a $160,000 basis, so the realised gain is $120,000.

Age 50, retires at 65, MFJ in TX, risk 5/10, portfolio $500,000.00.

**CI (current): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $400,000.00 | 0.00% | 3.961353 | 14.7562% |
| TREASURY | $100,000.00 | 0.00% | 1.255311 | 2.2996% |

- History used: 2015-12-31 to 2025-12-31 (month-end, S&P 500 with dividends); value at the end $1,710,072.15; 10-year rate from the $500,000.00 held before costs = 13.0830%; largest fall 21.49%.
- Projection rate = weighted average of the holding rates = **12.2649%** on $500,000.00.
- From age 65 the portfolio pays $70,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 50 | $500,000.00 | $500,000.00 | $0.00 |
| 60 | $1,590,043.34 | $1,242,139.32 | $0.00 |
| 65 | $2,835,492.11 | $1,957,809.64 | $101,380.87 |
| 70 | $4,379,689.66 | $2,672,797.34 | $114,703.15 |
| 80 | $11,695,954.30 | $5,575,960.66 | $146,829.73 |
| 90 | $34,337,206.60 | $12,788,227.27 | $187,954.47 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.444 x 0.1308 - 0.556 x 0.2149) = **93.88**.

### PI (Move half the S&P 500 into Treasuries)

**Day-one costs**

- Income before the switch $150,000.00 (MFJ, age 50); deduction $32,200.00; taxable $117,800.00; federal tax $15,340.00.
- Realised gain = ($400,000.00 - basis $160,000.00) x $200,000.00 sold / $400,000.00 held = $120,000.00.
- Long-term gain stacked on taxable income $117,800.00: $18,000.00 at 0/15/20% (15% from $98,900.00), plus NIIT 3.8% x $20,000.00 = $760.00.
- **Capital gains tax** = **$18,760.00** (15.633% of the gain).
- **Total day-one cost = $18,760.00**, paid out of the holding that was sold; $481,240.00 stays invested.

**PI (Move half the S&P 500 into Treasuries): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $181,240.00 | 0.00% | 3.961353 | 14.7562% |
| TREASURY | $300,000.00 | 0.00% | 1.255311 | 2.2996% |

- History used: 2015-12-31 to 2025-12-31 (month-end, S&P 500 with dividends); value at the end $1,094,548.87; 10-year rate from the $500,000.00 held before costs = 8.1488%; largest fall 13.39%.
- Projection rate = weighted average of the holding rates = **6.9909%** on $481,240.00.
- From age 65 the portfolio pays $70,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 50 | $481,240.00 | $481,240.00 | $0.00 |
| 60 | $945,863.94 | $738,907.40 | $0.00 |
| 65 | $1,326,056.86 | $915,596.59 | $101,380.87 |
| 70 | $1,248,316.80 | $761,811.47 | $114,703.15 |
| 80 | $702,952.72 | $335,127.57 | $146,829.73 |
| 85 | $100,954.72 | $42,539.40 | $166,124.36 |
| 90 | $0.00 | $0.00 | $187,954.47 |

- Money runs out: **during age 85**; lasts to 90: **no**.
- Score = 100 x (lasts 0 + 0.444 x 0.0815 - 0.556 x 0.1339) = **-3.82**.
- Break-even: the money invested grew 8.5632% a year against 13.0830% for the current portfolio, so the cost is never earned back (shown as 99).

## V402: Annuity surrendered at 52: surrender charge, income tax and the 10% penalty

Check: a non-qualified fixed annuity issued 2024-03-01 (contract year 3, a 5% surrender charge, 10% free withdrawal) is surrendered at 52.

Age 52, retires at 65, SINGLE in FL, risk 6/10, portfolio $500,000.00.

**CI (current): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $300,000.00 | 0.00% | 3.961353 | 14.7562% |
| FIXED_ANNUITY | $200,000.00 | 0.00% | 1.343916 | 2.9996% |

- History used: 2015-12-31 to 2025-12-31 (month-end, S&P 500 with dividends); value at the end $1,457,189.05; 10-year rate from the $500,000.00 held before costs = 11.2880%; largest fall 17.78%.
- Projection rate = weighted average of the holding rates = **10.0536%** on $500,000.00.
- From age 65 the portfolio pays $60,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 52 | $500,000.00 | $500,000.00 | $0.00 |
| 60 | $1,075,976.04 | $883,103.64 | $0.00 |
| 65 | $1,737,092.61 | $1,260,122.37 | $82,710.66 |
| 70 | $2,275,513.18 | $1,458,981.47 | $93,579.52 |
| 80 | $4,287,749.04 | $2,147,638.24 | $119,789.70 |
| 90 | $9,072,217.44 | $3,549,821.91 | $153,340.94 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.556 x 0.1129 - 0.444 x 0.1778) = **98.37**.

### PI (Surrender the annuity into Treasuries)

**Day-one costs**

- Income before the switch $95,000.00 (SINGLE, age 52); deduction $16,100.00; taxable $78,900.00; federal tax $12,070.00.
- Annuity issued 2024-03-01: on 2026-12-04 it is in contract year 3; schedule charge 5.0%, less the 10% free withdrawal = 4.50% of the contract.
- **Surrender charge** = $200,000.00 x 4.50% = **$9,000.00**.
- Realised gain = ($200,000.00 x (1 - 4.50%) - basis $150,000.00) x $200,000.00 sold / $200,000.00 held = $41,000.00.
- An annuity's gain is ordinary income: income $136,000.00, deduction $16,100.00, taxable $119,900.00, federal tax $21,374.00 (NIIT $0.00).
- **Tax on the gain** = $21,374.00 - $12,070.00 = **$9,304.00**.
- Under 59 1/2: **early-withdrawal penalty** = 10% x $41,000.00 = **$4,100.00**.
- **Total day-one cost = $22,404.00**, paid out of the holding that was sold; $477,596.00 stays invested.

**PI (Surrender the annuity into Treasuries): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $300,000.00 | 0.00% | 3.961353 | 14.7562% |
| TREASURY | $177,596.00 | 0.00% | 1.255311 | 2.2996% |

- History used: 2015-12-31 to 2025-12-31 (month-end, S&P 500 with dividends); value at the end $1,411,344.01; 10-year rate from the $500,000.00 held before costs = 10.9328%; largest fall 18.83%.
- Projection rate = weighted average of the holding rates = **10.1242%** on $477,596.00.
- From age 65 the portfolio pays $60,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 52 | $477,596.00 | $477,596.00 | $0.00 |
| 60 | $1,033,049.84 | $847,872.11 | $0.00 |
| 65 | $1,673,147.18 | $1,213,735.05 | $82,710.66 |
| 70 | $2,180,225.13 | $1,397,886.03 | $93,579.52 |
| 80 | $4,070,581.90 | $2,038,864.04 | $119,789.70 |
| 90 | $8,567,578.93 | $3,352,364.47 | $153,340.94 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.556 x 0.1093 - 0.444 x 0.1883) = **97.71**.
- Break-even: the money invested grew 11.4425% a year against 11.2880% for the current portfolio; the cost of $22,404.00 is earned back in **33.0 years**.

## V403: Annuity past its surrender schedule, sold at 66

Check: the same contract issued 2015-06-30 (contract year 12, no surrender charge), sold at 66: no penalty, the gain taxed as ordinary income with the age-65 deductions.

Age 66, retires at 65, SINGLE in FL, risk 4/10, portfolio $700,000.00.

**CI (current): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $450,000.00 | 0.00% | 3.961353 | 14.7562% |
| FIXED_ANNUITY | $250,000.00 | 0.00% | 1.343916 | 2.9996% |

- History used: 2015-12-31 to 2025-12-31 (month-end, S&P 500 with dividends); value at the end $2,118,587.76; 10-year rate from the $700,000.00 held before costs = 11.7090%; largest fall 18.60%.
- Projection rate = weighted average of the holding rates = **10.5574%** on $700,000.00.
- From age 65 the portfolio pays $25,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 66 | $700,000.00 | $700,000.00 | $25,000.00 |
| 70 | $924,736.42 | $837,765.55 | $27,595.32 |
| 80 | $2,026,918.40 | $1,434,505.28 | $35,324.35 |
| 90 | $4,894,996.48 | $2,706,322.91 | $45,218.15 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.333 x 0.1171 - 0.667 x 0.1860) = **91.50**.

### PI (Sell the annuity into Treasuries)

**Day-one costs**

- Income before the switch $40,000.00 (SINGLE, age 66); deduction $24,150.00; taxable $15,850.00; federal tax $1,654.00.
- Annuity issued 2015-06-30: on 2026-12-04 it is in contract year 12; schedule charge 0.0%, less the 10% free withdrawal = 0.00% of the contract.
- **Surrender charge** = $250,000.00 x 0.00% = **$0.00**.
- Realised gain = ($250,000.00 - basis $190,000.00) x $250,000.00 sold / $250,000.00 held = $60,000.00.
- An annuity's gain is ordinary income: income $100,000.00, deduction $22,650.00, taxable $77,350.00, federal tax $11,729.00 (NIIT $0.00).
- **Tax on the gain** = $11,729.00 - $1,654.00 = **$10,075.00**.
- Aged 59 1/2 or over: no early-withdrawal penalty.
- **Total day-one cost = $10,075.00**, paid out of the holding that was sold; $689,925.00 stays invested.

**PI (Sell the annuity into Treasuries): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $450,000.00 | 0.00% | 3.961353 | 14.7562% |
| TREASURY | $239,925.00 | 0.00% | 1.255311 | 2.2996% |

- History used: 2015-12-31 to 2025-12-31 (month-end, S&P 500 with dividends); value at the end $2,083,789.18; 10-year rate from the $700,000.00 held before costs = 11.5242%; largest fall 19.24%.
- Projection rate = weighted average of the holding rates = **10.4243%** on $689,925.00.
- From age 65 the portfolio pays $25,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 66 | $689,925.00 | $689,925.00 | $25,000.00 |
| 70 | $904,962.95 | $819,851.77 | $27,595.32 |
| 80 | $1,946,461.21 | $1,377,563.53 | $35,324.35 |
| 90 | $4,615,818.82 | $2,551,972.46 | $45,218.15 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.333 x 0.1152 - 0.667 x 0.1924) = **91.01**.
- Break-even: the money invested grew 11.6860% a year against 11.7090% for the current portfolio, so the cost is never earned back (shown as 99).

## V404: Traditional IRA converted to a Roth in one year

Check: $300,000 converted from a traditional IRA to a Roth is ordinary income in full.

Age 58, retires at 65, MFJ in FL, risk 6/10, portfolio $550,000.00.

**CI (current): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $300,000.00 | 0.00% | 3.349234 | 12.8463% |
| SP500_INDEX | $250,000.00 | 0.00% | 3.349234 | 12.8463% |

- History used: 2015-12-31 to 2025-12-31 (daily closes, price index); value at the end $1,842,078.87; 10-year rate from the $550,000.00 held before costs = 12.8463%; largest fall 33.93%.
- Projection rate = weighted average of the holding rates = **12.8463%** on $550,000.00.
- From age 65 the portfolio pays $75,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 58 | $550,000.00 | $550,000.00 | $0.00 |
| 60 | $700,385.95 | $666,637.43 | $0.00 |
| 65 | $1,281,664.23 | $1,078,219.56 | $89,151.43 |
| 70 | $1,743,462.25 | $1,296,361.62 | $100,866.66 |
| 80 | $3,821,614.21 | $2,219,840.67 | $129,117.85 |
| 90 | $10,215,838.78 | $4,635,646.79 | $165,281.77 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.556 x 0.1285 - 0.444 x 0.3393) = **92.06**.

### PI (Convert the whole IRA to a Roth now)

**Day-one costs**

- Income before the switch $110,000.00 (MFJ, age 58); deduction $32,200.00; taxable $77,800.00; federal tax $8,840.00.
- Roth conversion of $300,000.00 is ordinary income in full: taxable income becomes $377,800.00, federal tax $75,868.00.
- **Conversion tax** = $75,868.00 - $8,840.00 = **$67,028.00** (22.343% of the amount).
- **Total day-one cost = $67,028.00**, paid out of the holding that was sold; $482,972.00 stays invested.

**PI (Convert the whole IRA to a Roth now): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $232,972.00 | 0.00% | 3.349234 | 12.8463% |
| SP500_INDEX | $250,000.00 | 0.00% | 3.349234 | 12.8463% |

- History used: 2015-12-31 to 2025-12-31 (daily closes, price index); value at the end $1,617,586.39; 10-year rate from the $550,000.00 held before costs = 11.3895%; largest fall 33.93%.
- Projection rate = weighted average of the holding rates = **12.8463%** on $482,972.00.
- From age 65 the portfolio pays $75,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 58 | $482,972.00 | $482,972.00 | $0.00 |
| 60 | $615,030.55 | $585,394.93 | $0.00 |
| 65 | $1,125,468.98 | $946,817.93 | $89,151.43 |
| 70 | $1,457,634.31 | $1,083,832.57 | $100,866.66 |
| 80 | $2,864,467.84 | $1,663,868.16 | $129,117.85 |
| 90 | $7,010,661.64 | $3,181,231.79 | $165,281.77 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.556 x 0.1139 - 0.444 x 0.3393) = **91.25**.
- Break-even: the money invested grew 12.8463% a year against 12.8463% for the current portfolio, so the cost is never earned back (shown as 99).

## V405: Same holding, advisory fee cut from 1.20% to 0.40%

Check: nothing is sold, so day-one costs are zero and the only difference is the yearly fee.

Age 45, retires at 65, SINGLE in WA, risk 7/10, portfolio $500,000.00.

**CI (current): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $500,000.00 | 1.20% | 2.968300 | 11.4922% |

- History used: 2015-12-31 to 2025-12-31 (daily closes, price index); value at the end $1,484,150.03; 10-year rate from the $500,000.00 held before costs = 11.4922%; largest fall 34.00%.
- Projection rate = weighted average of the holding rates = **11.4922%** on $500,000.00.
- From age 65 the portfolio pays $60,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 45 | $500,000.00 | $500,000.00 | $0.00 |
| 60 | $2,556,434.64 | $1,765,130.06 | $0.00 |
| 65 | $4,404,090.71 | $2,687,688.59 | $98,316.99 |
| 70 | $6,940,586.36 | $3,743,686.97 | $111,236.65 |
| 80 | $18,510,830.23 | $7,799,928.27 | $142,392.31 |
| 90 | $52,264,898.58 | $17,204,266.82 | $182,274.20 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.667 x 0.1149 - 0.333 x 0.3400) = **96.33**.

### PI (Negotiate the advisory fee down to 0.40%)

**Day-one costs**

- Nothing is sold, so there is no day-one cost.

**PI (Negotiate the advisory fee down to 0.40%): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $500,000.00 | 0.40% | 3.217633 | 12.3949% |

- History used: 2015-12-31 to 2025-12-31 (daily closes, price index); value at the end $1,608,816.59; 10-year rate from the $500,000.00 held before costs = 12.3949%; largest fall 33.95%.
- Projection rate = weighted average of the holding rates = **12.3949%** on $500,000.00.
- From age 65 the portfolio pays $60,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 45 | $500,000.00 | $500,000.00 | $0.00 |
| 60 | $2,885,164.64 | $1,992,106.81 | $0.00 |
| 65 | $5,174,925.86 | $3,158,106.89 | $98,316.99 |
| 70 | $8,623,923.64 | $4,651,663.25 | $111,236.65 |
| 80 | $25,566,612.42 | $10,773,030.74 | $142,392.31 |
| 90 | $79,463,346.38 | $26,157,299.65 | $182,274.20 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.667 x 0.1239 - 0.333 x 0.3395) = **96.95**.
- Break-even: the money invested grew 12.3949% a year against 11.4922% for the current portfolio; the cost of $0.00 is earned back in **0.0 years**.

## V406: Retired at 68 with too little: when does the money run out?

Check: $300,000 against a $35,000 yearly gap that rises with inflation. The money runs out before 90 in both portfolios.

Age 68, retires at 65, SINGLE in NV, risk 3/10, portfolio $300,000.00.

**CI (current): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $200,000.00 | 1.00% | 3.582527 | 13.6086% |
| TREASURY | $100,000.00 | 0.00% | 1.255311 | 2.2996% |

- History used: 2015-12-31 to 2025-12-31 (month-end, S&P 500 with dividends); value at the end $842,036.51; 10-year rate from the $300,000.00 held before costs = 10.8702%; largest fall 19.72%.
- Projection rate = weighted average of the holding rates = **9.8389%** on $300,000.00.
- From age 65 the portfolio pays $35,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 68 | $300,000.00 | $300,000.00 | $35,000.00 |
| 70 | $287,619.21 | $273,760.10 | $36,771.88 |
| 80 | $95,852.42 | $71,271.63 | $47,071.11 |
| 82 | $15,691.77 | $11,105.49 | $49,454.08 |
| 90 | $0.00 | $0.00 | $60,255.00 |

- Money runs out: **during age 82**; lasts to 90: **no**.
- Score = 100 x (lasts 0 + 0.222 x 0.1087 - 0.778 x 0.1972) = **-12.92**.

### PI (Move everything into Treasuries)

**Day-one costs**

- Income before the switch $15,000.00 (SINGLE, age 68); deduction $24,150.00; taxable $0.00; federal tax $0.00.
- Realised gain = ($200,000.00 - basis $200,000.00) x $200,000.00 sold / $200,000.00 held = $0.00.
- Nothing is sold, so there is no day-one cost.

**PI (Move everything into Treasuries): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| TREASURY | $200,000.00 | 0.00% | 1.255311 | 2.2996% |
| TREASURY | $100,000.00 | 0.00% | 1.255311 | 2.2996% |

- History used: 2015-12-31 to 2025-12-31 (month-end, S&P 500 with dividends); value at the end $376,593.33; 10-year rate from the $300,000.00 held before costs = 2.2996%; largest fall 0.00%.
- Projection rate = weighted average of the holding rates = **2.2996%** on $300,000.00.
- From age 65 the portfolio pays $35,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 68 | $300,000.00 | $300,000.00 | $35,000.00 |
| 70 | $242,276.18 | $230,601.96 | $36,771.88 |
| 76 | $29,278.79 | $24,030.47 | $42,644.10 |
| 80 | $0.00 | $0.00 | $47,071.11 |
| 90 | $0.00 | $0.00 | $60,255.00 |

- Money runs out: **during age 76**; lasts to 90: **no**.
- Score = 100 x (lasts 0 + 0.222 x 0.0230 - 0.778 x 0.0000) = **0.51**.
- Break-even: the money invested grew 2.2996% a year against 10.8702% for the current portfolio, so the cost is never earned back (shown as 99).

## V407: Switch recommended: small-cap index sold into the S&P 500

Check: a case where the proposal wins. A $200,000 Russell 2000 holding with a $170,000 basis is sold into the S&P 500: the $30,000 gain is taxed at 15%, and the S&P 500 fell less and returned more over the backtest.

Age 50, retires at 65, MFJ in TX, risk 6/10, portfolio $500,000.00.

**CI (current): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $300,000.00 | 0.00% | 3.349234 | 12.8463% |
| RUSSELL2000_INDEX | $200,000.00 | 0.00% | 2.189695 | 8.1518% |

- History used: 2015-12-31 to 2025-12-31 (month-end, price indexes without dividends); value at the end $1,442,709.33; 10-year rate from the $500,000.00 held before costs = 11.1769%; largest fall 25.16%.
- Projection rate = weighted average of the holding rates = **10.9685%** on $500,000.00.
- From age 65 the portfolio pays $70,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 50 | $500,000.00 | $500,000.00 | $0.00 |
| 60 | $1,415,687.03 | $1,105,932.45 | $0.00 |
| 65 | $2,382,132.31 | $1,644,780.31 | $101,380.87 |
| 70 | $3,348,396.75 | $2,043,429.24 | $114,703.15 |
| 80 | $7,379,391.78 | $3,518,071.05 | $146,829.73 |
| 90 | $18,204,140.78 | $6,779,779.50 | $187,954.47 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.556 x 0.1118 - 0.444 x 0.2516) = **95.03**.

### PI (Sell the Russell 2000 into the S&P 500)

**Day-one costs**

- Income before the switch $130,000.00 (MFJ, age 50); deduction $32,200.00; taxable $97,800.00; federal tax $11,240.00.
- Realised gain = ($200,000.00 - basis $170,000.00) x $200,000.00 sold / $200,000.00 held = $30,000.00.
- Long-term gain stacked on taxable income $97,800.00: $4,335.00 at 0/15/20% (15% from $98,900.00), plus NIIT 3.8% x $0.00 = $0.00.
- **Capital gains tax** = **$4,335.00** (14.450% of the gain).
- **Total day-one cost = $4,335.00**, paid out of the holding that was sold; $495,665.00 stays invested.

**PI (Sell the Russell 2000 into the S&P 500): growth and retirement**

| Holding | Invested day 1 | Yearly fee | 10-year growth of $1 | Rate a year after fees |
|---|---:|---:|---:|---:|
| SP500_INDEX | $300,000.00 | 0.00% | 3.349234 | 12.8463% |
| SP500_INDEX | $195,665.00 | 0.00% | 3.349234 | 12.8463% |

- History used: 2015-12-31 to 2025-12-31 (month-end, price indexes without dividends); value at the end $1,660,098.22; 10-year rate from the $500,000.00 held before costs = 12.7481%; largest fall 24.77%.
- Projection rate = weighted average of the holding rates = **12.8463%** on $495,665.00.
- From age 65 the portfolio pays $70,000.00 a year in today's money, rising 2.5% a year (grow for the year, then pay).

| Age | Opening balance | In today's money | Withdrawal that year |
|---:|---:|---:|---:|
| 50 | $495,665.00 | $495,665.00 | $0.00 |
| 60 | $1,659,823.59 | $1,296,651.54 | $0.00 |
| 65 | $3,037,377.51 | $2,097,204.56 | $101,380.87 |
| 70 | $4,873,745.00 | $2,974,304.96 | $114,703.15 |
| 80 | $14,027,289.58 | $6,687,407.70 | $146,829.73 |
| 90 | $44,037,258.85 | $16,400,823.78 | $187,954.47 |

- Money runs out: **never before 90**; lasts to 90: **yes**.
- Score = 100 x (lasts 1 + 0.556 x 0.1275 - 0.444 x 0.2477) = **96.07**.
- Break-even: the money invested grew 12.8463% a year against 11.1769% for the current portfolio; the cost of $4,335.00 is earned back in **0.6 years**.

## Comparison with the engine

372 of 392 figures match; these do not (engine minus expected):

| Client | Strategy | Figure | Expected | Engine | Difference |
|---|---|---|---:|---:|---:|
| V402 | PI | day1_cap_gains_tax | 9,304.00 | 9,153.25 | -150.75 |
| V402 | PI | total_day1_friction | 22,404.00 | 22,253.25 | -150.75 |
| V402 | PI | net_invested_principal_day1 | 477,596.00 | 477,746.75 | 150.75 |
| V402 | PI | breakeven_years | 33.00 | 33.20 | 0.200000 |
| V402 | PI | backtest_1yr_net_cagr | 0.154077 | 0.154060 | -0.000017 |
| V402 | PI | backtest_3yr_net_cagr | 0.191458 | 0.191433 | -0.000026 |
| V402 | PI | backtest_5yr_net_cagr | 0.121137 | 0.121122 | -0.000015 |
| V402 | PI | backtest_10yr_net_cagr | 0.109328 | 0.109343 | 0.000015 |
| V402 | PI | max_drawdown_10yr | 0.188262 | 0.188227 | -0.000035 |
| V402 | PI | net_wealth_age_60_nominal | 1,033,049.84 | 1,033,190.58 | 140.74 |
| V402 | PI | net_wealth_age_70_nominal | 2,180,225.13 | 2,180,012.19 | -212.94 |
| V402 | PI | net_wealth_age_80_nominal | 4,070,581.90 | 4,068,929.35 | -1,652.55 |
| V402 | PI | net_wealth_age_90_nominal | 8,567,578.93 | 8,561,091.91 | -6,487.02 |
| V402 | PI | net_wealth_age_60_real | 847,872.11 | 847,987.63 | 115.51 |
| V402 | PI | net_wealth_age_70_real | 1,397,886.03 | 1,397,749.50 | -136.53 |
| V402 | PI | net_wealth_age_80_real | 2,038,864.04 | 2,038,036.32 | -827.72 |
| V402 | PI | net_wealth_age_90_real | 3,352,364.47 | 3,349,826.20 | -2,538.27 |
| V402 | PI | implied_withdrawal_rate_age_70 | 0.042922 | 0.042926 | 0.000004 |
| V402 | PI | implied_withdrawal_rate_age_80 | 0.029428 | 0.029440 | 0.000012 |
| V402 | PI | implied_withdrawal_rate_age_90 | 0.017898 | 0.017911 | 0.000014 |
