'use strict';
/*
 * ui.js: display layer for the input page. It reads what app.js puts on the page and draws extra views.
 * It never creates form inputs, never changes a field's value, and never touches the export or the analysis.
 * Every element it adds carries data-ux, so its own changes are ignored by its observers.
 *
 *  1. Step strip: locked / done / current, plus a check mark once a step's fields are complete.
 *  2. Status toast: confirmations fade, problems stay; a clear hint when the backend is not running.
 *  3. Header figures: whole-dollar copies of the totals that count up, and a short difference line
 *     ("+$11,235 vs current"). app.js's exact text stays for screen readers and shows as the tooltip.
 *  4. Money fields: a formatted view with thousands separators, hidden while the field is being edited.
 *     Percent fields get .pct-on on their label once filled (the "%" marker), and long sentences in results
 *     tables get data-long so they wrap. Both are attributes on display elements, never on form fields.
 *  5. Current holdings: weight of each holding in the portfolio (bar and %).
 *  6. Proposal rows: "from" line (type, ID, amount today) and a tag (Retained / Changed / Sold / New) with the dollar change.
 *  7. Proposal turnover: rows changed, amount sold, amount bought, net change.
 *  8. Hero preview: current vs proposed allocation by asset family, drawn on one scale.
 *  9. Results: the verdict sentence in two tones, and a scorecard with the recommended strategy's key figures
 *     next to the current portfolio's, plus Print report.
 *     New results get a staged reveal and count-up figures (both skipped with reduced motion).
 * 10. Ctrl/Cmd + Enter runs the analysis.
 * 11. Layout helpers: header height for the sticky step tracker, progress bar, hero buttons.
 * 12. Risk score control: ten buttons under the risk input. A click puts the number in the input and fires
 *     the same input/change events typing would, so app.js sees an ordinary edit. The input stays the keyboard path.
 * 13. Friendlier validation text under fields the browser marks invalid (the browser's own check still runs).
 */
