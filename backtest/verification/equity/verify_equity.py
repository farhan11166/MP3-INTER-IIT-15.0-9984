"""Independently reconcile 1-, 3-, 5- and 10-year FF49 historical replays."""

import argparse
import calendar
import csv
import hashlib
import io
import json
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from backtest.contracts import AssetRequest
from backtest.registry import Registry
from backtest.workflow import historical_replay

HERE = Path(__file__).resolve().parent
START, END = date(2024, 12, 31), date(2025, 12, 31)
HORIZONS = (1, 3, 5, 10)
AMOUNT = Decimal('10000')
CENT = Decimal('0.01')
BALANCE_TOLERANCE = Decimal('0.000001')
TICKERS = ('MSFT', 'NVDA')


def table(text, frequency, keys):
    rows = list(csv.reader(io.StringIO(text)))
    heading = next(i for i, row in enumerate(rows) if row and
                   row[0].strip() == f'Average Value Weighted Returns -- {frequency}')
    header = [cell.strip() for cell in rows[heading + 1][1:]]
    if len(header) != 49 or len(set(header)) != 49:
        raise ValueError('Expected 49 different industry columns')
    result = {}
    for row in rows[heading + 2:]:
        if not row or not row[0].strip().isdigit():
            break
        key = row[0].strip()
        if key in keys:
            if key in result or len(row) != 50:
                raise ValueError(f'Unexpected row for {key}')
            result[key] = dict(zip(header, map(Decimal, row[1:]), strict=True))
    if set(result) != keys:
        raise ValueError(f'Missing dates in {frequency} table: {keys - set(result)}')
    if any(value in {Decimal('-99.99'), Decimal('-999')} for row in result.values() for value in row.values()):
        raise ValueError(f'Missing return in {frequency} table')
    return result


def source_mapping(ticker, folder):
    with (folder / 'cik_ticker_sic.csv').open(encoding='utf-8-sig', newline='') as stream:
        row, = [row for row in csv.DictReader(stream) if row['ticker'] == ticker]
    sic = int(row['sic'])
    matches = []
    for line in (folder / 'Siccodes49.txt').read_text(encoding='utf-8-sig').splitlines():
        heading = re.match(r'^\s*\d{1,2}\s+(\w+)\s+', line)
        interval = re.match(r'^\s*(\d{4})-(\d{4})\b', line)
        if heading:
            industry = heading[1]
        if interval and int(interval[1]) <= sic <= int(interval[2]):
            matches.append((industry, interval[0].strip()))
    (industry, interval), = matches
    return {'cik': row['cik'].zfill(10), 'sic': f'{sic:04}', 'industry': industry, 'source_sic_range': interval}


def write_csv(output, name, rows):
    with (output / name).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def replay_industry(market, industry, name, years, monthly, published):
    start = END.replace(year=END.year - years)
    asset = AssetRequest('FF49_INDUSTRY', industry)
    result, = historical_replay(market, asset, start, END, amount=float(AMOUNT))['results']
    if result['status'] != 'ok':
        raise ValueError(f'{industry}, {years} years: {result["message"]}')
    if len(result['path']) != 1 + 12 * years:
        raise ValueError(f'{industry}, {years} years: incomplete monthly path')

    wealth, rows = AMOUNT, []
    for offset, point in enumerate(result['path']):
        year, zero_month = divmod(start.year * 12 + start.month - 1 + offset, 12)
        month = zero_month + 1
        expected_date = date(year, month, calendar.monthrange(year, month)[1])
        if point['date'] != expected_date:
            raise ValueError(f'{industry}: expected {expected_date}, got {point["date"]}')
        month_code = f'{year}{month:02}'
        rate = monthly[month_code][industry] if offset else None
        publisher_rate = published[month_code][industry] if published is not None and offset else None
        if rate is not None:
            wealth *= 1 + rate / 100
        expected = wealth.quantize(CENT)
        engine_raw = Decimal(str(point['value']))
        engine = engine_raw.quantize(CENT)
        gap = engine_raw - wealth
        rows.append(dict(industry=industry, date=expected_date, source_return_pct=rate,
                         publisher_return_pct=publisher_rate,
                         source_minus_publisher_pct_points=rate - publisher_rate if publisher_rate is not None else None,
                         expected_balance=expected, engine_balance=engine, difference_usd=gap,
                         displayed_cents_match=expected == engine,
                         status='PASS' if abs(gap) <= BALANCE_TOLERANCE else 'FAIL', horizon_years=years))

    balances_passed = sum(row['status'] == 'PASS' for row in rows)
    publisher_rows = [row for row in rows if row['publisher_return_pct'] is not None]
    publisher_matches = sum(row['source_minus_publisher_pct_points'] == 0 for row in publisher_rows)
    publisher_status = ('NOT_CHECKED' if not publisher_rows else
                        'PASS' if publisher_matches == len(publisher_rows) else 'FAIL')
    verdict = dict(industry_code=industry, industry_name=name.strip(), horizon_years=years,
                   start_date=start, end_date=END, starting_usd=AMOUNT,
                   expected_ending_usd=rows[-1]['expected_balance'], engine_ending_usd=rows[-1]['engine_balance'],
                   balances_checked=len(rows), balances_within_tolerance=balances_passed,
                   balances_matched_to_cent=sum(row['displayed_cents_match'] for row in rows),
                   max_absolute_balance_error_usd=max(abs(row['difference_usd']) for row in rows),
                   replay_status='PASS' if balances_passed == len(rows) else 'FAIL',
                   publisher_returns_checked=len(publisher_rows), publisher_returns_matched=publisher_matches,
                   publisher_status=publisher_status)
    return result['path'], wealth, rows, verdict


