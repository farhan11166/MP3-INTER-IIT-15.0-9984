import numpy as np
import pytest

from core import stock_proxy as sp
from core.asset_projection import build_market, project
from server import service


def synthetic(beta=1.4, alpha=0.002, n=400, seed=3):
    rng = np.random.default_rng(seed)
    mkt = rng.normal(0.008, 0.045, n)
    ind = alpha + beta * mkt + rng.normal(0, 0.01, n)
    months = [f"{1980 + i // 12}-{i % 12 + 1:02d}" for i in range(n)]
    ret = np.column_stack([ind, rng.normal(0.01, 0.05, n)])
    return sp.Universe(months, ["Foo ", "Bar"], ret, mkt)


def test_normalise_ticker_writes_share_classes_the_sec_way():
    assert sp.normalise_ticker(" brk.b ") == "BRK-B"
    assert sp.normalise_ticker("BF/B") == "BF-B"
    assert sp.normalise_ticker("") == ""


def test_resolve_statuses():
    assert sp.resolve("aapl").industry_tag == "Hardw" and sp.resolve("AAPL").usable
    assert sp.resolve("brk.b").industry_tag == "Insur"
    assert sp.resolve("SPY").status == "no_sic"
    assert sp.resolve("ZZZZ9").status == "not_found"
    assert sp.resolve("").status == "not_found"


def test_derived_market_matches_the_known_french_market_return():
    u = sp.load_universe()
    # Fama-French Mkt-RF for 2008-10 was -17.23%; with RF about 0.08% the total market return is about -17.2%
    assert u.market[u.months.index("2008-10")] == pytest.approx(-0.172, abs=0.004)
    assert u.months[0] == "1926-07" and len(u.months) == len(u.market)


def test_regression_recovers_known_loadings():
    fit = sp.fit_industry("Foo", synthetic(), factors=None)
    assert fit.beta_market == pytest.approx(1.4, abs=0.05)
    assert fit.alpha_monthly == pytest.approx(0.002, abs=0.002)
    assert fit.n == sp.WINDOW_MONTHS and fit.r2 > 0.9 and not fit.excess


def test_three_factor_file_is_read_and_used(tmp_path):
    u = synthetic(n=300)
    rng = np.random.default_rng(5)
    mkt, smb, hml = u.market * 100, rng.normal(0.2, 2, 300), rng.normal(0.3, 2.5, 300)
    rf = np.full(300, 0.3)
    ind = rf + 0.1 + 1.2 * mkt + 0.5 * smb - 0.3 * hml + rng.normal(0, 0.3, 300)
    ret = np.column_stack([ind / 100 + 0.0 + 0, ind / 100])
    u = sp.Universe(u.months, u.columns, ret, u.market)
    path = tmp_path / "f.csv"
    rows = ["This file was created by CMPT_ME_BEME_RETS using the 202609 CRSP database.", "",
            ",Mkt-RF,SMB,HML,RF"] + [f"{m[:4]}{m[5:]},{a:.4f},{b:.4f},{c:.4f},{d}" for m, a, b, c, d in
                                    zip(u.months, mkt, smb, hml, rf)] + ["", " Annual Factors", ",Mkt-RF,SMB,HML,RF",
                                                                         "1980,12.0,3.0,1.0,5.0"]
    path.write_text("\n".join(rows))
    factors = sp.load_factors(path)
    assert len(factors["months"]) == 300  # the annual table is not mixed in
    fit = sp.fit_industry("Foo", u, factors)
    assert fit.factors == ("Mkt-RF", "SMB", "HML") and fit.excess
    # the industry return included RF already, so subtracting it leaves the loadings intact
    assert fit.betas["Mkt-RF"] == pytest.approx(1.2, abs=0.05)
    assert fit.betas["SMB"] == pytest.approx(0.5, abs=0.05)
    assert fit.betas["HML"] == pytest.approx(-0.3, abs=0.05)
    assert set(fit.factor_means) == {"SMB", "HML"}


