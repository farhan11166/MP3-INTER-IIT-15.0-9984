"""Targeted offline SEC lookups. Keep class returns separate from series holdings."""
import csv
import mmap
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from math import isfinite
from pathlib import Path

from backtest.contracts import HistoryUnavailable
from backtest.sources.french import shift_month_end


def tsv(path, field, keys):
    """Filter before decoding. Large holdings tables stay on disk."""
    if not keys:
        return
    wanted = {key.encode() for key in keys}
    with path.open('rb') as stream:
        columns = stream.readline().decode('utf-8-sig').strip().split('\t')
        index = columns.index(field)
        lines = stream
        if len(wanted) == 1 and path.stat().st_size > 1_000_000:
            key = next(iter(wanted))
            with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                offset = stream.tell()
                while (pos := data.find(key, offset)) != -1:
                    start = data.rfind(b'\n', 0, pos) + 1
                    stop = data.find(b'\n', pos)
                    stop = len(data) if stop == -1 else stop
                    offset = stop + 1
                    cells = data[start:stop].rstrip(b'\r').split(b'\t')
                    if len(cells) > index and cells[index] == key:
                        yield dict(zip(columns, (c.decode('utf-8') for c in cells)))
            return
        for line in lines:
            cells = line.split(b'\t', index + 1)
            if len(cells) <= index or cells[index].rstrip(b'\r\n') not in wanted:
                continue
            yield dict(zip(columns, line.rstrip(b'\r\n').decode('utf-8').split('\t')))


@lru_cache(maxsize=4096)
def sec_date(value):
    return datetime.strptime(value, '%d-%b-%Y').date()


@dataclass(frozen=True)
class Identity:
    ticker: str
    class_id: str
    series: str
    cik: str
    name: str
    share_name: str
    snapshot: str


def _ticker_key(symbol):
    symbol = symbol.strip().upper()
    if symbol.startswith("(") and symbol.endswith(")"):
        return symbol[1:-1].strip()
    return symbol


@lru_cache(maxsize=6)
def directory(path):
    identities = {}
    series_classes = {}
    with path.open(encoding='cp1252', errors='replace', newline='') as stream:
        reader = csv.reader(stream)
        for header in reader:
            fields = [name.strip().lower().replace('_',' ') for name in header]
            if 'class id' in fields:
                break
        else:
            raise HistoryUnavailable('invalid_directory', f'No class header in {path.name}')
        def col(*names):
            return next(fields.index(name) for name in names if name in fields)
        org = col('entity org type','org type')
        indexes = [col('class ticker','class ticker symbol'),col('class id'),col('series id'),
                   col('cik','cik number'),col('series name'),col('class name')]
        for row in reader:
            if len(row) <= max(indexes) or row[org].strip() != '30':
                continue
            values = [row[i].strip() for i in indexes]
            if values[0].upper() in ('NULL','[NULL]','N/A'):
                values[0] = ''
            values[3] = values[3].zfill(10)
            item = Identity(*values, path.name)
            if not item.class_id or not item.series:
                continue
            series_classes.setdefault(item.series, set()).add(item.class_id)
            for key in {item.class_id, _ticker_key(item.ticker)} - {''}:
                identities.setdefault(key, set()).add(item)
    return identities, series_classes


def _snapshots(root, year):
    paths = sorted((root / 'series_class').glob('*.csv'), key=lambda path: path.stem[-4:], reverse=True)
    return (p for p in paths if p.stem[-4:].isdigit() and int(p.stem[-4:]) <= year)


def snapshot(root, year):
    return next(_snapshots(root, year), None)


@lru_cache(maxsize=256)
def identify(root, symbol, year):
    for path in _snapshots(root, year):
        matches = directory(path)[0].get(_ticker_key(symbol), set())
        if len(matches) == 1:
            return next(iter(matches))
        if matches:
            raise HistoryUnavailable('ambiguous_fund', f'{symbol} maps to several classes. Enter the SEC Class ID.')
    raise HistoryUnavailable('fund_not_found', f'{symbol} has no registered open-end share class in the available directories through {year}.')


@dataclass(frozen=True)
class Filing:
    report: date
    filed: date
    accession: str
    folder: Path


