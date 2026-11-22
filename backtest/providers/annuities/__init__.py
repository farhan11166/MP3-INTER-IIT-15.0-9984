"""Indexes that annuities credit their returns against: Dow Jones, Nasdaq Composite and Russell 2000.

The S&P 500 is the fourth such index. It stays in providers/benchmarks because the backtest also uses it as
the comparison benchmark.

These providers supply only the index PRICE history. The annuity contract itself (cap, floor, participation
rate, fees) is not applied in the backtest yet; the projection engine models that in core/asset_projection.py.
"""
