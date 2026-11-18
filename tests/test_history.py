"""Per-asset history files: loading, the registry, the common-months panel, and projection from them.

All data here is SYNTHETIC (generated in the test), never real market data.
"""
import calendar
import json
from datetime import date

import numpy as np
import pytest

from core import asset_projection as core
from core.history import HistorySpec, build_panel, describe, load_registry, load_series

RNG = np.random.default_rng(11)


def write_monthly_prices(path, start=(2000, 1), months=120, drift=0.004, vol=0.03, shock=None, fmt="{m:02d}/{d:02d}/{y}"):
    """One row per month dated on the last weekday of the month; log returns drift + vol*shock."""
    shock = RNG.standard_normal(months) if shock is None else shock
    level, rows = 100.0, []
    y, m = start
    for i in range(months):
        d = calendar.monthrange(y, m)[1]  # dated on the month's last day, as a monthly price file is
        level *= np.exp(drift + vol * shock[i])
        rows.append((fmt.format(m=m, d=d, y=y), level))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    path.write_text("Date,Price\n" + "".join(f'"{d}","{p:,.2f}"\n' for d, p in rows))
    return shock


def write_daily_prices(path, start=date(2000, 1, 3), days=900):
    level, rows, d = 100.0, [], start
    while len(rows) < days:
        if d.weekday() < 5:
            level *= np.exp(0.0004 + 0.01 * RNG.standard_normal())
            rows.append((d.strftime("%m/%d/%Y"), level))
        d = date.fromordinal(d.toordinal() + 1)
    path.write_text("Date,Price\n" + "".join(f'"{x}","{p:,.2f}"\n' for x, p in rows))
    return rows


# ----------------------------- loading ------------------------------------------------------
def test_monthly_price_file_gives_consecutive_log_returns(tmp_path):
    path = tmp_path / "BOND_FUND.csv"
    shock = write_monthly_prices(path, months=60, drift=0.003, vol=0.02)
    months, returns = load_series(HistorySpec("BOND_FUND", path))
    # one row per month: the first month has no earlier close, so 59 returns remain
    assert len(returns) == 59 and months[0] == "2000-02" and months[-1] == "2004-12"
    assert returns == pytest.approx(0.003 + 0.02 * shock[1:], abs=1e-4)  # prices are rounded to cents


def test_daily_price_file_measures_the_first_month_from_its_first_price(tmp_path):
    path = tmp_path / "REAL_ESTATE.csv"
    rows = write_daily_prices(path)
    months, returns = load_series(HistorySpec("REAL_ESTATE", path))
    first_month = [p for d, p in rows if d.startswith("01/")  and d.endswith("/2000")]
    assert months[0] == "2000-01"
    assert returns[0] == pytest.approx(np.log(first_month[-1] / first_month[0]), abs=1e-4)


def test_return_pct_file_skips_missing_codes_at_the_ends_only(tmp_path):
    path = tmp_path / "GOLD_COMMODITIES.csv"
    pct = RNG.normal(0.5, 3, 40)
    lines = ["Date,Gold"] + ["192601,-99.99", "192602,-99.99"]
    y, m = 1926, 3
    for v in pct:
        lines.append(f"{y}{m:02d},{v:.2f}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    path.write_text("\n".join(lines) + "\n")
    spec = HistorySpec("GOLD_COMMODITIES", path, kind="return_pct", value_col="Gold", date_format="%Y%m")
    months, returns = load_series(spec)
    assert months[0] == "1926-03" and len(returns) == 40
    assert returns == pytest.approx(np.log1p(np.round(pct, 2) / 100))
    lines[10] = lines[10].split(",")[0] + ",-99.99"  # a missing code in the middle is an error
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="inside the series"):
        load_series(spec)


@pytest.mark.parametrize("content,message", [
    ("Date,Price\n", "no data rows"),
    ("Date,Cost\n01/30/2000,100\n", "no column"),
    ('Date,Price\n"01/30/2000","abc"\n', "not a number"),
    ('Date,Price\n"13/45/2000","100"\n', "does not match the format"),
    ('Date,Price\n"01/30/2000","-5"\n', "must be positive"),
])
def test_bad_files_are_rejected_with_a_clear_message(tmp_path, content, message):
    path = tmp_path / "BOND_FUND.csv"
    path.write_text(content)
    with pytest.raises(ValueError, match=message):
        load_series(HistorySpec("BOND_FUND", path))


def test_a_missing_month_is_rejected(tmp_path):
    path = tmp_path / "BOND_FUND.csv"
    write_monthly_prices(path, months=40)
    lines = path.read_text().splitlines()
    del lines[20]
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="months are missing"):
        load_series(HistorySpec("BOND_FUND", path))


def test_duplicate_dates_are_rejected(tmp_path):
    path = tmp_path / "BOND_FUND.csv"
    write_monthly_prices(path, months=40)
    lines = path.read_text().splitlines()
    lines.insert(5, lines[5])
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="appears twice"):
        load_series(HistorySpec("BOND_FUND", path))