def proxy_for(beta=1.4, alpha=0.002, **kw):
    fit = sp.fit_industry("Foo", synthetic(beta, alpha), factors=None)
    return sp.StockProxy(sp.Resolution("FOO", "mapped", industry_tag="Foo"), fit, **kw)


def test_blend_schedule_is_one_then_straight_down_to_zero():
    p = proxy_for()
    lam = p.blend(np.array([1, 60, 90, 120, 200]))
    assert lam.tolist() == [1.0, 1.0, 0.5, 0.0, 0.0]


def test_after_the_merge_the_stock_is_exactly_the_s_and_p_and_alpha_is_gone():
    p = proxy_for(concentration_vol=0.0)
    p = sp.StockProxy(p.resolution, sp.Fit(**{**p.fit.__dict__, "resid_vol_monthly": 0.0}), 0.0)
    w = np.ones(180)
    eq = np.random.default_rng(1).normal(0.005, 0.04, (50, 180))
    out = sp.stock_log_steps(p, eq, w, 0.005, 0.035, None)
    assert np.allclose(out[:, 125:], eq[:, 125:])  # months 125+ are beyond the merge window
    assert not np.allclose(out[:, :50], eq[:, :50])
    # inside the explicit period the market deviation is scaled by beta
    dev = (out - eq)[:, 0] - (out - eq)[:, 0].mean()
    assert np.allclose(dev, (p.fit.beta_market - 1) * (eq[:, 0] - eq[:, 0].mean()))


def test_concentration_noise_persists_after_the_merge():
    p = proxy_for(concentration_vol=0.30)
    eq = np.zeros((4000, 180))
    out = sp.stock_log_steps(p, eq, np.ones(180), 0.0, 0.035, np.random.default_rng(2))
    late = out[:, 150:].std()
    assert late == pytest.approx(np.sqrt(p.fit.resid_vol_monthly ** 2 + 0.30 ** 2 / 12), rel=0.05)
    assert abs(out[:, 150:].mean()) < 0.002  # noise is centred: it does not move the median


def test_project_uses_the_industry_and_falls_back_for_unknown_tickers():
    m = build_market(np.random.default_rng(1).normal(0.007, 0.04, 400), 10, n_paths=400)
    mapped = project(m, "INDIVIDUAL_STOCK", 1000, ticker="XOM")
    assert mapped.basis.startswith("industry proxy: Oil")
    assert "XOM" in mapped.notes[0] and "merged into the S&P 500" in mapped.notes[0]
    bad = project(m, "INDIVIDUAL_STOCK", 1000, ticker="ZZZZ9")
    assert bad.basis.startswith("placeholder") and "not_found" in bad.notes[0]
    none = project(m, "INDIVIDUAL_STOCK", 1000)
    assert none.basis.startswith("placeholder")
    other = project(m, "EQUITY_ETF", 1000, ticker="XOM")  # ticker only matters for individual stocks
    assert other.basis.startswith("S&P")
    # wider than the S&P because of the concentration volatility
    assert mapped.paths[:, -1].std() > project(m, "EQUITY_ETF", 1000).paths[:, -1].std()


def test_service_lookup_reports_status_and_regression():
    ok = service.stock_lookup({"ticker": "jpm"})
    assert ok["status"] == "mapped" and ok["industry"] == "Banks"
    assert ok["proxy"]["regression"]["months"] == sp.WINDOW_MONTHS
    assert service.stock_lookup({"ticker": "SPY"})["status"] == "no_sic"
    with pytest.raises(ValueError):
        service.stock_lookup({})


def test_industry_prices_are_a_weekday_index_matching_month_ends():
    from datetime import date
    prices, tag = sp.industry_prices("XOM", date(2014, 12, 31), date(2020, 12, 31))
    days = sorted(prices)
    assert tag == "Oil" and prices[days[0]] == 1.0 and all(d.weekday() < 5 for d in days)
    u = sp.load_universe()
    i, j = u.months.index("2015-01"), u.months.index("2020-12")
    col = [c.strip() for c in u.columns].index("Oil")
    growth = np.prod(1 + u.returns[i:j + 1, col])  # Jan 2015 through Dec 2020
    assert prices[date(2020, 12, 31)] / prices[date(2014, 12, 31)] == pytest.approx(growth, rel=1e-9)
    assert sp.industry_prices("ZZZZ9", date(2015, 1, 1), date(2020, 12, 31)) is None
    assert max(sp.industry_prices("AAPL", date(2025, 1, 1), date(2030, 1, 1))[0]) <= date(2026, 9, 30)