(function () {
  const $ = id => document.getElementById(id);
  const form = $('clientForm');
  const holdings = $('holdings');
  const proposed = $('proposed');
  const proposedSection = $('proposedSection');
  const resultsSection = $('resultsSection');
  const resultsBody = $('resultsBody');

  const dollars = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 });
  const grouped = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });
  const MINUS = '−';
  const signed = value => (value > 0 ? '+' : value < 0 ? MINUS : '') + dollars.format(Math.abs(value));
  const num = value => {
    if (value === null || value === undefined || String(value).trim() === '') return null;
    const n = Number(value);
    return Number.isFinite(n) ? n : null;
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    node.dataset.ux = '';
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  const put = (node, text) => { if (node.textContent !== text) node.textContent = text; };
  const attr = (node, name, value) => { if (node.getAttribute(name) !== value) node.setAttribute(name, value); };
  const style = (node, prop, value) => { if (node.style.getPropertyValue(prop) !== value) node.style.setProperty(prop, value); };
  const NS = 'http://www.w3.org/2000/svg';
  const svgEl = (tag, attrs) => { const n = document.createElementNS(NS, tag); Object.entries(attrs || {}).forEach(([k, v]) => n.setAttribute(k, v)); return n; };
  const ours = node => {
    const element = node && (node.nodeType === 1 ? node : node.parentElement);
    return Boolean(element && element.closest('[data-ux]'));
  };

  /* Asset families: display grouping only (colours and legend), keyed by app.js asset_class values. */
  const FAMILIES = [
    { key: 'eq', name: 'Equities', types: ['SP500_INDEX', 'DJIA_INDEX', 'NASDAQ_INDEX', 'RUSSELL2000_INDEX', 'MUTUAL_FUND', 'ETF', 'INDIVIDUAL_STOCK', 'EQUITY_MUTUAL_FUND', 'EQUITY_ETF', 'TARGET_DATE_FUND'] },
    { key: 'bd', name: 'Bonds', types: ['BOND_FUND', 'TREASURY', 'CORPORATE_BOND', 'MUNICIPAL_BOND'] },
    { key: 'an', name: 'Annuities', types: ['FIXED_ANNUITY', 'VARIABLE_ANNUITY', 'INDEXED_ANNUITY'] },
    { key: 'cs', name: 'Cash & CDs', types: ['MONEY_MARKET', 'CD'] },
    { key: 're', name: 'Real estate', types: ['REIT', 'REAL_ESTATE'] },
    { key: 'al', name: 'Alternatives', types: ['CRYPTO', 'GOLD_COMMODITIES', 'COMMODITY'] },
    { key: 'ot', name: 'Other', types: ['OTHER', ''] }
  ];
  const familyOf = type => (FAMILIES.find(family => family.types.includes(type)) || FAMILIES[FAMILIES.length - 1]).key;
  // Compact names where space is tight (the header strip, the transition map): the ticker if there is one, else these.
  const SHORT = {
    MUTUAL_FUND: 'Mutual fund', ETF: 'ETF', INDIVIDUAL_STOCK: 'Stock', CRYPTO: 'Crypto', COMMODITY: 'Commodity',
    MONEY_MARKET: 'Money market', REIT: 'REIT', FIXED_ANNUITY: 'Fixed annuity', INDEXED_ANNUITY: 'Index annuity',
    SP500_INDEX: 'S&P 500 index', DJIA_INDEX: 'Dow Jones index', NASDAQ_INDEX: 'Nasdaq index', RUSSELL2000_INDEX: 'Russell 2000',
    BOND_FUND: 'Bond fund', MUNICIPAL_BOND: 'Muni bond', CD: 'CD', GOLD_COMMODITIES: 'Gold', VARIABLE_ANNUITY: 'Variable annuity',
    CORPORATE_BOND: 'Corporate bond', OTHER: 'Other'
  };
  const shortName = item => item.ticker || SHORT[item.type] || item.label;

  /* ---------- reading the page ---------- */
  const field = (row, name) => row.querySelector('[name="' + name + '"]');
  const value = (row, name) => { const node = field(row, name); return node ? node.value.trim() : ''; };
  const typeLabel = (row) => {
    const select = field(row, 'asset_class');
    if (!select || !select.value) return 'Type not chosen';
    const text = select.selectedOptions[0] ? select.selectedOptions[0].text : select.value;
    return text.replace(/\s*\(no history source yet\)$/, '');
  };
  // ticker only counts where the type takes one (app.js hides and clears it for the others)
  const tickerOf = row => {
    if (value(row, 'asset_class') === 'COMMODITY') return value(row, 'commodity');
    const node = field(row, 'ticker');
    const label = node && node.closest('label');
    return node && !(label && label.hidden) ? node.value.trim().toUpperCase() : '';
  };

  function readCurrent() {
    const rows = Array.from(holdings.children).map(row => ({
      row, id: value(row, 'holding_id'), type: value(row, 'asset_class'), ticker: tickerOf(row), label: typeLabel(row), amount: num(value(row, 'current_market_value')),
      fee: num(value(row, 'advisory_fee'))
    }));
    const total = rows.reduce((sum, item) => sum + (item.amount || 0), 0);
    return { rows, total, byId: new Map(rows.map(item => [item.id, item])) };
  }

  const panels = () => Array.from(proposed.children).filter(node => node.classList.contains('pi-option'));
  const activePanel = () => panels().find(panel => !panel.hidden) || null;
  function proposalName(panel) {
    const input = panel.querySelector('.pi-option-head input');
    if (input && (input.value.trim() || input.placeholder)) return input.value.trim() || input.placeholder;
    const tab = document.querySelector('#piTabs .pi-tab.active');
    return tab ? tab.textContent.trim() : 'Proposal';
  }

  function readProposal(panel, current) {
    const container = panel.querySelector('.pi-rows');
    const rows = container ? Array.from(container.children) : [];
    let total = 0; let sold = 0; let bought = 0; let changed = 0;
    const items = rows.map(row => {
      const id = value(row, 'replaces');
      const type = value(row, 'asset_class');
      const ticker = tickerOf(row);
      const amount = num(value(row, 'proposed_value'));
      const was = id ? current.byId.get(id) || null : null;
      const switched = Boolean(was) && (was.type !== type || was.ticker !== ticker);   // a new type or a new fund/stock
      total += amount || 0;
      let diff = 'new';
      if (id) {
        // a blank proposal fee keeps the current one (as app.js does), so only an entered, different fee is a change
        const fee = num(value(row, 'advisory_fee'));
        const feeChanged = Boolean(was) && !switched && fee !== null && fee !== was.fee;
        if (amount === 0) diff = 'sold';
        else if (was && !switched && was.amount === amount) diff = feeChanged ? 'fee' : 'same';
        else if (switched) diff = 'switched';
        else diff = was && amount !== null && was.amount !== null && amount > was.amount ? 'up' : 'down';
      }
      if (diff !== 'same') changed += 1;
      const before = was && was.amount !== null ? was.amount : 0;
      const after = amount || 0;
      if (!was) bought += after;
      else if (switched) { sold += before; bought += after; }       // a switch sells the old holding and buys the new one
      else if (after > before) bought += after - before;
      else sold += before - after;
      return { row, id, type, ticker, label: typeLabel(row), amount, was, diff };
    });
    return { panel, name: proposalName(panel), items, total, sold, bought, changed };
  }

  /* ---------- 1. step strip ---------- */
  const stepLinks = Array.from(document.querySelectorAll('#steps a[data-step]'));
  const stepSections = stepLinks.map(link => $(link.dataset.step));
  // validity.valid, not checkValidity(): checkValidity() fires an "invalid" event, which made section 13 show
  // "Needed before you can continue." on an empty page before anyone had typed. Real errors still appear when
  // app.js runs reportValidity() (Continue, Export, Run analysis).
  const valid = node => node.validity.valid;
  function complete(section) {
    if (!section || section.hidden) return false;
    const inputs = Array.from(section.querySelectorAll('input, select')).filter(node => node.type !== 'file');
    switch (section.id) {
      case 's-client': return inputs.length > 0 && inputs.every(valid);
      case 's-income': return inputs.some(node => node.value.trim() !== '') && inputs.every(valid);
      case 'holdingsSection': return holdings.children.length > 0 && inputs.every(valid);
      case 'proposedSection': return panels().length > 0 && inputs.every(valid);
      case 'resultsSection': return $('resultsStale').hidden;
      default: return false;
    }
  }
  function updateSteps() {
    const line = Math.max(160, window.innerHeight * 0.4);
    let current = 0;
    stepSections.forEach((section, index) => {
      if (section && !section.hidden && section.getBoundingClientRect().top - line <= 0) current = index;
    });
    if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4) {
      for (let i = stepSections.length - 1; i >= 0; i -= 1) if (stepSections[i] && !stepSections[i].hidden) { current = i; break; }
    }
    stepLinks.forEach((link, index) => {
      const section = stepSections[index];
      const locked = !section || section.hidden;
      link.classList.toggle('locked', locked);
      link.classList.toggle('current', !locked && index === current);
      link.classList.toggle('done', !locked && index < current);
      link.classList.toggle('ok', !locked && complete(section));
      if (locked) attr(link, 'aria-disabled', 'true'); else link.removeAttribute('aria-disabled');
      if (!locked && index === current) attr(link, 'aria-current', 'step'); else link.removeAttribute('aria-current');
    });
  }

  /* ---------- 2. status toast ----------
   * app.js writes plain sentences into #status, the polite live region screen readers hear; it stays in the page,
   * visually hidden. What the eye sees is a card built here (aria-hidden): an icon, the message and, while an analysis
   * runs, one line per check the page asked the server for (read from the requests themselves), each ticking off as
   * its answer arrives, with a ring for how many are done. Display only. */
  const status = $('status');
  const PROBLEM = /could not|failed|add at least|need an|continue to current|no client data/i;
  const RUN_STEPS = {
    analyze: 'Backtest on market history', project_portfolios: 'Projections', withdrawal_intake: 'Will the money last',
    compare_intake: 'After-tax comparison', score_intake: 'Scores', recommend_intake: 'Verdict and suggestions',
    roth_intake: 'Roth conversion', switch_backtest: 'Switch replay'
  };
  const STEP_ORDER = Object.keys(RUN_STEPS);
  let run = null;            // { steps: [{ key, state, t0, t1 }], t0 }
  let hideTimer = 0;
  let dismissed = false;
  const toast = el('div', 'toast');
  toast.setAttribute('aria-hidden', 'true');
  toast.hidden = true;
  const R = 15, C = 2 * Math.PI * R;
  const ring = svgEl('svg', { viewBox: '0 0 36 36', class: 'ts-ring', 'aria-hidden': 'true', focusable: 'false' });
  ring.append(svgEl('circle', { cx: 18, cy: 18, r: R, class: 'ts-track' }), svgEl('circle', { cx: 18, cy: 18, r: R, class: 'ts-arc', 'stroke-dasharray': C.toFixed(2), 'stroke-dashoffset': C.toFixed(2), transform: 'rotate(-90 18 18)' }));
  const icon = el('span', 'ts-ic');
  const iconText = el('b', 'ts-n', '');
  icon.append(ring, iconText);
  const title = el('b', 'ts-title', '');
  const sub = el('span', 'ts-sub', '');
  const words = el('div', 'ts-text');
  words.append(title, sub);
  const close = el('span', 'ts-x');
  const head = el('div', 'ts-head');
  head.append(icon, words, close);
  const list = el('ol', 'ts-steps');
  toast.append(head, list);
  document.body.append(toast);

  const secs = ms => (ms / 1000 < 10 ? (ms / 1000).toFixed(1) : Math.round(ms / 1000)) + 's';
  function split(text) {
    // a short lead clause becomes the title and the rest the line under it: "Analysis failed: …", "Projections are
    // ready; the backtest …", "Client inputs exported. Percentages …"
    const t = text.replace(/[.…]+$/, '').trim();
    const m = /^(.{6,56}?)(?:: |; |\. )(.+)$/.exec(t);
    if (!m) return [t, ''];
    const rest = m[2].charAt(0).toUpperCase() + m[2].slice(1);
    return [m[1], /[.!?…]$/.test(rest) ? rest : rest + '.'];
  }
  function render() {
    const text = status.textContent.trim();
    const steps = run ? run.steps : [];
    const pending = steps.filter(x => x.state === 'run').length;
    const busy = pending > 0;
    const problem = PROBLEM.test(text);
    // "ready, but one part could not run" is a partial success: amber, not the red of a failed request
    const partial = problem && /ready/i.test(text);
    const state = busy ? 'busy' : partial ? 'warn' : problem ? 'alert' : steps.length && run.fresh ? 'ok' : 'info';
    if (toast.dataset.state !== state) toast.dataset.state = state;
    const done = steps.length - pending, failed = steps.filter(x => x.state === 'fail').length;
    let head1, head2;
    if (state === 'busy') {
      head1 = /^running analysis/i.test(text) || !text ? 'Running analysis' : /looking for one/i.test(text) ? 'Finding a proposal to test' : 'Main results ready';
      head2 = /looking for one/i.test(text) ? 'No proposal was given, so the tool looks for one to suggest' : done + ' of ' + steps.length + ' checks done';
    } else if (state === 'ok' || state === 'warn') {
      [head1, head2] = split(text || 'Analysis complete');
      head2 = head2 || (steps.length + ' checks in ' + secs(Math.max(...steps.map(x => x.t1)) - run.t0) + (failed ? ' · ' + failed + ' could not run' : ''));
    } else {
      [head1, head2] = split(text);
    }
    put(title, head1);
    put(sub, head2);
    sub.hidden = !head2;
    const frac = steps.length ? done / steps.length : 0;
    ring.lastChild.setAttribute('stroke-dashoffset', (C * (1 - (state === 'busy' ? frac : 1))).toFixed(2));
    put(iconText, state === 'busy' ? String(done) : '');
    const showSteps = (state === 'busy' || ((state === 'ok' || state === 'warn') && run.fresh)) && steps.length > 1;
    list.hidden = !showSteps;
    if (showSteps) {
      const sorted = steps.slice().sort((x, y) => STEP_ORDER.indexOf(x.key) - STEP_ORDER.indexOf(y.key));
      list.replaceChildren(...sorted.map(x => {
        const li = el('li', 'ts-step');
        li.dataset.s = x.state;
        li.append(el('i', ''), el('span', '', RUN_STEPS[x.key]), el('em', '', x.state === 'run' ? '' : x.state === 'fail' ? 'no result' : secs(x.t1 - x.t0)));
        return li;
      }));
    }
    toast.hidden = dismissed || (!text && !busy);
    clearTimeout(hideTimer);
    if (!toast.hidden && !busy && state !== 'alert') hideTimer = setTimeout(() => { toast.classList.add('leaving'); setTimeout(() => { toast.hidden = true; toast.classList.remove('leaving'); }, 260); }, state === 'warn' ? 9000 : state === 'ok' ? 6000 : 4500);
  }
  const realFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    const match = /\/api\/([a-z_]+)/.exec(url);
    const answer = realFetch(input, init);
    if (match && RUN_STEPS[match[1]]) {
      if (!run || !run.steps.some(x => x.state === 'run')) run = { steps: [], t0: performance.now(), fresh: true };
      const step = { key: match[1], state: 'run', t0: performance.now(), t1: 0 };
      run.steps.push(step);
      dismissed = false;
      render();
      answer.then(r => { step.state = r.ok ? 'done' : 'fail'; }, () => { step.state = 'fail'; })
        .finally(() => { step.t1 = performance.now(); render(); });
    }
    return answer;
  };
  new MutationObserver(() => {
    // A static file server (python -m http.server, or a page host) has no /api routes.
    if (/request failed \((501|404|405)\)/i.test(status.textContent) && !/python -m server/.test(status.textContent)) {
      status.textContent += ' This page is being served without the analysis backend. Start it with "python -m server" from the project folder and open http://127.0.0.1:8000.';
      return;
    }
    dismissed = false;
    // a message that is not about the run (an import, an export) is shown on its own, without the old run's checks
    if (run && !run.steps.some(x => x.state === 'run') && !/complete|ready|analysis/i.test(status.textContent)) run.fresh = false;
    toast.classList.remove('leaving');
    render();
  }).observe(status, { childList: true, characterData: true, subtree: true });
  toast.addEventListener('click', () => { dismissed = true; toast.hidden = true; });

  // the missing-fields list (app.js) gives each holding row its family colour, the same edge as the ledger rows
  const missingBox = $('missing');
  if (missingBox) new MutationObserver(() => missingBox.querySelectorAll('.missing-item[data-type]')
    .forEach(item => style(item, '--c', 'var(--f-' + familyOf(item.dataset.type) + ')'))).observe(missingBox, { childList: true });

  /* ---------- 3. header figures: whole-dollar display copies ---------- */
  // app.js writes exact totals (with cents) and a full sentence for the difference. Its text stays in the page,
  // visually hidden, for screen readers; ui.js shows a copy next to it: totals in whole dollars (the same rounding
  // as the preview card and the results tables) that count up, and a short difference line. Hovering a copy shows
  // app.js's exact text.
  const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function displayCopy(node, key, className) {
    let copy = node.nextElementSibling;
    if (!copy || !copy.classList.contains(key)) {
      copy = el('span', className);
      copy.setAttribute('aria-hidden', 'true');
      node.after(copy);
    }
    return copy;
  }
  const tooltip = (copy, text) => { if (text && text !== '—') attr(copy, 'title', text); else copy.removeAttribute('title'); };
  function figure(node) {
    const copy = displayCopy(node, 'fig-v', 'fig-v');
    let shown = null;          // number currently on screen
    let seen = null;           // app.js text last handled
    let frame = 0;
    const paint = amount => put(copy, (amount < 0 ? MINUS : '') + dollars.format(Math.abs(amount)));
    function take() {
      const text = node.textContent.trim();
      if (text === seen) return;
      seen = text;
      tooltip(copy, text);
      const match = /^(−|-)?\$([\d,]+(?:\.\d+)?)$/.exec(text);
      cancelAnimationFrame(frame);
      if (!match) { shown = null; put(copy, text); return; }
      const target = (match[1] ? -1 : 1) * Number(match[2].replace(/,/g, ''));
      const start = shown;
      if (start === null || reduceMotion || start === target) { shown = target; paint(target); return; }
      const began = performance.now();
      const step = now => {
        const t = Math.min(1, Math.max(0, (now - began) / 650));
        const eased = 1 - Math.pow(1 - t, 3);
        shown = start + (target - start) * eased;
        paint(t === 1 ? target : shown);
        if (t < 1) frame = requestAnimationFrame(step); else shown = target;
      };
      frame = requestAnimationFrame(step);
    }
    take();
    new MutationObserver(take).observe(node, { childList: true, characterData: true, subtree: true });
  }
  ['total', 'piTotal'].forEach(id => { if ($(id)) figure($(id)); });

  // "$115,374.27 more than current (new money needed)" becomes a chip next to the proposed total: "+$115,374".
  function differenceLine(node) {
    const copy = displayCopy(node, 'fig-d', 'fig-d');
    const take = () => {
      const text = node.textContent.trim();
      const match = /^\$([\d,]+(?:\.\d+)?) (more|less) than current/.exec(text);
      const amount = match ? Number(match[1].replace(/,/g, '')) : null;
      const shown = amount === null ? (/^Matches the current/.test(text) ? 'Matches current' : text)
        : (match[2] === 'more' ? '+' : MINUS) + (amount < 1 ? '$' + amount.toFixed(2) : dollars.format(amount));
      put(copy, shown);
      tooltip(copy, text);
      const trend = amount === null ? 'flat' : match[2] === 'more' ? 'up' : 'down';
      if (copy.dataset.trend !== trend) copy.dataset.trend = trend;
    };
    take();
    new MutationObserver(take).observe(node, { childList: true, characterData: true, subtree: true });
  }
  if ($('piDiff')) differenceLine($('piDiff'));

  // Header labels: "Proposed value · <name>" shows as "Proposed" (or "Proposal 2 of 3" when there are several), never a
  // name cut off mid-word; the full name is the tooltip. The holdings count moves into the current total's tooltip.
  // app.js's text stays in the page for screen readers.
  function headerFigures() {
    const label = $('piLabel');
    if (label) {
      let name = label.nextElementSibling;
      if (!name || !name.classList.contains('pi-name')) {
        name = el('span', 'pi-name');
        name.setAttribute('aria-hidden', 'true');
        label.after(name);
      }
      const all = panels(), open = activePanel();
      const full = label.textContent.replace(/^Proposed value\s*·\s*/, '').trim();
      put(name, all.length > 1 && open ? 'Proposal ' + (all.indexOf(open) + 1) + ' of ' + all.length : 'Proposed');
      const box = $('piBox');
      if (box) tooltip(box, full);
    }
    const who = document.querySelector('.who');
    if (who) tooltip(who, [$('summaryName').textContent.trim(), $('summaryId').textContent.trim()].filter(Boolean).join(' · '));
    const total = $('total'); const count = $('count');
    // nothing to total yet: the header hides its figures instead of showing a lone dash
    const figures = document.querySelector('.figures');
    if (figures && total) figures.classList.toggle('is-empty', ['', '—'].includes(total.textContent.trim()));
    const copy = total && total.nextElementSibling;
    if (copy && copy.classList.contains('fig-v') && count) {
      const text = [total.textContent.trim(), count.textContent.trim()].filter(t => t && t !== '—').join(' · ');
      tooltip(copy, text);
    }
  }

  /* ---------- 4. money fields: formatted view ---------- */
  // Whole amounts show as 145,000; amounts with cents always show both digits (135,500.50, not 135,500.5).
  const cents = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const moneyText = amount => (Number.isInteger(amount) ? grouped.format(amount) : cents.format(amount));
  function moneyViews() {
    form.querySelectorAll('input[data-type="money"]').forEach(input => {
      const label = input.closest('label');
      if (!label) return;
      let view = label.querySelector(':scope > .mv');
      if (!view) {
        view = el('span', 'mv');
        view.setAttribute('aria-hidden', 'true');
        label.classList.add('has-mv');
        label.append(view);
      }
      const amount = num(input.value);
      put(view, amount === null ? '' : moneyText(amount));
      label.classList.toggle('mv-on', amount !== null);
    });
    // percent fields: the "%" marker shows once a value is entered, so empty fee cells in the ledgers stay clean
    form.querySelectorAll('input[data-type="percent"]').forEach(input => {
      const label = input.closest('label');
      if (label) label.classList.toggle('pct-on', input.value.trim() !== '');
    });
  }

  // Results tables: long sentences (reasons, notes, lookup messages) wrap instead of pushing the table sideways.
  function longCells() {
    resultsBody.querySelectorAll('.result-table td:not([data-long-checked])').forEach(cell => {
      cell.setAttribute('data-long-checked', '');
      if (cell.textContent.trim().length > 48) cell.setAttribute('data-long', '');
    });
  }

  /* ---------- 4b. ticker hints ----------
   * app.js gives every ticker box the same long example ("e.g. AAPL, VFIAX, VTI, BTC"), which the ledger column cuts
   * off. Each box gets one example that fits its row's type. Placeholder text only; the value is never touched. */
  const TICKER_HINT = { ETF: 'e.g. VTI', MUTUAL_FUND: 'e.g. VFIAX', INDIVIDUAL_STOCK: 'e.g. AAPL', CRYPTO: 'e.g. BTC', REIT: 'e.g. VNQ' };
  function tickerHints() {
    form.querySelectorAll('input[name="ticker"]').forEach(input => {
      const row = input.closest('.holding');
      const hint = TICKER_HINT[row ? value(row, 'asset_class') : ''] || 'Ticker';
      if (input.placeholder !== hint) input.placeholder = hint;
    });
  }

  /* ---------- 5. weight column ---------- */
  function weights(current) {
    current.rows.forEach(item => {
      let cell = item.row.querySelector(':scope > .wt');
      if (!cell) {
        cell = el('span', 'wt');
        cell.append(el('i', 'wt-bar'), el('b', 'wt-v'));
        item.row.append(cell);
      }
      const share = current.total > 0 && item.amount !== null ? item.amount / current.total : null;
      style(cell.firstChild, '--w', share === null ? '0%' : (share * 100).toFixed(2) + '%');
      style(cell.firstChild, '--c', 'var(--f-' + familyOf(item.type) + ')');
      style(item.row, '--fam', 'var(--f-' + familyOf(item.type) + ')');   // the family colour as a thin edge on the row
      put(cell.lastChild, share === null ? '—' : (share * 100 >= 10 || share === 0 ? Math.round(share * 100) : (share * 100).toFixed(1)) + '%');
    });
  }

  /* ---------- 6 and 7. proposal rows, ledger header, turnover ---------- */
  function proposalPanels(current) {
    let active = null;
    panels().forEach(panel => {
      const rows = panel.querySelector('.pi-rows');
      if (!rows) return;
      let head = rows.previousElementSibling;
      if (!head || !head.classList.contains('ledger-head')) {
        head = el('div', 'ledger-head pro');
        head.setAttribute('aria-hidden', 'true');
        ['Proposed type', 'Ticker', 'Account', 'Amount ($)', 'From current holding', ''].forEach((text, index) => head.append(el('span', index === 3 ? 'r' : index === 4 ? 'from' : '', text)));
        rows.before(head);
      }
      let strip = rows.nextElementSibling;      // the proposal's summary closes its ledger, after the rows it sums
      if (!strip || !strip.classList.contains('turnover')) {
        strip = el('div', 'turnover');
        [['Rows changed', 'tv-rows'], ['Sold', 'tv-sold'], ['Bought', 'tv-bought'], ['Net change', 'tv-net']].forEach(([label, key]) => {
          const cell = el('div', 'tv ' + key);
          cell.append(el('span', 'tv-k', label), el('b', 'tv-v', '—'));
          strip.append(cell);
        });
        rows.after(strip);
      }
      const data = readProposal(panel, current);
      if (!panel.hidden) active = data;
      const cells = strip.querySelectorAll('.tv-v');
      put(cells[0], data.changed + ' of ' + data.items.length);
      put(cells[1], data.sold ? dollars.format(data.sold) : '$0');
      put(cells[2], data.bought ? dollars.format(data.bought) : '$0');
      const net = data.total - current.total;
      put(cells[3], net === 0 ? '$0' : signed(net));
      strip.dataset.net = net > 0 ? 'up' : net < 0 ? 'down' : 'flat';

      data.items.forEach(item => {
        if (item.row.dataset.diff !== item.diff) item.row.dataset.diff = item.diff;
        const title = item.row.querySelector('h3');
        if (!title) return;
        const delta = item.was && item.was.amount !== null && item.amount !== null ? item.amount - item.was.amount : null;
        const feeText = v => (v === null ? 'none' : grouped.format(v) + '%');
        // said as a short phrase ("Increased by $9,800"), not a label and a signed figure
        const by = delta ? ' by ' + dollars.format(Math.abs(delta)) : '';
        const tag = item.diff === 'new' ? 'New purchase' + (item.amount ? ' of ' + dollars.format(item.amount) : '')
          : item.diff === 'fee' ? 'Fee ' + feeText(item.was.fee) + ' → ' + feeText(num(value(item.row, 'advisory_fee')))
          : item.diff === 'sold' ? 'Sold in full' + (item.was && item.was.amount ? ' (' + dollars.format(item.was.amount) + ')' : '')
            : item.diff === 'switched' ? 'Switched to a new holding' + (delta ? ', ' + (delta > 0 ? 'up' : 'down') + by : '')
              : item.diff === 'up' ? 'Increased' + by
                : item.diff === 'down' ? 'Reduced' + by
                  : 'Retained';
        const from = item.was
          ? item.was.label + (item.was.ticker ? ' · ' + item.was.ticker : '') + '\n' + item.was.id + ' · ' + (item.was.amount === null ? 'amount not entered' : dollars.format(item.was.amount) + ' today')
          : 'Not in current portfolio\nnew position';
        if (title.dataset.tag !== tag) title.dataset.tag = tag;
        if (title.dataset.from !== from) title.dataset.from = from;
      });
    });
    return active;
  }

  /* ---------- 7b. transition map ----------
   * Where each current dollar goes in a proposal, drawn from the same form values the turnover strip reads:
   * current holdings on the left, proposed holdings on the right. Money a holding keeps runs straight across;
   * money sold runs into the middle pool and out again to what is bought. New money enters the pool, and money
   * not reinvested leaves it as cash. Widths are proportional to dollars. Display only. */
  const compact = v => {
    const a = Math.abs(v);
    // pick the unit after rounding, so 999,600 reads "$1M" rather than "$1000K"
    const r = x => x >= 100 ? Math.round(x) : Math.round(x * 10) / 10;
    const [s, u] = r(a / 1e6) >= 1000 ? [1e9, 'B'] : r(a / 1e3) >= 1000 ? [1e6, 'M'] : a >= 1e3 ? [1e3, 'k'] : [1, ''];
    const x = a / s;
    return (v < 0 ? '−' : '') + '$' + (u ? x.toFixed(x >= 100 || Number.isInteger(x) ? 0 : 1).replace(/\.0$/, '') : String(Math.round(a))) + u;
  };
  function mapModel(current, data) {
    const left = current.rows.filter(r => (r.amount || 0) > 0).map(r => ({ key: 'c:' + r.id, item: r, name: shortName(r), full: r.label + (r.ticker ? ' · ' + r.ticker : ''), value: r.amount, fam: familyOf(r.type), out: [] }));
    const byId = new Map(left.map(n => [n.item.id, n]));
    const remaining = new Map(left.map(n => [n.item.id, n.value]));
    const right = []; const kept = []; const buys = [];
    data.items.forEach((it, index) => {
      const after = it.amount || 0;
      const was = it.was && byId.get(it.id);
      const switched = Boolean(it.was) && it.diff === 'switched';
      let keep = 0;
      if (was && !switched) { keep = Math.min(remaining.get(it.id), after); remaining.set(it.id, remaining.get(it.id) - keep); }
      if (after <= 0) return;
      const node = { key: 'p:' + index, name: shortName(it), full: it.label + (it.ticker ? ' · ' + it.ticker : ''), value: after, fam: familyOf(it.type), diff: it.diff, in: [] };
      right.push(node);
      if (keep > 0) kept.push({ from: was, to: node, value: keep, kind: 'keep' });
      if (after - keep > 0) buys.push({ to: node, value: after - keep, kind: 'buy' });
    });
    const sells = left.map(n => ({ from: n, value: remaining.get(n.item.id), kind: 'sell' })).filter(s => s.value > 0.005);
    const S = sells.reduce((a, s) => a + s.value, 0), B = buys.reduce((a, b) => a + b.value, 0);
    if (B - S > 0.5) { const n = { key: 'new', name: 'New money', value: B - S, fam: 'new', out: [] }; left.push(n); sells.push({ from: n, value: B - S, kind: 'sell' }); }
    if (S - B > 0.5) { const n = { key: 'cash', name: 'Left as cash', value: S - B, fam: 'cash', in: [] }; right.push(n); buys.push({ to: n, value: S - B, kind: 'buy' }); }
    return { left, right, kept, sells, buys, pool: Math.max(S, B), S, B };
  }
  function drawMap(fig, m, width) {
    const narrow = width < 640;
    const W = narrow ? Math.max(340, width) : Math.max(760, Math.min(1200, width));
    const rows = Math.max(m.left.length, m.right.length, 1);
    const colW = 12, gap = narrow ? 7 : 9, top = 40;
    const step = narrow ? 33 : 21;                     // the least room one label needs (two lines on a phone)
    const H = Math.max(200, Math.min(narrow ? 560 : 620, 40 + rows * (narrow ? 36 : 30)));
    const labelW = narrow ? Math.round(W * .29) : Math.round(Math.min(250, W * .23));
    const xL = labelW + 16, xR = W - labelW - 16 - colW, xM = Math.round((xL + colW + xR) / 2);
    const maxName = narrow ? 14 : 24;
    const sumL = m.left.reduce((a, n) => a + n.value, 0), sumR = m.right.reduce((a, n) => a + n.value, 0);
    const avail = H - gap * Math.max(m.left.length, m.right.length, 1);
    const k = avail / Math.max(sumL, sumR, m.pool, 1);
    const place = (nodes, x) => { let y = top; nodes.forEach(n => { n.h = Math.max(3, n.value * k); n.x = x; n.y = y; n.cur = y; y += n.h + gap; }); return y; };
    const endL = place(m.left, xL), endR = place(m.right, xR);
    const pool = m.pool > 0 ? { h: Math.max(3, m.pool * k), x: xM - colW / 2 } : null;
    if (pool) { pool.y = top + (Math.max(endL, endR) - top - gap - pool.h) / 2; pool.inY = pool.y; pool.outY = pool.y; }
    // label positions: centred on their bar, pushed apart where bars are thin, then pulled back up if they run off the end
    const spread = nodes => {
      const ys = nodes.map(n => n.y + n.h / 2);
      for (let i = 1; i < ys.length; i += 1) ys[i] = Math.max(ys[i], ys[i - 1] + step);
      const floor = Math.max(endL, endR) - gap + (narrow ? 4 : 0);
      const over = ys.length ? ys[ys.length - 1] - floor : 0;
      if (over > 0) {
        ys[ys.length - 1] -= over;
        for (let i = ys.length - 2; i >= 0; i -= 1) ys[i] = Math.min(ys[i], ys[i + 1] - step);
      }
      nodes.forEach((n, i) => { n.ly = ys[i]; });
    };
    spread(m.left); spread(m.right);
    const lowest = Math.max(...m.left.map(n => n.ly), ...m.right.map(n => n.ly), 0) + (narrow ? 22 : 12);
    const total = Math.max(endL, endR, pool ? pool.y + pool.h : 0, lowest) + 8;
    const svg = svgEl('svg', { viewBox: '0 0 ' + W + ' ' + total, class: 'tmap-svg' + (narrow ? ' tm-narrow' : ''), role: 'img' });
    const flows = svgEl('g', { class: 'tm-flows' });
    svg.append(flows);
    const ribbon = (x1, y1, x2, y2, h, cls, keys) => {
      const c = (x1 + x2) / 2;
      const path = svgEl('path', { class: 'tm-r ' + cls, d: `M${x1},${y1} C${c},${y1} ${c},${y2} ${x2},${y2} L${x2},${y2 + h} C${c},${y2 + h} ${c},${y1 + h} ${x1},${y1 + h} Z` });
      path.dataset.k = keys;
      flows.append(path);
    };
    // straight-across money first (top of each node), then sales into the pool
    const order = m.right.map(n => n.key);
    m.kept.sort((a, b) => order.indexOf(a.to.key) - order.indexOf(b.to.key)).forEach(l => {
      const h = l.value * k;
      ribbon(l.from.x + colW, l.from.cur, l.to.x, l.to.cur, h, 'tm-keep f-' + l.from.fam, l.from.key + ' ' + l.to.key);
      l.from.cur += h; l.to.cur += h;
    });
    if (pool) {
      m.sells.forEach(l => { const h = l.value * k; ribbon(l.from.x + colW, l.from.cur, pool.x, pool.inY, h, 'tm-sell', l.from.key + ' pool'); l.from.cur += h; pool.inY += h; });
      m.buys.forEach(l => { const h = l.value * k; ribbon(pool.x + colW, pool.outY, l.to.x, l.to.cur, h, 'tm-buy' + (l.to.fam === 'cash' ? ' tm-cash' : ''), l.to.key + ' pool'); l.to.cur += h; pool.outY += h; });
    }
    const focus = key => {
      svg.classList.toggle('tm-focus', Boolean(key));
      flows.querySelectorAll('.tm-r').forEach(r => r.classList.toggle('on', Boolean(key) && r.dataset.k.split(' ').includes(key)));
      svg.querySelectorAll('.tm-g').forEach(g => g.classList.toggle('on', g.dataset.k === key));
    };
    const node = (n, side) => {
      const g = svgEl('g', { class: 'tm-g' });
      g.dataset.k = n.key;
      const bar = svgEl('rect', { class: 'tm-n f-' + n.fam, x: n.x, y: n.y, width: colW, height: n.h, rx: 3 });
      const tip = svgEl('title'); tip.textContent = (n.full || n.name) + ': ' + dollars.format(n.value); g.append(tip);
      g.append(bar);
      const edge = side === 'l' ? n.x - 6 : n.x + colW + 6;
      const tx = side === 'l' ? n.x - 14 : n.x + colW + 14;
      const anchor = side === 'l' ? 'end' : 'start';
      const mid = n.y + n.h / 2;
      if (Math.abs(n.ly - mid) > Math.max(2, n.h / 2 - 2)) {   // the label moved off its bar: a hairline leads back to it
        g.append(svgEl('path', { class: 'tm-lead', d: `M${side === 'l' ? n.x - 2 : n.x + colW + 2},${mid} L${edge},${mid} L${tx + (side === 'l' ? 3 : -3)},${n.ly}` }));
      }
      const name = svgEl('text', { class: 'tm-t', x: tx, y: narrow ? n.ly - 2 : n.ly + 4.5, 'text-anchor': anchor });
      name.textContent = n.name.length > maxName ? n.name.slice(0, maxName - 1).trim() + '…' : n.name;
      g.append(name);
      if (narrow) {
        const amt = svgEl('text', { class: 'tm-a', x: tx, y: n.ly + 12, 'text-anchor': anchor });
        amt.textContent = compact(n.value);
        g.append(amt);
      } else {
        const sp = svgEl('tspan', { class: 'tm-a', dx: 7 }); sp.textContent = compact(n.value); name.append(sp);
      }
      g.addEventListener('mouseenter', () => focus(n.key));
      g.addEventListener('mouseleave', () => focus(null));
      svg.append(g);
    };
    m.left.forEach(n => node(n, 'l'));
    m.right.forEach(n => node(n, 'r'));
    if (pool) {
      const pg = svgEl('g', { class: 'tm-g' });
      pg.dataset.k = 'pool';
      pg.append(svgEl('rect', { class: 'tm-pool', x: pool.x, y: pool.y, width: colW, height: pool.h, rx: 3 }));
      const lab = svgEl('text', { class: 'tm-pl', x: xM, y: Math.max(top - 6, pool.y - 12), 'text-anchor': 'middle' });
      lab.textContent = narrow ? compact(m.S) + ' → ' + compact(m.B) : 'Sold ' + compact(m.S) + '  ·  bought ' + compact(m.B);
      pg.append(lab);
      pg.addEventListener('mouseenter', () => focus('pool'));
      pg.addEventListener('mouseleave', () => focus(null));
      svg.append(pg);
    }
    [['Today', xL + colW, 'end'], ['Proposed', xR, 'start']].forEach(([text, x, anchor]) => {
      const t = svgEl('text', { class: 'tm-h', x, y: 16, 'text-anchor': anchor }); t.textContent = text.toUpperCase(); svg.append(t);
    });
    svg.setAttribute('aria-label', 'Transition map: ' + m.left.map(n => (n.full || n.name) + ' ' + compact(n.value)).join(', ') + ' today; '
      + m.right.map(n => (n.full || n.name) + ' ' + compact(n.value)).join(', ') + ' proposed' + (pool ? '; sold ' + compact(m.S) + ', bought ' + compact(m.B) : '') + '.');
    return svg;
  }
  function transitionMaps(current) {
    panels().forEach(panel => {
      const strip = panel.querySelector('.turnover');
      if (!strip) return;
      let fig = strip.nextElementSibling;       // drawn under the rows and their summary: it shows what the edits above did
      if (!fig || !fig.classList.contains('tmap')) {
        fig = el('figure', 'tmap');
        fig.append(el('figcaption', 'tmap-cap'));
        strip.after(fig);
      }
      if (panel.hidden) return;
      const data = readProposal(panel, current);
      const m = mapModel(current, data);
      const empty = !m.left.length || !m.right.length;
      fig.hidden = empty;
      if (empty) return;
      const width = Math.round(fig.clientWidth || 900);
      const key = width + '|' + [...m.left, ...m.right].map(n => n.key + n.name + n.value).join(',') + '|' + m.kept.map(l => l.value).join(',');
      if (fig.dataset.key === key) return;
      const first = !fig.dataset.key;
      fig.dataset.key = key;
      const unchanged = !m.pool;
      put(fig.firstChild, unchanged ? 'Transition map · no holdings sold or bought' : 'Transition map · where each dollar goes');
      fig.querySelector('svg')?.remove();
      fig.append(drawMap(fig, m, width));
      if (!reduceMotion && !first) { fig.classList.remove('tm-in'); void fig.offsetWidth; }
      if (!reduceMotion) fig.classList.add('tm-in');
    });
  }

  /* ---------- 7c. ticker tape ----------
   * A market-feed strip above the hero, read from the form: each current holding with its amount and weight, and,
   * once a proposal is open, the change that proposal makes to it (▲ / ▼ / retained), new purchases, and the
   * proposal's total. Hidden until there are holdings. Display only; the second copy of the track is aria-hidden. */
  const heroNode = document.querySelector('.hero');
  let tapeNode = null;
  function tape(current, active) {
    if (!heroNode) return;
    if (!tapeNode) {
      tapeNode = el('div', 'tape');
      tapeNode.setAttribute('role', 'marquee');
      tapeNode.setAttribute('aria-label', 'Portfolio feed');
      heroNode.before(tapeNode);
    }
    const rows = current.rows.filter(r => (r.amount || 0) > 0);
    tapeNode.hidden = !rows.length;
    if (!rows.length) return;
    const hasProposal = Boolean(active) && !proposedSection.hidden;
    const quotes = [];
    quotes.push({ sym: 'Portfolio', val: dollars.format(current.total), note: rows.length + (rows.length === 1 ? ' holding' : ' holdings') });
    rows.forEach(r => {
      const q = { sym: shortName(r), fam: familyOf(r.type), val: dollars.format(r.amount), note: current.total ? (r.amount / current.total * 100).toFixed(1) + '%' : '' };
      if (hasProposal) {
        const after = active.items.filter(it => it.id === r.id && it.diff !== 'switched').reduce((a, it) => a + (it.amount || 0), 0);
        const d = after - r.amount;
        q.chg = d === 0 ? 'Retained' : signed(d);
        q.dir = d > 0 ? 'up' : d < 0 ? 'down' : 'flat';
      }
      quotes.push(q);
    });
    if (hasProposal) {
      active.items.filter(it => (it.diff === 'new' || it.diff === 'switched') && (it.amount || 0) > 0)
        .forEach(it => quotes.push({ sym: shortName(it), fam: familyOf(it.type), val: 'New', chg: signed(it.amount), dir: 'up' }));
      const net = active.total - current.total;
      quotes.push({ sym: 'Proposed', val: dollars.format(active.total), note: active.name, chg: net ? signed(net) : 'No net change', dir: net > 0 ? 'up' : net < 0 ? 'down' : 'flat' });
    }
    const key = JSON.stringify(quotes);
    if (tapeNode.dataset.key === key) return;
    tapeNode.dataset.key = key;
    const track = () => {
      const t = el('div', 'tape-track');
      quotes.forEach(q => {
        const item = el('span', 'tq' + (q.dir ? ' tq-' + q.dir : '') + (q.fam ? '' : ' tq-total'));
        if (q.fam) item.style.setProperty('--c', 'var(--f-' + q.fam + ')');
        item.append(el('b', 'tq-sym', q.sym), el('span', 'tq-val', q.val));
        if (q.note) item.append(el('span', 'tq-note', q.note));
        if (q.chg) item.append(el('span', 'tq-chg', (q.dir === 'up' ? '▲ ' : q.dir === 'down' ? '▼ ' : '') + q.chg));
        t.append(item);
      });
      return t;
    };
    const a = track(), b = track();
    b.setAttribute('aria-hidden', 'true');
    const belt = el('div', 'tape-belt');
    belt.append(a, b);
    belt.style.setProperty('--tape-dur', Math.max(48, quotes.length * 11) + 's');
    tapeNode.replaceChildren(belt);
  }

  /* ---------- 7d. intake visuals ----------
   * Drawn from the fields in each section, live as they are typed, beside (or above, on a phone) the form:
   *  02  the retirement need against the yearly income that does not depend on the portfolio (beside the form);
   *  03  the current holdings by asset family, as the closing line of the holdings ledger (see allocationView).
   * (01 has none: a timeline of the ages just typed told the advisor nothing new.)
   * Nothing is drawn until the fields it reads are filled. No defaults are assumed. Display only. */
  const formNum = name => { const node = form.querySelector('[name="' + name + '"]'); return node ? num(node.value) : null; };
  function sideSlot(sectionId, cls, where) {
    const section = $(sectionId);
    if (!section) return null;
    let slot = section.querySelector('.' + cls);
    if (!slot) {
      slot = el('div', 'iv ' + cls);
      if (where === 'after-side') section.querySelector('.side').after(slot);
      else section.querySelector('.side').append(slot);
    }
    return slot;
  }
  function coverageView() {
    const slot = sideSlot('s-income', 'iv-cover');
    if (!slot) return;
    const need = formNum('annual_income_need');
    const ss = formNum('social_security_income') || 0, other = formNum('other_retire_income') || 0;
    if (!need || need <= 0) { slot.hidden = true; return; }
    const fixed = ss + other;
    const key = [need, ss, other].join('|');
    slot.hidden = false;
    if (slot.dataset.key === key) return;
    slot.dataset.key = key;
    const covered = Math.min(fixed, need), gap = Math.max(need - fixed, 0);
    const pct = v => { const p = v / need * 100; return (p >= 10 || p === 0 ? Math.round(p) : p.toFixed(1)) + '%'; };
    const ssPart = Math.min(ss, need), otherPart = Math.min(other, Math.max(need - ssPart, 0));
    // the same shape as the transition preview: an eyebrow, the figure, one bar, a small ledger, a strip at the foot
    const head = el('p', 'cv-k', 'Retirement need');
    const big = el('p', 'cv-big');
    big.append(el('b', '', dollars.format(need)), el('span', '', 'a year, in today’s dollars'));
    const parts = [];
    if (ssPart) parts.push({ cls: 'cv-ss', name: 'Social Security', value: ssPart });
    if (otherPart) parts.push({ cls: 'cv-other', name: 'Other income', value: otherPart });
    if (gap) parts.push({ cls: 'cv-gap', name: 'From the portfolio', value: gap });
    const track = el('div', 'cv-bar');
    track.setAttribute('role', 'img');
    track.setAttribute('aria-label', parts.map(p => p.name + ' ' + dollars.format(p.value) + ' (' + pct(p.value) + ')').join(', ') + '.');
    parts.forEach(p => { const s = el('span', 'cv-seg ' + p.cls); s.style.flexGrow = String(p.value); s.title = p.name + ': ' + dollars.format(p.value) + ' a year'; track.append(s); });
    const legend = el('ul', 'cv-legend');
    const lh = el('li', 'cv-lh');
    lh.setAttribute('aria-hidden', 'true');
    lh.append(el('span', '', 'Paid by'), el('span', '', 'A year'), el('span', '', 'Share'));
    legend.append(lh);
    parts.forEach(p => { const li = el('li', 'cv-li ' + p.cls); li.append(el('span', 'cv-name', p.name), el('b', 'cv-amt', dollars.format(p.value)), el('span', 'cv-pct', pct(p.value))); legend.append(li); });
    const stats = el('div', 'cv-stats');
    const cell = (k, v, cls) => { const c = el('div', 'cv-st' + (cls ? ' ' + cls : '')); c.append(el('span', 'cv-st-k', k), el('b', 'cv-st-v', v)); return c; };
    stats.append(cell('Covered by income', pct(covered), fixed >= need ? 'ok' : ''),
      cell('From the portfolio', gap ? dollars.format(gap) : 'Nothing', gap ? 'gap' : ''));
    slot.replaceChildren(head, big, track, legend, stats);
  }
  // The holdings ledger closes the way a statement does: a total line under the amount column (ruled above, double-ruled
  // under the figure), then the mix by asset family as one proportional bar with each family's share and dollars.
  function allocationView(current) {
    const ledger = document.querySelector('#holdingsSection .ledger');
    if (!ledger) return;
    let foot = ledger.querySelector(':scope > .ledger-foot');
    if (!foot) {
      foot = el('div', 'ledger-foot');
      ledger.querySelector('#holdings').after(foot);
    }
    const sums = {};
    const held = current.rows.filter(r => (r.amount || 0) > 0);
    held.forEach(r => { sums[familyOf(r.type)] = (sums[familyOf(r.type)] || 0) + r.amount; });
    const fams = FAMILIES.filter(f => sums[f.key] > 0);
    if (!fams.length || !current.total) { foot.hidden = true; return; }
    const key = current.rows.length + '|' + fams.map(f => f.key + sums[f.key]).join('|');
    foot.hidden = false;
    if (foot.dataset.key === key) return;
    foot.dataset.key = key;
    const pct = v => { const p = v / current.total * 100; return (p >= 10 || p === 0 ? Math.round(p) : p.toFixed(1)) + '%'; };
    const total = el('div', 'lf-total');
    total.append(el('span', 'lf-k', 'Total'),
      el('span', 'lf-n', current.rows.length + (current.rows.length === 1 ? ' holding' : ' holdings') + '  ·  ' + fams.length + (fams.length === 1 ? ' asset family' : ' asset families')),
      el('b', 'lf-v', dollars.format(current.total)), el('b', 'lf-w', '100%'));
    const stack = el('div', 'al-stack');
    stack.setAttribute('role', 'img');
    stack.setAttribute('aria-label', 'Allocation by asset family: ' + fams.map(f => f.name + ' ' + pct(sums[f.key])).join(', ') + '.');
    const legend = el('ul', 'al-legend');
    fams.forEach(f => {
      const seg = el('span', 'al-seg');
      seg.style.setProperty('--c', 'var(--f-' + f.key + ')');
      seg.style.width = (sums[f.key] / current.total * 100).toFixed(2) + '%';
      seg.title = f.name + ': ' + dollars.format(sums[f.key]) + ' (' + pct(sums[f.key]) + ')';
      stack.append(seg);
      const li = el('li', '');
      li.style.setProperty('--c', 'var(--f-' + f.key + ')');
      const line = el('span', 'al-line');
      line.append(el('b', 'al-pct', pct(sums[f.key])), el('span', 'al-amt', dollars.format(sums[f.key])));
      li.append(el('span', 'al-name', f.name), line);
      legend.append(li);
    });
    const mix = el('div', 'lf-mix');
    mix.append(el('p', 'lf-cap', 'Allocation by asset family'), stack, legend);
    foot.replaceChildren(total, mix);
  }

  /* ---------- 7e. hero engraving ----------
   * A guilloche rosette (the fine line-work on a banknote or a share certificate) drawn behind the preview card.
   * Decorative only: aria-hidden, drawn once, no motion after the first two seconds. */
  function heroEngraving() {
    const hero = document.querySelector('.hero');
    if (!hero || hero.querySelector('.hero-art')) return;
    const size = 640, c = size / 2;
    const svg = svgEl('svg', { viewBox: '0 0 ' + size + ' ' + size, class: 'hero-art', 'aria-hidden': 'true', focusable: 'false' });
    const ring = (base, a, b, n, m, layers, cls) => {
      for (let j = 0; j < layers; j += 1) {
        const phase = j * (2 * Math.PI) / (layers * n);
        let d = '';
        for (let i = 0; i <= 720; i += 1) {
          const t = i / 720 * 2 * Math.PI;
          const r = base + a * Math.sin(n * t + phase * n) + b * Math.cos(m * t - phase * m);
          d += (i ? 'L' : 'M') + (c + r * Math.cos(t)).toFixed(1) + ',' + (c + r * Math.sin(t)).toFixed(1);
        }
        svg.append(svgEl('path', { d: d + 'Z', class: 'ga ' + cls, pathLength: 1 }));
      }
    };
    ring(262, 16, 9, 24, 48, 14, 'ga-out');
    ring(196, 22, 6, 18, 36, 12, 'ga-mid');
    ring(122, 14, 8, 12, 24, 10, 'ga-in');
    hero.prepend(svg);
  }
  heroEngraving();

  /* ---------- 8. hero preview ----------
   * The money's shape before and after. Today's mix is the top bar, the proposal's the bottom bar, and bands run
   * between them: what a family keeps runs straight down in its own colour, and what it gives up runs to the
   * families that grow, shared out in proportion to how much each one grows and shaded from one colour into the
   * other. These are net moves between families only. The transition map under the proposal rows follows each
   * holding. New money enters at the end of the top bar, and money left as cash leaves at the end of the bottom bar.
   * Before any holdings are entered, a grey sketch of the same drawing holds the card's shape. */
  const preview = $('preview');
  const pvArt = $('pvArt');
  const pvTip = $('pvTip');
  const PV_KEYS = FAMILIES.map(family => family.key).concat('nx');
  const PV_NAME = key => key === 'nx' ? (pvLast && pvLast.extra) || 'New money' : FAMILIES.find(family => family.key === key).name;
  const PV_GHOST = { cur: { eq: 46, bd: 20, cs: 21, re: 13 }, pro: { eq: 55, bd: 25, cs: 7, re: 13 } };
  const PV_H = 104; const PV_BAR = 12; const PV_GAP = 3;
  let pvLast = null; let pvSig = ''; let pvDrawn = false;
  const pctOf = (v, total) => {
    if (!total || !v) return '0%';
    const p = v / total * 100;
    return (p >= 10 ? String(Math.round(p)) : p < 0.1 ? '<0.1' : p.toFixed(1)) + '%';
  };

  // Bar slots and bands for the two bars: x positions in px across a width of W.
  function flowLayout(cur, pro, W) {
    const total = side => PV_KEYS.reduce((sum, key) => sum + (side[key] || 0), 0);
    const scale = Math.max(total(cur), total(pro)) || 1;
    const stay = {}; const out = {}; const inn = {};
    PV_KEYS.forEach(key => {
      const a = cur[key] || 0; const b = pro[key] || 0;
      stay[key] = key === 'nx' ? 0 : Math.min(a, b);
      out[key] = a - stay[key]; inn[key] = b - stay[key];
    });
    const totalIn = PV_KEYS.reduce((sum, key) => sum + inn[key], 0);
    const bands = PV_KEYS.filter(key => stay[key] > 0).map(key => ({ a: key, b: key, v: stay[key] }));
    PV_KEYS.forEach(a => { if (out[a] > 0) PV_KEYS.forEach(b => { if (inn[b] > 0 && a !== b && totalIn) bands.push({ a, b, v: out[a] * inn[b] / totalIn }); }); });
    const place = side => {
      const keys = PV_KEYS.filter(key => side[key] > 0);
      const usable = W - PV_GAP * Math.max(0, keys.length - 1);
      const slots = {}; let x = 0;
      keys.forEach(key => { const w = side[key] / scale * usable; slots[key] = { x, w }; x += w + PV_GAP; });
      return slots;
    };
    const top = place(cur); const bottom = place(pro);
    const order = key => PV_KEYS.indexOf(key);
    // within a bar slot, a family's bands are laid in family order, so bands going left leave from its left edge
    Object.keys(top).forEach(key => {
      let x = top[key].x;
      bands.filter(f => f.a === key).sort((p, q) => order(p.b) - order(q.b)).forEach(f => { const w = f.v / cur[key] * top[key].w; f.t = [x, x + w]; x += w; });
    });
    Object.keys(bottom).forEach(key => {
      let x = bottom[key].x;
      bands.filter(f => f.b === key).sort((p, q) => order(p.a) - order(q.a)).forEach(f => { const w = f.v / pro[key] * bottom[key].w; f.u = [x, x + w]; x += w; });
    });
    return { top, bottom, bands: bands.filter(f => f.t && f.u) };
  }

  function drawFlow(mode, cur, pro, extra) {
    const W = Math.round(pvArt.clientWidth);
    if (!W) return;
    const sig = JSON.stringify([W, mode, cur, pro, extra]);
    if (sig === pvSig) return;
    const first = !pvDrawn && mode !== 'ghost';
    pvSig = sig;
    const data = mode === 'ghost' ? PV_GHOST : { cur, pro };
    const layout = flowLayout(data.cur, mode === 'current' ? data.cur : data.pro, W);
    const y0 = PV_BAR + 1.5; const y1 = PV_H - PV_BAR - 1.5; const ym = (y0 + y1) / 2;
    const svg = svgEl('svg', { viewBox: '0 0 ' + W + ' ' + PV_H, width: W, height: PV_H, 'aria-hidden': 'true', class: 'pv-svg pv-' + mode + (first && !reduceMotion ? ' pv-in' : '') });
    const defs = svgEl('defs');
    const hatch = svgEl('pattern', { id: 'pvHatch', width: 6, height: 6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' });
    hatch.append(svgEl('rect', { width: 6, height: 6, class: 'pv-hatch-bg' }), svgEl('rect', { width: 2.5, height: 6, class: 'pv-hatch-ln' }));
    defs.append(hatch);
    svg.append(defs);
    const colour = key => key === 'nx' ? (extra === 'Left as cash' ? 'var(--f-ot)' : 'var(--blue-2)') : 'var(--f-' + key + ')';
    const bandsGroup = svgEl('g', { class: 'pv-bands' });
    layout.bands.forEach((f, i) => {
      if (f.t[1] - f.t[0] < .35 && f.u[1] - f.u[0] < .35) return;
      const [x0, x1] = f.t; const [x2, x3] = f.u;
      const d = 'M' + x0.toFixed(1) + ',' + y0 + 'C' + x0.toFixed(1) + ',' + ym + ' ' + x2.toFixed(1) + ',' + ym + ' ' + x2.toFixed(1) + ',' + y1
        + 'L' + x3.toFixed(1) + ',' + y1 + 'C' + x3.toFixed(1) + ',' + ym + ' ' + x1.toFixed(1) + ',' + ym + ' ' + x1.toFixed(1) + ',' + y0 + 'Z';
      const moved = f.a !== f.b;
      const path = svgEl('path', { d, class: 'pv-band' + (moved ? ' mv' : '') });
      path.dataset.a = f.a; path.dataset.b = f.b; path.dataset.v = f.v;
      if (mode === 'ghost') { /* grey, no colour */ }
      else if (mode === 'current') {
        const id = 'pvFade' + i;
        const g = svgEl('linearGradient', { id, gradientUnits: 'userSpaceOnUse', x1: 0, y1: y0, x2: 0, y2: y1 });
        g.append(svgEl('stop', { offset: 0, style: 'stop-color:' + colour(f.a) + ';stop-opacity:1' }), svgEl('stop', { offset: 1, style: 'stop-color:' + colour(f.a) + ';stop-opacity:0' }));
        defs.append(g); path.setAttribute('fill', 'url(#' + id + ')');
      } else if (moved) {
        const id = 'pvMix' + i;
        const g = svgEl('linearGradient', { id, gradientUnits: 'userSpaceOnUse', x1: 0, y1: y0, x2: 0, y2: y1 });
        g.append(svgEl('stop', { offset: .12, style: 'stop-color:' + colour(f.a) }), svgEl('stop', { offset: .88, style: 'stop-color:' + colour(f.b) }));
        defs.append(g); path.setAttribute('fill', 'url(#' + id + ')');
      } else path.style.fill = colour(f.a);
      bandsGroup.append(path);
    });
    svg.append(bandsGroup);
    const bars = svgEl('g', { class: 'pv-bars' });
    const slotRects = (slots, y, side) => Object.entries(slots).forEach(([key, slot]) => {
      const rect = svgEl('rect', { x: slot.x.toFixed(1), y, width: Math.max(slot.w, 1.5).toFixed(1), height: PV_BAR, rx: Math.min(3, slot.w / 2).toFixed(1), class: 'pv-seg' + (key === 'nx' ? ' nx' : '') });
      rect.dataset.a = key; rect.dataset.b = key; rect.dataset.side = side;
      if (mode !== 'ghost') rect.style.fill = key === 'nx' ? 'url(#pvHatch)' : colour(key);
      if (key === 'nx') rect.style.setProperty('--nx', colour(key));
      bars.append(rect);
    });
    slotRects(layout.top, 0, 'cur');
    if (mode === 'current') bars.append(svgEl('rect', { x: .5, y: PV_H - PV_BAR + .5, width: W - 1, height: PV_BAR - 1, rx: 3, class: 'pv-slot' }));
    else slotRects(layout.bottom, PV_H - PV_BAR, 'pro');
    svg.append(bars);
    const old = pvArt.querySelector('svg');
    if (old) old.replaceWith(svg); else pvArt.prepend(svg);
    if (mode !== 'ghost') pvDrawn = true;
    pvTip.hidden = true;
    preview.classList.remove('pv-focus');
  }

  // Hover: a band, a bar slot or a legend row lights up its families and dims the rest; bands and slots also
  // show a small card with the amount.
  function pvFocus(test) {
    preview.classList.toggle('pv-focus', Boolean(test));
    preview.querySelectorAll('.pv-band, .pv-seg, .pv-li').forEach(node => node.classList.toggle('on', Boolean(test) && test(node)));
  }
  function pvPoint(event) {
    const target = event.target.closest && event.target.closest('.pv-band, .pv-seg');
    if (!target || !pvLast || pvLast.mode === 'ghost') { pvFocus(null); pvTip.hidden = true; return; }
    const { a, b } = target.dataset;
    let title; let text;
    if (target.classList.contains('pv-seg')) {
      const side = target.dataset.side === 'cur' ? pvLast.cur : pvLast.pro;
      const total = target.dataset.side === 'cur' ? pvLast.curT : pvLast.proT;
      title = PV_NAME(a) + (target.dataset.side === 'cur' ? ' · current' : ' · proposed');
      text = dollars.format(side[a] || 0) + (a === 'nx' ? '' : ' · ' + pctOf(side[a], total));
      pvFocus(node => node.dataset.a === a || node.dataset.b === a);
    } else {
      const v = Number(target.dataset.v);
      title = a === b ? PV_NAME(a) + (pvLast.mode === 'current' ? '' : ' · kept') : PV_NAME(a) + ' → ' + PV_NAME(b);
      text = dollars.format(Math.round(v));
      pvFocus(node => node === target || (!node.classList.contains('pv-band') && (node.dataset.a === a || node.dataset.a === b)));
    }
    pvTip.replaceChildren(el('b', '', title), el('span', '', text));
    pvTip.hidden = false;
    const box = pvArt.getBoundingClientRect();
    const half = pvTip.offsetWidth / 2;
    const x = Math.min(Math.max(event.clientX - box.left, half), box.width - half);
    style(pvTip, 'left', x.toFixed(0) + 'px');
    style(pvTip, 'top', Math.max(event.clientY - box.top, 0).toFixed(0) + 'px');
  }
  if (pvArt) {
    pvArt.addEventListener('pointermove', pvPoint);
    pvArt.addEventListener('pointerdown', pvPoint);
    pvArt.addEventListener('pointerleave', () => { pvFocus(null); pvTip.hidden = true; });
    if (window.ResizeObserver) new ResizeObserver(() => { if (pvLast) drawFlow(pvLast.mode, pvLast.cur, pvLast.pro, pvLast.extra); }).observe(pvArt);
  }

  function renderPreview(current, active) {
    if (!preview) return;
    const cur = {}; const pro = {};
    current.rows.forEach(item => { if (item.amount > 0) cur[familyOf(item.type)] = (cur[familyOf(item.type)] || 0) + item.amount; });
    const hasCurrent = current.total > 0;
    const hasProposal = hasCurrent && Boolean(active) && !proposedSection.hidden && active.total > 0;
    if (hasProposal) active.items.forEach(item => { if (item.amount > 0) pro[familyOf(item.type)] = (pro[familyOf(item.type)] || 0) + item.amount; });
    const curT = current.total; const proT = hasProposal ? active.total : 0;
    const mode = !hasCurrent ? 'ghost' : hasProposal ? 'proposal' : 'current';
    preview.classList.toggle('pv-empty', !hasCurrent);
    preview.classList.toggle('pv-nopro', !hasProposal);
    // what balances the two bars: new money on the top bar, or what is left as cash on the bottom one
    const net = hasProposal ? proT - curT : 0;
    const extra = net > 0 ? 'New money' : net < 0 ? 'Left as cash' : '';
    const curSide = Object.assign({}, cur, net > 0 ? { nx: net } : {});
    const proSide = Object.assign({}, pro, net < 0 ? { nx: -net } : {});
    pvLast = { mode, cur: curSide, pro: proSide, extra, curT, proT };
    drawFlow(mode, curSide, proSide, extra);

    const all = panels();
    put($('pvCount'), hasProposal && all.length > 1 ? 'Proposal ' + (all.indexOf(active.panel) + 1) + ' of ' + all.length : '');
    put($('pvName'), hasProposal ? active.name : hasCurrent ? 'Current portfolio' : 'Waiting for holdings');
    put($('pvCurV'), hasCurrent ? dollars.format(curT) : '—');
    put($('pvProV'), hasProposal ? dollars.format(proT) : '—');
    put($('pvProK'), hasProposal || !hasCurrent ? 'Proposed' : 'Proposed · not started');

    // the ledger under the drawing: each family's share before and after, and the dollar change
    const legend = $('pvLegend');
    let head = legend.querySelector(':scope > .pv-lh');
    if (!head) {
      head = el('li', 'pv-lh'); head.setAttribute('aria-hidden', 'true');
      head.append(el('span', '', 'Asset family'), el('span', ''), el('span', ''));
      legend.prepend(head);
    }
    put(head.children[1], 'Share');
    put(head.children[2], hasProposal ? 'Change' : 'Amount');
    FAMILIES.forEach(family => {
      let item = legend.querySelector(':scope > [data-f="' + family.key + '"]');
      if (!item) {
        item = el('li', 'pv-li'); item.dataset.f = family.key; item.dataset.a = family.key; item.dataset.b = family.key;
        const shares = el('span', 'pv-sh');
        shares.append(el('span', 'pv-s0'), el('span', 'pv-arr', '→'), el('span', 'pv-s1'));
        item.append(el('span', 'pv-fam', family.name), shares, el('span', 'pv-d'));
        item.addEventListener('pointerenter', () => pvFocus(node => node.dataset.a === family.key || node.dataset.b === family.key));
        item.addEventListener('pointerleave', () => pvFocus(null));
        legend.append(item);
      }
      const a = cur[family.key] || 0; const b = pro[family.key] || 0;
      const show = a > 0 || (hasProposal && b > 0);
      item.hidden = !show;
      if (!show) return;
      const [s0, , s1] = item.children[1].children;
      put(s0, pctOf(a, curT));
      put(s1, hasProposal ? pctOf(b, proT) : '');
      const d = hasProposal ? b - a : 0;
      put(item.children[2], hasProposal ? (d ? signed(d) : '—') : dollars.format(a));
      item.dataset.trend = !hasProposal ? 'flat' : d > 0 ? 'up' : d < 0 ? 'down' : 'flat';
      attr(item, 'title', hasProposal ? family.name + ': ' + dollars.format(a) + ' → ' + dollars.format(b) : family.name + ': ' + dollars.format(a));
      attr(item, 'aria-label', hasProposal
        ? family.name + ', ' + pctOf(a, curT) + ' now, ' + pctOf(b, proT) + ' proposed, ' + (d ? (d > 0 ? 'up ' : 'down ') + dollars.format(Math.abs(d)) : 'no change')
        : family.name + ', ' + pctOf(a, curT) + ', ' + dollars.format(a));
    });

    // the strip along the bottom: the same figures as the turnover strip under the proposal rows
    const stats = $('pvStats');
    stats.hidden = !hasProposal;
    if (hasProposal) {
      const cells = [['Rows changed', active.changed + ' of ' + active.items.length], ['Sold', dollars.format(active.sold)], ['Bought', dollars.format(active.bought)]];
      if (net) cells.push([extra, (net > 0 ? '+' : '') + dollars.format(Math.abs(net))]);
      const sig = JSON.stringify(cells);
      if (stats.dataset.sig !== sig) {
        stats.dataset.sig = sig;
        stats.style.setProperty('--n', cells.length);
        stats.classList.toggle('pv-2x2', cells.length === 4 && cells.some(([, v]) => v.length > 9));
        stats.replaceChildren(...cells.map(([k, v], i) => {
          const cell = el('div', 'pv-st' + (i === 3 ? ' nx' : ''));
          cell.append(el('span', 'pv-st-k', k), el('strong', 'pv-st-v', v));
          return cell;
        }));
      }
    }
    const foot = $('pvFoot');
    foot.hidden = hasProposal;
    if (!hasProposal) {
      const families = FAMILIES.filter(family => cur[family.key] > 0).length;
      put(foot, hasCurrent
        ? current.rows.length + (current.rows.length === 1 ? ' holding' : ' holdings') + ' in ' + families + (families === 1 ? ' asset family' : ' asset families') + '. Add a proposal in step 04 to see where the money moves.'
        : 'Import a client file or add holdings in step 03. This card then shows how the money moves from today’s mix to the proposal.');
    }
  }

  /* ---------- 9. results headline and scorecard ---------- */
  // app.js writes the verdict as one sentence. ui.js shows a copy split at the first ":" or ",": the verdict in ink,
  // the reason in grey. In "Best after costs on this backtest: <strategy>." the strategy name is the answer, so it
  // gets the ink. app.js's sentence stays in the page, visually hidden, for screen readers.
  const headline = $('resultsHeadline');
  function verdictLine() {
    if (!headline) return;
    const text = headline.textContent.trim();
    let copy = headline.nextElementSibling;
    if (!copy || !copy.classList.contains('verdict-line')) {
      copy = el('p', 'verdict-line');
      copy.setAttribute('aria-hidden', 'true');
      headline.after(copy);
    }
    if (copy.dataset.text === text) return;
    copy.dataset.text = text;
    const match = /^(.+?[:,.])\s+(.+)$/.exec(text);
    if (!match) { copy.replaceChildren(el('span', 'vl-strong', text)); return; }
    const answerLast = /^Best\b/.test(text);
    copy.replaceChildren(el('span', answerLast ? 'vl-soft' : 'vl-strong', match[1]), ' ', el('span', answerLast ? 'vl-strong' : 'vl-soft', match[2]));
  }

  const score = $('scorecard');
  function cellText(cell, part) {
    if (!cell) return '—';
    if (part === 'sub') { const small = cell.querySelector('small'); return small ? small.textContent.replace(/\s*real$/, '') : '—'; }
    return (cell.firstChild && cell.firstChild.nodeType === 3 ? cell.firstChild.textContent : cell.textContent).trim();
  }
  function renderScore() {
    if (!score) return;
    // the strategy comparison table; when the backtest is incomplete there is none (the first table is the issues list)
    const table = Array.from(resultsBody.querySelectorAll('.result-table'))
      .find(node => { const th = node.querySelector('thead th'); return th && th.textContent.trim() === 'Strategy'; });
    if (!table || resultsSection.hidden) { score.replaceChildren(); score.hidden = true; return; }
    const heads = Array.from(table.querySelectorAll('thead th')).map(th => th.textContent.trim());
    const rows = Array.from(table.querySelectorAll('tbody tr'));
    if (!rows.length) { score.hidden = true; return; }
    const current = rows[0];
    // what the backtest itself picked (it sets the badge): the recommended row; else the proposal under review (its
    // costs are what to check); else the current portfolio
    const reviewed = rows.find(row => row.dataset.review);
    const backtestPick = rows.find(row => row.classList.contains('picked')) || reviewed || current;
    // the tiles follow the proposal the answer at the top suggests, when it is one the advisor entered, so its
    // day-1 cost and break-even show even when history alone did not confirm the switch
    const suggestedName = resultsBody.querySelector('[data-suggested]')?.dataset.suggested;
    const suggestedRow = suggestedName
      ? rows.find(row => row.cells[0] && row.cells[0].textContent.trim() === 'Proposal · ' + suggestedName)
      : null;
    const picked = suggestedRow || backtestPick;
    const col = prefix => heads.findIndex(text => text.startsWith(prefix));
    const wealthCols = heads.map((text, index) => (text.startsWith('Wealth at') ? index : -1)).filter(index => index >= 0);
    const lastWealth = wealthCols.length ? wealthCols[wealthCols.length - 1] : -1;
    const age = lastWealth >= 0 ? (heads[lastWealth].match(/\d+/) || [''])[0] : '';
    const metrics = [
      ['Day-1 cost', col('Day-1 cost'), 'main'],
      ['Break-even', col('Break-even'), 'main'],
      [heads[heads.findIndex(text => text.endsWith('yearly return'))], heads.findIndex(text => text.endsWith('yearly return')), 'main'],
      [heads[col('Worst fall')], col('Worst fall'), 'main'],
      [age ? 'Wealth at ' + age + ', after inflation' : 'Wealth, after inflation', lastWealth, 'sub']
    ].filter(([, index]) => index >= 0);
    const same = picked === current;
    const backtestKeeps = backtestPick === current;
    const name = cellText(picked.cells[0], 'main');
    // nothing picked means the server neither recommended a proposal nor said to retain: a review, not a keep
    const badge = backtestPick.dataset.review ? 'Needs review'
      : !backtestKeeps ? 'Recommended' : current.classList.contains('picked') ? 'Retain current' : 'Needs review';
    // Why these figures: which portfolio the tiles show, what its day-1 cost is made of, and how each proposal compares.
    const cagrCol = heads.findIndex(text => text.endsWith('yearly return'));
    const span = cagrCol >= 0 ? heads[cagrCol].replace(' yearly return', '') : '';
    const cell = (row, prefix) => (col(prefix) >= 0 ? cellText(row.cells[col(prefix)], 'main') : '—');
    const paidBack = row => {
      const text = cell(row, 'Break-even'), free = cell(row, 'Day-1 cost') === '$0';
      if (text === 'Not within horizon') return free ? 'Never catches up with the current portfolio.' : 'The cost is never earned back.';
      if (/^0\.0 yrs$/.test(text)) return free ? '' : 'The cost is earned back at once.';
      return /yrs$/.test(text) ? 'The cost is earned back in ' + text.replace(' yrs', ' years') + '.' : '';
    };
    const costOf = row => {
      const cost = cell(row, 'Day-1 cost');
      if (cost === '$0' && cell(row, 'Verdict') === 'Review: unpriced costs')
        return 'Shows $0 on day one only because some costs could not be priced (a taxable holding it sells has no cost basis).';
      return cost === '$0' ? 'Costs $0 on day one: nothing taxable is sold.'
        : 'Costs ' + cost + ' on day one' + (row.dataset.costs ? ': ' + row.dataset.costs : '') + '.';
    };
    const versus = row => 'Returned ' + cellText(row.cells[cagrCol], 'main') + ' a year vs ' + cellText(current.cells[cagrCol], 'main')
      + ' for the current portfolio (' + span + '). Worst fall ' + cell(row, 'Worst fall') + ' vs ' + cell(current, 'Worst fall') + '.';
    const sentence = row => {
      const label = cellText(row.cells[0], 'main').replace(/^(Full proposal \(PI\)|Selective \(RI\)) · /, '');
      return [label + '. ' + costOf(row), versus(row), paidBack(row)].filter(Boolean).join(' ');
    };
    const proposals = rows.filter(row => /^Full proposal \(PI\)/.test(cellText(row.cells[0], 'main')));
    const why = [];
    if (same) {
      why.push(!proposals.length
        ? 'Showing the current portfolio. No proposal was entered, so nothing is sold and the day-1 cost is $0.'
        : badge === 'Retain current'
          ? 'Showing the current portfolio: no proposal beat it on past data after costs. Keeping it costs $0 on day one.'
          : 'Showing the current portfolio: history could not confirm a proposal. Keeping it costs $0 on day one.');
      proposals.slice(0, 3).forEach(row => why.push(sentence(row)));
    } else {
      why.push('Showing the proposal ' + (picked === backtestPick && badge === 'Recommended' ? 'the backtest recommends'
        : picked === backtestPick ? 'under review' : 'suggested at the top') + '. The current portfolio’s figure is under each number.');
      if (picked.dataset.trades) why.push('Approved changes only is the proposal with just the changes that passed the history check: '
        + picked.dataset.trades + '. Every other holding stays as it is.');
      why.push(sentence(picked));
    }
    const key = name + '|' + badge + '|' + why.join(' ') + '|' + metrics.map(([, index, part]) => cellText(picked.cells[index], part) + '/' + cellText(current.cells[index], part)).join('|');
    if (score.dataset.key === key) { score.hidden = false; return; }
    score.dataset.key = key;
    const head = el('div', 'sc-head');
    head.append(el('span', 'sc-badge' + (backtestKeeps ? ' keep' : ''), 'Backtest: ' + badge), el('b', 'sc-name', name));
    const grid = el('div', 'sc-grid');
    // the wealth tile reads better as $1.66B / $46.4M / $820K than as a ten-digit figure
    const shortMoney = text => {
      const match = /^(-?)\$([\d,]+(?:\.\d+)?)$/.exec(text.trim());
      if (!match) return text;
      const value = Number(match[2].replace(/,/g, ''));
      const [scale, unit] = value >= 1e9 ? [1e9, 'B'] : value >= 1e6 ? [1e6, 'M'] : value >= 1e3 ? [1e3, 'k'] : [1, ''];
      const short = value / scale;
      return match[1] + '$' + (unit ? short.toFixed(short >= 100 ? 0 : short >= 10 ? 1 : 2) : String(value)) + unit;
    };
    metrics.forEach(([label, index, part]) => {
      // a tile fits a short value: "Not within horizon" (break-even never reached) becomes "Never"
      const show = text => (part === 'sub' ? shortMoney(text) : text === 'Not within horizon' ? 'Never' : text);
      const tile = el('div', 'sc-tile');
      const full = cellText(picked.cells[index], part);
      // the current portfolio is kept: say so, instead of a bare $0 and a dash that read like the proposal's figures
      const keptText = same && proposals.length ? { 'Day-1 cost': 'No switch', 'Break-even': 'Not needed' }[label] : null;
      const value = el('b', 'sc-v', keptText || show(full));
      if (keptText) value.title = 'The current portfolio is kept, so nothing is sold: ' + (label === 'Day-1 cost' ? 'no day-1 cost' : 'no cost to earn back');
      else if (full === 'Not needed') value.title = 'There is no day-1 cost, so there is nothing to earn back';
      else if (full === 'Costs not priced') value.title = 'Some day-1 costs could not be priced, so the time to earn them back is unknown';
      else if (full === 'Current kept') value.title = 'No proposed change was approved, so the current portfolio is kept';
      else if (show(full) !== full) value.title = full === 'Not within horizon'
        ? 'The day-1 cost is not paid back within the planning horizon' : full;  // the full text on hover
      tile.append(el('span', 'sc-k', label), value);
      if (!same) tile.append(el('span', 'sc-was', 'Current ' + show(cellText(current.cells[index], part))));
      // the current portfolio is shown: put each proposal's figure under it, so its cost is always on screen
      else if (proposals.length) {
        const theirs = proposals.slice(0, 3).map(row => show(cellText(row.cells[index], part)));
        const line = el('span', 'sc-was', (theirs.length > 1 ? 'Proposals ' : 'Proposal ') + theirs.join(' / '));
        line.title = proposals.slice(0, 3).map(row => cellText(row.cells[0], 'main')).join(' / ');
        tile.append(line);
      }
      grid.append(tile);
    });
    const reason = el('div', 'sc-why');
    reason.append(el('b', 'sc-why-k', 'Why these figures'), ...why.map(text => el('p', '', text)));
    score.replaceChildren(head, grid, reason);
    score.hidden = false;
    celebrate(grid, backtestKeeps || Boolean(backtestPick.dataset.review));
  }

  // Count a figure such as "$12,000", "8.4%", "-24.6%" or "3.4 yrs" up from zero; other text is left alone.
  function countUp(node) {
    const text = node.textContent;
    const match = /^([^\d−-]*)([−-]?)([\d,]*\.?\d+)(.*)$/.exec(text);
    if (!match || reduceMotion) return;
    const [, pre, sign, digits, post] = match;
    const target = Number(digits.replace(/,/g, ''));
    const decimals = (digits.split('.')[1] || '').length;
    const comma = digits.includes(',');
    const fmt = v => pre + sign + (comma ? v.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals }) : v.toFixed(decimals)) + post;
    const began = performance.now();
    const step = now => {
      const t = Math.min(1, Math.max(0, (now - began) / 900));
      node.textContent = t === 1 ? text : fmt(target * (1 - Math.pow(1 - t, 3)));
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  // New results: figures count up and the verdict is highlighted in (CSS reveal). No confetti: this is advice.
  function celebrate(grid) {
    grid.querySelectorAll('.sc-v').forEach(countUp);
    if (reduceMotion) return;
    resultsSection.classList.remove('reveal');
    void resultsSection.offsetWidth;            // restart the CSS reveal
    resultsSection.classList.add('reveal');
  }

  const printButton = $('printReport');
  if (printButton) printButton.addEventListener('click', () => { try { window.print(); } catch (error) { /* printing blocked by the host */ } });

  /* ---------- 10. keyboard: Ctrl/Cmd + Enter runs the analysis ---------- */
  document.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || !(event.ctrlKey || event.metaKey)) return;
    const run = $('run');
    if (!run || proposedSection.hidden || run.disabled) return;
    event.preventDefault();
    run.click();
  });
  const kbd = document.querySelector('.kbd-hint');
  if (kbd && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)) kbd.firstElementChild.textContent = '⌘';

  /* ---------- 11. layout helpers ---------- */
  const header = document.querySelector('.bar');
  function measureBar() {
    const h = Math.round(header.getBoundingClientRect().height) + 'px';
    if (document.documentElement.style.getPropertyValue('--bar-h') !== h) document.documentElement.style.setProperty('--bar-h', h);
  }
  function progress() {
    const done = stepLinks.filter(link => link.classList.contains('ok')).length;
    const value = Math.round(done / stepLinks.length * 100) + '%';
    if (document.documentElement.style.getPropertyValue('--progress') !== value) document.documentElement.style.setProperty('--progress', value);
  }
  const heroStart = $('heroStart');
  if (heroStart) heroStart.addEventListener('click', () => {
    $('s-client').scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
    const first = form.querySelector('#identity input');
    if (first) setTimeout(() => first.focus({ preventScroll: true }), reduceMotion ? 0 : 450);
  });
  // Header "Run analysis": shown once proposals are open; it presses app.js's own Run button.
  const barRun = $('barRun');
  if (barRun) barRun.addEventListener('click', () => { const run = $('run'); if (run && !run.disabled) run.click(); });
  // Header "Generate proposal": shown once there are results, beside Run analysis; it presses the results' own
  // Generate proposal button (app.js), so it is enabled exactly when that one is and says why when it is not.
  const barProposal = $('barProposal');
  if (barProposal) barProposal.addEventListener('click', () => {
    const generate = $('generateProposal');
    if (generate && !generate.disabled) generate.click();
  });
  function headerRun() {
    if (barRun) {
      const run = $('run');
      barRun.hidden = proposedSection.hidden;
      barRun.disabled = Boolean(run && run.disabled);
    }
    if (barProposal) {
      const generate = $('generateProposal');
      barProposal.hidden = !generate || resultsSection.hidden;
      barProposal.disabled = !generate || generate.disabled;
      const status = ($('proposalStatus')?.textContent || '').trim();
      barProposal.title = barProposal.disabled ? (status || 'Available once the analysis has finished') : 'Download the client proposal PDF';
    }
  }
  const heroImport = $('heroImport');
  if (heroImport) heroImport.addEventListener('click', () => $('import').click());

  /* ---------- 12. risk score control ---------- */
  const RISK_ZONES = [{ name: 'Conservative', from: 1, to: 3 }, { name: 'Moderate', from: 4, to: 6 }, { name: 'Growth', from: 7, to: 8 }, { name: 'Aggressive', from: 9, to: 10 }];
  function riskControl() {
    const input = form.querySelector('input[name="risk_tolerance"]');
    if (!input) return;
    const label = input.closest('label');
    let seg = label.querySelector(':scope > .risk-seg');
    if (!seg) {
      seg = el('div', 'risk-seg');
      seg.setAttribute('aria-hidden', 'true');          // the number input remains the accessible control
      for (let i = 1; i <= 10; i += 1) {
        const button = el('button', '', String(i));
        button.type = 'button';
        button.tabIndex = -1;
        button.addEventListener('click', event => {
          event.preventDefault();
          input.value = String(i);
          input.dispatchEvent(new Event('input', { bubbles: true }));
          input.dispatchEvent(new Event('change', { bubbles: true }));
        });
        seg.append(button);
      }
      // the four bands of the scale, each under its own stretch of the rail (1-3, 4-6, 7-8, 9-10)
      const zones = el('div', 'risk-zones');
      zones.setAttribute('aria-hidden', 'true');
      RISK_ZONES.forEach(z => { const s = el('span', 'rz', z.name); s.style.gridColumn = 'span ' + (z.to - z.from + 1); s.dataset.z = z.name; zones.append(s); });
      const word = el('span', 'risk-word', '');
      word.setAttribute('aria-hidden', 'true');
      label.append(seg, zones, word);
    }
    const raw = num(input.value);
    const v = raw !== null && raw >= 1 && raw <= 10 ? Math.round(raw) : null;
    const zone = v === null ? null : RISK_ZONES.find(z => v >= z.from && v <= z.to);
    put(label.querySelector('.risk-word'), zone ? 'of 10 · ' + zone.name : 'of 10');
    label.querySelectorAll('.rz').forEach(s => s.classList.toggle('on', !!zone && s.dataset.z === zone.name));
    style(seg, '--v', v === null ? '' : String((v - 1) / 9));
    seg.classList.toggle('set', v !== null);
    Array.from(seg.children).forEach((button, index) => {
      button.classList.toggle('on', v === index + 1);
      button.classList.toggle('fill', v !== null && index + 1 < v);
    });
  }

  /* ---------- 12b. evaluation ages: quick-pick chips under the text box ----------
   * Each chip adds or removes one age; the text box stays the source of truth (and takes any other age). */
  function ageChips() {
    const input = form.querySelector('input[name="eval_ages"]');
    if (!input) return;
    const label = input.closest('label');
    const now = formNum('current_age');
    const chosen = new Set((input.value || '').split(/[,\s]+/).map(Number).filter(a => Number.isInteger(a) && a > 0));
    const options = [60, 65, 70, 75, 80, 85, 90, 95, 100].filter(a => now === null || a > now);
    chosen.forEach(a => { if (!options.includes(a)) options.push(a); });
    options.sort((a, b) => a - b);
    let row = label.querySelector(':scope > .age-chips');
    const key = options.join(',') + '|' + [...chosen].sort((a, b) => a - b).join(',');
    if (row && row.dataset.key === key) return;
    if (!row) {
      row = el('div', 'age-chips');
      row.setAttribute('role', 'group');
      row.setAttribute('aria-label', 'Evaluation ages: quick pick');
      label.append(row);
    }
    row.dataset.key = key;
    row.replaceChildren(...options.map(age => {
      const on = chosen.has(age);
      const chip = el('button', 'age-chip' + (on ? ' on' : ''), String(age));
      chip.type = 'button';
      chip.setAttribute('aria-pressed', String(on));
      chip.addEventListener('click', event => {
        event.preventDefault();
        const next = new Set(chosen);
        if (next.has(age)) next.delete(age); else next.add(age);
        input.value = [...next].sort((a, b) => a - b).join(', ');
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
      });
      return chip;
    }));
  }

  /* ---------- 12c. contract terms: a status line on each folded box ---------- */
  function termsStatus() {
    form.querySelectorAll('details.terms-box').forEach(box => {
      const labels = Array.from(box.querySelectorAll('.terms > label')).filter(label => !label.hidden);
      const inputs = labels.map(label => label.querySelector('input, select')).filter(Boolean);
      const need = inputs.filter(input => input.required && !input.value.trim()).length;
      const filled = inputs.filter(input => input.value.trim()).length;
      const summary = box.querySelector('summary');
      // right-hand side: one tick per field (filled, still required, optional and empty), the count, and a plain
      // word for the state: "2 required" in amber, or a check and "Ready" once nothing required is missing
      let meta = summary.querySelector('.terms-meta');
      if (!meta) { meta = el('span', 'terms-meta'); summary.append(meta); }
      let meter = summary.querySelector('.terms-ticks');
      if (!meter) { meter = el('span', 'terms-ticks'); meter.setAttribute('aria-hidden', 'true'); meta.before(meter); }
      let chip = summary.querySelector('.terms-chip');
      if (!chip) { chip = el('span', 'terms-chip'); summary.append(chip); }
      const marks = inputs.map(input => (input.value.trim() ? 'f' : input.required ? 'r' : 'o')).sort((a, b) => 'fro'.indexOf(a) - 'fro'.indexOf(b)).join('');
      if (meter.dataset.marks !== marks) {
        meter.dataset.marks = marks;
        meter.replaceChildren(...marks.split('').map(m => el('i', 'tk-' + m)));
        meter.classList.toggle('solo', marks.length < 2);
      }
      put(meta, labels.length ? filled + ' of ' + labels.length : '');
      put(chip, need ? need + ' required' : 'Ready');
      const state = need ? 'need' : 'done';
      if (box.dataset.state !== state) box.dataset.state = state;
    });
  }
  // a field the browser flags (Continue, Export, Run analysis) may sit in a folded box: open it first
  form.addEventListener('invalid', event => {
    const box = event.target.closest && event.target.closest('details');
    if (box && !box.open) box.open = true;
  }, true);

  /* ---------- 12d. reveal on scroll ---------- */
  const revealed = new WeakSet();
  const revealer = !reduceMotion && 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
    entries.forEach(entry => {
      if (!entry.isIntersecting) return;
      entry.target.classList.add('rv-in');
      revealer.unobserve(entry.target);
    });
  }, { rootMargin: '0px 0px -8% 0px', threshold: 0.06 }) : null;
  function reveal() {
    if (!revealer) return;
    document.querySelectorAll('main .card, main .ledger, main .iv, #proposed, .compare-settings, .missing').forEach(node => {
      if (revealed.has(node)) return;
      revealed.add(node);
      const box = node.getBoundingClientRect();
      if (box.top < window.innerHeight && box.bottom > 0) return;   // already on screen: no entrance
      node.classList.add('rv');
      revealer.observe(node);
    });
  }

  /* ---------- 13. friendlier validation text ---------- */
  function friendly(input) {
    const v = input.validity;
    if (v.valid) return '';
    if (v.customError) return input.validationMessage;
    if (v.valueMissing) return 'Needed before you can continue.';
    if (v.rangeUnderflow) return 'Use ' + input.min + ' or more.';
    if (v.rangeOverflow) return 'Use ' + input.max + ' or less.';
    if (v.stepMismatch) return input.step === '1' ? 'Use a whole number.' : 'Use at most two decimal places.';
    if (v.badInput) return 'Enter a number.';
    return input.validationMessage;
  }
  function showError(input) {
    const label = input.closest && input.closest('label');
    if (!label || !input.validity) return;
    let msg = label.querySelector(':scope > .err-msg');
    const text = friendly(input);
    if (!text) { if (msg) msg.remove(); return; }
    if (!msg) { msg = el('span', 'err-msg'); msg.setAttribute('role', 'alert'); label.append(msg); }
    put(msg, text);
  }
  const recheck = event => {
    const label = event.target.closest && event.target.closest('label');
    if (label && label.querySelector(':scope > .err-msg')) showError(event.target);
  };
  form.addEventListener('invalid', event => showError(event.target), true);
  form.addEventListener('input', recheck);
  form.addEventListener('change', recheck);

  /* =========================================================================
     14. Info icons and tooltips
     ========================================================================= */
  const TIPS = {
    // Client details
    persona_id:               'Enter a short ID to find this client in exported or imported files.',
    persona_name:             'Enter a name or label to identify whose investments are being analyzed.',
    current_age:              'Enter the client\'s age in years.',
    retirement_age:           'Enter the age the client expects to retire. Leave blank if unknown.',
    eval_ages:                'Enter ages separated by commas, such as 60, 70, 80, 90. Leave blank to use the defaults.',
    risk_tolerance:           'Enter a score from 1 (very cautious) to 10 (very aggressive), if known.',
    state_code:               'Choose the client\'s US state if known. It helps estimate state income taxes.',
    filing_status:            'Choose the client\'s tax filing status if known. It helps estimate taxes.',
    // Income and retirement needs
    current_earned_income:    'Enter yearly income from work, in dollars. Leave blank if unknown.',
    other_retire_income:      'Enter expected yearly income besides portfolio withdrawals, such as Social Security or a pension.',
    social_security_income:   'Enter the expected yearly Social Security benefit in today\'s dollars. Leave blank if none or unknown.',
    social_security_start_age:'Enter the age Social Security payments begin. Leave blank to use the default age of 67.',
    annual_income_need:       'Enter the client\'s expected yearly retirement spending, in dollars.',
    spendingUnit:             'Choose how to enter retirement spending: a dollar amount a year, or a percentage of the balance at retirement (the tool turns it into dollars).',
    min_liquidity_buffer:     'Enter the minimum amount that should remain readily available after transition costs.',
    withdrawal_strategy:      'Choose the order money is drawn in retirement. Conventional: taxable accounts, then tax-deferred (traditional IRA, non-qualified annuities), then Roth. Tax-aware: the traditional IRA first, up to the top of the chosen federal bracket and no more than the year\'s need, then the conventional order. Within each, cash first, then the overweight side of the stock/bond mix, then the other side, annuities last. RMDs apply either way.',
    spending_rule:            'Fixed: spending is the retirement income need, raised by inflation each year. Guardrails: when the draw from the portfolio drifts 20% above the first retirement year\'s rate, spending is cut 10%; it is restored (never above the plan) when the rate drifts 20% below.',
    cash_reserve:             'Spend cash first, or keep the minimum liquidity reserve untouched in years the stock side did not fall, so that it is there to spend in a down year instead of selling stocks low.',
    withdrawal_rate_rule:     'Enter the planned yearly withdrawal as a percentage of the balance at retirement. Used only when the retirement income need and the earned income are blank: spending is then this rate times the starting balance, raised by inflation each year.',
    inflation_assumption:     'Enter the expected yearly increase in prices as a percentage.',
    // Holdings and proposals
    asset_class:              'Choose the closest type of investment. This determines which data and method the analysis can use.',
    proposed_asset_class:     'Choose the type of investment being considered for this proposal.',
    ticker:                   'Enter the fund or stock\'s market symbol, such as VTI or AAPL, or a coin\'s symbol, such as BTC. For a stock not found, choose its industry.',
    commodity:                'Choose which commodity benchmark this holding tracks, such as Gold or WTI crude oil.',
    industry:                 'Choose the stock\'s industry when its ticker is not recognized. The stock will be analyzed using that industry.',
    stock_size:               'Choose the company\'s size if known. It affects the assumed company-specific risk; Large is the default.',
    current_market_value:     'Enter the holding\'s current market value in US dollars.',
    proposed_value:           'Enter the amount to hold after the proposed change. Use 0 to sell the holding completely.',
    advisory_fee:             'Enter the yearly advisory fee as a percentage. Leave blank if unknown.',
    cost_basis:               'Enter the total dollar amount originally paid for this holding, used to estimate capital-gains tax if sold.',
    purchase_date:            'Enter when this holding was bought, to determine whether a sale is short-term or long-term for taxes.',
    replaces:                 'Select the current holding this proposed investment replaces. Leave blank for a new purchase.',
    holding_id:               'This ID is assigned by the app. You do not need to enter anything.',
    weight:                   'This holding\'s share of the total current portfolio, shown as a percentage.',
    option_name:              'Enter a short name to distinguish this proposal from the others.',
    client_notes:             'Enter any client goals, restrictions, or extra context to save with the client file.',
    // Fund and annuity terms
    expense_ratio:            'Enter the fund\'s yearly operating cost as a percentage, usually listed in its prospectus.',
    exit_surrender_pct:       'Enter the one-time sales charge as a percentage, if the fund charges one when sold. Enter 0 if none.',
    annuity_index:            'Choose the market index this annuity uses to calculate interest credits.',
    fixed_rate:               'Enter the fixed annuity\'s guaranteed yearly growth rate as a percentage.',
    cap_rate:                 'Enter the maximum yearly interest credit as a percentage, if stated in the contract.',
    floor_rate:               'Enter the minimum yearly interest credit as a percentage, if stated in the contract.',
    participation_rate:       'Enter the percentage of the index\'s gain credited by the contract.',
    annuity_issue_date:       'Enter the date the annuity contract began.',
    annuity_wrapper:          'Qualified: traditional IRA (or other pre-tax account) for a contract held there; Qualified: Roth IRA for one held in a Roth; Non-qualified for other money.',
    contract_status:          'Choose whether the contract is still accumulating value or has started paying income.',
    annuity_term_years:       'Enter the number of years in the contract\'s accumulation period.',
    surrender_schedule:       'Enter the surrender charge percentage for each contract year, separated by commas. Enter 0 if there is no charge.',
    free_withdrawal_pct:      'Enter the percentage of the contract that can be withdrawn each year without a surrender charge.',
    payout_rate:              'Enter the payout as a percentage of the original premium for each payment.',
    payout_amount:            'Enter the dollar amount of each payment if you know it. Use this or the payout rate.',
    payout_frequency:         'Choose how often the annuity pays income.',
    payout_start_date:        'Enter the date annuity payments began or are expected to begin.',
    // After-tax comparison & backtest assumptions
    cmpWorst:                 'Enter the largest modeled one-year loss as a percentage.',
    cmpMildest:               'Enter the smallest modeled bad-year loss as a percentage.',
    cmpBad:                   'Enter how many bad years to model in a typical 20-year period. The default is based on historical data.',
    cmpDraws:                 'Enter how many possible market paths to compare. More simulations can take longer.',
    btYears:                  'Enter a custom backtest window length in years, or leave blank for the standard 1, 3, 5, and 10-year windows.',
    btStep:                   'Enter how many months to slide the rolling backtest window between samples.',
    proposalOption:           'Choose which proposal option to include in the generated client proposal document.',
    // Result table / chart column keys (matched by substring)
    'Strategy':               'The portfolio being compared: Current is the existing holdings; Proposal is every proposed change; Approved changes only applies just the changes that passed the history tests.',
    'Current':                'The client\'s existing portfolio, used as the comparison starting point.',
    'Proposal':               'The complete proposed portfolio, including all changes in this option.',
    'Approved changes only':  'The proposal with only the changes that passed the history check; every other holding stays as it is.',
    'Day-1 cost':             'The estimated one-time costs and taxes applied when making the change.',
    'Net start':              'The amount left invested after the modeled day-one costs.',
    'Invested after costs':   'The amount left invested after the day-one costs of switching.',
    'Safe spending':          'The most that can be spent each year (today\'s dollars, rising with inflation) with the money still lasting in that many simulated markets.',
    'Change from the plan':   'Safe spending minus the planned spending. Negative means the plan spends more than is safe.',
    'Share of the portfolio taken': 'The first retirement year\'s withdrawal (spending minus Social Security, pension and annuity income) as a share of the portfolio then.',
    'Safe share to take':     'The same share at the safe spending level.',
    'add this much now':      'Extra money invested today that would make the planned spending safe. When it is many times the portfolio, the plan depends on the spending, not on the investments.',
    'yearly return':          'Growth per year, compounded, after the costs in this analysis. It is an average over the period and hides the ups and downs between years.',
    'Yearly return':          'Growth per year, compounded, over this period. It is an average and hides the ups and downs between years.',
    'Total growth':           'The whole gain or loss over the period, not converted to a yearly rate.',
    'Ups and downs':          'How much returns swung from period to period (volatility). Higher means a bumpier ride; it does not say whether the investment gained or lost.',
    'Worst fall':             'The largest drop from a previous high during the period (max drawdown). The worst fall seen in this history, not the most that could be lost.',
    'Dates covered':          'The dates of the history used. Results depend on this specific period.',
    'Chance the money lasts': 'The share of simulated markets in which the portfolio pays the planned spending every year to the last age of the plan (90, or the oldest evaluation age if that is later). It depends on the assumptions and is not a guarantee.',
    'Age it runs out':        'The average age at which the spending could no longer be paid, counting only the simulated markets where that happened.',
    'Cash available on day one': 'Money that can be reached straight away after the day-one costs: holdings with no lock-up.',
    'Covers the cash reserve': 'Whether that cash is at least the liquidity reserve entered for the client.',
    'Proposal minus current': 'The proposal\'s value minus the current portfolio\'s. Positive means the proposal is ahead.',
    'worst 1 in 10':          'The outcome that only 1 simulated market in 10 did worse than (the 10th percentile).',
    'Range across test groups': 'The lowest and highest score when the simulations are split into five groups. A narrow range means the score is steady.',
    'Break-even':             'How long the proposal took to catch up with the current portfolio after the modeled transition costs.',
    'net CAGR':               'The annualized growth rate after the costs included in this analysis. Smoothed over the period; does not show year-to-year ups and downs.',
    'CAGR':                   'The average yearly compounded growth rate over this period. It smooths returns and does not show year-to-year ups and downs.',
    'Annualized return':      'The average yearly compounded growth rate over this period. It smooths returns and does not show year-to-year ups and downs.',
    'Net CAGR':               'The annualized growth rate after the costs included in this analysis.',
    'Cumulative return':      'The total percentage gain or loss over the full period, without converting it to a yearly rate.',
    'Annualized volatility':  'A measure of how much returns varied. Higher volatility means returns moved around more; it does not show whether the investment gained or lost.',
    'Max drawdown':           'The largest peak-to-trough decline during the period. It describes the worst historical fall shown, not the maximum possible loss.',
    'Ending value':           'The portfolio value at the end of the displayed period.',
    'Funds spending':         'Whether the simulated portfolio can cover modeled spending to the last age of the plan in this scenario. Depends on assumptions; not a guarantee.',
    'Probability of funding': 'The share of simulated outcomes where the portfolio covers modeled spending to the last age of the plan. It depends on the assumptions and is not a guarantee.',
    'Average age of first shortfall': 'The average age when modeled spending first exceeded available money, among simulations with a shortfall.',
    'Meets liquidity reserve':'Whether the money available after modeled costs meets the minimum reserve entered above.',
    'Day-1 liquidity':        'The estimated amount available immediately after modeled transition costs are applied.',
    'Wealth at':              'Projected portfolio value at this age, in today\'s dollars (adjusted for inflation). Illustrative only, not a guarantee.',
    'Verdict':                'From how often the proposal ends ahead of the current portfolio after tax: Switch at 65% or more of simulations, Probably switch above 50%, Probably don\'t switch from 35% to 50% (or when the money runs out more often), Don\'t switch at 35% or less (keep the current portfolio). Needs cost basis: a holding it sells has no cost basis, so its tax is understated. Review the results and client circumstances before deciding.',
    'Recommendation':         'A summary from the model\'s rules and assumptions. Review the results and client circumstances before making a decision.',
    'Proposal':               'The proposed portfolio option being compared here.',
    'Action':                 'What the model recommends doing with this holding.',
    'Side':                   'Current (kept) is this holding left as it is; Proposed is what the proposal turns it into.',
    'History used':           'The price or return series this row was replayed on.',
    'Historical window':      'The dates covered by the historical comparison. Results depend on this specific period.',
    'return':                 'The percentage gain or loss over the period shown.',
    'worst fall':             'The largest peak-to-trough decline for this holding during the period.',
    'After tax':              'The estimated amount remaining after the taxes included in this analysis, if the portfolio were cashed out.',
    'PI − CI':                'The proposal\'s after-tax value minus the current portfolio\'s value. A positive number means the proposal is higher in this comparison.',
    'Surrender charge':       'A contract fee that may apply when money is withdrawn or the annuity is sold early.',
    'Grows with':             'The data or substitute market series used to model this investment.',
    'Holding':                'The investment being described. CI = current; PI = full proposal.',
    'Method':                 'The growth method or scenario used to build this projection.',
    'Basis':                  'The data or substitute market series used to model this investment. Check the accompanying note for details.',
    'Scenario':               'A set of assumed market conditions used to explore possible outcomes.',
    'Chance of money lasting':'The share of simulated outcomes where the portfolio covers modeled spending to this age. An illustrative estimate, not a guarantee.',
    'Ahead of current':       'The share of simulated outcomes where the proposal ends higher than the current portfolio.',
    'Typical difference':     'The median difference in final value between the proposal and the current portfolio across simulations.',
    // Switch backtest & T-bill model check tables
    'Worst year':             'The single worst calendar-year percentage return during this historical period.',
    'Worst month':            'The single worst calendar-month percentage return during this historical period.',
    'Actual yield':           'The actual historical US Treasury bill yield recorded for that year.',
    'Model':                  'The T-bill yield predicted by the model using only data available before this test period.',
    'Fixed rate':             'A constant annual rate assumption compared alongside the T-bill model.',
    'Rate path':              'The interest rate scenario or benchmark being compared.',
    '$1 grows to':            'How much $1 invested at the start would grow to over this period under each rate path.',
    'A year':                 'The equivalent annualized (yearly) return for that rate path.',
    // Projection table view & "Every method in numbers"
    'Simulated median (shaded: 10th to 90th)': 'The middle simulated outcome at each point in time, with the shaded band showing the middle 80% of simulated paths. Illustrative, not a prediction.',
    'Fixed growth':           'An illustrative path assuming a constant yearly growth rate.',
    'Fixed, low':             'An illustrative path assuming a constant, conservative yearly growth rate.',
    'Fixed, base':            'An illustrative path assuming a constant, moderate (base) yearly growth rate.',
    'Fixed, history':         'An illustrative path assuming a constant yearly growth rate equal to the historical average.',
    'A dot-com style fall first': 'An illustrative stress test applying a 2000–2002 dot-com style market drop at the start.',
    'A 2008-style fall first':    'An illustrative stress test applying a 2008 financial-crisis style market drop at the start.',
    'A COVID-style fall first':   'An illustrative stress test applying a 2020 COVID-style market drop at the start.',
    'A 2022-style fall first':    'An illustrative stress test applying a 2022-style stock and bond drop at the start.',
    'Historical replay (median)': 'The middle outcome from replaying actual historical market periods of this length.',
    'Median, year':           'The middle simulated portfolio value in that year. Half of simulated paths end higher and half end lower.',
    'range (10th–90th)':      'The 10th to 90th percentile range of simulated values in that year, containing the middle 80% of outcomes.',
    'Ends below start':       'The share of simulated paths that finish with less money than the starting amount.',
    'Year':                   null,
    'Age':                    null,
  };

  const tipBubble = (function () {
    const div = document.createElement('div');
    div.className = 'info-tip';
    div.setAttribute('role', 'tooltip');
    div.setAttribute('aria-live', 'polite');
    document.body.append(div);
    let activeBtn = null;

    function place(btn) {
      const rect = btn.getBoundingClientRect();
      const vw = window.innerWidth;
      const GAP = 8;
      let left = rect.left + rect.width / 2 - div.offsetWidth / 2;
      left = Math.max(GAP, Math.min(left, vw - div.offsetWidth - GAP));
      const above = rect.top - div.offsetHeight - GAP;
      const below = rect.bottom + GAP;
      const side = above >= GAP ? 'top' : 'bottom';
      div.style.left = left + 'px';
      div.style.top  = (side === 'top' ? above : below) + 'px';
    }

    function show(btn, text) {
      activeBtn = btn;
      btn.setAttribute('aria-expanded', 'true');
      div.textContent = text;
      div.classList.remove('visible');
      requestAnimationFrame(() => { place(btn); div.classList.add('visible'); });
    }

    function hide(btn) {
      if (btn && btn !== activeBtn) return;
      activeBtn = null;
      div.classList.remove('visible');
      if (btn) btn.setAttribute('aria-expanded', 'false');
    }

    document.addEventListener('keydown', event => { if (event.key === 'Escape') hide(activeBtn); });
    document.addEventListener('pointerdown', event => {
      if (activeBtn && !activeBtn.contains(event.target) && !div.contains(event.target)) hide(activeBtn);
    }, true);
    window.addEventListener('scroll', () => { if (activeBtn) place(activeBtn); }, { passive: true });
    window.addEventListener('resize', () => { if (activeBtn) place(activeBtn); });

    return { show, hide };
  }());

  let tipIdCounter = 0;
  function infoBtn(text, label) {
    const id = 'tip-' + (++tipIdCounter);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'info-btn';
    btn.setAttribute('aria-label', 'Information about ' + (label || 'this field'));
    btn.setAttribute('aria-expanded', 'false');
    btn.setAttribute('aria-describedby', id);
    btn.addEventListener('mouseenter', () => tipBubble.show(btn, text));
    btn.addEventListener('mouseleave', () => tipBubble.hide(btn));
    btn.addEventListener('focus',  () => tipBubble.show(btn, text));
    btn.addEventListener('blur',   () => tipBubble.hide(btn));
    btn.addEventListener('click', event => {
      event.stopPropagation();
      if (btn.getAttribute('aria-expanded') === 'true') tipBubble.hide(btn);
      else tipBubble.show(btn, text);
    });
    return btn;
  }

  function attachToLabel(label, fieldName, tip) {
    if (!tip || label.querySelector('.info-btn')) return;
    const caption = label.querySelector(':scope > .field-label');
    const textNode = caption ? caption.firstChild : label.firstChild;
    if (!textNode || textNode.nodeType !== Node.TEXT_NODE) return;
    const displayLabel = textNode.textContent.replace(/\s*\*\s*$/, '').trim();
    const btn = infoBtn(tip, displayLabel);
    if (caption) caption.after(btn);
    else label.insertBefore(btn, textNode.nextSibling);
  }

  function attachToHeading(th, tip, labelText) {
    if (!tip || th.querySelector('.info-btn')) return;
    const wrap = document.createElement('span');
    wrap.className = 'th-wrap';
    while (th.firstChild) wrap.append(th.firstChild);
    wrap.append(infoBtn(tip, labelText || wrap.textContent.trim()));
    th.append(wrap);
  }

  function tipForHeading(text) {
    if (!text) return null;
    const t = text.trim();
    if (TIPS[t] !== undefined) return TIPS[t];
    let best = null, bestLen = 0;
    for (const [key, value] of Object.entries(TIPS)) {
      if (value === null) continue;
      if (t.includes(key) && key.length > bestLen) { best = value; bestLen = key.length; }
    }
    return best;
  }

  const LEDGER_COL_TIPS = {
    'Investment type':      TIPS.asset_class,
    'Proposed type':        TIPS.proposed_asset_class,
    'Ticker':               TIPS.ticker,
    'Amount ($)':           TIPS.current_market_value,
    'Fee (%)':              TIPS.advisory_fee,
    'Weight':               TIPS.weight,
    'ID':                   TIPS.holding_id,
    'From current holding': TIPS.replaces,
    'Account':              'The kind of account the holding sits in: taxable, traditional IRA / 401(k) or Roth. It decides how a sale and withdrawals are taxed.',
  };

  function addFormTips() {
    ['#identity', '#income', '#s-notes'].forEach(sel => {
      document.querySelectorAll(sel + ' label').forEach(label => {
        const input = label.querySelector('input, select, textarea');
        if (!input) return;
        const tip = TIPS[input.name];
        if (tip) attachToLabel(label, input.name, tip);
      });
    });
    document.querySelectorAll('.compare-settings label input, .compare-settings label select, #proposalPicker select').forEach(input => {
      const tip = TIPS[input.id] || TIPS[input.name];
      if (tip) {
        const label = input.closest('label');
        if (label) attachToLabel(label, input.id || input.name, tip);
      }
    });
    document.querySelectorAll('.ledger-head span').forEach(span => {
      const text = span.textContent.trim();
      const tip = LEDGER_COL_TIPS[text];
      if (tip && !span.querySelector('.info-btn')) span.append(infoBtn(tip, text));
    });
  }

  function addHoldingTips(container) {
    container.querySelectorAll('label').forEach(label => {
      const input = label.querySelector('input, select');
      if (!input) return;
      const isProposed = Boolean(label.closest('.proposed'));
      const name = (isProposed && input.name === 'asset_class') ? 'proposed_asset_class' : input.name;
      const tip = TIPS[name] || TIPS[input.name];
      if (tip) attachToLabel(label, name, tip);
    });
  }

  function addResultTips() {
    document.querySelectorAll('.result-table th').forEach(th => {
      if (th.querySelector('.info-btn')) return;
      const text = th.textContent.trim();
      const tip = tipForHeading(text);
      if (tip) attachToHeading(th, tip, text);
    });
    document.querySelectorAll('.cmp-table th').forEach(th => {
      if (th.querySelector('.info-btn')) return;
      const text = th.textContent.trim();
      const tip = tipForHeading(text);
      if (tip) attachToHeading(th, tip, text);
    });
    document.querySelectorAll('.chart-legend-item').forEach(item => {
      if (item.querySelector('.info-btn')) return;
      const text = item.querySelector('span:last-child')?.textContent.trim() || '';
      const tip = tipForHeading(text);
      if (tip) item.append(infoBtn(tip, text));
    });
  }

  new MutationObserver(mutations => {
    let newHoldingRows = false, newResults = false, newLedgerHeads = false, newPiOptions = false;
    mutations.forEach(m => {
      m.addedNodes.forEach(node => {
        if (node.nodeType !== 1) return;
        if (node.classList.contains('holding') || node.querySelector('.holding')) newHoldingRows = true;
        if (node.classList.contains('pi-option') || node.querySelector('.pi-option')) newPiOptions = true;
        if (node.classList.contains('ledger-head') || node.querySelector('.ledger-head')) newLedgerHeads = true;
        if (node.classList.contains('result-block') || node.classList.contains('compare-card') ||
            node.classList.contains('result-table') || node.querySelector('.result-table, .cmp-table, .chart-legend'))
          newResults = true;
      });
    });
    if (newHoldingRows) document.querySelectorAll('.holding').forEach(addHoldingTips);
    if (newPiOptions) {
      document.querySelectorAll('.pi-option-head label').forEach(label => {
        const input = label.querySelector('input[name="option_name"]');
        if (input && !label.querySelector('.info-btn')) attachToLabel(label, 'option_name', TIPS.option_name);
      });
    }
    if (newLedgerHeads) {
      document.querySelectorAll('.ledger-head span').forEach(span => {
        const text = span.textContent.trim();
        const tip = LEDGER_COL_TIPS[text];
        if (tip && !span.querySelector('.info-btn')) span.append(infoBtn(tip, text));
      });
    }
    if (newResults) addResultTips();
  }).observe(document.querySelector('main'), { childList: true, subtree: true });

  addFormTips();
  document.querySelectorAll('.holding').forEach(addHoldingTips);

  /* ---------- 15. Dollar-field mouse-wheel step (100 per scroll tick) ---------- */
  form.addEventListener('wheel', event => {
    const input = event.target;
    if (!input || input.tagName !== 'INPUT' || input.type !== 'number' || input.dataset.type !== 'money') return;
    if (document.activeElement !== input || input.readOnly || input.disabled) return;
    if (!event.deltaY) return;
    event.preventDefault();
    const current = num(input.value) ?? 0;
    const min = input.min !== '' ? Number(input.min) : 0;
    const max = input.max !== '' ? Number(input.max) : 1000000000000;
    const step = event.deltaY < 0 ? 100 : -100;
    const next = Math.min(max, Math.max(min, Math.round((current + step) * 100) / 100));
    if (next === current && input.value !== '') return;
    input.value = String(next);
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }, { passive: false });

  /* ---------- 16. Results as a report ----------
   * A contents rail beside the results (every card, chart and part, one click away), the plain answer laid out as a
   * cover with its parts in tiles, dollar figures in the answer set in bold, and the full analysis open on arrival.
   * It moves app.js's own answer nodes into wrappers (no values, text or listeners change) and never adds content. */
  const opened = new WeakSet();
  const shortLabel = text => {
    const t = text.replace(/\s+/g, ' ').trim();
    if (/^Asset \d/.test(t)) return t.replace(/\s·\s\$[\d,.]+[KMB]?$/, '');
    const q = t.indexOf('?');
    if (q > 0 && q < 48) return t.slice(0, q + 1);
    const cut = t.search(/[:(,]/);
    return cut > 0 ? t.slice(0, cut).trim() : t;
  };
  function reportTargets() {
    const out = [];
    const answer = resultsBody.querySelector('.lead-card');
    if (answer) out.push({ el: answer, label: 'Our answer', level: 1 });
    resultsBody.querySelectorAll('.results-part').forEach(part => {
      const head = part.querySelector(':scope > .result-heading, :scope > details > summary.result-heading');
      if (!head || head.closest('.lead-card')) return;
      const text = head.textContent.replace(/\s+/g, ' ').trim();
      if (text === 'Portfolio analysis') return;
      out.push({ el: head, label: text.split(':')[0], level: 1 });
      part.querySelectorAll('.compare-title, h3, h4.chart-title').forEach(node => {
        if (node.closest('.results-part') !== part) return;
        const card = node.closest('.compare-card');
        if (card && !node.classList.contains('compare-title')) return;   // a card is listed once, by its title
        if (node.matches('h4.chart-title') && /^Backtest: what it did/.test(node.textContent)) return;  // repeats per asset
        out.push({ el: card || node, label: shortLabel(node.textContent), level: 2 });
      });
    });
    return out;
  }
  let toc = null;
  function report() {
    if (!resultsBody || !resultsSection) return;
    const live = !resultsSection.hidden && resultsBody.firstElementChild;
    if (!live) { if (toc) toc.hidden = true; return; }
    resultsSection.classList.add('is-report');
    // the four result tabs are their own contents: no side list, and each tab's details stay folded until asked for
    if (resultsBody.querySelector('.rt')) { if (toc) toc.hidden = true; return; }
    // the full analysis is open when the results arrive; the advisor can still fold it
    resultsBody.querySelectorAll('details.more-details, details.results-fold').forEach(box => {
      if (opened.has(box)) return;
      opened.add(box);
      if (!box.open) box.open = true;
    });
    answerCover();
    const targets = reportTargets();
    if (!toc) {
      toc = el('nav', 'report-toc');
      toc.setAttribute('aria-label', 'Results contents');
      toc.addEventListener('click', event => {
        const link = event.target.closest('a[data-i]');
        if (!link) return;
        event.preventDefault();
        const target = reportTargets()[Number(link.dataset.i)];
        if (!target) return;
        for (let box = target.el.parentElement.closest('details'); box; box = box.parentElement.closest('details')) box.open = true;
        target.el.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
      });
      resultsBody.before(toc);
    }
    toc.hidden = false;
    const key = targets.map(t => t.level + t.label).join('|');
    if (toc.dataset.key !== key) {
      toc.dataset.key = key;
      const list = el('ol', 'toc-list');
      targets.forEach((t, i) => {
        const item = el('li', 'toc-' + t.level);
        const link = el('a', '', t.label);
        link.href = '#';
        link.dataset.i = String(i);
        link.title = t.label;
        item.append(link);
        list.append(item);
      });
      toc.replaceChildren(el('p', 'toc-title', 'On this page'), list);
    }
    spy();
  }
  // the contents entry for the part of the report on screen
  function spy() {
    if (!toc || toc.hidden) return;
    const line = (parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--bar-h')) || 64) + 120;
    const targets = reportTargets();
    let index = 0;
    targets.forEach((t, i) => { if (t.el.getBoundingClientRect().top - line <= 0 && t.el.offsetParent !== null) index = i; });
    toc.querySelectorAll('a[data-i]').forEach(link => link.classList.toggle('on', Number(link.dataset.i) === index));
    const on = toc.querySelector('a.on');
    if (on && toc.scrollWidth > toc.clientWidth + 4) {      // the phone strip scrolls sideways to keep the entry in view
      const left = on.offsetLeft - toc.clientWidth / 2 + on.offsetWidth / 2;
      if (Math.abs(toc.scrollLeft - left) > 40) toc.scrollTo({ left, behavior: 'auto' });
    }
  }
  window.addEventListener('scroll', () => requestAnimationFrame(spy), { passive: true });

  // The plain answer as a cover: kicker, headline and reasons on ink; each "What changes" / "Will the money last?" part a tile.
  const MONEY_RE = /[+−-]?\$[\d,]+(?:\.\d+)?(?:\s?(?:million|billion|[KMB]))?(?: a year)?/g;
  function boldMoney(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) if (!n.parentElement.closest('.amt, button, summary')) nodes.push(n);
    nodes.forEach(node => {
      const text = node.textContent;
      MONEY_RE.lastIndex = 0;
      if (!MONEY_RE.test(text)) return;
      MONEY_RE.lastIndex = 0;
      const frag = document.createDocumentFragment();
      let last = 0;
      for (let m = MONEY_RE.exec(text); m; m = MONEY_RE.exec(text)) {
        frag.append(text.slice(last, m.index), el('b', 'amt', m[0]));
        last = m.index + m[0].length;
      }
      frag.append(text.slice(last));
      node.replaceWith(frag);
    });
  }
  function answerCover() {
    const card = resultsBody.querySelector('.plain-card');
    if (!card || card.querySelector(':scope > .pa-head')) return;
    const kids = [...card.children];
    const head = el('div', 'pa-head');
    const grid = el('div', 'pa-grid');
    let tile = null;
    const foot = kids[kids.length - 1] && kids[kids.length - 1].matches('p.result-note') ? kids.pop() : null;
    kids.forEach(node => {
      if (node.matches('h3.plain-sub')) {
        tile = el('div', 'pa-tile' + (node.classList.contains('plain-alert') ? ' pa-alert' : ''));
        grid.append(tile);
      }
      (tile || head).append(node);
    });
    card.replaceChildren(head, ...(grid.childElementCount ? [grid] : []), ...(foot ? [foot] : []));
    if (foot) foot.classList.add('pa-foot');
    boldMoney(head);
    grid.querySelectorAll('.pa-tile').forEach(boldMoney);
  }

  /* ---------- scheduler ---------- */
  let frame = 0;
  function refresh() {
    frame = 0;
    const current = readCurrent();
    moneyViews();
    tickerHints();
    weights(current);
    const active = proposalPanels(current);
    renderPreview(current, active);
    transitionMaps(current);
    tape(current, active);
    coverageView();
    allocationView(current);
    verdictLine();
    renderScore();
    report();
    longCells();
    riskControl();
    ageChips();
    termsStatus();
    reveal();
    form.querySelectorAll('.err-msg').forEach(msg => {         // values set by import/restore fire no events
      const input = msg.parentElement.querySelector('input, select');
      if (input) showError(input);
    });
    updateSteps();
    progress();
    headerRun();
    headerFigures();
    measureBar();
  }
  const schedule = () => { if (!frame) frame = requestAnimationFrame(refresh); };
  form.addEventListener('input', schedule);
  form.addEventListener('change', schedule);
  window.addEventListener('scroll', () => requestAnimationFrame(updateSteps), { passive: true });
  window.addEventListener('resize', schedule);
  new MutationObserver(mutations => {
    if (mutations.every(m => ours(m.target) || (m.type === 'childList' && [...m.addedNodes, ...m.removedNodes].every(ours)))) return;
    schedule();
  }).observe(document.querySelector('main'), { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['hidden', 'class'] });
  // app.js sets some values from code (import, restore, synced proposal rows) without firing events.
  setInterval(schedule, 600);
  refresh();
})();
