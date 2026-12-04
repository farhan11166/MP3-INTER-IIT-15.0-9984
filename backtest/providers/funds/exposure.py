"""Reconstruct a filed portfolio using reported percentages of net assets."""
import csv
import json
import re
from collections import defaultdict
from functools import cached_property, lru_cache

from backtest.contracts import HistoryUnavailable
from backtest.registry import sec_data_dir
from .filings import directory, filings, sec_date, snapshot, tsv

DEVELOPED = set('AU AT BE CA DK FI FR DE GR HK IE IL IT JP NL NZ NO PT SG ES SE CH GB'.split())
EMERGING = set('AR BR CL CN CO CZ EG HU IN ID KR MY MX PE PH PL QA SA ZA TW TH TR AE PK KW'.split())


# N-PORT asset categories by what the holding is: a stock, a debt instrument, or cash and its equivalents. Every
# asset-backed category (ABS-MBS, ABS-O, ...) is a bond; derivatives and the rest are counted as OTHER.
HELD_AS = {'EC': 'EQUITY', 'EP': 'EQUITY', 'DBT': 'BOND', 'LON': 'BOND', 'SN': 'BOND', 'STIV': 'CASH', 'RA': 'CASH'}


def name_key(name):
    return re.sub(r'[^A-Z0-9]', '', re.sub(r'\b(CORPORATION|CORP|INCORPORATED|INC|PLC|LTD|COMPANY|CO)\b',
                                          '', name.upper()))


