"""Pure functions behind the API, so they can be tested without HTTP.

analyze  - backtest + retirement projection for every client/proposal in an intake JSON;
project  - one holding (asset type + amount) run through several projection methods.
"""
from __future__ import annotations

import math
from dataclasses import asdict, is_dataclass
from datetime import date, timedelta
from functools import lru_cache

from backtest.contracts import AssetRequest, HistoryUnavailable, month_end
from backtest.engine import DEFAULT_PLANNING_AGE, IncompleteHistory, StockTaxRates, backtest_holding
from backtest.registry import Registry
from backtest.runner import clients_from_data, evaluate_client
from backtest.units import check_rate_units
from backtest.workflow import asset_from_data, historical_replay
from backtest.annuity_terms import prepare_rows as prepare_annuities
from server.cache import memoize_by_payload
from server.tax_rates import client_tax_rates, switch_sales, total_gain
from core.inflation import CPI_FILE, DEFAULT_INFLATION

MAX_PROJECTION_YEARS = 50


def _clean(value):
    """Make a result JSON-safe: dates become ISO text, NaN/inf become null."""
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value):
        return _clean(asdict(value))
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if hasattr(value, "item"):  # numpy scalar
        return _clean(value.item())
    return value


def _month_ends(dates: list[date]) -> list[int]:
    """Indices of the first day, the last day, and the last trading day of every month."""
    last = len(dates) - 1
    return [i for i, day in enumerate(dates) if i in (0, last) or dates[i + 1].month != day.month]


def _chart_series(row: dict) -> dict:
    """Shrink one proposal's daily value series to month-ends for the browser."""
    return {"persona_id": row["persona_id"], "option_id": row["option_id"], "option_name": row["option_name"],
            "starting_liquidity": row["starting_liquidity"],
            **({"commodity_day1_charges": row["commodity_day1_charges"]} if "commodity_day1_charges" in row else {}),
            **({"rolling": row["rolling"]} if "rolling" in row else {}),
            **_chart_window(row),
            "windows": {key: window if "unavailable" in window else _chart_window(window)
                        for key, window in row["windows"].items()}}


def _chart_window(row: dict) -> dict:
    keep = _month_ends(row["dates"])
    strategies = [key for key in ("CI", "PI", "RI") if key in row]
    real = row["real"]
    real_keep = _month_ends(real["dates"])
    return {"dates": [row["dates"][i] for i in keep], "frequency": row["frequency"],
            "return_basis": row["return_basis"],
            "window_metrics": row["window_metrics"],
            "real": {"dates": [real["dates"][i] for i in real_keep], "note": real["note"],
                     "metrics": {key: real["metrics"][key] for key in strategies if key in real["metrics"]},
                     "values": {key: [round(real["values"][key][i], 2) for i in real_keep]
                                for key in strategies if key in real["values"]}},
            "unpriced_costs": row["unpriced_costs"],
            "values": {key: [round(row[key][i], 2) for i in keep] for key in strategies},
            "gross_values": {key: [round(row["gross_values"][key][i], 2) for i in keep] for key in strategies}}


def _rate(options: dict, key: str, default: float) -> float:
    value = options.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise ValueError(f"{key} must be a decimal between 0 and 1")
    return float(value)


DEFAULT_WINDOW_YEARS = 11  # a little over 10, so the 10-year metrics are defined even if data lags a few days


def _default_start(end: date) -> date:
    try:
        return end.replace(year=end.year - DEFAULT_WINDOW_YEARS)
    except ValueError:  # 29 February
        return end.replace(year=end.year - DEFAULT_WINDOW_YEARS, day=28)


def _asset_backtests(clients, market, requested_start, requested_end, as_of):
    @lru_cache(maxsize=None)
    def replay(holding):
        end = requested_end or market.latest_date((holding.asset.kind,), as_of)
        start = requested_start or (date(1, 1, 1) if holding.asset.kind in ("COMMODITY", "CRYPTO")
                                    else _default_start(end))
        try:
            if start >= end:
                return {"status": "unavailable", "code": "no_history_in_range",
                        "message": f"No history after the requested start date {start}."}
            return {"status": "ok", **backtest_holding(holding, market, start, end)}
        except IncompleteHistory as error:
            issue = error.issues[0]
            return {"status": "unavailable", "code": issue["code"], "message": issue["message"]}
        except ValueError as error:
            return {"status": "unavailable", "code": "invalid_holding", "message": str(error)}

    rows = []
    for client in clients:
        for index, proposal in enumerate(client.proposals):
            for sleeve in proposal.sleeves:
                for side, holding in (("CI", sleeve.current), ("PI", sleeve.proposed)):
                    if holding.value <= 0 or (side == "CI" and index) or (side == "PI" and not proposal.option_id):
                        continue
                    rows.append({
                        "persona_id": client.persona_id, "sleeve_id": sleeve.sleeve_id,
                        "strategy": side, "option_id": proposal.option_id if side == "PI" else "",
                        "option_name": proposal.name if side == "PI" else "",
                        "asset": holding.asset, "asset_class": holding.asset_class, "ticker": holding.ticker,
                        **replay(holding),
                    })
    return rows


FEE_TOLERANCE = 0.0005  # a typed expense ratio this far (0.05 percentage points) from the filing is flagged


@lru_cache(maxsize=512)
def _filed_fees(kind: str, ticker: str) -> dict:
    """The fund's latest SEC-filed fees (expense ratio, front load, CDSC), or {} when the archive has none."""
    try:
        market = Registry()
        provider = market.provider(kind)
        today = date.today()
        return dict(provider.fees(provider.profile(AssetRequest(kind, ticker), today), today) or {})
    except (HistoryUnavailable, OSError, ValueError, KeyError):
        return {}


def fund_fee_warnings(payload: dict) -> list[str]:
    """Plain warnings where a typed fund fee disagrees with the fund's own SEC filing, and for sales loads on funds
    the proposals buy. Every engine charges the expense ratio typed on the form, while the history backtest replays
    the fund's real returns (already net of its real expenses), so a wrong figure makes the two disagree."""
    rows = [(row, "holding") for row in payload.get("current_holdings") or []]
    rows += [(row, "proposal") for option in payload.get("proposed_options") or [] for row in option.get("holdings") or []]
    warnings, seen = [], set()
    # an advisory fee typed on a holding and one entered for the whole portfolio are both charged
    plan = payload.get("current_advisory") if isinstance(payload.get("current_advisory"), dict) else {}
    own = [str(row.get("holding_id") or n) for n, row in enumerate(payload.get("current_holdings") or [], 1)
           if isinstance(row.get("advisory_fee"), (int, float)) and row["advisory_fee"] > 0]
    if own and str(plan.get("fee_type") or "none").lower() != "none":
        warnings.append(f"Advisory fees are entered twice: on holding {', '.join(own)} and for the whole portfolio. Both "
                        "are charged, so remove one of them unless the client really pays both.")
    for row, side in rows:
        kind, ticker = str(row.get("asset_class") or "").upper(), str(row.get("ticker") or "").strip().upper()
        if kind not in ("MUTUAL_FUND", "ETF") or not ticker:
            continue
        filed = _filed_fees(kind, ticker)
        typed = row.get("expense_ratio")
        if typed is not None and filed.get("expense") is not None and (ticker, "er") not in seen                 and abs(float(typed) - float(filed["expense"])) > FEE_TOLERANCE:
            seen.add((ticker, "er"))
            warnings.append(f"{ticker}: the expense ratio entered is {float(typed):.2%} a year, but the fund's SEC filing "
                            f"says {float(filed['expense']):.2%}. The projections charge the figure entered, so please "
                            "check it; a wrong figure makes keeping or swapping this fund look better or worse than it is.")
        load = filed.get("front_load_max") or 0
        if side == "proposal" and load > 0 and (ticker, "load") not in seen and                 str(row.get("replaces") or "") not in {str(h.get("holding_id")) for h in payload.get("current_holdings") or []
                                                       if str(h.get("ticker") or "").upper() == ticker}:
            seen.add((ticker, "load"))
            warnings.append(f"{ticker}: buying it can cost a sales charge of up to {load:.2%} (from its SEC filing). The "
                            "history check includes it; the after-tax projections do not.")
    return warnings