def test_backtest_uses_the_industry_for_a_mapped_stock_and_the_old_path_otherwise():
    from datetime import date
    from backtest.market_data import MarketData
    market = MarketData(offline=True)
    mapped = market.series("INDIVIDUAL_STOCK", date(2016, 1, 4), date(2020, 1, 3), ticker="AAPL")
    assert mapped.source.startswith("industry:Hardw")
    other = market.series("INDIVIDUAL_STOCK", date(2016, 1, 4), date(2020, 1, 3), ticker="ZZZZ9")
    assert not other.source.startswith("industry:")
    etf = market.series("EQUITY_ETF", date(2016, 1, 4), date(2020, 1, 3), ticker="AAPL")
    assert not etf.source.startswith("industry:")


def test_retirement_growth_for_a_stock_matches_the_projection_charts():
    from backtest.engine import Holding, _forward_cagr
    from core.asset_projection import project_portfolios, stock_forward_cagr
    assert _forward_cagr(Holding("EQUITY_ETF", 1000, ticker="AAPL")) is None
    assert _forward_cagr(Holding("INDIVIDUAL_STOCK", 1000)) is None
    assert _forward_cagr(Holding("INDIVIDUAL_STOCK", 1000, ticker="ZZZZ9")) is None
    run = project_portfolios({"x": [{"asset_type": "INDIVIDUAL_STOCK", "amount": 1, "ticker": "AAPL"}]}, 20, n_paths=3000)
    chart = run.results["x"][0]
    chart_cagr = np.median(chart.paths[:, -1]) ** (1 / chart.elapsed[-1]) - 1
    assert stock_forward_cagr("AAPL") == pytest.approx(chart_cagr, abs=0.005)


def test_alpha_is_stored_but_only_used_at_its_weight():
    zero = np.zeros((1, 60))
    base = proxy_for(alpha=0.01, concentration_vol=0.0)
    quiet = sp.StockProxy(base.resolution, sp.Fit(**{**base.fit.__dict__, "resid_vol_monthly": 0.0}), 0.0)
    off = sp.stock_log_steps(quiet, zero, np.ones(60), 0.0, 0.0, None)
    full = sp.stock_log_steps(sp.StockProxy(quiet.resolution, quiet.fit, 0.0, alpha_weight=1.0), zero,
                              np.ones(60), 0.0, 0.0, None)
    assert quiet.alpha_weight == sp.ALPHA_WEIGHT == 0.0 and quiet.fit.alpha_monthly > 0.005
    assert np.allclose(off, 0.0)  # default: stored alpha does not move the forecast
    assert full[0, 0] == pytest.approx(quiet.fit.alpha_monthly)  # weight 1 brings it back
    assert quiet.describe()["alpha_weight"] == 0.0


def test_advisor_industry_rescues_an_unmapped_ticker_and_wins_over_the_map():
    assert sp.resolve("SPY").status == "no_sic"
    manual = sp.resolve_with("SPY", "drugs")  # case-insensitive
    assert manual.usable and manual.status == "manual" and manual.industry_tag == "Drugs"
    assert manual.csv_column == "Drugs"
    assert sp.resolve_with("AAPL", "Oil").industry_tag == "Oil"  # an explicit pick wins
    assert sp.resolve_with("AAPL").industry_tag == "Hardw"
    assert sp.resolve_with(None, "Banks").usable  # no ticker at all
    with pytest.raises(ValueError, match="unknown industry"):
        sp.resolve_with("SPY", "Nonsense")
    assert [t for t, _ in sp.industry_choices()][:3] == ["Agric", "Food", "Soda"] and len(sp.industry_choices()) == 49


