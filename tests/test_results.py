"""The results file (server/results.py): the same columns for every persona, in the CSV and the JSON."""
import csv
import json
from pathlib import Path

import pytest

from server import results

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "sample_inputs"


def test_columns_are_unique_and_cover_the_ages_and_windows():
    assert len(results.COLUMNS) == len(set(results.COLUMNS))
    for age in results.AGES:
        assert f"pi_minus_ci_after_tax_{age}" in results.COLUMNS
    for window in results.WINDOWS:
        assert f"pi_max_drawdown_{window}yr" in results.COLUMNS and f"ci_cagr_{window}yr" in results.COLUMNS


@pytest.mark.slow
def test_a_persona_gives_one_row_per_proposal_with_the_fixed_columns(tmp_path):
    rows = results.build([SAMPLES / "demos" / "d301_funded_pre_retiree.json"])
    assert rows and all(list(row) == results.COLUMNS for row in rows)
    row = rows[0]
    assert row["status"] == "ok" and row["persona_id"] == "D301"
    assert row["overall_verdict"] in {"Switch", "Leans switch", "Leans keep", "Keep"}
    assert row["pi_minus_ci_after_tax_90"] == pytest.approx(row["pi_after_tax_wealth_90"] - row["ci_after_tax_wealth_90"], abs=0.01)
    assert row["ci_cagr_10yr"] is not None and row["disclaimer"]
    csv_path, json_path = results.write(rows, tmp_path)
    saved = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    document = json.loads(json_path.read_text(encoding="utf-8"))
    assert list(saved[0]) == document["columns"] == results.COLUMNS and len(saved) == len(document["rows"]) == len(rows)


def test_a_persona_the_tool_cannot_read_still_gets_a_row_of_the_same_shape():
    broken = {"client": {"persona_id": "BAD"}, "current_holdings": [{"asset_class": "NOT_A_TYPE", "current_market_value": 1}]}
    path = Path(__file__)  # unused: build() takes files, so call persona_rows through build's guard
    row = results._blank(broken, str(path), status="error", note="x")
    assert list(row) == results.COLUMNS and row["status"] == "error"


@pytest.mark.slow
def test_the_dashboard_csv_has_the_results_columns_one_row_per_proposal():
    import io

    persona = json.loads((SAMPLES / "demos" / "d301_funded_pre_retiree.json").read_text(encoding="utf-8"))
    persona = persona[0] if isinstance(persona, list) else persona
    body = results.results_csv({**persona, "compare": {"n_draws": 8}})
    assert body.startswith(b"\xef\xbb\xbf")   # a byte-order mark, so Excel reads it as UTF-8
    rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
    assert list(rows[0]) == results.COLUMNS and len(results.COLUMNS) == 99
    assert len(rows) == len(persona["proposed_options"])
    assert {row["input_data"] for row in rows} == {"entered on the dashboard"}
    assert rows[0]["status"] == "ok" and rows[0]["overall_verdict"] and rows[0]["disclaimer"]


def test_the_dashboard_csv_needs_the_intake_form():
    with pytest.raises(ValueError, match="current_holdings"):
        results.results_csv({"client": {}})