def analyze(payload: dict, *, market: Registry | None = None) -> dict:
    """Run the backtest for the intake JSON in `payload`.

    The intake keys (client, current_holdings, proposed_options) sit at the top level, exactly as
    the page exports them. Optional "options": start, end (ISO dates), offline (default true),
    gain_tax_rate, conversion_tax_rate, planning_age (the age a switch must have paid back its cost by, default 90),
    backtest_years (a whole number of years: slide a window of that length across all the shared history and average
    the windows) with rolling_step_months (how far the window moves each time, default 12).
    """
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    options = payload.get("options") or {}
    if not isinstance(options, dict):
        raise ValueError("options must be an object")
    entered = {key: value for key, value in payload.items() if key != "options"}
    # surrender charges and an annuitised-sale check. `entered` keeps the rows as typed for switch_sales below: the
    # projection engine works out the surrender charge from the schedule itself, so the prepared rows (charge already
    # filled in) would have it deducted twice when the sale's gain is measured.
    data, annuity_notes = prepare_annuities(entered, date.today())
    clients = clients_from_data(data)
    if not clients:
        raise ValueError("No client found in the request")
    market = market or Registry()
    kinds = (holding.asset.kind for client in clients for proposal in client.proposals for sleeve in proposal.sleeves
             for holding in (sleeve.current, sleeve.proposed) if holding.value > 0)
    as_of = date.today() - timedelta(days=1)
    requested_start = date.fromisoformat(options["start"]) if options.get("start") else None
    requested_end = date.fromisoformat(options["end"]) if options.get("end") else None
    end = requested_end or market.latest_date(kinds, as_of)
    start = requested_start or _default_start(end)
    if requested_end is not None and start >= end:
        raise ValueError("start must be before end")
    form = data.get("client") if isinstance(data.get("client"), dict) else None
    rates = client_tax_rates(form, gain=total_gain(data.get("current_holdings") or []))  # federal + state, from data/
    gain = _rate(options, "gain_tax_rate", rates["gain"])
    conversion = _rate(options, "conversion_tax_rate", rates["ordinary"])
    set_by_you = "gain_tax_rate" in options or "conversion_tax_rate" in options
    rolling_years = options.get("backtest_years")  # None: the standard 1, 3, 5 and 10-year windows only
    rolling_step = options.get("rolling_step_months", 12)
    if rolling_years is not None and (isinstance(rolling_years, bool) or not isinstance(rolling_years, int)
                                      or not 1 <= rolling_years <= 50):
        raise ValueError("backtest_years must be a whole number of years from 1 to 50")
    if isinstance(rolling_step, bool) or not isinstance(rolling_step, int) or not 1 <= rolling_step <= 60:
        raise ValueError("rolling_step_months must be a whole number of months from 1 to 60")
    planning_age = options.get("planning_age", DEFAULT_PLANNING_AGE)  # a switch must pay back before this age
    if isinstance(planning_age, bool) or not isinstance(planning_age, int) or not 0 < planning_age <= 120:
        raise ValueError("planning_age must be a whole age between 1 and 120")
    # a stock sale is taxed by its holding term plus NIIT; unless the request sets them, the client's own rates
    stock_defaults = {"stock_short_term_rate": rates.get("stock_short_term", rates["ordinary"]),
                      "stock_long_term_rate": rates.get("stock_long_term", rates["gain"]),
                      "stock_effective_niit": rates.get("stock_niit", 0.0)}
    stock_rates = StockTaxRates(*(_rate(options, key, default) for key, default in stock_defaults.items()),
                                None if set_by_you else rates.get("ordinary_gain"))
    # Unless the request sets the rates, each option's rates are measured on what that option really sells (the sale
    # the projection engine charges on day one), so a large sale is taxed through the brackets it fills.
    sales = {} if set_by_you or form is None else switch_sales(entered)

    def rates_for(proposal):
        sale = sales.get(proposal.option_id or "")
        if sale is None:
            return None
        measured = client_tax_rates(form, gain=sale["gain"], ordinary=sale["ordinary"])
        return (measured["gain"], measured["ordinary"],
                StockTaxRates(measured.get("stock_short_term", measured["ordinary"]),
                              measured.get("stock_long_term", measured["gain"]), measured.get("stock_niit", 0.0),
                              measured.get("ordinary_gain")))
    results: list[dict] = []
    decisions: list[dict] = []
    value_series: list[dict] = []
    asset_backtests = _asset_backtests(clients, market, requested_start, requested_end, as_of)
    if start >= end:
        return _clean({"status": "incomplete", "results": [], "decisions": [], "series": [],
                       "asset_backtests": asset_backtests,
                       "holdings": [{"asset": row["asset"], "code": row["code"], "message": row["message"]}
                                    for row in asset_backtests if row["status"] == "unavailable"]})
    for client in clients:
        try:
            client_results, client_decisions = evaluate_client(
                client, market, start, end, gain_tax_rate=gain, conversion_tax_rate=conversion,
                row_offset=len(results), series=value_series, stock_rates=stock_rates, planning_age=planning_age,
                decision_date=date.today(), rolling_years=rolling_years, rolling_step_months=rolling_step,
                rates_for=rates_for if sales else None)
        except IncompleteHistory as error:
            return _clean({"status": "incomplete", "results": [], "decisions": [], "series": [],
                           "asset_backtests": asset_backtests,
                           "holdings": [{"persona_id": client.persona_id, **issue} for issue in error.issues]})
        except ValueError as error:
            raise ValueError(f"{client.persona_id}: {error}") from error
        results.extend(client_results)
        decisions.extend(client_decisions)
    notes = ["The tax rates were set in the request options." if set_by_you else rates["note"],
             *([] if not sales else ["The day-one tax of each option is charged at the client's rate on what that option "
                                     "sells (a flat rate for the sale's size, from the same tax rules as the after-tax "
                                     "comparison): a taxable annuity's gain at the ordinary rate, other gains at the "
                                     "capital-gains rate. The backtest taxes only that sale; growth after it is not taxed."]),
             *annuity_notes,
             f"A switch is approved only if its cost is paid back by age {planning_age} (the planning horizon), "
             "or by the client's own planning age when one is given."]
    for first, last in sorted({(row["dates"][0], row["dates"][-1]) for row in value_series
                               if row["frequency"] == "monthly"}):
        if (first, last) != (start, end):
            notes.append(f"Backtest used the shared monthly range {first} to {last} within the requested dates {start} to {end}.")
    if rolling_years is not None and any(row.get("rolling") for row in value_series):
        notes.append(f"Rolling backtest: a {rolling_years}-year window slid across the shared history every {rolling_step} "
                     "month(s); each window is a complete CI / PI / RI comparison with the switch and its day-1 costs at the "
                     "window's start, and the table averages them. Windows overlap when the step is shorter than the period, "
                     "so they are not independent observations.")
    if value_series:
        notes.append("Retirement values assume each holding keeps growing at its own trailing 10-year rate, after fees. "
                     "That is a historical scenario, not a forecast.")
    if any(holding.mode == "industry_proxy" or holding.asset_class == "FF49_INDUSTRY"
           for client in clients for proposal in client.proposals for sleeve in proposal.sleeves
           for holding in (sleeve.current, sleeve.proposed) if holding.value > 0):
        notes.append("An individual stock is replayed on its own saved month-end prices (price only: dividends are not "
                     "included, so its return is understated by its yield). A stock with under three years of saved "
                     "prices is replayed through its industry instead.")
    if any(str(row.get(f"{side}_price_source", "")).startswith("S&P 500 total return")
           for row in decisions for side in ("current", "proposed")):
        notes.append("The S&P 500 holding is shown as total return (its price index plus the dividend yield, about 2% a "
                     "year) because the other holdings include dividends or interest.")
    if any(h.asset_class in ("DJIA_INDEX", "NASDAQ_INDEX", "RUSSELL2000_INDEX") and h.value > 0
           for client in clients for proposal in client.proposals for sleeve in proposal.sleeves
           for h in (sleeve.current, sleeve.proposed)):
        notes.append("Dow Jones, Nasdaq Composite and Russell 2000 history is price only (the data has no dividends), "
                     "so those holdings are understated by their dividend yield, about 0.7% to 1.8% a year, next to "
                     "holdings that include dividends or interest.")
    annuities = {(h.annuity_index, h.cap, h.floor, h.participation)
                 for client in clients for proposal in client.proposals for sleeve in proposal.sleeves
                 for h in (sleeve.current, sleeve.proposed) if h.asset_class == "INDEXED_ANNUITY" and h.value > 0}
    for index, cap, floor, participation in sorted(annuities):
        notes.append(f"Fixed index annuity: credited once a year on the {index} price index, at {participation:.0%} of the "
                     f"index return, never below {floor:.1%} and never above {cap:.1%}; the value stays flat between "
                     "anniversaries and the contract starts on the first date of the replay. These are the terms you entered.")
    fixed = {h.fixed_rate for client in clients for proposal in client.proposals for sleeve in proposal.sleeves
             for h in (sleeve.current, sleeve.proposed) if h.asset_class == "FIXED_ANNUITY" and h.value > 0}
    for rate in sorted(fixed):
        notes.append(f"Fixed annuity: the value compounds at its guaranteed {rate:.2%} a year from the first date of the "
                     "replay. A replay longer than the contract term assumes the contract is renewed at the same rate.")
    if any(row["reason"] == "industry_proxy_history" for row in decisions):
        notes.append("The decision rule requires actual stock returns to approve a stock transition.")
    if any(row["reason"] == "fund_proxy_history" for row in decisions):
        notes.append("One or more fund months are estimates. The fund transition requires review.")
    if any(row["asset_class"] == "COMMODITY" for row in asset_backtests):
        notes.append("Commodity holdings use World Bank monthly average price changes. They represent benchmark exposure "
                     "and exclude embedded product costs, futures rolls and collateral yield. Commodity sale tax is "
                     "estimated per taxable sale using the selected treatment and the shared federal and state tax tables. "
                     "Annual taxes and household-wide netting of commodity sales are outside this estimate.")
    if any(row["asset_class"] == "CRYPTO" for row in asset_backtests):
        notes.append("Crypto holdings replay each coin's own month-end closes (investing.com, saved in data/crypto). A coin "
                     "pays no income, so its price change is its whole return. Exchange and custody fees are not included.")
    unpriced = list(dict.fromkeys(row["unpriced_costs"] for row in results if row["unpriced_costs"]))
    if unpriced:
        notes.append("Proposals marked Costs need review include the costs we could calculate. Their balances and break-even depend on the missing costs.")
        notes.extend(unpriced)
    if (not unpriced and not any(row["asset_class"] == "COMMODITY" for row in asset_backtests)
            and any(row["strategy_type"] != "CI" for row in results)) and all(
            row["total_day1_friction"] == 0 for row in results):
        basis_given = isinstance(payload, dict) and any(
            isinstance(row, dict) and row.get("cost_basis") not in (None, "") for row in payload.get("current_holdings") or [])
        notes.append("All day-1 costs are $0: with the cost basis entered, nothing these proposals sell has a taxable "
                     "gain, and no exit charge or trading fee was entered. Check that none applies before reading this "
                     "as a cost-free transition." if basis_given else
                     "All day-1 costs are $0 because no cost basis, account type, exit charge or fee details "
                     "were supplied. Real costs will be higher, so do not read this as a cost-free transition.")
    # a taxable index fund or annuity a proposal sells, with no cost basis: its sale is priced with no taxable gain
    changed = {str(row.get("replaces")) for option in payload.get("proposed_options") or [] for row in option.get("holdings") or []
               if row.get("replaces")} if isinstance(payload, dict) else set()
    no_basis = [str(row.get("holding_id") or n) for n, row in enumerate(payload.get("current_holdings") or [], 1)
                if isinstance(row, dict) and str(row.get("holding_id") or n) in changed and row.get("cost_basis") in (None, "")
                and str(row.get("account_tax_wrapper") or "TAXABLE").upper() in ("TAXABLE", "NON_QUALIFIED")
                and str(row.get("asset_class") or "").upper() not in ("TREASURY", "MONEY_MARKET", "CD", "COMMODITY",
                                                                     "INDIVIDUAL_STOCK", "MUTUAL_FUND", "ETF", "REIT", "CRYPTO")] \
        if isinstance(payload, dict) else []
    if no_basis and any(row["total_day1_friction"] != 0 for row in results):   # the all-$0 note above covers the other case
        notes.append(f"No cost basis was given for {', '.join(no_basis)}, so any sale of {'it' if len(no_basis) == 1 else 'them'} "
                     "is priced with no taxable gain. Enter the cost basis to include the tax.")
    notes.extend(fund_fee_warnings(payload))
    notes.append("Historical results are evidence, not a guarantee of future performance.")
    return _clean({
        "status": "ok", "results": results, "decisions": decisions, "notes": notes,
        "asset_backtests": asset_backtests,
        "series": [_chart_series(row) for row in value_series],
        "options_used": {"start": start, "end": end, "offline": True,
                         "gain_tax_rate": gain, "conversion_tax_rate": conversion},
    })