def test_size_sets_concentration_volatility_and_rejects_bad_values():
    assert sp.build_proxy("XOM").concentration_vol == sp.SIZE_VOL["large"] == 0.20
    assert sp.build_proxy("XOM", size="small").concentration_vol == 0.40
    assert sp.build_proxy("SPY", industry="Drugs", size="mid").concentration_vol == 0.30
    with pytest.raises(ValueError, match="size"):
        sp.build_proxy("XOM", size="huge")
    with pytest.raises(ValueError, match="no_sic"):
        sp.build_proxy("SPY")


def test_projection_uses_the_picked_industry_and_a_small_company_has_a_wider_range():
    m = build_market(np.random.default_rng(1).normal(0.007, 0.04, 400), 10, n_paths=1500)
    placeholder = project(m, "INDIVIDUAL_STOCK", 1000, ticker="SPY")
    picked = project(m, "INDIVIDUAL_STOCK", 1000, ticker="SPY", industry="Drugs")
    assert placeholder.basis.startswith("placeholder") and picked.basis.startswith("industry proxy: Drugs")
    assert "industry chosen by the advisor" in picked.notes[0]
    small = project(m, "INDIVIDUAL_STOCK", 1000, ticker="SPY", industry="Drugs", size="small")
    assert "small company" in small.notes[0] and "40%" in small.notes[0]
    assert np.log(small.paths[:, -1]).std() > np.log(picked.paths[:, -1]).std() * 1.3
    assert np.median(small.paths[:, -1]) == pytest.approx(np.median(picked.paths[:, -1]), rel=0.15)  # centred noise


def test_backtest_and_analyze_follow_the_picked_industry():
    import json
    from datetime import date
    from backtest.engine import Holding, _forward_cagr
    from backtest.market_data import MarketData
    s = MarketData(offline=True).series("INDIVIDUAL_STOCK", date(2016, 1, 4), date(2020, 1, 3), ticker="SPY", industry="Drugs")
    assert s.source.startswith("industry:Drugs")
    assert _forward_cagr(Holding("INDIVIDUAL_STOCK", 1000, ticker="SPY", industry="Drugs")) is not None
    assert _forward_cagr(Holding("INDIVIDUAL_STOCK", 1000, ticker="SPY")) is None
    data = json.load(open("data/sample_inputs/p102_mid_career.json"))
    data["current_holdings"][0].update(asset_class="INDIVIDUAL_STOCK", ticker="SPY", industry="Drugs")
    out = service.analyze(data)
    assert out["status"] == "incomplete"
    assert any(issue["code"] == "different_return_basis" for issue in out["holdings"])

    for holding in data["current_holdings"] + [
        holding for option in data["proposed_options"] for holding in option["holdings"]
    ]:
        holding.update(asset_class="INDIVIDUAL_STOCK", ticker="SPY", industry="Drugs")
    out = service.analyze(data)
    assert out["status"] == "ok"
    assert any("French Data Library" in row["current_price_source"] for row in out["decisions"])
    assert any(row["reason"] == "industry_proxy_history" for row in out["decisions"])


def test_service_exposes_industries_and_sizes_and_passes_the_choices_through():
    out = service.industries({})
    assert len(out["industries"]) == 49 and out["sizes"] == {"large": 0.2, "mid": 0.3, "small": 0.4}
    run = service.project_portfolios({"years": 10, "portfolios": [{"name": "x", "holdings": [
        {"asset_type": "INDIVIDUAL_STOCK", "amount": 1000, "ticker": "SPY", "industry": "Drugs", "size": "small"}]}]})
    holding = run["portfolios"][0]["holdings"][0]
    assert holding["basis"].startswith("industry proxy: Drugs") and "small company" in " ".join(holding["notes"])
    bad = service.project_portfolios({"years": 10, "portfolios": [{"name": "x", "holdings": [
        {"asset_type": "INDIVIDUAL_STOCK", "amount": 1, "industry": "Nope"}]}]})  # falls back, like an unmapped ticker
    assert bad["portfolios"][0]["holdings"][0]["basis"].startswith("placeholder")
