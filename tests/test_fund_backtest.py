import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from backtest.contracts import AssetRequest, HistoryUnavailable
from backtest.engine import Holding, _net_growth
from backtest.providers.funds.filings import Filing, observed
from backtest.providers.funds.provider import FundProvider
from backtest.providers.funds.review import risk_summary
from backtest.providers.funds.wrapper import trade_charge
from server import service

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
END = date(2025, 12, 31)


def put(path, text):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(text.strip()+'\n',encoding='utf-8')


def archive(tmp_path):
    root = tmp_path/'mf_etf_data'
    put(root/'series_class/funds-2024.csv',
        'CIK,Org Type,Series ID,Series Name,Class ID,Class Name,Class Ticker\n'
        '44,30,S1,Test portfolio,C1,Investor,FUNDX\n44,30,S1,Test portfolio,C2,ETF Shares,TF')
    folder = root/'nport/2025q1_nport'
    put(folder/'FUND_REPORTED_INFO.tsv','ACCESSION_NUMBER\tSERIES_ID\nA\tS1\nB\tS1\nC\tS1')
    put(folder/'SUBMISSION.tsv','ACCESSION_NUMBER\tSUB_TYPE\tREPORT_DATE\tFILING_DATE\n'
        'A\tNPORT-P\t31-DEC-2024\t15-JAN-2025\nB\tNPORT-P/A\t31-DEC-2024\t30-JAN-2025\n'
        'C\tNPORT-P\t31-MAR-2025\t15-APR-2025')
    put(folder/'MONTHLY_TOTAL_RETURN.tsv','ACCESSION_NUMBER\tCLASS_ID\tMONTHLY_TOTAL_RETURN1\tMONTHLY_TOTAL_RETURN2\tMONTHLY_TOTAL_RETURN3\n'
        'A\tC1\t10\t-5\t2\nA\tC2\t1\t1\t1\nB\tC1\t10\t-5\t3\nC\t\t80\t70\t90')
    return root


def test_class_specific_dates_amendment_and_missing_month(tmp_path):
    root = archive(tmp_path)
    p = FundProvider(tmp_path)
    req = AssetRequest('MUTUAL_FUND','FUNDX')
    end = date(2024,12,31)
    s = p.history(req,date(2024,9,30),end)
    assert s.points[-1][1] == pytest.approx(1.1*0.95*1.03)
    assert s.evidence[end]['accession'] == 'B'
    assert observed(root,'S1','C1',date(2025,1,20))[end][0] == .02
    assert p.history(AssetRequest('ETF','C2'),date(2024,9,30),end).points[-1][1] == pytest.approx(1.01**3)
    with pytest.raises(HistoryUnavailable, match='no reported return'):
        p.history(req,end,date(2025,3,31))
    with pytest.raises(HistoryUnavailable, match='mutual fund'):
        p.history(AssetRequest('ETF','FUNDX'),date(2024,9,30),end)


def test_proxy_fee_and_account_tax_once(tmp_path):
    p = FundProvider(tmp_path)
    p.policy['fund_overrides']['TESTX'] = {'kind':'MUTUAL_FUND','default_category':'cash_example',
                                        'effective':'2018-01-01','expense':.012,'source':'test prospectus'}
    p.policy['category_defaults']['cash_example'] = {'weights':{'CASH':1.0},'effective':'2018-01-01','source':'test mandate'}
    p.blocks.folder = tmp_path/'block_returns'   # the fixture goes in the test's own folder, never into the repo
    put(p.blocks.folder/'DGS3MO.csv','observation_date,DGS3MO\n2024-11-29,4.8\n2024-12-31,4.7')
    req = AssetRequest('MUTUAL_FUND','TESTX','holdings_proxy')
    s = p.history(req,date(2024,11,30),date(2024,12,31))
    net = (1+.048*31/365)*(.988**(1/12))
    assert s.points[-1][1] == pytest.approx(net)
    old = Holding('MUTUAL_FUND',100,ticker='TESTX',mode='holdings_proxy',expense_ratio=.012,
                  distribution_tax_by_year=((2024,.01),))
    assert _net_growth(old,{req:dict(s.points)},[d for d,_ in s.points])[-1] == pytest.approx(net*.99)
    assert s.evidence[date(2024,12,31)]['method'] == 'category_default'