@lru_cache(maxsize=4)
def _sp500_history(path=None):
    from core.asset_projection import SP500_CSV, load_sp500_last_date, load_sp500_monthly
    path = path if path is not None else SP500_CSV
    months, log_returns = load_sp500_monthly(path)
    return months, log_returns, load_sp500_last_date(path)


# The page and the backtest name these kinds SP500_INDEX, ETF and MUTUAL_FUND; the projection models use older names.
_PROJECTION_TYPE = {"SP500_INDEX": "EQUITY_ETF", "ETF": "EQUITY_ETF", "MUTUAL_FUND": "EQUITY_MUTUAL_FUND",
                    "LISTED_EQUITY": "INDIVIDUAL_STOCK", "DJIA_INDEX": "EQUITY_ETF", "NASDAQ_INDEX": "EQUITY_ETF",
                    "RUSSELL2000_INDEX": "EQUITY_ETF",  # the other indexes use the S&P-shaped equity model
                    "REIT": "REAL_ESTATE"}  # REITs: the FTSE Nareit history in data/history/REAL_ESTATE.csv


def _projection_type(asset_type: str, ticker: str | None = None) -> str:
    """The projection model of a page asset type. A fund entered as ETF or MUTUAL_FUND with a ticker is modelled by
    what it holds (server/fund_class): a bond fund as BOND_FUND, a money market fund as MONEY_MARKET, a gold trust
    as GOLD_COMMODITIES; a stock fund, or a fund the SEC archive cannot class, keeps the equity model."""
    from server import fund_class
    held = fund_class.held_class({"asset_class": asset_type, "ticker": ticker}) if ticker else None
    if held:
        return fund_class.HELD_AS[held["class"]]
    return _PROJECTION_TYPE.get(asset_type.upper(), asset_type)