# ----------------------------- the registry ---------------------------------------------------
def test_registry_finds_files_named_after_asset_types_and_reads_assets_json(tmp_path):
    write_monthly_prices(tmp_path / "bond_fund.csv")
    write_monthly_prices(tmp_path / "notatype.csv")
    write_monthly_prices(tmp_path / "gold.csv")
    (tmp_path / "assets.json").write_text(json.dumps({"assets": {
        "GOLD_COMMODITIES": {"file": "gold.csv", "source": "synthetic", "accessed": "2026-11-17"}}}))
    registry = load_registry(tmp_path, known_types=set(core.ASSET_MODELS))
    assert set(registry) == {"BOND_FUND", "GOLD_COMMODITIES"}  # notatype.csv is ignored
    assert registry["GOLD_COMMODITIES"].source == "synthetic"
    assert describe(registry["BOND_FUND"])["months"] > 100


@pytest.mark.parametrize("entry,message", [
    ({"file": "x.csv", "colour": "red"}, "unknown keys"), ({}, "needs a 'file'"),
    ({"file": "x.csv", "kind": "weekly"}, "kind must be"),
])
def test_registry_rejects_bad_entries(tmp_path, entry, message):
    (tmp_path / "assets.json").write_text(json.dumps({"assets": {"BOND_FUND": entry}}))
    with pytest.raises(ValueError, match=message):
        load_registry(tmp_path)


# ----------------------------- the panel --------------------------------------------------------
def test_panel_keeps_only_the_shared_months_and_names_the_limiting_asset():
    long = ([f"{2000 + i // 12}-{i % 12 + 1:02d}" for i in range(120)], RNG.standard_normal(120) * 0.04)
    short = ([f"{2003 + i // 12}-{i % 12 + 1:02d}" for i in range(60)], RNG.standard_normal(60) * 0.02)
    panel = build_panel({"SP500": long, "BOND_FUND": short})
    assert panel.keys == ("SP500", "BOND_FUND") and panel.returns.shape == (60, 2)
    assert panel.months[0] == "2003-01" and panel.info["limits_start"] == ["BOND_FUND"]
    assert panel.column("SP500") == pytest.approx(long[1][36:96])
    with pytest.raises(ValueError, match="shared by all assets"):
        build_panel({"SP500": long, "X": (["1990-01", "1990-02"], np.zeros(2))})


# ----------------------------- the projection ----------------------------------------------------
def panel_of(corr, months=240, vols=(0.04, 0.02)):
    z = RNG.standard_normal((months, 2))
    z[:, 1] = corr * z[:, 0] + np.sqrt(1 - corr ** 2) * z[:, 1]
    labels = [f"{2000 + i // 12}-{i % 12 + 1:02d}" for i in range(months)]
    return build_panel({"SP500": (labels, 0.006 + vols[0] * z[:, 0]), "BOND_FUND": (labels, 0.003 + vols[1] * z[:, 1])})


def test_joint_bootstrap_keeps_the_historical_correlation_between_assets():
    # every step copies the SAME history month for both assets, so the pooled monthly correlation of the
    # simulated returns equals the panel's own sample correlation
    for corr in (0.8, -0.5, 0.0):
        panel = panel_of(corr, months=600)
        market = core.build_panel_market(panel, 10, n_paths=2000, mean_uncertainty=False)
        pooled = np.corrcoef(market.equity_log.ravel(), market.asset_log["BOND_FUND"].ravel())[0, 1]
        assert pooled == pytest.approx(np.corrcoef(panel.returns.T)[0, 1], abs=0.03)
        assert pooled == pytest.approx(corr, abs=0.1)


def test_each_assets_median_is_pinned_to_its_own_target():
    panel = panel_of(0.5)
    market = core.build_panel_market(panel, 10, n_paths=3000, stub=0.4)
    time = 120.4
    assert np.median(market.equity_log.sum(axis=1)) == pytest.approx(np.log(1.055) / 12 * time)  # scenario target
    bond_target = core.ASSET_MODELS["BOND_FUND"].median_cagr  # 3.5% assumed level, history supplies the shape
    assert np.median(market.asset_log["BOND_FUND"].sum(axis=1)) == pytest.approx(np.log1p(bond_target) / 12 * time)
    hist = core.build_panel_market(panel, 10, scenario="historical", n_paths=3000, stub=0.4)
    assert np.median(hist.asset_log["BOND_FUND"].sum(axis=1)) == pytest.approx(panel.column("BOND_FUND").mean() * time)


def test_a_one_asset_panel_gives_exactly_the_single_series_result():
    returns = RNG.normal(0.006, 0.04, 200)
    labels = [f"{2000 + i // 12}-{i % 12 + 1:02d}" for i in range(200)]
    single = core.build_market(returns, 10, n_paths=300, stub=0.5)
    panel = core.build_panel_market(build_panel({"SP500": (labels, returns)}), 10, n_paths=300, stub=0.5)
    assert np.array_equal(single.equity_log, panel.equity_log) and panel.asset_log == {}


