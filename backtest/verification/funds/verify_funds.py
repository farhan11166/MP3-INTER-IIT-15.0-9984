"""Replay $10,000 over complete calendar years and check separate annual disclosures."""
import argparse
import csv
import sys
from calendar import monthrange
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from backtest.contracts import AssetRequest
from backtest.registry import Registry
from backtest.workflow import historical_replay
from backtest.providers.funds.prospectus import calendar_returns, disclosures
from backtest.providers.funds.workbook import sheet_rows
from backtest.providers.funds.filings import sec_date

SAMPLES = [('MUTUAL_FUND','VFIAX'), ('ETF','VOO'), ('MUTUAL_FUND','VDIGX'),
           ('ETF','GOVT'), ('MUTUAL_FUND','VTINX'), ('MUTUAL_FUND','VMFXX'), ('ETF','GLD')]
D = Decimal


def annual_checks(provider, profile):
    if profile['category'] != 'commodity':
        facts = disclosures(provider.root,profile['series'],profile['class_id'])
        return calendar_returns(facts,date.max),D('0.00005')
    closes = {}
    for row in sheet_rows(provider.data/'funds/GLD_issuer_history.xlsx','US GLD Historical Archive'):
        if row.get('A','').endswith('Date') or not row.get('A'):
            continue
        try:
            price = D(row['B'])
        except ArithmeticError:
            continue
        day = sec_date(row['A'])
        if day.month == 12 and (day.year not in closes or day > closes[day.year][0]):
            closes[day.year] = day,price
    return {year:(price/closes[year-1][1]-1,'Issuer closing prices '+str(closes[year-1][0])+' / '+str(day))
            for year,(day,price) in closes.items() if year-1 in closes},D('0')


def verify(market, kind, ticker, end, horizons, annual, monthly):
    provider = market.provider(kind)
    p = provider.profile(AssetRequest(kind,ticker),end)
    refs, uncertainty = annual_checks(provider,p)
    for years in (1,3,5,10):
        start = end.replace(year=end.year-years)
        mode = 'holdings_proxy' if p['category']=='money_market' else 'observed'
        modes = [mode,'backcast'] if mode=='observed' and years==10 and ticker=='VFIAX' else [mode]
        for mode in modes:
            r = historical_replay(market,AssetRequest(kind,ticker,mode),start,end)['results'][0]
            summary = {'ticker':ticker,'class_id':p.get('class_id',''),'years':years,'mode':mode,
                       'start':start,'end':end}
            horizons.append(summary)
            if r['status']!='ok':
                summary.update(verdict='UNAVAILABLE',reason=r['message'])
                continue
            by_year = defaultdict(list)
            for row in r['path'][1:]:
                by_year[row['date'].year].append(row)
                if row['evidence']['method']=='reported_class_return':
                    monthly[ticker,row['date']] = {'ticker':ticker,'class_id':p['class_id'],'series':p['series'],
                        'month':row['date'],'replay_return':row['period_return'],'accession':row['evidence']['accession']}
            wealth = lower = upper = D(10000)
            available = True
            for year, rows in by_year.items():
                if len(rows)!=12:
                    raise ValueError(f'Partial verification year {year}')
                actual = D(1)
                for row in rows:
                    actual *= 1+D(str(row['period_return']))
                estimate = any(row['evidence']['method'] not in ('issuer_market_close','reported_class_return') for row in rows)
                key = (ticker,year,estimate)
                entry = {'ticker':ticker,'year':year,'method':'includes proxy' if estimate else 'observed',
                         'replay_return':float(actual-1)}
                if year in refs:
                    ref, source = refs[year]
                    target = D(str(ref))
                    diff = actual-1-target
                    entry.update(reference_return=float(target),difference_bp=float(diff*10000),reference=source,
                                 verdict='PROXY COMPARISON' if estimate else
                                 'MATCH' if abs(diff)<=uncertainty+D('1e-12') else 'DIFFERENCE')
                    wealth *= 1+target
                    lower *= 1+target-uncertainty
                    upper *= 1+target+uncertainty
                else:
                    available = False
                    entry['verdict'] = 'NO REFERENCE'
                annual[key] = entry
            ending = D(str(r['metrics']['ending_value']))
            eps = D('0.000001')
            modeled = r['mapping']['proxy_months']
            summary.update(ending_value=float(ending),observed_months=r['mapping']['observed_months'],proxy_months=modeled)
            if available:
                summary.update(reference_value=float(wealth),difference_usd=float(ending-wealth))
            summary['verdict'] = ('PROXY COMPARISON' if modeled else 'NO REFERENCE' if not available else
                                  'MATCH' if lower-eps<=ending<=upper+eps else 'DIFFERENCE')


