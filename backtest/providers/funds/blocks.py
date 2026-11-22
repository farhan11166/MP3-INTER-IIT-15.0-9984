"""Monthly gross building-block returns for historical fund approximations."""
import csv
import io
import re
from datetime import date
from functools import cached_property, lru_cache
from math import isfinite
from .workbook import sheet_rows
from zipfile import ZipFile

from backtest.contracts import HistoryUnavailable, month_end
from backtest.registry import sec_data_dir
from backtest.sources.french import read_factors, read_industry_returns, read_sic_definitions, shift_month_end


class Blocks:
    def __init__(self, data):
        self.data = data
        self.folder = sec_data_dir(data) / 'block_returns'

    @cached_property
    def supplied_returns(self):
        path = self.data/'funds'/'block_returns.csv'
        result = {}
        if path.is_file():
            with path.open(encoding='utf-8-sig', newline='') as stream:
                for row in csv.DictReader(stream):
                    day = date.fromisoformat(row['month'])
                    value = float(row['return_decimal'])
                    records = result.setdefault(row['block'], {})
                    if day != month_end(day) or day in records or value <= -1 or not isfinite(value) or not row['source'].strip():
                        raise HistoryUnavailable('invalid_block', f'Invalid or duplicate block return in {path} for {day}.')
                    records[day] = (value,row['source'])
        return result

    @cached_property
    def industries(self):
        return read_sic_definitions(self.data / 'equity' / 'Siccodes49.txt')

    @cached_property
    def french(self):
        codes = tuple(self.industries[0])
        table = read_industry_returns(self.folder / '49_Industry_Portfolios.csv', codes)
        return {d: dict(zip(codes, values)) for d, values in table.items()}

    @lru_cache(maxsize=8)
    def market(self, region):
        if region == 'US':
            rows = read_factors(self.data / 'equity' / 'F-F_Research_Data_Factors.csv')
            return {day: market + rf for day, (market, _, _, rf) in rows.items()}
        filename = {'DEVELOPED': 'Developed_ex_US_3_Factors', 'EMERGING': 'Emerging_5_Factors'}[region]
        path = self.data / 'funds' / (filename + '_CSV.zip')
        with ZipFile(path) as archive:
            member, = [n for n in archive.namelist() if n.lower().endswith('.csv')]
            rows = csv.reader(io.StringIO(archive.read(member).decode('latin1')))
            for header in rows:
                columns = [x.strip() for x in header]
                if 'Mkt-RF' in columns and 'RF' in columns:
                    break
            result = {}
            for row in rows:
                if not row or not re.fullmatch(r'\d{6}', row[0].strip()):
                    if result:
                        break
                    continue
                key = row[0].strip()
                market, rf = (float(row[columns.index(c)]) for c in ('Mkt-RF', 'RF'))
                if market not in (-99.99, -999) and rf not in (-99.99, -999):
                    result[month_end(date(int(key[:4]), int(key[4:]), 1))] = (market + rf) / 100
            return result

    @lru_cache(maxsize=16)
    def yields(self, symbol):
        result = {}
        with (self.folder / (symbol + '.csv')).open(encoding='utf-8-sig') as stream:
            for row in csv.DictReader(stream):
                raw = row[symbol].strip()
                if raw and raw != '.':
                    result[month_end(date.fromisoformat(row['observation_date']))] = float(raw) / 100
        return result

    @lru_cache(maxsize=12)
    def commodity_prices(self, name):
        # Read the named monthly price column from the World Bank Pink Sheet.
        result = {}
        column = None
        for cells in sheet_rows(self.folder / 'CMO-Historical-Data-Monthly.xlsx', 'Monthly Prices'):
            if column is None:
                column = next((k for k, v in cells.items() if v == name), None)
            stamp = cells.get('A', '')
            if column and re.fullmatch(r'\d{4}M\d{2}', stamp) and column in cells:
                try:
                    value = float(cells[column])
                except ValueError:
                    continue
                if value > 0:
                    result[month_end(date(int(stamp[:4]), int(stamp[-2:]), 1))] = value
        return result

    def change(self, block, day):
        previous = shift_month_end(day, -1)
        try:
            if block in self.supplied_returns:
                return self.supplied_returns[block][day][0]
            family, _, name = block.partition('/')
            if family == 'FF49':
                value = self.french[day][name]
            elif family == 'MARKET':
                value = self.market(name)[day]
            elif family == 'COMMODITY':
                prices = self.commodity_prices(name)
                value = prices[day] / prices[previous] - 1
            elif block == 'CASH':
                value = self.yields('DGS3MO')[previous] * (day - previous).days / 365
            elif family in ('TREASURY', 'CORPORATE'):
                years = {'short': 2, 'intermediate': 5, 'long': 10}[name]
                # US Baa is a constant corporate yield proxy across maturities.
                symbol = 'DBAA' if family == 'CORPORATE' else f'DGS{years}'
                rates = self.yields(symbol)
                y0, y1 = rates[previous], rates[day]
                duration = sum((1 + y0/2) ** -k for k in range(1, 2*years+1)) / 2
                value = y0 * (day - previous).days / 365 - duration * (y1-y0)
            else:
                raise KeyError(block)
            if value is None or not isfinite(value) or value <= -1:
                raise ValueError(block)
            return value
        except (KeyError, ValueError, OSError) as exc:
            raise HistoryUnavailable('block_unavailable', f'No usable {block} return for {day:%Y-%m}.') from exc
