"""The page's switch backtest panel, run in a real headless browser against the real server.

A copy of input_page/ is served with one extra script that does what "Run analysis" does (the same API calls, then
renderResults), waits for the switch backtest panel to draw, and writes what it found into the page. The browser's
--dump-dom output is then checked. Skipped when no Chrome or Edge is installed."""
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from server import app as server_app

ROOT = Path(__file__).resolve().parents[1]
BROWSERS = [shutil.which(name) for name in ("chrome", "google-chrome", "chromium", "msedge")] + [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
BROWSER = next((path for path in BROWSERS if path and os.path.isfile(path)), None)
pytestmark = pytest.mark.skipif(BROWSER is None, reason="needs Chrome or Edge for a headless page run")

HARNESS = r"""
<script>
(() => {
  const errors = [];
  window.addEventListener('error', event => errors.push(String(event.message)));
  window.addEventListener('unhandledrejection', event => errors.push(String(event.reason)));
  const done = result => {
    const out = document.createElement('pre');
    out.id = 'harness-result';
    out.textContent = JSON.stringify({ ...result, errors });
    document.body.append(out);
  };
  const waitFor = (label, test, ms = 120000) => new Promise((resolve, reject) => {
    const start = Date.now();
    const tick = () => test() ? resolve() : Date.now() - start > ms ? reject(new Error('Timed out waiting for ' + label)) : setTimeout(tick, 50);
    tick();
  });
  const panelInfo = panel => ({
    title: panel.querySelector('h3')?.textContent,
    text: panel.textContent,
    charts: panel.querySelectorAll('figure.chart').length,
    svgPaths: panel.querySelectorAll('figure.chart svg path').length,
    tables: [...panel.querySelectorAll('table')].filter(table => !table.closest('figure')).length,
    options: panel.querySelectorAll('select option').length
  });
  async function runLikeThePage(payload) {      // runAnalysis() without the form: same calls, same renderResults
    const years = projectionYears(payload.client), inflation = payload.client.inflation_assumption ?? 0.025;
    const compare = compareSettings();
    const switchRun = postJson('/api/switch_backtest', payload).catch(error => ({ error: error.message }));
    const [analysis, portfolioRun, comparison, ...projections] = await Promise.all([
      postJson('/api/analyze', payload),
      postJson('/api/project_portfolios', portfolioRequest(payload, years, inflation)).catch(error => ({ error: error.message })),
      postJson('/api/compare_intake', { ...payload, compare }).catch(error => ({ error: error.message })),
      ...payload.current_holdings.map(holding => postJson('/api/project', withProjectionInputs({
        asset_type: holding.asset_class, amount: holding.current_market_value, years, inflation,
        bad_year_range: compare.bad_year_range, bad_year_probability: compare.bad_year_probability
      }, holding)))
    ]);
    renderResults(payload, analysis, projections, portfolioRun, comparison, switchRun);
    const panel = document.querySelector('#resultsBody .switch-backtest');
    const loading = panel.textContent.includes('Replaying the switch');
    await waitFor('the switch backtest', () => document.querySelector('#resultsBody .switch-backtest h4'));
    return { loading, panel: document.querySelector('#resultsBody .switch-backtest') };
  }
  (async () => {
    const result = {};
    const annuity = await (await fetch('cases/annuity.json')).json();
    let run = await runLikeThePage(annuity);
    result.loadingShownFirst = run.loading;
    result.annuity = panelInfo(run.panel);
    result.insideResults = Boolean(run.panel.closest('.results-part'));
    const select = run.panel.querySelector('select');
    select.value = '1';
    select.dispatchEvent(new Event('change'));
    result.secondOption = panelInfo(document.querySelector('#resultsBody .switch-backtest'));

    const tbill = await (await fetch('cases/tbill.json')).json();
    run = await runLikeThePage(tbill);
    result.tbill = panelInfo(run.panel);

    const sample = await (await fetch('cases/proposal.json')).json();
    applyDraft(draftFromGroup(groupsFromJson(sample)[0], { risk: false, untyped: 0 }));
    document.getElementById('cmpDraws').value = 20;
    await runAnalysis();
    await waitFor('the proposal button', () => !generateProposalButton.disabled);
    const budget = document.querySelector('.withdrawal-card');
    budget.querySelector('button').click();
    await waitFor('the spending results', () => !budget.querySelector('button').disabled);
    result.withdrawal = budget.textContent;
    proposalOption.value = '1';
    const download = new Promise(resolve => {
      document.addEventListener('click', async event => {
        const link = event.target.closest('a[download]');
        if (!link) return;
        event.preventDefault();
        const pdf = await fetch(link.href);
        resolve({ filename: link.download, type: pdf.headers.get('content-type'),
          header: (await pdf.text()).slice(0, 5) });
      });
    });
    generateProposalButton.click();
    result.download = await download;
    const label = document.querySelector('[name="persona_name"]');
    label.value += ' (edited)';
    label.dispatchEvent(new Event('input', { bubbles: true }));
    result.staleBlocked = generateProposalButton.disabled;

    const box = document.createElement('div');
    renderSwitchBacktest(box, { error: 'h1 (MUTUAL_FUND) needs a fund ticker to replay its history' }, {});
    result.error = box.textContent;
    renderSwitchBacktest(box, { options: [] }, {});
    result.empty = box.textContent;
    const commodityCase = {
      ...await (await fetch('cases/tbill.json')).json(),
      current_holdings: [{ holding_id: 'metal', asset_class: 'COMMODITY', commodity: 'GOLD', current_market_value: 10000 }],
      proposed_options: [{ option_id: 'pi1', option_name: 'Silver instead of gold',
        holdings: [{ replaces: 'metal', asset_class: 'COMMODITY', commodity: 'SILVER', proposed_value: 10000 }] }]
    };
    applyDraft(draftFromGroup(groupsFromJson(commodityCase)[0], { risk: false, untyped: 0 }));
    const currentCommodity = holdings.querySelector('[name="commodity"]');
    const proposedCommodity = proposed.querySelector('[name="commodity"]');
    result.commodityPicker = {
      visible: !currentCommodity.closest('label').hidden,
      required: currentCommodity.required && proposedCommodity.required,
      choices: currentCommodity.options.length - 1,
      current: collectInputs().current_holdings[0].commodity,
      proposed: collectInputs().proposed_options[0].holdings[0].commodity
    };
    await runAnalysis();
    result.commodityResults = document.getElementById('resultsBody').textContent;
    done(result);
  })().catch(error => done({ failed: String(error && error.stack || error) }));
})();
</script>
"""

INTAKE_TBILL = {
    "client": {"persona_id": "TB1", "persona_name": "T-bills and the Dow", "current_age": 50, "retirement_age": 60, "eval_ages": [60, 70, 80, 90], "risk_tolerance": 5,
               "state_code": "CA", "filing_status": "SINGLE", "current_earned_income": 120000,
               "other_retire_income": 20000, "annual_income_need": 40000, "min_liquidity_buffer": 20000,
               "withdrawal_rate_rule": 0.04, "inflation_assumption": 0.025},
    "current_holdings": [
        {"holding_id": "h1", "asset_class": "TREASURY", "current_market_value": 60000, "cost_basis": 60000,
         "ticker": None, "industry": None, "stock_size": None, "confirmed_us_common_stock": None},
        {"holding_id": "h2", "asset_class": "DJIA_INDEX", "current_market_value": 40000, "cost_basis": 30000,
         "ticker": None, "industry": None, "stock_size": None, "confirmed_us_common_stock": None}],
    "proposed_options": [{"option_id": "pi1", "option_name": "Bills into the S&P 500", "holdings": [
        {"replaces": "h1", "asset_class": "SP500_INDEX", "proposed_value": 60000, "ticker": None}]}]}


@pytest.fixture
def page_server(tmp_path, monkeypatch):
    web = tmp_path / "web"
    shutil.copytree(ROOT / "input_page", web, ignore=shutil.ignore_patterns("tested_csv"))
    html = (web / "index.html").read_text(encoding="utf-8")
    (web / "harness.html").write_text(html.replace("</body>", HARNESS + "</body>"), encoding="utf-8")
    (web / "cases").mkdir()
    shutil.copy(ROOT / "backtest" / "Annuities" / "annuity_case.json", web / "cases" / "annuity.json")
    shutil.copy(ROOT / "data" / "sample_inputs" / "p102_mid_career.json", web / "cases" / "proposal.json")
    (web / "cases" / "tbill.json").write_text(json.dumps(INTAKE_TBILL), encoding="utf-8")
    monkeypatch.setattr(server_app, "WEB_DIR", web)
    server = server_app.make_server("127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], tmp_path
    server.shutdown()
    server.server_close()


def run_page(port, profile):
    out = subprocess.run([BROWSER, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                          f"--user-data-dir={profile}", "--virtual-time-budget=360000", "--dump-dom",
                          f"http://127.0.0.1:{port}/harness.html"],
                         capture_output=True, text=True, encoding="utf-8", timeout=300)
    marker = '<pre id="harness-result">'
    assert marker in out.stdout, (out.stdout[-2000:], out.stderr[-2000:])
    text = out.stdout.split(marker, 1)[1].split("</pre>", 1)[0]
    return json.loads(text.replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))


def test_the_page_draws_the_switch_backtest_panel(page_server):
    port, tmp_path = page_server
    result = run_page(port, tmp_path / "profile")
    assert "failed" not in result, result.get("failed")
    assert result["errors"] == []

    assert result["download"] == {"filename": "client-proposal-P102.pdf", "type": "application/pdf", "header": "%PDF-"}
    assert "Entered spending" in result["withdrawal"] and "Funds spending through 90" in result["withdrawal"]
    assert result["staleBlocked"]

    annuity = result["annuity"]
    assert result["loadingShownFirst"] and result["insideResults"]
    assert annuity["title"].startswith("Switch backtest")
    assert annuity["charts"] == 2 and annuity["svgPaths"] > 0  # yearly and monthly after-tax lines
    assert annuity["tables"] == 4  # holdings, yearly summary, later switch, monthly summary
    assert annuity["options"] == 2
    assert "new purchase" in annuity["text"] and "Move the Nas-new1" not in annuity["text"]
    for text in ("Nasdaq Composite price index", "Russell 2000 price index", "at 0 of 10 year ends",
                 "Switching paid off for", "dividends are not included"):
        assert text in annuity["text"]
    assert "at 10 of 10 year ends" in result["secondOption"]["text"]  # the proposal picker redraws the panel

    tbill = result["tbill"]
    assert "T-bill yield (DGS1)" in tbill["text"] and "T-bill projection model check" in tbill["text"]
    assert tbill["tables"] == 6 and tbill["options"] == 0  # + the model's two tables; one proposal, no picker

    assert "could not run: h1 (MUTUAL_FUND) needs a fund ticker" in result["error"]
    assert "Add a proposal" in result["empty"]
    assert result["commodityPicker"] == {"visible": True, "required": True, "choices": 17,
                                         "current": "GOLD", "proposed": "SILVER"}
    assert "World Bank Pink Sheet" in result["commodityResults"]
    for label in ("Gold · 10Y", "Silver · 10Y"):
        assert label in result["commodityResults"]
    for label in ("Whole portfolio, current vs proposals", "World Bank Pink Sheet (GOLD, price only)",
                  "World Bank Pink Sheet (SILVER, price only)", "Simulated median"):
        assert label in result["commodityResults"]
    assert "Projection unavailable" not in result["commodityResults"]
