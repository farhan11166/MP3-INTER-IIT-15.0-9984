"""Task 2: block length via arch, cross-check with arch's StationaryBootstrap, comparison."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

PROJ = Path(__file__).resolve().parents[1]
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJ))

pytest.importorskip("arch")

from sp_projection import block_length as bl  # noqa: E402
from sp_projection.config import load_config, scenarios  # noqa: E402
from sp_projection.marketdata import load_price_csv, month_end_last, monthly_log_returns  # noqa: E402
from sp_projection.simulation import simulate, stationary_bootstrap_indices  # noqa: E402
from sp_projection.trading_calendar import drop_incomplete_last_month  # noqa: E402

SP_CSV = ROOT / "data" / "S&P_500_Historical_Data.csv"


@pytest.fixture(scope="module")
def lr():
    px = load_price_csv(SP_CSV)
    monthly, _ = drop_incomplete_last_month(px, month_end_last(px))
    return monthly_log_returns(px, monthly).values


def test_arch_return_type_and_values(lr):
    t = bl.arch_block_lengths(lr)
    assert list(t.index) == ["returns", "squared_demeaned", "absolute_demeaned"]
    assert {"stationary", "circular"} <= set(t.columns)
    assert t.attrs["arch_version"]
    # returns are close to serially uncorrelated; squared/absolute returns are persistent
    assert t.loc["returns", "stationary"] < 1
    assert 5 < t.loc["squared_demeaned", "stationary"] < 25
    assert 5 < t.loc["absolute_demeaned", "stationary"] < 30
    assert bl.recommended_block(lr) == pytest.approx(t.loc["squared_demeaned", "stationary"])
    assert bl.recommended_block(lr, "returns") == 1.0  # floored at one month


def test_hand_written_estimator_removed():
    src = "".join(p.read_text(encoding="utf-8") for p in (PROJ / "sp_projection").glob("*.py"))
    assert "estimate_ppw_block_length" not in src


@pytest.mark.parametrize("b", [1.0, 6.0, 12.0, 36.0])
def test_realised_mean_block_matches_target(b):
    idx = stationary_bootstrap_indices(442, 4000, 240, b, np.random.default_rng(0))
    assert bl.realised_mean_block(idx, 442) == pytest.approx(b, rel=0.03)


def test_crosscheck_against_arch(lr):
    xc = bl.crosscheck_with_arch(lr - lr.mean(), 12.0, 240, 4000, seed=3).set_index("statistic")
    assert xc.loc["mean_block_realised", "own"] == pytest.approx(12, rel=0.03)
    assert xc.loc["mean_block_realised", "arch"] == pytest.approx(12, rel=0.03)
    assert xc.loc["ks_pvalue", "own"] > 0.01  # same distribution of 240-month sums
    assert xc.loc["sum_240m_sd", "own"] == pytest.approx(xc.loc["sum_240m_sd", "arch"], rel=0.05)


def test_common_random_numbers_across_block_lengths():
    """Same seed -> same uniforms; a huge block never restarts, so idx is start + t (mod N)."""
    a = stationary_bootstrap_indices(50, 10, 30, 1e12, np.random.default_rng(5))
    assert (a == (a[:, :1] + np.arange(30)) % 50).all()
    b = stationary_bootstrap_indices(50, 10, 30, 3.0, np.random.default_rng(5))
    assert (a[:, 0] == b[:, 0]).all()


def test_comparison_pins_terminal_median_and_is_reproducible(lr):
    cfg = load_config()
    scen = scenarios(cfg)
    start = 100.0

    def sim(s, b, rng):
        return simulate(lr, start, s.target, 2000, 120, b, rng, exact_median=True, mean_se=0.002)

    blocks = {"12": 12.0, "36": 36.0}
    df = bl.compare_block_lengths(sim, scen, blocks, [1, 2], start, [5, 10])
    df2 = bl.compare_block_lengths(sim, scen, blocks, [1, 2], start, [5, 10])
    pd.testing.assert_frame_equal(df, df2)
    for s in scen:
        if s.target is None:
            continue
        p50 = df[(df.scenario == s.key) & (df.horizon_years == 10)].level_p50
        assert np.allclose(p50, start * (1 + s.target) ** 10, rtol=1e-6)  # pinned by exact median
    summ = bl.summarise(df, "12")
    assert set(summ.metric) == set(bl.METRICS)
    ref = summ[summ.block_label == "12"]
    assert (ref["diff_vs_12"] == 0).all()
    # quantile ordering in every row
    q = df[[f"level_p{p}" for p in bl.PCTS]].values
    assert (np.diff(q, axis=1) >= 0).all()


def test_shuffled_control_long_blocks_depend_more_on_the_history(lr):
    c = bl.shuffled_control(lr, {"1": 1.0, "36": 36.0}, 1000, 240, seed=7, n_perms=30)
    sd = c[c.metric == "sum_sd"].set_index("block_label")
    # with long blocks the bootstrap spread depends much more on the particular history
    # (fewer independent blocks); the average narrowing is too noisy to assert
    assert sd.loc["36", "perm_sd"] > 3 * sd.loc["1", "perm_sd"]
    assert np.isfinite(c[["real", "perm_mean", "perm_sd", "z_real_vs_perm"]].values).all()
