"""Write a run() result to results.json and results.csv (one row per scenario, strategy and evaluation age)."""
from __future__ import annotations
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

def to_rows(result: dict) -> list[dict]:
    """Fixed-schema rows for results.csv."""
    r6 = lambda x: None if x is None else round(x, 6)
    rows = []
    for block in result["scenarios"]:
        for label, strategy in block["strategies"].items():
            for age in result["client"]["eval_ages"]:
                snap, cmp = strategy["ages"][age], block["comparison"][age]
                rows.append({
                    "scenario": block["name"], "strategy": label, "age": age,
                    "gross_wealth": round(snap["gross_wealth"], 2), "net_wealth": round(snap["wealth"], 2),
                    "after_tax_wealth": round(snap["after_tax_wealth"], 2),
                    "gross_annualised_return": r6(snap["gross_annualised_return"]),
                    "net_annualised_return": r6(snap["annualised_return_after_costs"]),
                    "cumulative_income_need": round(snap["cumulative_income_need"], 2),
                    "cumulative_income_funded": round(snap["cumulative_income_funded"], 2),
                    "funded_ratio": r6(snap["funded_ratio"]),
                    "guaranteed_income_this_year": round(snap["guaranteed_income_this_year"], 2),
                    "cumulative_taxes": round(snap["cumulative_taxes"], 2),
                    "cumulative_fees_and_charges": round(snap["cumulative_fees_and_charges"], 2),
                    "shortfall_years": snap["shortfall_years"], "money_lasts": snap["money_lasts"],
                    "first_shortfall_age": snap["first_shortfall_age"], "death_benefit": round(snap["death_benefit"], 2),
                    "day1_total_cost": round(strategy["day1_charges"]["total"], 2),
                    "winner": cmp["winner"], "pi_beats_ci": cmp["pi_beats_ci"], "break_even_age": block["break_even_age"],
                })
    return rows

def write_outputs(result: dict, folder: Path = HERE) -> tuple[Path, Path]:
    json_path, csv_path = folder / "results.json", folder / "results.csv"
    json_path.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    rows = to_rows(result)
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return json_path, csv_path