def project(payload: dict) -> dict:
    """Project one holding by several methods, using its selected benchmark where applicable."""
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    try:
        from core.asset_projection import ASSET_MODELS, project_all_methods
    except ImportError as error:  # numpy missing
        raise RuntimeError("Projection needs numpy: pip install numpy") from error
    asset_type = payload.get("asset_type")
    kind = _projection_type(asset_type, _choice(payload, "ticker")).upper() if isinstance(asset_type, str) else ""
    if kind != "COMMODITY" and kind not in ASSET_MODELS:
        raise ValueError(f"Unknown asset type: {asset_type!r}")
    number = lambda key, default: payload.get(key, default)
    for key in ("amount", "years", "expense_ratio", "advisory_fee", "exit_charge"):
        if key in payload and (isinstance(payload[key], bool) or not isinstance(payload[key], (int, float))):
            raise ValueError(f"{key} must be a number")
    check_rate_units({"expense_ratio": payload.get("expense_ratio"), "advisory_fee": payload.get("advisory_fee"),
                      "exit_surrender_pct": payload.get("exit_charge")})
    years = int(number("years", 20))
    if not 1 <= years <= MAX_PROJECTION_YEARS:
        raise ValueError(f"years must be between 1 and {MAX_PROJECTION_YEARS}")
    inflation = DEFAULT_INFLATION if payload.get("inflation") is None else payload["inflation"]
    if isinstance(inflation, bool) or not isinstance(inflation, (int, float)):
        raise ValueError("inflation must be a number")
    from core.asset_projection import BAD_YEAR_PROB, BAD_YEAR_RANGE
    bad_range = payload.get("bad_year_range", BAD_YEAR_RANGE)  # [worst, mildest], e.g. [-0.5, -0.01]
    if (not isinstance(bad_range, (list, tuple)) or len(bad_range) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in bad_range)):
        raise ValueError("bad_year_range must be two numbers such as [-0.5, -0.01]")
    bad_prob = payload.get("bad_year_probability", BAD_YEAR_PROB)
    n_early = payload.get("early_bad_years", 2)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (bad_prob, n_early)):
        raise ValueError("bad_year_probability and early_bad_years must be numbers")
    market = Registry()
    amount = float(number("amount", 0))
    terms = dict(n_paths=max(1, min(5000, int(number("n_paths", 1000)))), inflation=float(inflation),
                 expense_ratio=float(number("expense_ratio", 0.0)), advisory_fee=float(number("advisory_fee", 0.0)),
                 exit_charge=float(number("exit_charge", 0.0)))
    if kind == "COMMODITY":
        from core.commodity_projection import project_commodity
        result = project_commodity(market, _choice(payload, "commodity"), amount, years, **terms)
        start_date = month_end(date.fromisoformat(result.sample["end"] + "-01")).isoformat()
        scenario_note = "Commodity simulations center on the selected benchmark's historical growth."
    elif kind == "CRYPTO" and _choice(payload, "ticker"):
        from core.asset_projection import crypto_target
        from core.crypto_projection import project_crypto
        months, log_returns, _ = _sp500_history(market.data_dir / "S&P_500_Historical_Data.csv")
        result, proxy_note = project_crypto(market, _choice(payload, "ticker"), amount, years,
                                            sp500=(months, log_returns), cpi_path=market.data_dir / CPI_FILE, **terms)
        start_date = month_end(date.fromisoformat(result.sample["end"] + "-01")).isoformat()
        scenario_note = (f"Crypto simulations use the coin's own month-end prices for the shape and center on "
                         f"{crypto_target('low'):+.0%} (low) or {crypto_target('base'):+.0%} (base) a year; "
                         "'historical' keeps the coin's own past growth, which is not a forecast.")
        if proxy_note:
            scenario_note += " " + proxy_note
    else:
        data_dir = market.data_dir
        months, log_returns, last_date = _sp500_history(data_dir / "S&P_500_Historical_Data.csv")
        start_date = last_date.isoformat()
        result = project_all_methods(
            kind, amount, years, log_returns=log_returns, months=months, last_date=last_date,
            cpi_path=data_dir / CPI_FILE, assumptions=payload.get("assumptions"), ticker=_choice(payload, "ticker"),
            industry=_choice(payload, "industry"), size=_choice(payload, "size"),
            bad_range=(float(bad_range[0]), float(bad_range[1])), bad_prob=float(bad_prob), n_early_bad=int(n_early),
            **terms)
        scenario_note = "S&P 500 scenarios use price-return observations and the selected model assumptions."
    shown = tuple(sorted({y for y in (5, 10, years) if y <= years}))
    replay = result.results.get("replay_history")
    curves = {name: {basis: {f"p{q}": [round(v, 2) for v in getattr(r, basis)(q).tolist()] for q in (10, 50, 90)}
                     for basis in ("nominal", "real")} for name, r in result.results.items()}
    reference = result.results.get("bootstrap_base") or next(iter(result.results.values()), None)
    notes = reference.notes if reference else ()
    return _clean({
        "asset_type": asset_type.upper(), "amount": result.amount, "years": years, "shown_years": shown,
        "table": result.table(shown), "skipped": result.skipped, "series": curves,
        "start_date": start_date, "basis": result.basis, "sample": result.sample,
        "replay": None if replay is None else {"worst": replay.extreme("worst"), "best": replay.extreme("best"),
                                               "real_note": replay.real_note},
        "notes": [n for n in notes if not n.startswith("method=")] + [
            "Real simulations use the inflation assumption. Real historical replay uses observed monthly CPI.",
            scenario_note],
        "inflation": float(inflation),
    })


def capabilities() -> dict:
    return {"providers": Registry().capabilities()}