def audit_raw(root, monthly):
    """Independently join the three raw tables, date each cell and compound using Decimal."""
    by_accession = defaultdict(list)
    for row in monthly.values():
        by_accession[row['accession']].append(row)
    for path in sorted((root/'nport').glob('*/SUBMISSION.tsv')):
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reports = {r['ACCESSION_NUMBER']:sec_date(r['REPORT_DATE']) for r in csv.DictReader(stream,delimiter='\t')
                       if r['ACCESSION_NUMBER'] in by_accession}
        if not reports:
            continue
        with path.with_name('FUND_REPORTED_INFO.tsv').open(encoding='utf-8-sig',newline='') as stream:
            series = {r['ACCESSION_NUMBER']:r['SERIES_ID'] for r in csv.DictReader(stream,delimiter='\t')
                      if r['ACCESSION_NUMBER'] in reports}
        with path.with_name('MONTHLY_TOTAL_RETURN.tsv').open(encoding='utf-8-sig',newline='') as stream:
            classes = defaultdict(list)
            for r in csv.DictReader(stream,delimiter='\t'):
                if r['ACCESSION_NUMBER'] in reports:
                    classes[r['ACCESSION_NUMBER']].append(r)
        for acc, report in reports.items():
            for row in by_accession[acc]:
                if series[acc] != row['series']:
                    continue
                records = [r for r in classes[acc] if r['CLASS_ID']==row['class_id']]
                if not records and len(classes[acc])==1 and not classes[acc][0]['CLASS_ID']:
                    records = classes[acc]
                day = row['month']
                offset = 3 - ((report.year-day.year)*12+report.month-day.month)
                if len(records)==1 and 1<=offset<=3 and day.day==monthrange(day.year,day.month)[1]:
                    row['raw_decimal_return'] = D(records[0][f'MONTHLY_TOTAL_RETURN{offset}'])/100
    for row in monthly.values():
        ref = row.get('raw_decimal_return')
        row['verdict'] = ('MATCH' if ref is not None and abs(ref-D(str(row['replay_return'])))<=D('1e-12')
                          else 'DIFFERENCE')


def write_csv(path,rows):
    with path.open('w',encoding='utf-8',newline='') as stream:
        writer = csv.DictWriter(stream,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--year',type=int,default=2025)
    parser.add_argument('--output-dir',type=Path,default=Path(__file__).with_name('outputs'))
    parser.add_argument('--fund',nargs=2,action='append',metavar=('KIND','TICKER'))
    args = parser.parse_args()
    end = date(args.year,12,31)
    market, horizons, annual, monthly = Registry(), [], {}, {}
    for kind,ticker in args.fund or SAMPLES:
        verify(market,kind,ticker,end,horizons,annual,monthly)
        print(f'{ticker}: completed',flush=True)
    args.output_dir.mkdir(exist_ok=True,parents=True)
    audit_raw(market.data_dir/'mf_etf_data',monthly)
    if monthly:
        write_csv(args.output_dir/'reported_months.csv',sorted(monthly.values(),key=lambda r:(r['ticker'],r['month'])))
    write_csv(args.output_dir/'horizons.csv',horizons)
    write_csv(args.output_dir/'annual_checks.csv',sorted(annual.values(),key=lambda r:(r['ticker'],r['year'],r['method'])))
    print(args.output_dir)
    return int(any(r['verdict']=='DIFFERENCE' for r in monthly.values()))


if __name__=='__main__':
    raise SystemExit(main())