def summarize_window(years, verdicts):
    return dict(horizon_years=years, start_date=verdicts[0]['start_date'].isoformat(), end_date=END.isoformat(),
                industries_checked=len(verdicts), industries_replay_passed=sum(v['replay_status'] == 'PASS' for v in verdicts),
                balances_checked=sum(v['balances_checked'] for v in verdicts),
                balances_within_tolerance=sum(v['balances_within_tolerance'] for v in verdicts),
                balances_matched_to_cent=sum(v['balances_matched_to_cent'] for v in verdicts),
                max_absolute_balance_error_usd=str(max(v['max_absolute_balance_error_usd'] for v in verdicts)),
                publisher_returns_checked=sum(v['publisher_returns_checked'] for v in verdicts),
                publisher_returns_matched=sum(v['publisher_returns_matched'] for v in verdicts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, help='Optional separate French Data Library CSV or ZIP download')
    parser.add_argument('--output-dir', type=Path, default=HERE / 'outputs', help='Folder for the generated reports')
    parser.add_argument('--refresh-2025-files', action='store_true', help='Also rewrite the original one-year walkthrough files')
    args = parser.parse_args()
    market = Registry()
    sources = market.data_dir / 'equity'
    source = sources / '49_Industry_Portfolios.csv'
    sic_file = (sources / 'Siccodes49.txt').read_text(encoding='utf-8-sig')
    industry_names = dict(re.findall(r'^ *\d{1,2} +([A-Za-z]+) +([^\r\n]+)', sic_file, re.MULTILINE))
    month_codes = {f'{year}{month:02}' for year in range(END.year - max(HORIZONS) + 1, END.year + 1)
                   for month in range(1, 13)}
    source_text = source.read_text(encoding='utf-8-sig')
    monthly = table(source_text, 'Monthly', month_codes)
    annual = table(source_text, 'Annual', {'2025'})['2025']
    if industry_names.keys() != annual.keys():
        raise ValueError('Industry definitions do not match the return table columns')
    reference = None
    published = None
    if args.reference:
        if args.reference.suffix.lower() == '.zip':
            with ZipFile(args.reference) as archive:
                name, = [name for name in archive.namelist() if name.lower().endswith('.csv')]
                raw = archive.read(name)
        else:
            raw = args.reference.read_bytes()
        published = table(raw.decode('utf-8-sig'), 'Monthly', month_codes)
        gaps = [abs(published[key][industry] - monthly[key][industry])
                for key in sorted(month_codes) for industry in annual]
        reference = {'file': args.reference.name, 'csv_sha256': hashlib.sha256(raw).hexdigest(),
                     'monthly_returns_compared': len(gaps), 'monthly_returns_matching': gaps.count(0),
                     'max_difference_percentage_points': str(max(gaps))}

    paths, annual_rows, mapping_rows = {}, [], []
    horizon_rows, horizon_verdicts, horizon_summary = [], [], []
    for years in HORIZONS:
        window_verdicts = []
        for industry, reported in annual.items():
            path, wealth, rows, verdict = replay_industry(
                market, industry, industry_names[industry], years, monthly, published,
            )
            horizon_rows.extend(rows)
            window_verdicts.append(verdict)
            if years == 1:
                paths[industry] = path
                compounded = (wealth / AMOUNT - 1) * 100
                annual_rows.append(dict(industry=industry, expected_ending_balance=verdict['expected_ending_usd'],
                                        engine_ending_balance=verdict['engine_ending_usd'],
                                        compounded_monthly_return_pct=compounded.quantize(Decimal('0.000001')),
                                        published_annual_return_pct=reported,
                                        difference_basis_points=((compounded - reported) * 100).quantize(Decimal('0.0001'))))
        horizon_verdicts.extend(window_verdicts)
        horizon_summary.append(summarize_window(years, window_verdicts))

    industry_order = {industry: position for position, industry in enumerate(annual)}
    horizon_verdicts.sort(key=lambda row: (industry_order[row['industry_code']], row['horizon_years']))
    horizon_rows.sort(key=lambda row: (industry_order[row['industry']], row['horizon_years'], row['date']))

    # Keep the original 2025 evidence files available for the existing walkthrough.
    monthly_rows = [row for row in horizon_rows if row['horizon_years'] == 1]
    verdict_rows = [row for row in horizon_verdicts if row['horizon_years'] == 1]
    for ticker in TICKERS:
        mapping = source_mapping(ticker, sources)
        result, = historical_replay(market, AssetRequest('LISTED_EQUITY', ticker, 'industry_proxy', True), START, END)['results']
        good = (result['status'] == 'ok' and all(result['mapping'][key] == mapping[key]
                for key in ('cik', 'sic', 'industry')) and result['path'] == paths[mapping['industry']])
        mapping_rows.append(dict(ticker=ticker, **mapping, engine_industry=(result.get('mapping') or {}).get('industry'),
                                 engine_ending_balance=round(result['metrics']['ending_value'], 2) if good else None,
                                 status='PASS' if good else 'FAIL'))

    output = args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output, 'horizon_summary.csv', horizon_summary)
    write_csv(output, 'horizon_verdicts.csv', horizon_verdicts)
    write_csv(output, 'horizon_monthly_comparison.csv', horizon_rows)
    if args.refresh_2025_files:
        write_csv(output, 'industry_verdicts.csv', verdict_rows)
        write_csv(output, 'monthly_comparison.csv', monthly_rows)
        write_csv(output, 'annual_comparison.csv', annual_rows)
        write_csv(output, 'ticker_mapping.csv', mapping_rows)
    passed = all(row['status'] == 'PASS' for row in horizon_rows + mapping_rows)
    if reference:
        passed &= reference['monthly_returns_compared'] == reference['monthly_returns_matching']
    one_year_reference = None
    if reference:
        one_year_reference = {**reference,
                              'monthly_returns_compared': horizon_summary[0]['publisher_returns_checked'],
                              'monthly_returns_matching': horizon_summary[0]['publisher_returns_matched'],
                              'max_difference_percentage_points': str(max(abs(row['source_minus_publisher_pct_points'])
                                  for row in monthly_rows if row['publisher_return_pct'] is not None))}
    summary = {'verdict': 'PASS' if passed else 'FAIL', 'start': str(START), 'end': str(END),
               'industries_checked': len(verdict_rows),
               'industries_replay_passed': sum(row['replay_status'] == 'PASS' for row in verdict_rows),
               'starting_balance': str(AMOUNT), 'balance_tolerance_usd': str(BALANCE_TOLERANCE),
               'industry_valuations': len(monthly_rows),
               'failed_industry_valuations': sum(row['status'] == 'FAIL' for row in monthly_rows),
               'max_absolute_balance_error_usd': str(max(abs(row['difference_usd']) for row in monthly_rows)),
               'source_sha256': {name: hashlib.sha256((sources / name).read_bytes()).hexdigest()
                                 for name in ('49_Industry_Portfolios.csv', 'cik_ticker_sic.csv', 'Siccodes49.txt')},
               'ticker_mappings': mapping_rows, 'publisher_download_comparison': one_year_reference,
               'horizons': horizon_summary, 'publisher_download_comparison_unique_months': reference}
    summary_text = json.dumps(summary, indent=2) + '\n'
    (output / 'horizon_summary.json').write_text(summary_text, encoding='utf-8')
    if args.refresh_2025_files:
        (output / 'summary.json').write_text(summary_text, encoding='utf-8')
    print(f'{summary["verdict"]}: {len(horizon_verdicts)} industry-window checks across {len(HORIZONS)} horizons')
    for window in horizon_summary:
        print(f'  {window["horizon_years"]:2} years: {window["industries_replay_passed"]}/{window["industries_checked"]} '
              f'industries; {window["balances_within_tolerance"]}/{window["balances_checked"]} balances passed; '
              f'{window["balances_checked"] - window["balances_matched_to_cent"]} display rounding differences')
    print(f'Evidence: {output}')
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
