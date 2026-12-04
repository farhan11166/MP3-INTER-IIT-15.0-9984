"""Share-class historical replay with a separate, explicitly requested backcast."""
import csv
import json
from dataclasses import asdict
from datetime import date
from functools import lru_cache
from math import isclose, isfinite
from pathlib import Path

from backtest.contracts import HistoricalSeries, HistoryUnavailable, month_end
from backtest.registry import sec_data_dir
from backtest.sources.french import shift_month_end
from .blocks import Blocks
from .exposure import Exposures
from .filings import census, filings, identify, is_etf, money_filing, observed, sec_date
from .prospectus import calendar_returns, disclosures, fees_at
from .workbook import sheet_rows
from .wrapper import trade_charge


def months(base, end):
    day = shift_month_end(base, 1)
    while day <= end:
        yield day
        day = shift_month_end(day, 1)


class FundProvider:
    def trade_charge(self, holding, amount, buying, day, *, profile=None, unpriced=None, held_on=None):
        return trade_charge(self, holding, amount, buying, day, profile=profile, unpriced=unpriced, held_on=held_on)

    def __init__(self, data):
        self.data = data
        self.root = sec_data_dir(data)
        self.policy = json.loads(Path(__file__).with_name('policy.json').read_text())
        custom = data / 'funds' / 'policy.json'
        if custom.exists():
            self.policy.update(json.loads(custom.read_text()))
        self.blocks = Blocks(data)
        self.exposures = Exposures(data, self.blocks, self.policy)

    @lru_cache(maxsize=128)
    def profile(self, request, end):
        symbol = request.identifier.upper()
        commodity = self.policy['commodity_etfs'].get(symbol)
        if commodity:
            if request.kind != 'ETF':
                raise HistoryUnavailable('wrong_fund_type', f'{symbol} is a commodity ETF.')
            return {'ticker': symbol, 'category': 'commodity', 'commodity': commodity, 'is_etf': True,
                    'as_of': end.isoformat(), 'source': commodity['source']}
        ticker_source = {}
        try:
            item = identify(self.root, symbol, end.year)
        except HistoryUnavailable as error:
            alias = self.policy.get('ticker_aliases', {}).get(symbol)
            if error.code == 'fund_not_found' and alias:
                item = identify(self.root, alias['class_id'], end.year)
                ticker_source = {'ticker': symbol, 'ticker_source': alias['source']}
            else:
                return self._manual_profile(request, symbol, end, error)
        flags = census(self.root, item.series, end)
        etf = is_etf(item, flags, self.root)
        if (request.kind == 'ETF') != etf:
            raise HistoryUnavailable('wrong_fund_type', f'{symbol} is in the {"ETF" if etf else "mutual fund"} route.')
        nmfp = None
        if flags.get('IS_MONEY_MARKET') or not filings(self.root, item.series):
            nmfp = money_filing(self.root, item.series, end)
        category = next((label for key,label in [('IS_MONEY_MARKET','money_market'),('IS_TARGET_DATE','target_date'),
                        ('IS_FUND_OF_FUND','fund_of_funds'),('IS_INDEX','index')] if flags.get(key)), 'registered')
        return {**asdict(item), **ticker_source, 'is_etf': etf, 'flags': flags,
                'category': 'money_market' if nmfp else category, 'nmfp_accession': nmfp, 'as_of': end.isoformat()}

    @lru_cache(maxsize=512)
    def held_class(self, symbol, end):
        """What a fund mostly holds, for a model with one asset class per holding: {class: EQUITY, BOND, CASH or a
        commodity (GOLD), shares, basis}. None when the archive cannot say: not a registered fund, no holdings report,
        a leveraged or inverse fund, more than a fifth of the holdings outside stocks, bonds and cash, or mostly cash
        in a fund that is not a money market fund (the collateral behind futures or swaps).

        A commodity ETF is its commodity (policy.json), a money market fund is cash (its SEC flag), and every other
        fund is whichever is larger in its latest holdings report: stocks, or bonds plus cash."""
        symbol = symbol.strip().upper()
        if not symbol:
            return None
        commodity = self.policy['commodity_etfs'].get(symbol)
        if commodity:
            metal = commodity['block'].upper()
            return {'class': metal, 'shares': {metal: 1.0}, 'basis': 'a physically backed commodity fund'}
        try:
            try:
                item = identify(self.root, symbol, end.year)
            except HistoryUnavailable as error:
                alias = self.policy.get('ticker_aliases', {}).get(symbol)
                if error.code != 'fund_not_found' or not alias:
                    return None
                item = identify(self.root, alias['class_id'], end.year)
            flags = census(self.root, item.series, end)
            if flags.get('IS_MULTI_INVERSE_INDEX'):
                return None
            if (flags.get('IS_MONEY_MARKET') or not filings(self.root, item.series)) and money_filing(self.root, item.series, end):
                return {'class': 'CASH', 'shares': {'CASH': 1.0}, 'name': item.name, 'basis': 'SEC money market fund filings'}
            shares = self.exposures.mix(item.series, end)
        except (HistoryUnavailable, OSError, KeyError):
            return None
        if not shares or shares.get('OTHER', 0.0) > 0.2 or shares.get('CASH', 0.0) > 0.5:
            return None
        steady = shares.get('BOND', 0.0) + shares.get('CASH', 0.0)
        return {'class': 'BOND' if steady > shares.get('EQUITY', 0.0) else 'EQUITY', 'shares': shares, 'name': item.name,
                'basis': 'its latest SEC holdings report (N-PORT)'}

    def _manual_profile(self, request, symbol, end, error):
        manual = self.policy['fund_overrides'].get(symbol, {})
        if (error.code != 'fund_not_found' or manual.get('kind') != request.kind
                or manual.get('effective','9999') > end.isoformat() or not manual.get('source')
                or 'default_category' not in manual):
            raise error
        return {'ticker':symbol,'lookup_key':symbol,'category':manual['default_category'],
                'is_etf':request.kind=='ETF','as_of':end.isoformat(),'source':manual['source'],
                'quality_flag':'No SEC identity. Uses configured category.'}

    @lru_cache(maxsize=4)
    def commodity_actuals(self, ticker):
        config = self.policy['commodity_etfs'][ticker]
        if 'market_history' in config:
            path = self.data / 'funds' / config['market_history']
            if not path.is_file():
                return {}
            prices = {}
            with path.open(encoding='utf-8-sig', newline='') as stream:
                for row in csv.DictReader(stream):
                    day = date.fromisoformat(row['month'])
                    value = float(row['total_return_level'])
                    if day != month_end(day) or day in prices or not isfinite(value) or value <= 0:
                        raise HistoryUnavailable('invalid_market_history', f'Invalid market level for {ticker} at {day}')
                    prices[day] = value
            return {day: value/prices[shift_month_end(day,-1)]-1 for day,value in prices.items()
                    if shift_month_end(day,-1) in prices}
        if ticker != 'GLD' or not (self.data / 'funds/GLD_issuer_history.xlsx').is_file():
            return {}
        prices = {}
        rows = sheet_rows(self.data / 'funds/GLD_issuer_history.xlsx', 'US GLD Historical Archive')
        header = next(rows)
        col = next(k for k,v in header.items() if v == 'Closing Price')
        last_date = None
        for row in rows:
            if not row.get('A'):
                continue
            day = sec_date(row['A'])
            try:
                value = float(row[col])
            except (ValueError, KeyError):
                continue
            if not isfinite(value) or value <= 0:
                continue
            prices[month_end(day)] = value
            last_date = day
        # A mid-month archive cannot establish the final month's closing price.
        if last_date and last_date < month_end(last_date):
            prices.pop(month_end(last_date), None)
        return {day: px/prices[shift_month_end(day,-1)]-1 for day,px in prices.items()
                if shift_month_end(day,-1) in prices}

    def actuals(self, profile, known_by=None):
        if profile['category'] == 'commodity':
            return {d:(value, {'method':'issuer_market_close','source':profile['commodity'].get('market_history','GLD_issuer_history.xlsx')})
                    for d,value in self.commodity_actuals(profile['ticker']).items()}
        if 'series' not in profile:
            return {}
        return {d:(value, {'method':'reported_class_return','accession':f.accession,'filed':f.filed.isoformat()})
                for d,(value,f) in observed(self.root,profile['series'],profile['class_id'],known_by).items()}

    def fees(self, profile, cutoff):
        if profile['category'] == 'commodity':
            c = profile['commodity']
            return {'expense': c['annual_expense'], 'source':c['source']}
        override = self.policy['fund_overrides'].get(profile.get('class_id',profile.get('lookup_key')), {})
        facts = fees_at(disclosures(self.root,profile['series'],profile['class_id']), cutoff) if 'series' in profile else {}
        if override and override.get('effective','9999') <= cutoff.isoformat() and override.get('source'):
            facts.update(override)
        if facts.get('waiver_expiry', '9999') < cutoff.isoformat():
            facts['expense'] = facts.get('gross_expense')
        return facts

    def default_recipe(self, p, cutoff):
        option = self.policy['fund_overrides'].get(p.get('class_id'), {})
        category = option.get('default_category', p['category'])
        default = self.policy['category_defaults'].get(category)
        if not default or default['effective'] > cutoff.isoformat() or not default.get('source'):
            raise HistoryUnavailable('recipe_unavailable', f'No dated holdings or configured {category} recipe at {cutoff}.')
        weights = default['weights']
        if not weights or min(weights.values()) < 0 or not isclose(sum(weights.values()), 1.0):
            raise HistoryUnavailable('invalid_recipe', 'Category weights must be nonnegative and sum to one.')
        return {**default, 'method':'category_default'}

    def recipe(self, p, cutoff, backcast=False):
        if p['category'] == 'commodity':
            if cutoff < date.fromisoformat(p['commodity']['since']):
                raise HistoryUnavailable('before_inception','The requested month precedes the commodity ETF.')
            return {'weights':{'COMMODITY/'+p['commodity']['block']:1.0}, 'method':'commodity_proxy',
                    'source':p['commodity']['source']}
        if 'series' not in p:
            return self.default_recipe(p,cutoff)
        if p['category'] == 'money_market':
            proof = money_filing(self.root, p['series'], cutoff)
            if not proof:
                raise HistoryUnavailable('money_filing_missing', f'No N-MFP filing by {cutoff}.')
            return {'weights':{'CASH':1.0},'method':'cash_proxy','accession':proof}
        all_filings = filings(self.root,p['series'])
        eligible = [f for f in all_filings if f.filed <= cutoff]
        if not eligible and not (backcast and all_filings):
            return self.default_recipe(p, cutoff)
        filing = eligible[-1] if eligible else min(all_filings,key=lambda f:(f.filed,f.report))
        try:
            recipe = self.exposures.recipe(filing,(p['series'],),filing.filed)
        except HistoryUnavailable as exc:
            if exc.code != 'incomplete_exposure' or not self.policy['category_defaults']:
                raise
            return {**self.default_recipe(p,cutoff), 'quality_flag':str(exc)}
        return {**recipe, 'method':'filed_holdings' if eligible else 'retrospective_first_holdings'}

    def projected_month(self, p, day, backcast=False):
        cutoff = shift_month_end(day,-1)
        recipe = self.recipe(p,cutoff,backcast)
        fees = self.fees(p,cutoff)
        if fees.get('expense') is None:
            raise HistoryUnavailable('expense_missing', f'No dated expense ratio for {day:%Y-%m}.')
        gross = sum(w*self.blocks.change(block, day) for block,w in recipe['weights'].items())
        net = (1+gross)*(1-fees['expense'])**(1/12)-1
        sources = {b:self.blocks.supplied_returns[b][day][1] for b in recipe['weights'] if b in self.blocks.supplied_returns}
        return net, {'method':recipe['method'], 'recipe':recipe,'fees':fees,'gross_return':gross,
                     **({'additional_block_sources':sources} if sources else {})}

    def _annual_returns(self, profile):
        if profile.get("category") == "commodity":
            # a commodity trust files no prospectus return table: a calendar year is its twelve issuer month-end closes
            monthly = self.commodity_actuals(profile["ticker"])
            source = profile["commodity"].get("market_history", "GLD_issuer_history.xlsx")
            years = {}
            for year in sorted({day.year for day in monthly}):
                ends = [month_end(date(year, month, 1)) for month in range(1, 13)]
                if all(day in monthly for day in ends):
                    growth = 1.0
                    for day in ends:
                        growth *= 1 + monthly[day]
                    years[date(year, 12, 31)] = (growth - 1, {"method": "issuer_market_close", "source": source})
            return years
        if "class_id" not in profile:
            return {}
        facts = disclosures(self.root, profile["series"], profile["class_id"])
        return {
            date(year, 12, 31): (ret, {"method": "prospectus_calendar_return", "accession": accession})
            for year, (ret, accession) in calendar_returns(facts, date.max).items()
            if 1 < year <= date.max.year and ret > -1
        }

    def _annual_history(self, request, profile, start, end, returns):
        if (start.month, start.day) != (12, 31) or (end.month, end.day) != (12, 31):
            raise HistoryUnavailable("annual_dates", "Annual replay starts and ends on December 31.")
        points, evidence = [(start, 1.0)], {}
        for year in range(start.year + 1, end.year + 1):
            day = date(year, 12, 31)
            if day not in returns:
                raise HistoryUnavailable("missing_annual_return",
                                         f"{request.identifier} has no prospectus calendar-year return for {year}.")
            ret, evidence[day] = returns[day]
            points.append((day, points[-1][1] * (1 + ret)))
        commodity = profile.get("category") == "commodity"
        return HistoricalSeries(request, "annual", "total_return",
                                "Issuer closing prices" if commodity else "SEC prospectus calendar-year returns", tuple(points),
                                {**profile, "valuation_basis": "market close" if commodity else "fund NAV"}, evidence)

    def longest_history(self, request, frequency=None):
        frequency = frequency or "monthly"
        if frequency not in ("monthly", "annual") or request.mode != "observed":
            raise HistoryUnavailable("unsupported_range", "Choose reported monthly or annual returns for the longest range.")
        profile = self.profile(request, date.today())
        returns = self._annual_returns(profile) if frequency == "annual" else self.actuals(profile)
        if not returns:
            raise HistoryUnavailable("missing_class_return", f"No reported {frequency} returns for {request.identifier}.")

        def previous_period(day):
            return date(day.year - 1, 12, 31) if frequency == "annual" else shift_month_end(day, -1)

        segments = []
        for day in sorted(returns):
            if not segments or previous_period(day) != segments[-1][-1]:
                segments.append([])
            segments[-1].append(day)
        longest = max(segments, key=lambda segment: (len(segment), segment[-1]))
        start, end = previous_period(longest[0]), longest[-1]
        if frequency == "annual":
            return self._annual_history(request, profile, start, end, returns)
        return self._monthly_history(request, profile, start, end, returns)

    def monthly_return_dates(self, request, end):
        if request.mode == "observed":
            return self.actuals(self.profile(request, end)).keys()
        return None

    def history(self, request, start, end, frequency=None, *, identity_date=None):
        if frequency == "annual":
            if request.mode != "observed":
                raise HistoryUnavailable("unsupported_mode", "Annual replay uses reported prospectus returns.")
            profile = self.profile(request, end)
            return self._annual_history(request, profile, start, end, self._annual_returns(profile))
        if frequency not in (None,'monthly'):
            raise HistoryUnavailable('unsupported_frequency','Fund replay uses calendar month ends.')
        p = self.profile(request, identity_date or end)
        return self._monthly_history(request, p, start, end, self.actuals(p))

    def _monthly_history(self, request, p, start, end, actual):
        base = month_end(start)
        if 'class_id' in p and request.mode != 'observed':
            # A recently launched class cannot be backcast merely because its series is older.
            identify(self.root,p['class_id'],base.year)
        points, evidence = [(base,1.0)], {}
        first = min(actual,default=None)
        last = max(actual, default=None)
        for day in months(base,end):
            if request.mode != 'holdings_proxy' and day in actual:
                ret, trace = actual[day]
            elif request.mode == 'observed' or (request.mode == 'backcast' and first and day >= first):
                message = f'{request.identifier} has no reported return for {day:%Y-%m}.'
                if last is not None and day > last:
                    message += f' The last reported month ends {last:%Y-%m-%d}. Set the backtest end date to {last:%Y-%m-%d} or earlier.'
                raise HistoryUnavailable('missing_class_return', message)
            else:
                ret, trace = self.projected_month(p,day,backcast=request.mode=='backcast')
            points.append((day,points[-1][1]*(1+ret)))
            evidence[day] = trace
        proxy = sum(t['method'] not in ('reported_class_return','issuer_market_close') for t in evidence.values())
        source = 'Issuer closing prices' if p['category']=='commodity' else 'SEC Form N-PORT B.5 share-class total returns'
        if proxy:
            source = f'{len(evidence)-proxy} observed months and {proxy} modeled months (fund building blocks)'
        return HistoricalSeries(request,'monthly','total_return',source,tuple(points),
                                {**p,'proxy_months':proxy,'observed_months':len(evidence)-proxy,
                                 'valuation_basis':'market close' if p['category']=='commodity' else 'fund NAV' if not proxy else 'fund replay'},
                                evidence)


def build(data_dir, dependencies):
    return FundProvider(data_dir)