def history(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    asset = asset_from_data(payload.get("asset"))
    comparison = asset_from_data(payload["comparison"]) if payload.get("comparison") is not None else None
    longest = payload.get("longest", False)
    if not isinstance(longest, bool):
        raise ValueError("longest must be true or false.")
    if longest and ("start" in payload or "end" in payload):
        raise ValueError("Omit start and end when requesting the longest range.")
    start = None if longest else date.fromisoformat(payload["start"])
    end = None if longest else date.fromisoformat(payload["end"])
    return _clean(historical_replay(Registry(), asset, start, end, payload.get("amount", 10_000),
                                    payload.get("frequency"), comparison))


def model(payload: dict) -> dict:
    from backtest.equity_workflow import model_report
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    return _clean(model_report(payload, Registry()))


def forecast(payload: dict) -> dict:
    from backtest.equity_workflow import equity_forecast
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    return _clean(equity_forecast(payload, Registry()))


def _number(payload: dict, key: str, default: float, low: float, high: float) -> float:
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{key} must be a number between {low} and {high}")
    return float(value)


def _choice(item: dict, key: str) -> str | None:
    value = item.get(key)
    if value in (None, ""):
        return None
    if not isinstance(value, str) or len(value) > 20:
        raise ValueError(f"{key} must be text of at most 20 characters")
    return value


def industries(payload=None) -> dict:
    """The 49 Fama-French industries, for the page's dropdown."""
    from core import stock_proxy
    return {"industries": [[tag, name] for tag, name in stock_proxy.industry_choices()],
            "sizes": {name: vol for name, vol in stock_proxy.SIZE_VOL.items()}}


@lru_cache(maxsize=1)
def _lookup_registry() -> Registry:
    return Registry()


def _backtest_refusal(ticker: str) -> HistoryUnavailable | None:
    """Return the backtest's stock lookup error, if any."""
    try:
        _lookup_registry().provider("LISTED_EQUITY").resolve(AssetRequest("LISTED_EQUITY", ticker, "industry_proxy"))
    except HistoryUnavailable as error:
        return error
    return None


def stock_lookup(payload: dict) -> dict:
    """Which industry a ticker maps to and how its industry regression came out. Never raises for a
    ticker that cannot be used: it answers with the status so the page can ask the advisor."""
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    ticker = _choice(payload, "ticker")
    if ticker is None:
        raise ValueError("ticker is required")
    try:
        from core import stock_proxy
    except ImportError as error:
        raise RuntimeError("Stock lookup needs numpy: pip install numpy") from error
    res = stock_proxy.resolve(ticker)
    refusal = _backtest_refusal(ticker)
    out = {"ticker": res.ticker, "status": res.status, "note": res.note, "name": res.name, "sic": res.sic,
           "sic_description": res.sic_description, "industry": res.industry_tag, "industry_name": res.industry_name,
           "confirmed_us_common_stock": refusal is None}
    try:   # does the history backtest have this stock's own saved prices (data/stocks), or only its industry?
        own = _lookup_registry().provider("LISTED_EQUITY").own_levels(ticker)
        out["own_history"] = None if own is None else {"from": min(own), "to": max(own)}
    except (HistoryUnavailable, ValueError):
        out["own_history"] = None
    if res.usable and refusal:
        out.update(status=refusal.code, note=str(refusal))
    elif res.usable:
        out["proxy"] = stock_proxy.build_proxy(ticker).describe()
    return _clean(out)


def _holdings(raw, where: str) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"{where} needs a non-empty list of holdings")
    holdings = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("asset_type"), str):
            raise ValueError(f"{where}: every holding needs an asset_type")
        entry = {"asset_type": _projection_type(item["asset_type"], _choice(item, "ticker")), "page_type": item["asset_type"].upper(),
                 "amount": _number(item, "amount", 0, 0, 1e13)}
        check_rate_units({"expense_ratio": item.get("expense_ratio"), "advisory_fee": item.get("advisory_fee"),
                          "exit_surrender_pct": item.get("exit_charge")}, f"{where}: ")
        for key in ("expense_ratio", "advisory_fee", "exit_charge"):
            if key in item:
                entry[key] = _number(item, key, 0, 0, 0.99)
        if isinstance(item.get("assumptions"), dict):
            entry["assumptions"] = item["assumptions"]
        for key, value in (("ticker", _choice(item, "ticker")), ("industry", _choice(item, "industry")), ("size", _choice(item, "size"))):
            if value:
                entry[key] = value
        if entry["asset_type"].upper() == "COMMODITY":
            entry["commodity"] = _choice(item, "commodity")
        # where the money sits and what was paid for it: they set the tax on a withdrawal (_withdrawal_schedule)
        account = str(item.get("account") or "TAXABLE").upper()
        entry["account"] = account if account in WITHDRAWAL_ACCOUNTS else "TAXABLE"
        if item.get("cost_basis") not in (None, ""):
            entry["cost_basis"] = _number(item, "cost_basis", 0, 0, 1e13)
        holdings.append(entry)
    return holdings


# How a withdrawal from each kind of account is taxed: a traditional IRA (or an annuity held in one) as ordinary income,
# a taxable account on its gain over cost basis as a capital gain, a non-qualified annuity on its gain as ordinary
# income, a Roth not at all.
WITHDRAWAL_ACCOUNTS = ("TAXABLE", "TRAD_IRA", "ROTH_IRA", "CONTRACT")
NO_GAIN_TYPES = {"MONEY_MARKET", "TREASURY", "CD"}  # cash-like: their interest is taxed as it is paid, not on sale


def _withdrawal_schedule(retirement: dict, holdings: list[dict], elapsed, inflation: float) -> tuple[list[float], dict]:
    """The nominal amount taken from one portfolio at the end of each projection year (index 0 unused), and a summary.

    From the retirement age the client spends `annual_income_need` (today's dollars, raised by inflation). Other
    retirement income counts as taxable income from the retirement age as a fixed dollar amount (it does not rise with
    inflation, as in the after-tax comparison) and Social Security from its start age in today's dollars, raised by
    inflation. The portfolio
    pays what they leave short plus all of that year's income tax: the tax on the pension and Social Security and the
    tax the withdrawal itself triggers. Money is taken from every holding in proportion to its starting value, so the
    withdrawal is a fixed mix: ordinary income for traditional IRA money and an annuity's gain, a capital gain for
    the gain share of a taxable holding, nothing for Roth money. Tax comes from projections/new/taxes.py (federal
    brackets, capital gains rates, NIIT, state tax) at today's brackets, in today's dollars."""
    from server.tax_rates import _taxes
    taxes = _taxes()
    total = sum(h["amount"] for h in holdings) or 1.0
    ordinary_share = gain_share = annuity_gain_share = 0.0
    for h in holdings:
        share = h["amount"] / total
        basis = h.get("cost_basis")
        gain = 0.0 if basis is None or not h["amount"] else max(0.0, h["amount"] - basis) / h["amount"]
        if h["account"] == "TRAD_IRA":
            ordinary_share += share
        elif h["account"] == "CONTRACT":
            ordinary_share += share * gain
            annuity_gain_share += share * gain   # investment income for the 3.8% tax; IRA withdrawals are not
        elif h["account"] == "TAXABLE" and h["page_type"] not in NO_GAIN_TYPES:
            gain_share += share * gain
    status = str(retirement.get("filing_status") or "").upper()
    status = status if status in taxes.FED_BRACKETS else "SINGLE"
    state = str(retirement.get("state_code") or "").upper()
    current_age, retire = int(retirement["current_age"]), int(retirement["retirement_age"])
    need = float(retirement.get("annual_income_need") or 0)
    pension_entered = float(retirement.get("other_retire_income") or 0)
    benefit = float(retirement.get("social_security_income") or 0)
    benefit_age = int(retirement.get("social_security_start_age") or 67)

    def tax(age, withdrawn, pension):
        context = taxes.TaxContext(status, state, age, taxes.TAX_YEAR, 1.0)
        income = taxes.Income(ordinary=pension + withdrawn * ordinary_share,
                              social_security=benefit if age >= benefit_age else 0.0,
                              ltcg=withdrawn * gain_share, nii=withdrawn * (gain_share + annuity_gain_share))
        return taxes.total_tax(income, context)

    amounts, taxes_paid = [0.0], []
    for year in range(1, len(elapsed)):
        age = current_age + year - 1          # year k pays for the age the client reaches at its start
        index = (1 + inflation) ** float(elapsed[year])
        if age < retire or not need:
            amounts.append(0.0)
            continue
        # other retirement income is a fixed dollar amount (no cost-of-living rise), as in the after-tax comparison:
        # in today's dollars it shrinks with inflation; Social Security and the spending need keep pace with it
        pension = pension_entered / index
        cash_in = pension + (benefit if age >= benefit_age else 0.0)
        withdrawn = 0.0                       # today's dollars; grows until it covers the gap and its own tax
        for _ in range(30):
            wanted = max(0.0, need + tax(age, withdrawn, pension) - cash_in)
            if abs(wanted - withdrawn) < 0.5:
                break
            withdrawn = wanted
        taxes_paid.append(tax(age, withdrawn, pension))
        amounts.append(withdrawn * index)
    first = next((i for i, a in enumerate(amounts) if a), None)
    summary = {"ordinary_share": ordinary_share, "gain_share": gain_share, "filing_status": status, "state": state or None,
               "first_withdrawal_today": amounts[first] / (1 + inflation) ** float(elapsed[first]) if first else 0.0,
               "first_year_tax_today": taxes_paid[0] if taxes_paid else 0.0}
    return amounts, summary


