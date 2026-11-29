import pytest

from core.transition import Position, evaluate


def test_worked_example_sell_a_buy_b():
    result = evaluate(
        [
            Position("A", before=20000, after=10000, cost_basis=8000, sell_charge_pct=0.01),
            Position("B", before=0, after=10000, buy_charge_pct=0.005),
        ],
        gain_tax_rate=0.15,
    )
    a, b = result["lines"]
    assert a["action"] == "sell" and a["amount_sold"] == 10000
    assert a["surrender_charge"] == pytest.approx(100)
    assert a["realised_gain"] == pytest.approx(5900)  # 10,000 sold less the 100 charge, less 4,000 of basis
    assert a["capital_gains_tax"] == pytest.approx(885)  # 15% of 5,900
    assert b["action"] == "buy" and b["capital_gains_tax"] == 0
    assert b["buy_charge"] == pytest.approx(50)
    assert result["total_cost"] == pytest.approx(1035)  # 100 + 885 + 50
    # proceeds 10,000 - 985 sell costs = 9,015 vs 10,050 needed for B
    assert result["funding_gap"] == pytest.approx(1035)


def test_unchanged_holding_costs_nothing():
    result = evaluate([Position("A", 5000, 5000, cost_basis=1000, sell_charge_pct=0.02)])
    assert result["lines"][0]["action"] == "hold"
    assert result["total_cost"] == 0


def test_tax_advantaged_holding_has_no_gain_tax():
    result = evaluate([Position("IRA", 200000, 100000, cost_basis=0, taxable=False)])
    assert result["total_capital_gains_tax"] == 0


def test_sale_below_basis_realises_no_gain():
    result = evaluate([Position("A", 10000, 0, cost_basis=15000)])
    assert result["lines"][0]["realised_gain"] == 0


def test_missing_basis_assumes_no_gain():
    result = evaluate([Position("A", 10000, 0)])
    assert result["total_capital_gains_tax"] == 0


@pytest.mark.parametrize(
    "bad",
    [
        Position("A", before=-1),
        Position("A", sell_charge_pct=1.5),
        Position("A", cost_basis=-5),
        Position(""),
    ],
)
def test_invalid_inputs_rejected(bad):
    with pytest.raises(ValueError):
        evaluate([bad])


def test_duplicate_ids_rejected():
    with pytest.raises(ValueError):
        evaluate([Position("A"), Position("A")])
