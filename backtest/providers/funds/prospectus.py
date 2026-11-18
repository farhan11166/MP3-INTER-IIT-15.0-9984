"""Dated, class-specific SEC risk/return facts. Rates in 'pure' are already decimals."""
import re
from collections import defaultdict
from datetime import date
from functools import lru_cache
from math import isfinite

from .filings import tsv

TAGS = {
    'NetExpensesOverAssets': 'net_expense', 'ExpensesOverAssets': 'gross_expense',
    'FeeWaiverOrReimbursementOverAssets': 'waiver', 'AcquiredFundFeesAndExpensesOverAssets': 'affe',
    'DistributionAndService12b1FeesOverAssets': '12b1',
    'MaximumSalesChargeImposedOnPurchasesOverOfferingPrice': 'front_load_max',
    'MaximumDeferredSalesChargeOverOfferingPrice': 'cdsc_max',
    'MaximumDeferredSalesChargeOverOther': 'cdsc_max', 'RedemptionFeeOverRedemption': 'redemption_max',
}


@lru_cache(maxsize=128)
def disclosures(root, series, class_id):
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
