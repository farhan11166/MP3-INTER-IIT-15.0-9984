"""The results file: one row per persona and proposal, the same columns for every persona.

    python -m server.results                               # every sample persona -> results/results.csv and .json
    python -m server.results my_clients.json --out-dir out  # your own intake file(s): a persona, or a list of them
    POST /api/results_csv                                   # the dashboard's "Download CSV": the client on the page

Each row is what the dashboard shows for that proposal, taken from the same analyses it runs: the recommendation
(recommend/), the after-tax comparison of the current portfolio (CI) and the proposal (PI) at ages 60, 70, 80 and 90 in
the Bear, Base and Bull markets (server/compare_intake.py), and the history backtest over 1, 3, 5 and 10 years
(backtest/). A persona with no proposal is given the one the recommender suggests, marked option_source "generated".
A persona the tool cannot analyse still gets a row (status "error" and the reason), so the file never changes shape.

Money is in US dollars, rates are decimals (0.05 is 5%), ages are years. A blank is "not available" (an age below the
client's current age, a backtest window longer than the shared history). Historical results are evidence, not a guarantee.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "data" / "sample_inputs"
DEFAULT_INPUTS = [SAMPLES / "all_personas.json", SAMPLES / "verify" / "all_verification_clients.json",
                  *sorted((SAMPLES / "demos").glob("*.json")), SAMPLES / "with_cost_details_example.json"]
SCHEMA_VERSION = 1
TAX_YEAR = 2026
AGES = (60, 70, 80, 90)
WINDOWS = (1, 3, 5, 10)
CASES = ("Bear", "Base", "Bull")
DISCLAIMER = ("Historical and simulated results are evidence for a decision, not a guarantee of future performance. "
              "Taxes: US federal and state rules for tax year 2026 as documented in the README.")

COLUMNS = [
    "persona_id", "persona_name", "input_file", "input_data", "option_id", "option_name", "option_source", "status", "note",
    "current_age", "retirement_age", "filing_status", "state", "annual_income_need", "portfolio_value",
    "recommendation", "recommended_option", "is_recommended", "recommendation_confidence", "recommendation_headline", "recommendation_reason",
    "overall_verdict", *(f"verdict_{c.lower()}" for c in CASES), *(f"prob_ahead_{c.lower()}" for c in CASES),
    "prob_money_lasts_current_base", "prob_money_lasts_proposed_base", "typical_after_tax_gain_base", "break_even_age_base",
    "day1_exit_and_surrender", "day1_purchase_fees", "day1_tax", "day1_total_cost",
    *(f"{name}_{age}" for age in AGES for name in ("ci_after_tax_wealth", "pi_after_tax_wealth", "pi_minus_ci_after_tax",
                                                  "ci_money_lasts", "pi_money_lasts")),
    "ci_fees_and_charges_to_90", "pi_fees_and_charges_to_90", "ci_taxes_to_90", "pi_taxes_to_90",
    "backtest_start", "backtest_end", "backtest_return_basis", "backtest_breakeven_years",
    "ci_annual_fee_drag_bps", "pi_annual_fee_drag_bps",
    *(f"{who}_{metric}_{w}yr" for w in WINDOWS for who in ("ci", "pi")
      for metric in ("cagr", "volatility", "max_drawdown", "ending_value")),
    "disclaimer",
]


def _round(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        return round(value, 2) if abs(value) >= 1000 else round(value, 6)
    return value


def _at(table, key):
    """A dict keyed by age (ints in process, strings after JSON)."""
    if not isinstance(table, dict):
        return None
    return table.get(key) if key in table else table.get(str(key))


def _personas(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else [data]


def _blank(persona: dict, file: str, **extra) -> dict:
    client = persona.get("client") or {}
    row = {c: None for c in COLUMNS}
    row.update(persona_id=client.get("persona_id"), persona_name=client.get("persona_name"), input_file=file,
               input_data="synthetic sample persona", current_age=client.get("current_age"),
               retirement_age=client.get("retirement_age"), filing_status=client.get("filing_status"),
               state=client.get("state_code"), annual_income_need=client.get("annual_income_need"),
               portfolio_value=sum(float(h.get("current_market_value") or 0) for h in persona.get("current_holdings") or []),
               disclaimer=DISCLAIMER)
    row.update(extra)
    return row


def persona_rows(persona: dict, file: str, cached: bool = False, recommend=None) -> list[dict]:
    """The rows for one persona (one per proposal). cached=True answers from the server's cache of the same requests
    (the dashboard's own run), which the batch file skips so every row is computed afresh. `recommend` replaces the
    recommender (the server's cached route, so the dashboard's export reuses the answer the page already has)."""
    import copy

    from recommend import api as recommend_api
    from server import service

    run = (lambda fn, body: fn(copy.deepcopy(body))) if cached else (   # noqa: E731
        lambda fn, body: getattr(fn, "__wrapped__", fn)(copy.deepcopy(body)))
    payload = copy.deepcopy(persona)
    try:
        recommendation = run(recommend or recommend_api.recommend_intake, payload)
    except (ValueError, KeyError) as error:
        return [_blank(persona, file, status="error", note=f"recommendation: {error}")]
    lead = recommendation.get("lead") or {}
    options = [(o, "advisor") for o in payload.get("proposed_options") or []]
    if not options and recommendation.get("suggested_option"):
        options = [(recommendation["suggested_option"], "generated")]
        payload["proposed_options"] = [options[0][0]]
    if not options:
        return [_blank(persona, file, status="no_proposal",
                       note="no proposal was entered and the tool found no change worth trying",
                       recommendation=lead.get("verdict"), recommendation_headline=lead.get("headline"),
                       recommendation_reason=lead.get("reason"))]
    try:
        comparison = run(service.compare_intake, payload)
    except (ValueError, KeyError) as error:
        return [_blank(persona, file, status="error", note=f"comparison: {error}", option_source=source,
                       option_id=option.get("option_id"), option_name=option.get("option_name"))
                for option, source in options]
    try:
        analysis = run(service.analyze, payload)
    except (ValueError, KeyError) as error:
        analysis = {"status": "error", "note": str(error)}
    notes = []
    if analysis.get("status") != "ok":
        notes.append(f"backtest: {analysis.get('note') or analysis.get('status')}")
    results = analysis.get("results") or []
    series = analysis.get("series") or []
    rows = []
    for k, (option, source) in enumerate(options):
        name = option.get("option_name") or option.get("option_id") or f"Option {k + 1}"
        row = _blank(persona, file, option_id=option.get("option_id"), option_name=name, option_source=source, status="ok",
                     recommendation=lead.get("verdict"), recommended_option=lead.get("winner"),
                     is_recommended=bool(lead.get("winner")) and lead.get("winner") == name,
                     recommendation_confidence=lead.get("confidence"), recommendation_headline=lead.get("headline"),
                     recommendation_reason=lead.get("reason"))
        refused = (comparison.get("refused") or {}).get(name)
        if refused:
            row.update(status="refused", note=refused)
            rows.append(row)
            continue
        blocks = {b["name"]: b for b in (comparison.get("plain", {}).get(name, {}).get("scenarios") or [])}
        overall = (comparison.get("overall") or {}).get(name) or {}
        row["overall_verdict"] = overall.get("verdict")
        for case in CASES:
            verdict = (comparison.get("verdicts", {}).get(case) or {}).get(name) or {}
            row[f"verdict_{case.lower()}"] = verdict.get("verdict")
            row[f"prob_ahead_{case.lower()}"] = verdict.get("prob_ahead")
        base = (comparison.get("verdicts", {}).get("Base") or {}).get(name) or {}
        mc = (comparison.get("monte_carlo", {}).get("Base") or {})
        row["prob_money_lasts_current_base"] = (mc.get("CI") or {}).get("prob_money_lasts")
        row["prob_money_lasts_proposed_base"] = ((mc.get("options") or {}).get(name) or {}).get("prob_money_lasts")
        row["typical_after_tax_gain_base"] = base.get("typical_gain")
        block = blocks.get("Base") or {}
        row["break_even_age_base"] = block.get("break_even_age")
        strategies = block.get("strategies") or {}
        charges = (strategies.get("PI") or {}).get("day1_charges") or {}
        tax = sum(charges.get(key) or 0.0 for key in ("tax_capital_gains_tax", "tax_roth_conversion_tax",
                                                      "tax_distribution_tax", "tax_early_withdrawal_penalty"))
        row.update(day1_exit_and_surrender=charges.get("exit_and_surrender"), day1_purchase_fees=charges.get("purchase_fees"),
                   day1_tax=charges.get("tax_total", tax), day1_total_cost=charges.get("total"))
        for age in AGES:
            ci, pi = _at((strategies.get("CI") or {}).get("ages"), age), _at((strategies.get("PI") or {}).get("ages"), age)
            if ci and pi:
                row[f"ci_after_tax_wealth_{age}"], row[f"pi_after_tax_wealth_{age}"] = ci["after_tax_wealth"], pi["after_tax_wealth"]
                row[f"pi_minus_ci_after_tax_{age}"] = pi["after_tax_wealth"] - ci["after_tax_wealth"]
                row[f"ci_money_lasts_{age}"], row[f"pi_money_lasts_{age}"] = ci["money_lasts"], pi["money_lasts"]
        last_ci = _at((strategies.get("CI") or {}).get("ages"), 90) or {}
        last_pi = _at((strategies.get("PI") or {}).get("ages"), 90) or {}
        row.update(ci_fees_and_charges_to_90=last_ci.get("cumulative_fees_and_charges"),
                   pi_fees_and_charges_to_90=last_pi.get("cumulative_fees_and_charges"),
                   ci_taxes_to_90=last_ci.get("cumulative_taxes"), pi_taxes_to_90=last_pi.get("cumulative_taxes"))
        # the history backtest of this proposal (series and result rows are in the order of the options it used)
        used = [(o.get("option_id"), o.get("option_name")) for o in analysis.get("options_used") or []
                if isinstance(o, dict)] or [(o.get("option_id"), o.get("option_name")) for o, _ in options]
        at = next((i for i, (oid, oname) in enumerate(used) if (oid and oid == option.get("option_id")) or oname == name), k)
        shown = next((s for s in series if s.get("option_id") == option.get("option_id")), series[at] if at < len(series) else None)
        if shown:
            row.update(backtest_start=shown["dates"][0], backtest_end=shown["dates"][-1],
                       backtest_return_basis=shown.get("return_basis"))
            for w in WINDOWS:
                window = (shown.get("windows") or {}).get(f"{w}yr") or (shown if w == 10 and not shown.get("windows") else None)
                metrics = (window or {}).get("window_metrics") or {}
                for who, key in (("ci", "CI"), ("pi", "PI")):
                    for metric in ("cagr", "volatility", "max_drawdown", "ending_value"):
                        row[f"{who}_{metric}_{w}yr"] = (metrics.get(key) or {}).get(metric)
        if len(results) > 1 + 2 * at:
            ci_row, pi_row = results[0], results[1 + 2 * at]
            row.update(backtest_breakeven_years=pi_row.get("breakeven_years"),
                       ci_annual_fee_drag_bps=ci_row.get("annual_fee_drag_bps"),
                       pi_annual_fee_drag_bps=pi_row.get("annual_fee_drag_bps"))
        if notes:
            row["note"] = "; ".join(notes)
        rows.append(row)
    return rows


def build(paths: list[Path]) -> list[dict]:
    rows = []
    for path in paths:
        for persona in _personas(path):
            if "current_holdings" not in persona:
                continue
            try:
                relative = str(path.relative_to(ROOT))
            except ValueError:
                relative = str(path)
            print(f"  {(persona.get('client') or {}).get('persona_id', '?'):<8} {relative}", flush=True)
            try:
                rows.extend(persona_rows(persona, relative))
            except Exception as error:   # a persona the tool cannot read must not stop the others
                rows.append(_blank(persona, relative, status="error", note=f"{type(error).__name__}: {error}"))
    return [{key: _round(row.get(key)) for key in COLUMNS} for row in rows]


def results_csv(payload: dict) -> bytes:
    """POST /api/results_csv: the dashboard's client (the intake JSON the page sends, with its compare settings) as
    the results file, the same columns as results/results.csv, one row per proposal. UTF-8 with a byte-order mark,
    so Excel opens it with the right characters."""
    if not isinstance(payload, dict) or not payload.get("current_holdings"):
        raise ValueError("Send the intake form: client and current_holdings")
    # The slow part is the recommender (several seconds). The page has just asked the server's cached route for it
    # with this same body plus "recommend": {}; asking the same route the same way returns that answer at once.
    # The comparison is cached on its own (service.compare_intake), and the backtest takes well under a second.
    from server.app import ROUTES
    cached_route = ROUTES["/api/recommend_intake"]
    try:
        rows = persona_rows(payload, "dashboard", cached=True,
                            recommend=lambda body: cached_route({**body, "recommend": body.get("recommend") or {}}))
    except (ValueError, KeyError, TypeError):
        raise
    except Exception as error:   # the same rule as the batch file: a client the tool cannot read still gets a row
        rows = [_blank(payload, "dashboard", status="error", note=f"{type(error).__name__}: {error}")]
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=COLUMNS)
    writer.writeheader()
    writer.writerows({key: _round(row.get(key)) for key in COLUMNS} | {"input_data": "entered on the dashboard"}
                     for row in rows)
    return stream.getvalue().encode("utf-8-sig")


def write(rows: list[dict], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path, json_path = out_dir / "results.csv", out_dir / "results.json"
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    json_path.write_text(json.dumps({"schema_version": SCHEMA_VERSION, "tax_year": TAX_YEAR, "columns": COLUMNS,
                                     "units": "US dollars; rates are decimals; ages in years; blank = not available",
                                     "disclaimer": DISCLAIMER, "rows": rows}, indent=1) + "\n", encoding="utf-8")
    return csv_path, json_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", nargs="*", type=Path, help="intake JSON file(s); default: the sample personas")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--workers", type=int, help="worker processes (default: one per core but one; 0 = in-line)")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(ROOT))
    if args.workers is not None:
        import os
        os.environ["LPL_WORKERS"] = str(args.workers)
    from server import parallel, warmup
    print("Loading market history and tax tables…", flush=True)
    warmup.preload()
    parallel.start()
    try:
        rows = build(args.inputs or [p for p in DEFAULT_INPUTS if p.exists()])
    finally:
        parallel.stop()
    csv_path, json_path = write(rows, args.out_dir)
    ok = sum(r["status"] == "ok" for r in rows)
    print(f"{len(rows)} rows ({ok} analysed) -> {csv_path} and {json_path}  [{date.today()}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
