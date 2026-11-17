"""Task 6: historical CAGR distribution, sourced scenario config, assumptions table."""
import numpy as np
import pandas as pd
import pytest

from sp_synthetic import PROJ, ROOT

from sp_projection.cli import run  # noqa: E402
from sp_projection.config import load_config, scenarios  # noqa: E402
from sp_projection.history_stats import rolling_cagr_distribution  # noqa: E402

PKG = PROJ / "sp_projection"


def test_rolling_cagr_constant_series():
    """SYNTHETIC: a constant 6% a year return gives 6% in every window."""
    idx = pd.date_range("2000-01-31", periods=300, freq="ME")
    lr = pd.Series(np.log1p(0.06) / 12, index=idx)
    t = rolling_cagr_distribution(lr, [10, 20, 30], "price")
    assert list(t.window_years) == ["full sample", 10, 20]  # 30y > 25y of data: skipped
    for c in ["min", "p5", "median", "p95", "max"]:
        assert np.allclose(t[c], 0.06)
    assert t.set_index("window_years").loc[10, "n_windows"] == 300 - 120 + 1


def test_recommended_config_is_sourced_and_runs(tmp_path):
    cfg = load_config(PKG / "scenarios_recommended.json", out_dir=str(tmp_path), n_paths=301,
                      horizon_years=5)
    cfg["assets"][0]["csv"] = str(ROOT / "data" / "S&P_500_Historical_Data.csv")
    sc = scenarios(cfg)
    assert [s.key for s in sc] == ["low", "base", "high", "historical"]
    assert all(len(s.source) > 20 for s in sc)
    targets = [s.target for s in sc if s.target is not None]
    assert targets == sorted(targets)
    run(cfg, make_plots=False, calibrate=False, verbose=False)
    out = pd.read_csv(tmp_path / "scenarios.csv")
    assert (out.source.str.len() > 20).all() and (out.target_basis == "price").all()
    hist = pd.read_csv(tmp_path / "historical_cagr_distribution.csv")
    assert {"full sample", "10", "20"} <= set(hist.window_years.astype(str))


def test_assumptions_table_marks_unverified_entries():
    t = pd.read_csv(PKG / "capital_market_assumptions.csv")
    need = {"institution", "published", "figure_as_published", "nominal_or_real", "price_or_total",
            "how_verified", "implied_price_cagr_approx"}
    assert need <= set(t.columns)
    # every row says how it was verified; anything not read from a primary page is flagged
    assert t.how_verified.notna().all()
    for r in t.itertuples():
        if not str(r.how_verified).startswith("primary"):
            assert any(w in str(r.how_verified) for w in ("SECONDARY", "SNIPPET", "not obtained"))