def test_loads_cdsc_and_etf_trading_costs():
    provider = SimpleNamespace(profile=lambda *args:{}, fees=lambda *args:{'front_load_max':.05,
        'load_breakpoints':[[10000,.02]],'cdsc_schedule':[[0,.03],[2,.01]],'cdsc_base':'lesser_of_cost_or_value'},
        policy={'etf_half_spread_bps':2,'etf_commission':1})
    h = Holding('MUTUAL_FUND',10000,ticker='TESTX',cost_basis=8000,purchase_date='2022-12-20')
    assert trade_charge(provider,h,10000,True,END) == 200
    assert trade_charge(provider,h,5000,False,END) == 40
    assert trade_charge(provider,Holding('ETF',10000),10000,True,END) == 3


def test_fund_alpha_and_tracking_error():
    policy={'minimum_alpha_months':12,'alpha_t_threshold':2}
    errors=[.005,.007]*6
    assert risk_summary(errors,True,policy)['alpha_used_monthly'] == 0
    assert risk_summary(errors,False,policy)['alpha_used_monthly'] == pytest.approx(.006)
    assert risk_summary(errors[:5],False,policy)['alpha_used_monthly'] == 0
    assert risk_summary(errors,True,policy)['annualized_tracking_error'] > 0


def test_nested_fund_uses_available_child_recipe(tmp_path):
    root = archive(tmp_path)
    p = FundProvider(tmp_path)
    folder = root/'nport/2025q1_nport'
    put(folder/'FUND_REPORTED_HOLDING.tsv',
        'ACCESSION_NUMBER\tHOLDING_ID\tISSUER_CUSIP\tISSUER_NAME\tISSUER_TYPE\tASSET_CAT\tINVESTMENT_COUNTRY\tPERCENTAGE\tPAYOFF_PROFILE\n'
        'B\tchild_cash\t0\tCash\tUST\tSTIV\tUS\t100\tLong\n'
        'PARENT\tfund\t1\tTest portfolio\tRF\tEC\tUS\t80\tLong\n'
        'PARENT\tcash\t0\tCash\tUST\tSTIV\tUS\t20\tLong')
    put(folder/'IDENTIFIERS.tsv','HOLDING_ID\tIDENTIFIER_TICKER\nfund\tFUNDX')
    filing = Filing(date(2024,12,31),date(2025,2,2),'PARENT',folder)
    recipe = p.exposures.recipe(filing,('PARENT_SERIES',),filing.filed)
    assert recipe['weights']=={'CASH':1.0}
    assert recipe['underlying_series']['S1']['accession']=='B'
    with pytest.raises(HistoryUnavailable,match='Circular'):
        p.exposures.recipe(filing,('S1','PARENT_SERIES'),filing.filed)


def test_extensible_bond_block_and_missing_month(tmp_path):
    put(tmp_path/'funds/block_returns.csv',
        'block,month,return_decimal,source\nMUNICIPAL/long,2025-01-31,-0.025,fixture')
    block = FundProvider(tmp_path).blocks
    assert block.change('MUNICIPAL/long',date(2025,1,31)) == -.025
    with pytest.raises(HistoryUnavailable,match='No usable'):
        block.change('MUNICIPAL/long',date(2025,2,28))


@pytest.mark.skipif(not (DATA/'mf_etf_data/nport').is_dir(),reason='Local SEC archive required')
def test_real_fund_intake_and_history_api():
    result = service.analyze(json.loads((ROOT/'backtest/verification/funds/sample_client.json').read_text()))
    assert result['status']=='ok'
    assert [r['strategy_type'] for r in result['results']]==['CI','PI','RI']
    reply = service.history({'asset':{'kind':'ETF','identifier':'VOO'},'start':'2024-12-31','end':'2025-12-31'})
    row = reply['results'][0]
    assert row['metrics']['ending_value']==pytest.approx(11784.2573,abs=.0001)
    assert row['path'][-1]['evidence']['method']=='reported_class_return'