@lru_cache(maxsize=256)
def filings(root, series):
    found = []
    for path in sorted((root / 'nport').glob('*/FUND_REPORTED_INFO.tsv')):
        ids = {r['ACCESSION_NUMBER'] for r in tsv(path, 'SERIES_ID', [series])}
        for row in tsv(path.with_name('SUBMISSION.tsv'), 'ACCESSION_NUMBER', ids):
            if row['SUB_TYPE'] in ('NPORT-P', 'NPORT-P/A'):
                found.append(Filing(sec_date(row['REPORT_DATE']), sec_date(row['FILING_DATE']),
                                    row['ACCESSION_NUMBER'], path.parent))
    return sorted(found, key=lambda f: (f.report, f.filed, f.accession))


@lru_cache(maxsize=256)
def observed(root, series, class_id, known_by=None):
    values = {}
    groups = {}
    for filing in filings(root, series):
        if known_by is not None and filing.filed > known_by:
            continue
        groups.setdefault(filing.folder, {})[filing.accession] = filing
    for folder, group in groups.items():
        rows = {}
        for row in tsv(folder / 'MONTHLY_TOTAL_RETURN.tsv', 'ACCESSION_NUMBER', group):
            rows.setdefault(row['ACCESSION_NUMBER'], []).append(row)
        for accession, records in rows.items():
            filing = group[accession]
            for row in records:
                if row['CLASS_ID'].strip() != class_id:
                    if row['CLASS_ID'].strip() or len(records) != 1:
                        continue
                    path = snapshot(root, filing.report.year)
                    if not path or directory(path)[1].get(series) != {class_id}:
                        continue
                for index in (1, 2, 3):
                    raw = row[f'MONTHLY_TOTAL_RETURN{index}'].strip()
                    if raw in ('', 'N/A'):
                        continue
                    value = float(raw) / 100
                    if not isfinite(value) or value <= -1:
                        raise HistoryUnavailable('invalid_return', f'Invalid return in {accession}: {raw}')
                    day = shift_month_end(filing.report, index - 3)
                    rank = (filing.filed, filing.accession)
                    if day in values and rank == values[day][0] and value != values[day][1]:
                        raise HistoryUnavailable('conflicting_returns', f'Conflicting class returns in {accession}')
                    if day not in values or rank > values[day][0]:
                        values[day] = rank, value, filing
    return {day: (value, filing) for day, (_, value, filing) in values.items()}


@lru_cache(maxsize=256)
def census(root, series, cutoff):
    for path in sorted((root / 'ncen').glob('*/FUND_REPORTED_INFO.tsv'), reverse=True):
        if int(path.parent.name[:4]) > cutoff.year:
            continue
        rows = {r['ACCESSION_NUMBER']: r for r in tsv(path, 'SERIES_ID', [series])}
        dated = [(sec_date(s['FILING_DATE']), s['ACCESSION_NUMBER'])
                 for s in tsv(path.with_name('SUBMISSION.tsv'), 'ACCESSION_NUMBER', rows)
                 if sec_date(s['FILING_DATE']) <= cutoff]
        if dated:
            filed, acc = max(dated)
            return {**{k: rows[acc].get(k) == 'Y' for k in
                       ('IS_ETF','IS_INDEX','IS_MONEY_MARKET','IS_FUND_OF_FUND','IS_TARGET_DATE','IS_MULTI_INVERSE_INDEX')},
                    'accession': acc, 'filed': filed.isoformat()}
    return {}


def is_etf(item, flags, root):
    # Mixed-class series can have both Admiral and ETF shares.
    name = item.share_name.upper()
    if 'ETF' in name or 'EXCHANGE TRADED' in name or 'EXCHANGE-TRADED' in name:
        return True
    path = root / 'series_class' / item.snapshot
    members = directory(path)[1][item.series]
    if any('ETF' in i.share_name.upper() for key in members for i in directory(path)[0][key]):
        return False
    return bool(flags.get('IS_ETF') or ' ETF' in item.name.upper())


@lru_cache(maxsize=128)
def money_filing(root, series, cutoff):
    for path in sorted((root / 'n-mfp').glob('*/NMFP_SUBMISSION.tsv'), reverse=True):
        if int(path.parent.name[:4]) > cutoff.year:
            continue
        found = [(sec_date(r['FILING_DATE']), r['ACCESSION_NUMBER']) for r in tsv(path, 'SERIESID', [series])
                 if sec_date(r['FILING_DATE']) <= cutoff]
        if found:
            return max(found)[1]
    return None
