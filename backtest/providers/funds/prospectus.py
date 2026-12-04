"""Dated, class-specific SEC risk/return facts. Rates in 'pure' are already decimals."""
import hashlib
import os
import pickle
import re
from collections import defaultdict
from datetime import date
from functools import lru_cache
from math import isfinite
from pathlib import Path

from .filings import tsv

TAGS = {
    'NetExpensesOverAssets': 'net_expense', 'ExpensesOverAssets': 'gross_expense',
    'FeeWaiverOrReimbursementOverAssets': 'waiver', 'AcquiredFundFeesAndExpensesOverAssets': 'affe',
    'DistributionAndService12b1FeesOverAssets': '12b1',
    'MaximumSalesChargeImposedOnPurchasesOverOfferingPrice': 'front_load_max',
    'MaximumDeferredSalesChargeOverOfferingPrice': 'cdsc_max',
    'MaximumDeferredSalesChargeOverOther': 'cdsc_max', 'RedemptionFeeOverRedemption': 'redemption_max',
}


# Reading one share class's facts scans every quarterly SEC file (about a second and a half per class), so the
# answer is also kept on disk and reused by later runs and restarts. The saved answer is used only while every
# file it was read from is unchanged (same files, sizes and modification times); otherwise it is read again.
CACHE_DIR = Path(__file__).resolve().parents[2] / 'market_cache' / 'disclosures'
CACHE_VERSION = 1


@lru_cache(maxsize=4)
def _archive_stamp(root) -> str:
    """What the quarterly files under `root` look like now: changes when any is added, removed or rewritten."""
    parts = []
    for scn in sorted((root / 'mfrr').glob('*/scn.tsv')):
        for path in (scn, scn.with_name('sub.tsv'), scn.with_name('num.tsv')):
            try:
                info = path.stat()
                parts.append(f'{path}|{info.st_size}|{info.st_mtime_ns}')
            except OSError:
                parts.append(f'{path}|missing')
    return hashlib.sha256('\n'.join(parts).encode()).hexdigest()


@lru_cache(maxsize=128)
def disclosures(root, series, class_id):
    try:
        stamp = _archive_stamp(root)
        name = hashlib.sha256(f'{CACHE_VERSION}|{root}|{series}|{class_id}'.encode()).hexdigest()[:32]
        saved = CACHE_DIR / f'{name}.pickle'
    except Exception:
        stamp = saved = None
    try:
        if saved is not None and saved.is_file():
            with saved.open('rb') as stream:
                kept = pickle.load(stream)
            if kept.get('stamp') == stamp and kept.get('key') == (str(root), series, class_id):
                return kept['facts']
    except Exception:   # a damaged saved answer is read again from the SEC files and written afresh below
        pass
    facts = _read_disclosures(root, series, class_id)
    if saved is not None:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            part = saved.with_name(f'{saved.name}.{os.getpid()}.part')
            with part.open('wb') as stream:
                pickle.dump({'stamp': stamp, 'key': (str(root), series, class_id), 'facts': facts}, stream)
            os.replace(part, saved)   # whole file or nothing: another process never sees half of it
        except OSError:
            pass
    return facts


def _read_disclosures(root, series, class_id):
    facts = defaultdict(dict)
    for scn in sorted((root / 'mfrr').glob('*/scn.tsv')):
        ids = {r['adsh'] for r in tsv(scn, 'classid', [class_id]) if r['seriesid'] == series}
        if not ids:
            continue
        dates = {r['adsh']: date.fromisoformat(r['filed'][:4]+'-'+r['filed'][4:6]+'-'+r['filed'][6:8])
                 for r in tsv(scn.with_name('sub.tsv'), 'adsh', ids)}
        for r in tsv(scn.with_name('num.tsv'), 'class', [class_id]):
            if r['adsh'] not in dates or r['series'] != series or r['uom'] != 'pure' or r['iprx'] != '0':
                continue
            tag = r['tag']
            if tag == 'AnnlRtrPct' and r['ddate'].endswith('1231') and r['qtrs'] == '4':
                tag = 'AnnualReturn' + r['ddate'][:4]
            if tag not in TAGS and not re.fullmatch(r'AnnualReturn\d{4}', tag):
                continue
            if not r['value'].strip() or r.get('measure','').strip():
                continue
            value = float(r['value'])
            if not isfinite(value):
                continue
            # Keep effective dates and amendments separate. Ambiguous contexts are unavailable.
            key = (dates[r['adsh']], r['adsh'], r['ddate'])
            name = TAGS.get(tag, tag)
            if name in facts[key] and facts[key][name] != value:
                facts[key][name] = None
            else:
                facts[key][name] = value
    return sorted(facts.items())


def fees_at(disclosed, cutoff):
    for (filed, accession, effective), values in reversed(disclosed):
        if filed > cutoff or effective > cutoff.strftime('%Y%m%d'):
            continue
        if 'net_expense' not in values and 'gross_expense' not in values:
            continue
        expense = values.get('net_expense', values.get('gross_expense'))
        if expense is not None and 0 <= expense < 1:
            return {**{k:v for k,v in values.items() if k in TAGS.values()}, 'expense': expense,
                    'filed': filed.isoformat(), 'accession': accession, 'effective': effective}
    return {}


def calendar_returns(disclosed, cutoff):
    result = {}
    for (filed, accession, _), values in disclosed:
        if filed <= cutoff:
            for key, value in values.items():
                if key.startswith('AnnualReturn') and value is not None:
                    result[int(key[-4:])] = (value, accession)
    return result