class Exposures:
    def __init__(self, data, blocks, policy):
        self.data, self.blocks, self.policy = data, blocks, policy
        self.root = sec_data_dir(data)

    @cached_property
    def stocks(self):
        tickers, names = {}, defaultdict(set)
        path = self.data / 'equity' / 'cik_ticker_sic.csv'
        if not path.is_file():
            return tickers, names
        with path.open(encoding='utf-8-sig', newline='') as stream:
            for r in csv.DictReader(stream):
                industry = self.blocks.industries[1].get(r['sic'].zfill(4))
                if industry:
                    tickers[r['ticker'].upper()] = industry
                    names[name_key(r['name'])].add(industry)
        return tickers, names

    @cached_property
    def raw_listings(self):
        folder = self.root/'ticker_sic'
        with (folder/'company_tickers_exchange.json').open(encoding='utf-8-sig') as stream:
            listings = json.load(stream)
        tickers, names = defaultdict(set), defaultdict(set)
        for values in listings['data']:
            row = dict(zip(listings['fields'], values))
            if row['ticker']:
                tickers[row['ticker'].upper()].add(str(row['cik']).zfill(10))
            names[name_key(row['name'])].add(str(row['cik']).zfill(10))
        return tickers, names

    @lru_cache(maxsize=8192)
    def industry_from_submission(self, ticker, name):
        by_ticker, by_name = self.raw_listings
        matches = by_ticker.get(ticker) or by_name.get(name, set())
        if len(matches) == 1:
            cik, = matches
            path = self.root/'ticker_sic'/'submissions_extracted'/f'CIK{cik}.json'
            if path.is_file():
                sic = json.loads(path.read_bytes()).get('sic','')
                return self.blocks.industries[1].get(str(sic).zfill(4))
        return None

    @lru_cache(maxsize=6)
    def fund_names(self, path):
        names = defaultdict(set)
        for members in directory(path)[1].values():
            for key in members:
                for item in directory(path)[0][key]:
                    names[name_key(item.name)].add(item.series)
        return names

    def classify(self, h, ticker, maturity, filing, chain, as_of, children_used):
        category, issuer, country = h['ASSET_CAT'], h['ISSUER_TYPE'], h['INVESTMENT_COUNTRY']
        override = self.policy.get('security_blocks', {}).get(h['ISSUER_CUSIP'])
        if override and override.get('source') and override['effective'] <= as_of.isoformat():
            return {override['block']: 1.0}
        if category.startswith('ABS-MBS'):
            return {'MBS': 1.0}
        if category in ('STIV', 'RA') or category == 'CASH':
            return {'CASH': 1.0}
        if category == 'DBT':
            if not maturity or maturity in ('N/A','Perpetual'):
                return {'UNCLASSIFIED': 1.0}
            years = (sec_date(maturity) - filing.report).days / 365.25
            tenor = 'short' if years <= 3 else 'intermediate' if years <= 10 else 'long'
            family = {'UST': 'TREASURY', 'CORP': 'CORPORATE', 'MUN': 'MUNICIPAL'}.get(issuer, 'OTHER_DEBT')
            if h['CURRENCY_CODE'] != 'USD':
                family = 'FOREIGN_DEBT'
            return {f'{family}/{tenor}': 1.0}
        if category != 'EC':
            return {'UNCLASSIFIED': 1.0}
        path = snapshot(self.root, filing.report.year)
        children = self.fund_names(path).get(name_key(h['ISSUER_NAME']), set()) if path else set()
        if ticker and path:
            classes = directory(path)[0].get(ticker, set())
            if classes:
                children = {i.series for i in classes}
        if len(children) == 1:
            series, = children
            if series in chain:
                raise HistoryUnavailable('fund_cycle', f'Circular fund holdings at {series}')
            available = [f for f in filings(self.root, series) if f.filed <= as_of and f.report <= filing.report]
            if not available:
                return {'UNCLASSIFIED': 1.0}
            child = self.recipe(available[-1], (*chain, series), as_of)
            children_used[series] = {'accession':child['accession'], 'filed':child['filed'],
                                     'underlying_series':child['underlying_series']}
            return child['weights']
        if len(children) > 1 or issuer == 'RF':
            return {'UNCLASSIFIED': 1.0}
        if country != 'US':
            region = 'DEVELOPED' if country in DEVELOPED else 'EMERGING' if country in EMERGING else None
            return {('MARKET/' + region if region else 'UNCLASSIFIED'): 1.0}
        tickers, names = self.stocks
        industry = tickers.get(ticker) or None
        if industry is None:
            matches = names.get(name_key(h['ISSUER_NAME']), set())
            if len(matches) == 1:
                industry, = matches
        if not industry and not (self.data/'equity'/'cik_ticker_sic.csv').is_file():
            industry = self.industry_from_submission(ticker, name_key(h['ISSUER_NAME']))
        return {('FF49/' + industry if industry else 'MARKET/US'): 1.0}

    @lru_cache(maxsize=256)
    def mix(self, series, as_of, chain=()):
        """{EQUITY, BOND, CASH, OTHER: share} of a series' latest holdings report filed by as_of, by reported percentage
        of net assets; None with no report. Percentages count in absolute value (a short position is still exposure to
        its own category), so this answers "what does the fund hold" even where recipe() refuses the fund. A holding
        that is one other registered fund is looked through: a target-date fund holds stock funds and bond funds."""
        reports = [f for f in filings(self.root, series) if f.filed <= as_of]
        if not reports:
            return None
        filing = reports[-1]
        path = snapshot(self.root, filing.report.year)
        funds = self.fund_names(path) if path else {}
        held = defaultdict(float)
        for h in tsv(filing.folder/'FUND_REPORTED_HOLDING.tsv', 'ACCESSION_NUMBER', [filing.accession]):
            try:
                weight = abs(float(h['PERCENTAGE']))
            except ValueError:
                continue
            group = 'BOND' if h['ASSET_CAT'].startswith('ABS') else HELD_AS.get(h['ASSET_CAT'], 'OTHER')
            children = funds.get(name_key(h['ISSUER_NAME']), set()) if group == 'EQUITY' and len(chain) < 2 else set()
            child = next(iter(children)) if len(children) == 1 else None
            inner = self.mix(child, as_of, (*chain, series)) if child and child != series and child not in chain else None
            for key, share in (inner or {group: 1.0}).items():
                held[key] += weight*share
        total = sum(held.values())
        return {key: value/total for key, value in held.items()} if total else None

    @lru_cache(maxsize=256)
    def recipe(self, filing, chain, as_of):
        folder, accession = filing.folder, filing.accession
        holdings = list(tsv(folder/'FUND_REPORTED_HOLDING.tsv', 'ACCESSION_NUMBER', [accession]))
        if not holdings:
            raise HistoryUnavailable('holdings_missing', f'No holdings in {accession}.')
        ids = {h['HOLDING_ID'] for h in holdings if h['ASSET_CAT'] == 'EC'}
        symbols = defaultdict(set)
        for r in tsv(folder/'IDENTIFIERS.tsv', 'HOLDING_ID', ids):
            if r['IDENTIFIER_TICKER']:
                symbols[r['HOLDING_ID']].add(r['IDENTIFIER_TICKER'].strip().upper())
        debt = {h['HOLDING_ID'] for h in holdings if h['ASSET_CAT'] == 'DBT'}
        maturities = {r['HOLDING_ID']: r['MATURITY_DATE'] for r in tsv(folder/'DEBT_SECURITY.tsv', 'HOLDING_ID', debt)}
        weights = defaultdict(float)
        children_used = {}
        derivatives = {h['HOLDING_ID'] for h in holdings if h['ASSET_CAT'] == 'DE'}
        notionals = {}
        if derivatives:
            for table in ('FUT_FWD_NONFOREIGNCUR_CONTRACT','NONFOREIGN_EXCHANGE_SWAP'):
                for r in tsv(folder/(table+'.tsv'), 'HOLDING_ID', derivatives):
                    if r['CURRENCY_CODE'] == 'USD' and r['NOTIONAL_AMOUNT']:
                        notionals[r['HOLDING_ID']] = abs(float(r['NOTIONAL_AMOUNT']))
            nav = float(next(tsv(folder/'FUND_REPORTED_INFO.tsv','ACCESSION_NUMBER',[accession]))['NET_ASSETS'])
            if notionals.keys() != derivatives or nav <= 0 or sum(notionals.values())/nav > self.policy['max_unclassified_weight']:
                raise HistoryUnavailable('complex_exposure', f'{accession} needs derivative risk inputs.')
        derivative_weight = sum(notionals.values())/nav if derivatives else 0.0
        for h in holdings:
            weight = float(h['PERCENTAGE'])/100
            if not weight:
                continue
            if h['ASSET_CAT'] != 'DE' and (h['PAYOFF_PROFILE'] == 'Short' or weight < 0):
                raise HistoryUnavailable('complex_exposure', f'{accession} contains a short position.')
            tokens = symbols[h['HOLDING_ID']]
            ticker = next(iter(tokens)) if len(tokens) == 1 else ''
            for block, fraction in self.classify(h, ticker, maturities.get(h['HOLDING_ID']), filing, chain, as_of, children_used).items():
                weights[block] += weight*fraction
        residual = 1 - sum(weights.values())
        unknown = weights.pop('UNCLASSIFIED', 0.0)
        derivative_mark = sum(float(h['PERCENTAGE'])/100 for h in holdings if h['ASSET_CAT'] == 'DE')
        # A derivative's notional replaces its carrying value in the exposure check.
        # The NAV reconciliation is a separate balance-sheet check.
        limit = self.policy['max_unclassified_weight']
        if abs(residual) > limit or abs(unknown - derivative_mark) + derivative_weight > limit:
            raise HistoryUnavailable('incomplete_exposure',
                                     f'{accession}: {unknown:.2%} unclassified, {residual:.2%} net residual.')
        weights['CASH'] += residual + unknown
        return {'weights': {k:v for k,v in weights.items() if abs(v) > 1e-12}, 'accession': accession,
                'underlying_series':children_used,
                'sources': ['SEC N-PORT holdings, identifiers and debt terms', 'SEC ticker / CIK / SIC snapshot',
                            'French SIC industry definitions'],
                'report': filing.report.isoformat(), 'filed': filing.filed.isoformat(),
                'unclassified_to_cash': unknown, 'net_residual_to_cash': residual, 'omitted_derivative_notional': derivative_weight,
                'broad_us_fallback_weight': weights.get('MARKET/US', 0.0), 'holdings': len(holdings)}
