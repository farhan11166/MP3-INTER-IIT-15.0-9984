"""Task 3: price + dividend return -> total return (SYNTHETIC data only)."""
import numpy as np
import pandas as pd
import pytest

from sp_synthetic import PROJ, ROOT, correlated_daily, with_dividends, write_csv  # noqa: F401

from sp_projection.cli import NO_DIVIDENDS, load_asset, run  # noqa: E402
from sp_projection.config import load_config  # noqa: E402
from sp_projection.simulation import simulate_assets  # noqa: E402

YIELD = 0.02  # SYNTHETIC constant dividend yield


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    d = tmp_path_factory.mktemp("synthetic")
    px = correlated_daily("2000-01-03", "2020-06-30", [0.18], [[1.0]], [0.06], seed=11)[0]
    p = write_csv(px, d / "SYNTHETIC_price.csv")
    t = write_csv(with_dividends(px, YIELD), d / "SYNTHETIC_total_return.csv")
    return d, p, t


def asset(p, t=None):
    a = load_config()["assets"][0]
    a.update(csv=p, tr_csv=t, dividend_source="SYNTHETIC test data", dividend_accessed="n/a")
    return a


def test_dividend_returns_recovered(files):
    _, p, t = files
    A = load_asset(asset(p, t), "fallback")
    assert A["div"] is not None and len(A["div"]) == len(A["lr"])
    # constant daily yield -> monthly dividend log return = sessions in month * ln(1+y)/252
    assert np.expm1(12 * A["div"].mean()) == pytest.approx(YIELD, abs=0.002)
    assert (A["div"] > 0).all()
    assert "SYNTHETIC" in A["dividend_source"]
    assert load_asset(asset(p), "fallback")["dividend_source"] == NO_DIVIDENDS


def _sim(lr, div, basis, g=0.05, n=4001, steps=120, seed=3):
    return simulate_assets(lr[:, None], 100.0, [g], n, steps, 12, np.random.default_rng(seed),
                           exact_median=True, mean_se=np.array([0.002]), div_lr=div[:, None],
                           target_basis=basis)


def test_same_month_index_for_price_and_dividend(files):
    _, p, t = files
    A = load_asset(asset(p, t), "fallback")
    lr, div = A["lr"].values, A["div"].values
    res = _sim(lr, div, "price")
    gap = np.log(res.total[:, 1:, 0] / res.price[:, 1:, 0])
    assert np.allclose(gap, np.cumsum(div[res.idx], axis=1), atol=1e-10)
    assert (res.price[:, 0, 0] == 100).all() and (res.total[:, 0, 0] == 100).all()


@pytest.mark.parametrize("basis", ["price", "total"])
def test_exact_median_on_chosen_basis(files, basis):
    _, p, t = files
    A = load_asset(asset(p, t), "fallback")
    res = _sim(A["lr"].values, A["div"].values, basis, g=0.05, steps=120)
    pinned = res.total if basis == "total" else res.price
    other = res.price if basis == "total" else res.total
    hand = 100 * 1.05 ** 10  # P0 * (1+g)^years
    # odd path count -> the median is one path, so the match is exact to rounding
    assert np.median(pinned[:, -1, 0]) == pytest.approx(hand, rel=1e-12)
    # the other basis differs by about the dividend yield
    gap = np.log(np.median(res.total[:, -1, 0]) / np.median(res.price[:, -1, 0])) / 10
    assert gap == pytest.approx(12 * A["div"].mean(), abs=0.003)
    assert not np.isclose(np.median(other[:, -1, 0]), hand, rtol=1e-3)


def test_total_basis_requires_dividends(files):
    _, p, _ = files
    A = load_asset(asset(p), "fallback")
    with pytest.raises(ValueError):
        simulate_assets(A["lr"].values[:, None], 100.0, [0.05], 10, 12, 12,
                        np.random.default_rng(0), target_basis="total")
    cfg = load_config(target_basis="total", calendar_backend="fallback")
    cfg["assets"][0]["csv"] = p
    with pytest.raises(SystemExit):
        run(cfg, make_plots=False, calibrate=False, verbose=False)


@pytest.mark.parametrize("basis", ["price", "total"])
def test_end_to_end_outputs_state_basis(files, tmp_path, basis):
    _, p, t = files
    # n_paths even on purpose: the median then averages two paths (see tolerance below)
    cfg = load_config(n_paths=500, horizon_years=10, target_basis=basis,
                      calendar_backend="fallback", out_dir=str(tmp_path))
    cfg["assets"][0].update(csv=p, tr_csv=t, dividend_source="SYNTHETIC", dividend_accessed="n/a")
    r = run(cfg, make_plots=False, calibrate=True, verbose=False)
    csvs = list(tmp_path.glob("*.csv"))
    assert any("totalreturn" in f.name for f in csvs)
    for f in csvs:
        cols = pd.read_csv(f, nrows=1).columns
        assert "target_basis" in cols or "return_basis" in cols, f.name
        if "target_basis" in cols:
            assert (pd.read_csv(f).target_basis == basis).all(), f.name
    tab = r["table"]
    assert set(tab.return_basis) == {"price", "total"}
    pinned = tab[(tab.return_basis == basis) & (tab.horizon_years == 10)]
    for s in r["scenarios"]:
        if s.target is not None:
            row = pinned[pinned.scenario == s.name(basis)].iloc[0]
            # stated tolerance: averaging the two middle levels (even n) moves CAGR by < 1e-6
            assert row.cagr_p50 == pytest.approx(s.target, abs=1e-6)
    # dividends are positive, so every total-return path ends above its price path
    for k in r["sims"]:
        assert (r["sims_total"][k][:, -1] > r["sims"][k][:, -1]).all()
