"""Export the fund library record, fee evidence and monthly tracking differences."""
import argparse
import json
from datetime import date
from math import sqrt
from pathlib import Path
from statistics import mean, stdev

from backtest.contracts import AssetRequest, HistoryUnavailable, month_end
from backtest.registry import Registry
from .provider import months
from .prospectus import calendar_returns, disclosures


def risk_summary(residuals, force_zero, policy):
    count = len(residuals)
    if count < 2:
        return {'months':count,'status':'insufficient_history','alpha_used_monthly':0.0 if force_zero else None}
    alpha, volatility = mean(residuals), stdev(residuals)
    significant = count >= policy['minimum_alpha_months'] and abs(alpha)*sqrt(count) > policy['alpha_t_threshold']*volatility
    return {'months':count,'alpha_monthly':alpha,'alpha_used_monthly':alpha if significant and not force_zero else 0.0,
            'annualized_tracking_error':volatility*sqrt(12),'status':'ok',
            'quality_flag':'review systematic tracking difference' if significant else 'below configured significance threshold',
            'alpha_rule':'zero for index or ETF' if force_zero else 'retain only above configured t threshold'}


def review(provider, asset, start, end):
    profile = provider.profile(asset,end)
    actual = provider.actuals(profile,known_by=end)
    rows, residuals = [], []
    latest_recipe = None
    for day in months(month_end(start),end):
        row = {'month':day,'reported_net_return':actual.get(day,(None,))[0]}
        try:
            net, trace = provider.projected_month(profile,day)
            latest_recipe = trace['recipe']
            row.update(proxy_net_return=net, **trace)
            if day in actual:
                gross_actual = (1+actual[day][0])/(1-trace['fees']['expense'])**(1/12)-1
                residual = gross_actual-trace['gross_return']
                residuals.append(residual)
                row.update(gross_fund_return=gross_actual, residual=residual, actual_source=actual[day][1])
        except HistoryUnavailable as error:
            row.update(code=error.code, message=str(error))
        rows.append(row)
    flags = profile.get('flags',{})
    category = profile['category']
    if latest_recipe:
        weights = latest_recipe['weights']
        equity = sum(v for k,v in weights.items() if k.startswith(('FF49/','MARKET/')))
        bonds = sum(v for k,v in weights.items() if k.startswith(('TREASURY/','CORPORATE/','MUNICIPAL/','FOREIGN_DEBT/','OTHER_DEBT/')))
        threshold = provider.policy['equity_or_debt_threshold']
        profile = {**profile, 'asset_mix':'equity' if equity>=threshold else 'debt' if bonds>=threshold else
                   category if category in ('commodity','money_market') else 'hybrid'}
    result = {'profile':profile,'fees_as_of_end':provider.fees(profile,end),'latest_evaluated_recipe':latest_recipe,
              'risk':risk_summary(residuals,bool(flags.get('IS_INDEX') or (profile['is_etf'] and category!='commodity')),provider.policy),
              'requested_months':len(rows),'months_with_proxy':sum('proxy_net_return' in r for r in rows),
              'months':rows}
    if 'class_id' in profile:
        facts = disclosures(provider.root,profile['series'],profile['class_id'])
        result['filed_calendar_returns_as_of_end'] = calendar_returns(facts,end)
    return result


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind',choices=('MUTUAL_FUND','ETF'))
    parser.add_argument('identifier')
    parser.add_argument('--start',type=date.fromisoformat,required=True)
    parser.add_argument('--end',type=date.fromisoformat,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--data-dir',type=Path)
    args = parser.parse_args(argv)
    if args.start >= args.end:
        parser.error('start must precede end')
    result = review(Registry(data_dir=args.data_dir).provider(args.kind),AssetRequest(args.kind,args.identifier),
                    args.start,args.end)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False,default=date.isoformat)+'\n',encoding='utf-8')
    print(f"{args.identifier}: {result['months_with_proxy']}/{result['requested_months']} modeled months, "
          f"{result['risk']['months']} matched to actual returns. {args.output}")
    return 0 if result['months_with_proxy'] == result['requested_months'] else 2