def compare(payload: dict) -> dict:
    """CI vs every proposed option after fees, transition costs and taxes (projections/new).

    Request: {client, current_portfolio, scenarios: [{name, rates: {EQUITY: ...}}], and either
    proposed_portfolio (one option) or proposed_options: [{name, holdings}],
    n_draws (default 100, at most 500), seed (default 8)}.

    Per option: the plain formula (Bear, Base, Bull). Per scenario: a Monte Carlo on paths drawn from real history
    (server/history_mc.py: each asset follows its own return history, the same calendar years for every asset),
    plain CI and every option on the same paths, and a ranking that lists the current portfolio (no change) among
    the options, by reliability and by profit.
    """
    import sys
    from pathlib import Path
    folder = str(Path(__file__).resolve().parent.parent / "projections" / "new")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    from projection import check_client, run  # noqa: E402  (projections/new modules import each other by name)
    from scenarios import monte_carlo_options, rank_options  # noqa: E402
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    for key in ("client", "current_portfolio", "scenarios"):
        if key not in payload:
            raise ValueError(f"{key} is required")
    client, current, scenarios = payload["client"], payload["current_portfolio"], payload["scenarios"]
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError("scenarios must be a non-empty list")
    raw = payload.get("proposed_options")
    if raw is None:
        if "proposed_portfolio" not in payload:
            raise ValueError("proposed_options or proposed_portfolio is required")
        raw = [{"name": "Proposed", "holdings": payload["proposed_portfolio"]}]
    if not isinstance(raw, list) or not raw:
        raise ValueError("proposed_options must be a non-empty list")
    options: dict[str, list] = {}
    for position, item in enumerate(raw, 1):
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.strip() or name in options:
            raise ValueError(f"option {position} needs a unique name")
        if not isinstance(item.get("holdings"), list):
            raise ValueError(f"option {name!r} needs a holdings list")
        options[name] = item["holdings"]
    draws = int(_number(payload, "n_draws", 100, 1, 500))   # one default for every analysis, so their figures agree
    seed = int(_number(payload, "seed", 8, 0, 2**31))
    check_client(client)
    model = history_model(current, options.values(), scenarios)
    carlo, ranking = {}, {}
    for i, scenario in enumerate(scenarios, 1):
        label = scenario.get("name") or f"scenario_{i}"
        carlo[label] = monte_carlo_options(client, current, options, scenario, draws, seed, sampler=model.sampler(scenario))
        ranking[label] = rank_options(carlo[label])
    return _clean({"ranking": ranking, "monte_carlo": carlo,
                   "plain": {name: run(client, current, holdings, scenarios) for name, holdings in options.items()},
                   "history": model.describe(_base_of(scenarios)),
                   "notes": [HISTORY_NOTE,
                             "Monte Carlo draws are paired: CI and every option see the same path in each draw.",
                             "Reliability = share of draws where the money lasts to the last age."]})


HISTORY_NOTE = ("Monte Carlo paths are drawn from real history: whole calendar years, in blocks of about 3, the same years "
                "for every asset, so each asset keeps its own volatility, skew and worst years, and crashes hit them together "
                "as they did. Each asset's average is its historical average, weighted by how precisely its history measures "
                "it (a short history leans toward the scenario's rate). Contracts such as CDs and annuities keep their own rate.")


