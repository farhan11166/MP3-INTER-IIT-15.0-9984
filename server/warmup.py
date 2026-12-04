"""Load the shared market and tax data once, before the server takes requests.

Nothing here changes an answer: it only reads, ahead of time, what the first analysis would read anyway (and what
each worker process would otherwise read again for itself). The server calls preload() before it starts its worker
processes, so they begin with the data already in memory. Every step is optional: one that fails is skipped and the
data is read on first use, as before. LPL_PRELOAD=0 (or --no-preload) skips all of it."""
from __future__ import annotations

import os
import time


def _steps():
    def taxes():
        from server.tax_rates import _taxes
        _taxes()   # puts projections/new on the path
        import projection  # noqa: F401
        import scenarios   # noqa: F401
        import taxes as tax_tables
        tax_tables.read_federal_files()
        tax_tables.state_tax_table()

    def simulation_history():
        from server import history_mc
        for key in history_mc.LOADERS:
            history_mc.load(key)
        history_mc.shared_window()

    def engines():
        import recommend.api   # noqa: F401
        import scoring.api     # noqa: F401
        from server import roth, withdrawal  # noqa: F401

    def warm_run():
        # one small client through the comparison and the backtest, in this process: whatever they read stays loaded
        from server import parallel, service
        payload = {"client": {"persona_id": "warm-up", "persona_name": "warm-up", "current_age": 55, "retirement_age": 65, "annual_income_need": 40000, "filing_status": "MFJ",
                              "state_code": "CA", "current_earned_income": 90000, "eval_ages": [65, 75, 90]},
                   "current_holdings": [
                       {"holding_id": "w1", "asset_class": "ETF", "ticker": "VTI", "current_market_value": 300000,
                        "cost_basis": 200000, "purchase_date": "2015-01-02", "expense_ratio": 0.0003},
                       {"holding_id": "w2", "asset_class": "MONEY_MARKET", "current_market_value": 50000}],
                   "proposed_options": [{"option_id": "pi1", "option_name": "warm", "holdings": [
                       {"replaces": "w1", "asset_class": "ETF", "ticker": "VOO", "proposed_value": 300000, "expense_ratio": 0.0003},
                       {"replaces": "w2", "asset_class": "MONEY_MARKET", "proposed_value": 50000}]}]}
        inline, parallel._in_worker = parallel._in_worker, True   # no worker processes yet: they start after this
        try:
            compare = getattr(service.compare_intake, "__wrapped__", service.compare_intake)   # not kept as an answer
            compare({**payload, "compare": {"n_draws": 20, "seed": 1}})
            service.analyze(payload)
            service.switch_backtest(payload)
        finally:
            parallel._in_worker = inline

    return (("tax tables", taxes), ("simulation history", simulation_history), ("engines", engines),
            ("first analysis", warm_run))


def preload(quiet: bool = False) -> float:
    """Run every step; return the seconds it took. Never raises."""
    if os.environ.get("LPL_PRELOAD", "1").strip() in ("0", "false", "no"):
        return 0.0
    began = time.time()
    for name, step in _steps():
        try:
            step()
        except Exception as error:   # optional: the data is then read on first use
            if not quiet:
                print(f"  (skipped loading {name}: {error.__class__.__name__})")
    return time.time() - began