def test_a_holding_with_its_own_history_uses_it_and_says_so():
    labels = [f"{2000 + i // 12}-{i % 12 + 1:02d}" for i in range(240)]
    sp = 0.006 + 0.04 * RNG.standard_normal(240)
    noise = RNG.standard_normal(240)

    def panel_with_bond_vol(vol):
        return build_panel({"SP500": (labels, sp), "BOND_FUND": (labels, 0.003 + vol * noise)})

    spread = lambda r: r.nominal(90)[15] / r.nominal(10)[15]
    calm = core.project(core.build_panel_market(panel_with_bond_vol(0.005), 15, n_paths=3000), "BOND_FUND", 1000)
    wild = core.project(core.build_panel_market(panel_with_bond_vol(0.05), 15, n_paths=3000), "BOND_FUND", 1000)
    assert calm.basis == wild.basis == "own history file" and any("own history" in n for n in calm.notes)
    assert spread(wild) > 1.5 * spread(calm)  # the range follows the file's volatility
    # without a file the holding ignores the data and uses its placeholder, whatever the file would say
    market = core.build_market(sp, 15, n_paths=3000)
    placeholder = core.project(market, "BOND_FUND", 1000)
    assert placeholder.basis.startswith("placeholder")
    assert np.array_equal(placeholder.paths, core.project(core.build_market(sp, 15, n_paths=3000), "BOND_FUND", 1000).paths)
    assert core.project(market, "FIXED_ANNUITY", 1000).basis == "assumed rate"
    assert core.project(market, "EQUITY_ETF", 1000).basis == "S&P 500 history (proxy)"


def test_project_all_methods_uses_a_history_file_for_bootstrap_and_replay(tmp_path):
    labels = [f"{2000 + i // 12}-{i % 12 + 1:02d}" for i in range(300)]
    sp = RNG.normal(0.006, 0.04, 300)
    write_monthly_prices(tmp_path / "BOND_FUND.csv", months=301, drift=0.003, vol=0.01)
    out = core.project_all_methods("BOND_FUND", 1000, 5, log_returns=sp, months=labels, n_paths=300,
                                   last_date=date(2025, 6, 16), history_dir=tmp_path)
    assert out.basis == "own history file" and out.sample["months"] > 200
    assert out.results["replay_history"].basis == "own history file"
    assert out.results["replay_history"].paths.shape[0] > 1  # windows of the file's own months
    assert out.results["bootstrap_base"].basis == "own history file"
    plain = core.project_all_methods("BOND_FUND", 1000, 5, log_returns=sp, months=labels, n_paths=300,
                                     last_date=date(2025, 6, 16), history_dir=tmp_path / "empty")
    assert plain.basis.startswith("placeholder") and plain.sample == {}


def test_an_unusable_history_file_falls_back_to_the_placeholder_and_says_why(tmp_path):
    labels = [f"{2000 + i // 12}-{i % 12 + 1:02d}" for i in range(300)]
    (tmp_path / "BOND_FUND.csv").write_text("Date,Price\n01/30/2000,100\n")
    out = core.project_all_methods("BOND_FUND", 1000, 5, log_returns=RNG.normal(0.006, 0.04, 300), months=labels,
                                   n_paths=100, history_dir=tmp_path)
    assert out.basis.startswith("placeholder") and "not used" in out.skipped["history_file"]
    fixed = core.project_all_methods("FIXED_ANNUITY", 1000, 5, log_returns=RNG.normal(0.006, 0.04, 300), months=labels,
                                     n_paths=100, history_dir=_with_file(tmp_path, "FIXED_ANNUITY"))
    assert "ignored" in fixed.skipped["history_file"]


def _with_file(tmp_path, name):
    write_monthly_prices(tmp_path / f"{name}.csv")
    return tmp_path


def test_portfolios_share_paths_so_current_and_proposed_differ_only_by_their_holdings(tmp_path):
    labels = [f"{2000 + i // 12}-{i % 12 + 1:02d}" for i in range(300)]
    write_monthly_prices(tmp_path / "BOND_FUND.csv", months=301)
    run = core.project_portfolios(
        {"Current": [{"asset_type": "EQUITY_ETF", "amount": 600}, {"asset_type": "BOND_FUND", "amount": 400}],
         "Proposal": [{"asset_type": "EQUITY_ETF", "amount": 600}, {"asset_type": "BOND_FUND", "amount": 400}]},
        5, n_paths=200, log_returns=RNG.normal(0.006, 0.04, 300), months=labels, history_dir=tmp_path)
    (cur, cur_parts), (prop, _) = run.results["Current"], run.results["Proposal"]
    assert np.array_equal(cur.paths, prop.paths)  # identical holdings on identical paths
    assert np.allclose(cur.paths, cur_parts[0].paths + cur_parts[1].paths) and cur.amount == 1000
    assert cur_parts[1].basis == "own history file" and run.sample["months"] > 200


def test_portfolios_reject_empty_input_and_unknown_assets():
    with pytest.raises(ValueError):
        core.project_portfolios({}, 5)
    with pytest.raises(ValueError, match="Unknown asset"):
        core.project_portfolios({"A": [{"asset_type": "STOCKS", "amount": 1}]}, 5)