def _base_of(scenarios: list[dict]) -> dict:
    return next((s for s in scenarios if (s.get("name") or "").lower() == "base"), scenarios[len(scenarios) // 2])


def history_model(current: list[dict], plans, scenarios: list[dict]):
    """The real-history Monte Carlo model for these holdings (every option's purchases included)."""
    from server.history_mc import HistoryModel, keys_for
    holdings = list(current) + [h for plan in plans for h in (plan or []) if isinstance(h, dict) and h.get("asset_type")]
    return HistoryModel(keys_for(holdings) | {"EQUITY"}, _base_of(scenarios).get("rates") or {})


@memoize_by_payload()
def compare_intake(payload: dict) -> dict:
    """The after-tax CI vs PI comparison from the intake form's own JSON (what /api/analyze takes).

    Extra optional fields: compare {n_draws, seed, scenarios}. Returns the verdict per option and scenario, the ranking (plain CI included)
    and the three projections of /api/compare."""
    from server import compare_intake as intake
    payload, refused = intake.screen_payload(payload)   # a proposal the projection refuses does not stop the others
    if refused and not payload.get("proposed_options"):
        raise ValueError(intake.refused_message(refused))
    client, current, options = intake.convert(payload)
    settings = payload.get("compare") or {}
    if not isinstance(settings, dict):
        raise ValueError("compare must be an object")
    scenarios = settings.get("scenarios") or intake.DEFAULT_SCENARIOS
    request = {"client": client, "current_portfolio": current,
               "proposed_options": [{"name": n, "holdings": h} for n, h in options.items()], "scenarios": scenarios}
    for key in ("n_draws", "seed"):
        if key in settings:
            request[key] = settings[key]
    out = compare(request)
    verdicts = {}
    for label, result in out["monte_carlo"].items():
        first = next(iter(out["plain"].values()))["scenarios"]
        notes = next((b["strategies"]["CI"]["notes"] for b in first if b["name"] == label), [])
        sold = {}
        for name in options:   # the holdings each option sells on day one (the Base block; day one is the same in every scenario)
            block = next((b for b in out["plain"][name]["scenarios"] if b["name"] == label), None)
            items = block["strategies"]["PI"]["day1_charges"].get("items", []) if block else []
            sold[name] = {i["holding"] for i in items if i.get("step") == "sell"}
        verdicts[label] = intake.verdict(result, notes, int(client["current_age"]), sold)
    overall = {}
    for name in options:
        marks = {sc: verdicts[sc][name]["verdict"] for sc in verdicts}
        overall[name] = {"verdict": intake.overall_verdict(marks), "by_scenario": marks}
    funds = intake.fund_class.note(intake.reclassed_funds(current, *options.values()))
    if funds:   # in the notes, and on its own so the page can show it under the verdicts
        out["notes"] = [*out.get("notes", []), funds]
        out["funds_note"] = funds
    out.update(verdicts=verdicts, overall=overall, options=list(options),
               spending={"annual_income_need": client["annual_income_need"], "rule": intake.spending_rule(payload)},
               refused=refused)   # {proposal name: why the projection refused it}; the others are compared
    return out


SWITCH_ASSETS = {"all": "all", "funds": "funds", "tbills": "tbills", "annuities": "indexes"}


def _iso_date(value, key: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{key} must be an ISO date such as 2015-12-31")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{key} must be an ISO date such as 2015-12-31") from None


def switch_backtest(payload: dict, assets: str = "all") -> dict:
    """The CI -> PI switch replayed on real history (backtest/switch.py, the engine of the three backtest scripts).

    Body: the intake form (client, current_holdings, proposed_options: what /api/analyze takes) or a projection
    input (client, current_portfolio, proposed_portfolio, scenarios), plus an optional "backtest" object:
    start, end (ISO dates, default 2015-12-31 and 2025-12-31, or the intake's options.start / options.end),
    scenario (rate for holdings without history, default Base), income_tax (0.24), gain_tax (0.15) and
    tickers {holding id: ticker} that override the input.

    assets picks the history sources: all (funds, T-bills and the four annuity indexes), funds (mutual funds and
    ETFs only), tbills (+ T-bill yields) or annuities (+ S&P 500, Dow, Nasdaq and Russell 2000 price levels).
    Per option: the holdings before and after day 1 with what each grows with, the day-1 costs, and
    yearly (A), later_switch (B) and monthly (C) CI vs PI value and after-tax value; tbill_model (D) when T-bills
    are involved. A section that has no history says why under "unavailable".
    """
    from backtest import switch
    if assets not in SWITCH_ASSETS:
        raise ValueError(f"assets must be one of {', '.join(SWITCH_ASSETS)}")
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    if "current_holdings" in payload:
        if not isinstance(payload["current_holdings"], list) or not payload["current_holdings"]:
            raise ValueError("current_holdings must be a non-empty list")
        if not isinstance(payload.get("client"), dict):
            raise ValueError("client must be an object")
    else:
        missing = [k for k in ("client", "current_portfolio", "proposed_portfolio", "scenarios") if k not in payload]
        if missing:
            raise ValueError("Send the intake form (client, current_holdings, proposed_options) or a projection "
                             f"input; missing {', '.join(missing)}")
    settings = {} if payload.get("backtest") is None else payload["backtest"]
    intake_options = {} if payload.get("options") is None else payload["options"]
    if not isinstance(settings, dict) or not isinstance(intake_options, dict):
        raise ValueError("backtest and options must be objects")
    start = settings.get("start") or intake_options.get("start")
    end = settings.get("end") or intake_options.get("end")
    start = _iso_date(start, "start") if start else switch.DEFAULT_START
    end = _iso_date(end, "end") if end else switch.DEFAULT_END
    tickers = settings.get("tickers") or {}
    if not isinstance(tickers, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.strip()
                                                for k, v in tickers.items()):
        raise ValueError("tickers must map holding ids to ticker text")
    scenario = settings.get("scenario", "Base")
    if not isinstance(scenario, str):
        raise ValueError("scenario must be a scenario name")
    data = {key: value for key, value in payload.items() if key not in ("backtest", "options")}
    rows = data.get("current_holdings") or data.get("current_portfolio") or []
    rates = client_tax_rates(data.get("client"), gain=total_gain(
        [{"current_market_value": r.get("current_market_value", r.get("value")), "cost_basis": r.get("cost_basis")} for r in rows]))
    out = switch.run_switch(data, assets=SWITCH_ASSETS[assets], start=start, end=end, scenario=scenario,
                            income_tax=_rate(settings, "income_tax", rates["ordinary"]),
                            gain_tax=_rate(settings, "gain_tax", rates["gain"]),
                            tickers={k: v.strip() for k, v in tickers.items()})
    out["assets"] = assets
    out["notes"] = ["The cash-out tax rates were set in the request." if ("income_tax" in settings or "gain_tax" in settings)
                    else rates["note"],
                    "Mutual funds and ETFs grow with their SEC-reported total returns (yearly: prospectus "
                    "calendar-year returns; monthly: Form N-PORT, from late 2019).",
                    "Index holdings grow with month-end PRICE levels: dividends are not included, so each index "
                    "return is understated by its yield. Annuity caps, floors and participation are not applied.",
                    "T-bill holdings grow with the 1-year Treasury yield (FRED DGS1); their interest is taxed as "
                    "ordinary income.",
                    "Crypto holdings grow with their coin's month-end closes (data/crypto); a coin pays no income.",
                    "Gold, silver and platinum products grow with their metal's monthly average benchmark prices "
                    "(World Bank Pink Sheet), less the product's own fees; a metal pays no income. Monthly averages "
                    "move less than month-end prices, so swings and drawdowns are a little understated.",
                    "Holdings without a history source grow at the projection's scenario rate."]
    if out.get("start_note"):
        out["notes"].insert(0, out["start_note"])
    if not switch.SEC_DATA.is_dir():
        out["notes"].insert(0, "The SEC mutual fund / ETF archive is not on this server, so fund holdings have no "
                               "history; set MP3_SEC_DATA to its folder and restart the server.")
    return _clean(out)


def client_proposal(payload: dict) -> bytes:
    """Format the completed dashboard result without rerunning its calculations."""
    try:
        from server.proposal_pdf import build_proposal
    except ModuleNotFoundError as error:
        if error.name != "reportlab":
            raise
        raise RuntimeError("PDF generation needs ReportLab. Install the project requirements.") from error
    return build_proposal(payload)


def project_portfolios(payload: dict) -> dict:
    """Project several named portfolios (for example the current one and each proposal) together.

    Request: {portfolios: [{name, holdings: [{asset_type, amount, expense_ratio?, advisory_fee?}]}],
    years, scenario ('low'|'base'|'historical'), inflation, n_paths}. All portfolios share one set of
    market paths, and every asset type with a history file is bootstrapped jointly with the S&P 500.
    """
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object")
    try:
        from core.asset_projection import SCENARIOS, project_portfolios as run_portfolios
    except ImportError as error:  # numpy missing
        raise RuntimeError("Projection needs numpy: pip install numpy") from error
    raw = payload.get("portfolios")
    if not isinstance(raw, list) or not raw:
        raise ValueError("portfolios must be a non-empty list")
    portfolios: dict[str, list[dict]] = {}
    option_ids = {}
    for position, item in enumerate(raw, 1):
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"portfolio {position} needs a name")
        if name in portfolios:
            raise ValueError(f"portfolio names must be unique ({name!r} appears twice)")
        portfolios[name] = _holdings(item.get("holdings"), f"portfolio {name!r}")
        option_ids[name] = _choice(item, "option_id")
    years = int(_number(payload, "years", 20, 1, MAX_PROJECTION_YEARS))
    scenario = payload.get("scenario", "base")
    if scenario not in SCENARIOS:
        raise ValueError(f"scenario must be one of {sorted(SCENARIOS)}")
    inflation = DEFAULT_INFLATION if payload.get("inflation") is None else _number(payload, "inflation", DEFAULT_INFLATION, -0.5, 1.0)
    retirement = payload.get("retirement")
    funding_args = None
    if retirement is not None:
        if not isinstance(retirement, dict):
            raise ValueError("retirement must be an object")
        current_age = int(_number(retirement, "current_age", 0, 18, 120))
        retirement_age = (int(_number(retirement, "retirement_age", 0, current_age, 120))
                          if retirement.get("retirement_age") is not None else max(current_age, 65))
        spending = (_number(retirement, "annual_income_need", 0, 0, 1e13)
                    if retirement.get("annual_income_need") is not None else None)
        income = (_number(retirement, "other_retire_income", 0, 0, 1e13)
                  if retirement.get("other_retire_income") is not None else 0)
        if spending is not None and current_age <= 90:
            funding_args = (current_age, retirement_age, max(0.0, spending - income))
    all_holdings = [holding for holdings in portfolios.values() for holding in holdings]
    commodity_holdings = [holding for holding in all_holdings if holding["asset_type"].upper() == "COMMODITY"]
    coins = sorted({held["ticker"].strip().upper() for held in all_holdings
                    if held["asset_type"].upper() == "CRYPTO" and held.get("ticker")})
    history = {}
    crypto_notes = []
    if coins:
        from core.asset_projection import crypto_key
        from core.crypto_projection import coin_history
        market = Registry()
        history["crypto_histories"] = {}
        used = {}
        for coin in coins:
            used[coin], months, log_returns, note = coin_history(market, coin, until=_sp500_history()[0][-1])
            history["crypto_histories"][crypto_key(used[coin])] = (months, log_returns)
            if note:
                crypto_notes.append(note)
        for held in all_holdings:  # a coin too new to project moves on Bitcoin's history; the page keeps its symbol
            coin = (held.get("ticker") or "").strip().upper()
            if held["asset_type"].upper() == "CRYPTO" and coin in used and used[coin] != coin:
                held["coin"], held["ticker"] = coin, used[coin]
    if len(commodity_holdings) < len(all_holdings):
        months, log_returns, last_date = _sp500_history()
        history.update(log_returns=log_returns, months=months, last_date=last_date)
    if commodity_holdings:
        from core.asset_projection import commodity_key
        from core.commodity_projection import monthly_history
        market = Registry()
        keys = {commodity_key(held["commodity"]) for held in commodity_holdings}
        history["commodity_histories"] = {key: monthly_history(market, key.split(":", 1)[1]) for key in sorted(keys)}
    simulation_years = max(years, 91 - funding_args[0]) if funding_args else years
    path_count = int(_number(payload, "n_paths", 2000, 100, 5000))
    run = run_portfolios(portfolios, simulation_years, scenario=scenario, n_paths=path_count,
                         inflation=inflation, **history)

    def curves(result):
        return {basis: {f"p{q}": [round(v, 2) for v in getattr(result, basis)(q)[:years + 1].tolist()] for q in (10, 50, 90)}
                for basis in ("nominal", "real")}

    def after_withdrawals(result, parts, holdings):
        """The same paths after every year's taxes and spending, or None: from today the yearly tax on the interest
        taxable cash-like holdings earn on that path (taxed as it is paid, whether spent or not), and from retirement
        the spending gap plus the income tax it costs (see _withdrawal_schedule)."""
        if not funding_args or not retirement.get("annual_income_need"):
            return None
        import numpy as np
        from server.tax_rates import client_tax_rates
        form = {**retirement, "current_age": funding_args[0], "retirement_age": funding_args[1]}
        amounts, summary = _withdrawal_schedule(form, holdings, result.elapsed, inflation)
        # interest on taxable cash: each path's own yearly gain on those holdings, at the client's ordinary rate
        # (on the salary while working, on retirement income after; marginal federal + state from the tax tables)
        cash = [part.paths for part, held in zip(parts, holdings)
                if held["account"] == "TAXABLE" and held["page_type"] in NO_GAIN_TYPES]
        interest = np.zeros(result.paths.shape)
        if cash:
            growth = sum(np.diff(path, axis=1) for path in cash)
            interest[:, 1:] = np.maximum(0.0, growth)
        working = client_tax_rates({**form, "current_age": funding_args[0]})["ordinary"]
        retired = client_tax_rates({**form, "current_age": max(funding_args[0], funding_args[1])})["ordinary"]
        ages = funding_args[0] + np.arange(result.paths.shape[1]) - 1     # year k is the year the client is this age
        rate = np.where(ages >= funding_args[1], retired, working)
        interest_tax = interest * rate[None, :]
        paths = result.after_withdrawals(np.array(amounts)[None, :] + interest_tax)
        summary.update(interest_tax_rate_working=working, interest_tax_rate_retired=retired,
                       first_year_interest_tax=float(np.median(interest_tax[:, 1])) if interest_tax.shape[1] > 1 else 0.0)
        deflate = (1 + inflation) ** result.elapsed
        series = {"nominal": paths, "real": paths / deflate}
        empty = (paths[:, years] <= 0).mean()   # at the chart's last year, which the simulation can run past
        return {**summary, "prob_empty_by_end": float(empty),
                "series": {basis: {f"p{q}": [round(v, 2) for v in np.percentile(values, q, axis=0)[:years + 1].tolist()]
                                   for q in (10, 50, 90)} for basis, values in series.items()}}

    return _clean({
        "years": years, "scenario": scenario, "inflation": inflation, "start_date": run.market.start_date,
        "portfolios": [{
            "name": name, "option_id": option_ids[name], "amount": total.amount, "series": curves(total),
            "prob_below_start": total.prob_below_start(years),
            "retirement_funding": total.retirement_funding(*funding_args) if funding_args else None,
            "after_withdrawals": after_withdrawals(total, parts, portfolios[name]),
            "holdings": [{"asset_type": held["page_type"], "amount": part.amount, "basis": part.basis,
                          "ticker": held.get("coin", held.get("ticker")),
                          **({"commodity": held["commodity"].strip().upper()} if "commodity" in held else {}),
                          "notes": [n for n in part.notes if n.startswith(("own history", "Starts from")) or "Own loadings for" in n]}
                         for part, held in zip(parts, portfolios[name])],
        } for name, (total, parts) in run.results.items()],
        "sample": run.sample, "skipped": run.skipped,
        "notes": ["Price-only and nominal; real values use the inflation shown.",
                  "Scenarios are not forecasts. Types without a history file use labelled placeholder assumptions."]
                 + (["Commodity projections use the price changes and historical growth of each selected benchmark."]
                    if commodity_holdings else [])
                 + (["Crypto holdings move on each coin's own month-end prices; the median growth follows the "
                     "scenario's crypto rate, not the coin's past growth (except in the historical scenario)."]
                    + crypto_notes if coins else []),
    })
