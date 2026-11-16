"""Reconcile the existing engine with saved Vanguard evidence. Standard library only."""
from pathlib import Path
from datetime import date, datetime, timezone
import csv
import hashlib
import json
import math
import re
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backtest.engine import Holding, Sleeve, run_backtest
from backtest.market_data import MarketData

HERE = Path(__file__).resolve().parent
SOURCE_URL = 'https://advisors.vanguard.com/investments/products/vfiax/vanguard-500-index-fund-admiral-shares'

def write_csv(name, rows):
    with (HERE / 'outputs' / name).open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

def engine(start, end):
    h = Holding('EQUITY_MUTUAL_FUND', 10000, ticker='VFIAX', expense_in_price=True, contract_fee=0)
    result = run_backtest([Sleeve('verification', h, h)], MarketData(offline=True), start, end,
                          current_age=30, retirement_age=65)
    if result.decisions[0].current_source != 'cache:VFIAX':
        raise ValueError('Verification requires actual VFIAX cache, never a proxy')
    return result

def reference_metrics(values):
    returns = [b/a-1 for a,b in zip(values,values[1:])]
    peak = values[0]
    dd = []
    for v in values:
        peak = max(peak,v)
        dd.append(1-v/peak)
    return max(dd), statistics.stdev(returns)*math.sqrt(252)

def main():
    (HERE/'outputs').mkdir(exist_ok=True)
    nav = {date.fromisoformat(d):float(p) for d,p in re.findall(
        r'(\d{4}-\d{2}-\d{2})\s+\$([\d.]+)',(HERE/'sources/vanguard_nav_table.txt').read_text())}
    distributions = {}
    for line in (HERE/'sources/vanguard_distributions_table.txt').read_text().splitlines():
        parts=line.split('\t')
        if len(parts)==6 and parts[0]=='Income':
            d=datetime.strptime(parts[4],'%m/%d/%Y').date()
            distributions[d]=(float(parts[1].strip('$')),float(parts[5].strip('$')))
    start,end=date(2025,5,16),date(2025,12,31)
    result=engine(start,end)
    dates=result.dates
    ref_dates=sorted(d for d in nav if start<=d<=end)
    if dates!=ref_dates:
        raise ValueError(f'Date mismatch: cache-only={set(dates)-set(ref_dates)}, issuer-only={set(ref_dates)-set(dates)}')
    shares=10000/nav[start]
    rows=[]
    for d,v in zip(dates,result.portfolios['CI'].values):
        distribution,reinvest_price=distributions.get(d,(0,nav[d]))
        if d>start:
            shares*=1+distribution/reinvest_price
        ref=shares*nav[d]
        rows.append(dict(date=d.isoformat(),nav=nav[d],distribution_per_share=distribution,
                         shares=shares,reference_value=ref,engine_value=v,
                         gap_dollars=v-ref,gap_bps=(v/ref-1)*10000))
    write_csv('daily_comparison.csv',rows)
    annual=[]
    for line in (HERE/'sources/vanguard_annual_table.txt').read_text().splitlines():
        p=line.split('\t')
        if len(p)==5 and p[0].isdigit():
            y=int(p[0])
            if not 2017<=y<=2025: continue
            r=engine(date(y-1,12,31),date(y,12,31))
            values=r.portfolios['CI'].values
            # Require the prior year's final cached trading close; never Jan 1 rebasing.
            if r.dates[0].year==y:
                r=engine(date(y-1,12,24),date(y,12,31))
                idx=max(i for i,d in enumerate(r.dates) if d.year==y-1)
                values=r.portfolios['CI'].values[idx:]
            actual=values[-1]/values[0]-1
            reported=float(p[3].strip('%'))/100
            gap=(actual-reported)*10000
            annual.append(dict(year=y,engine_return=actual,issuer_return=reported,gap_bps=gap,
                               rounding_only_match=abs(gap)<=0.5))
    write_csv('annual_comparison.csv',annual)
    cache=json.loads((ROOT/'backtest/market_cache/VFIAX.json').read_text())
    internal=max(abs(v-10000*cache[d.isoformat()]/cache[dates[0].isoformat()])
                 for d,v in zip(dates,result.portfolios['CI'].values))
    ref=[r['reference_value'] for r in rows]
    mdd,vol=reference_metrics(ref)
    worst=max(rows,key=lambda r:abs(r['gap_bps']))
    summary=dict(ticker='VFIAX',start=str(start),end=str(end),observations=len(rows),
        reference_source=SOURCE_URL,source_captured='2026-11-15',run_utc=datetime.now(timezone.utc).isoformat(),
        engine_end=rows[-1]['engine_value'],reference_end=ref[-1],end_gap_dollars=rows[-1]['gap_dollars'],
        largest_gap_bps=worst['gap_bps'],largest_gap_date=worst['date'],
        missing_dates=0,internal_max_gap_dollars=internal,
        reference_max_drawdown=mdd,engine_max_drawdown=result.portfolios['CI'].metrics.max_drawdown_10yr,
        reference_volatility=vol,engine_volatility=result.portfolios['CI'].metrics.volatility_10yr,
        verdict='REVIEW: independent differences need finance sign-off; not full-period certification',
        scope='Independent daily 2025-05-16 to 2025-12-31; annual endpoints 2017-2025. 2016 and earlier daily history not verified.',
        assumptions='Buy and hold; fractional shares; reinvest on Vanguard reinvest dates/prices; no extra fees or investor taxes; fund expenses embedded in NAV.',
        sha256={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in
                [ROOT/'backtest/engine.py',ROOT/'backtest/market_data.py',ROOT/'backtest/market_cache/VFIAX.json',*sorted((HERE/'sources').glob('*.txt'))]})
    (HERE/'outputs/summary.json').write_text(json.dumps(summary,indent=2))
    report=f'''# VFIAX verification\n\nStatus: {summary['verdict']}\n\n- Independent daily window: {start} to {end}; {len(rows)} valuations; no missing dates between sources.\n- Engine ending value: ${summary['engine_end']:,.6f}. Issuer reconstruction: ${summary['reference_end']:,.6f}.\n- Ending gap: ${summary['end_gap_dollars']:.6f}. Largest daily relative gap: {summary['largest_gap_bps']:.6f} bps on {summary['largest_gap_date']}.\n- Engine vs same-cache formula maximum gap: ${internal:.12f}. This is an internal check only.\n- Independent drawdown: {mdd:.6%}; volatility: {vol:.6%}.\n\nSee annual_comparison.csv for year-end checks. Published returns are rounded to 0.01 percentage point; rounding alone allows +/-0.5 bp. Differences outside this band require explanation, not automatic approval.\n\nDaily history before May 2025, other assets, fees, transition taxes, projections and dashboard integration are not certified by this run. Review reinvestment conventions and adjusted-close provider methodology before changing production code.\n\nSource: {SOURCE_URL}\nCaptured 2026-11-15. Raw observed tables are in sources; hashes in summary.json.\n'''
    (HERE/'outputs/report.md').write_text(report)
    print(report)

if __name__=='__main__': main()
