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
 *  5. Current holdings: weight of each holding in the portfolio (bar and %).
 *  6. Proposal rows: "from" line (type, ID, amount today) and a tag (Retained / Changed / Sold / New) with the dollar change.
 *  7. Proposal turnover: rows changed, amount sold, amount bought, net change.
 *  8. Hero preview: current vs proposed allocation by asset family, drawn on one scale.
 *  9. Results: the verdict sentence in two tones, and a scorecard with the recommended strategy's key figures
 *     next to the current portfolio's, plus Print report.
 *     New results get a staged reveal, count-up figures and a small burst (all skipped with reduced motion).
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
  const ours = node => {
    const element = node && (node.nodeType === 1 ? node : node.parentElement);
    return Boolean(element && element.closest('[data-ux]'));
  };

  /* Asset families: display grouping only (colours and legend), keyed by app.js asset_class values. */
  const FAMILIES = [
    { key: 'eq', name: 'Equities', types: ['SP500_INDEX', 'MUTUAL_FUND', 'ETF', 'INDIVIDUAL_STOCK', 'EQUITY_MUTUAL_FUND', 'EQUITY_ETF', 'TARGET_DATE_FUND'] },
    { key: 'bd', name: 'Bonds', types: ['BOND_FUND', 'TREASURY', 'CORPORATE_BOND', 'MUNICIPAL_BOND'] },
    { key: 'an', name: 'Annuities', types: ['FIXED_ANNUITY', 'VARIABLE_ANNUITY', 'INDEXED_ANNUITY'] },
    { key: 'cs', name: 'Cash & CDs', types: ['MONEY_MARKET', 'CD'] },
    { key: 're', name: 'Real estate', types: ['REIT', 'REAL_ESTATE'] },
    { key: 'al', name: 'Alternatives', types: ['CRYPTO', 'GOLD_COMMODITIES', 'COMMODITY'] },
    { key: 'ot', name: 'Other', types: ['OTHER', ''] }
  ];
  const familyOf = type => (FAMILIES.find(family => family.types.includes(type)) || FAMILIES[FAMILIES.length - 1]).key;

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

  /* ---------- 2. status toast ---------- */
  const status = $('status');
  const PROBLEM = /could not|failed|add at least|need an|continue to current|no client data/i;
  let hideTimer = 0;
  new MutationObserver(() => {
    clearTimeout(hideTimer);
    status.classList.remove('gone');
    // A static file server (python -m http.server, or a page host) has no /api routes.
    if (/request failed \((501|404|405)\)/i.test(status.textContent) && !/python -m server/.test(status.textContent)) {
      status.textContent += ' This page is being served without the analysis backend. Start it with "python -m server" from the project folder and open http://127.0.0.1:8000.';
      return;
    }
    const problem = PROBLEM.test(status.textContent);
    status.classList.toggle('alert', problem);
    if (status.textContent && !problem && !/running/i.test(status.textContent)) hideTimer = setTimeout(() => status.classList.add('gone'), 4500);
  }).observe(status, { childList: true, characterData: true, subtree: true });
  status.addEventListener('click', () => status.classList.add('gone'));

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
        const t = Math.min(1, (now - began) / 650);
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

  // Header labels: "Proposed value · Proposal 1" shows as just "Proposal 1"; the holdings count moves into the
  // current total's tooltip. app.js's text stays in the page for screen readers.
  function headerFigures() {
    const label = $('piLabel');
    if (label) {
      let name = label.nextElementSibling;
      if (!name || !name.classList.contains('pi-name')) {
        name = el('span', 'pi-name');
        name.setAttribute('aria-hidden', 'true');
        label.after(name);
      }
      put(name, label.textContent.replace(/^Proposed value\s*·\s*/, '').trim() || 'Proposed');
    }
    const total = $('total'); const count = $('count');
    const copy = total && total.nextElementSibling;
    if (copy && copy.classList.contains('fig-v') && count) {
      const text = [total.textContent.trim(), count.textContent.trim()].filter(t => t && t !== '—').join(' · ');
      tooltip(copy, text);
    }
  }

  /* ---------- 4. money fields: formatted view ---------- */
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
      put(view, amount === null ? '' : grouped.format(amount));
      label.classList.toggle('mv-on', amount !== null);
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
        ['From current holding', 'Proposed type', 'Ticker', 'Amount ($)', 'Fee (%)', ''].forEach((text, index) => head.append(el('span', index === 3 || index === 4 ? 'r' : '', text)));
        rows.before(head);
      }
      let strip = head.previousElementSibling;
      if (!strip || !strip.classList.contains('turnover')) {
        strip = el('div', 'turnover');
        [['Rows changed', 'tv-rows'], ['Sold', 'tv-sold'], ['Bought', 'tv-bought'], ['Net change', 'tv-net']].forEach(([label, key]) => {
          const cell = el('div', 'tv ' + key);
          cell.append(el('span', 'tv-k', label), el('b', 'tv-v', '—'));
          strip.append(cell);
        });
        head.before(strip);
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
        const tag = item.diff === 'new' ? 'New purchase' + (item.amount ? ' · ' + dollars.format(item.amount) : '')
          : item.diff === 'fee' ? 'Fee ' + feeText(item.was.fee) + ' → ' + feeText(num(value(item.row, 'advisory_fee')))
          : item.diff === 'sold' ? 'Sold in full' + (delta ? ' · ' + signed(delta) : '')
            : item.diff === 'switched' ? 'Switched' + (delta ? ' · ' + signed(delta) : '')
              : item.diff === 'up' ? 'Increased' + (delta ? ' · ' + signed(delta) : '')
                : item.diff === 'down' ? 'Reduced' + (delta ? ' · ' + signed(delta) : '')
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

  /* ---------- 8. hero preview ---------- */
  const preview = $('preview');
  function bar(node, amounts, scale, extra) {
    FAMILIES.forEach(family => {
      let seg = node.querySelector(':scope > [data-f="' + family.key + '"]');
      if (!seg) { seg = el('span', 'seg'); seg.dataset.f = family.key; node.append(seg); }
      const share = scale > 0 ? (amounts[family.key] || 0) / scale * 100 : 0;
      style(seg, 'width', share.toFixed(3) + '%');
      attr(seg, 'title', family.name + ': ' + dollars.format(amounts[family.key] || 0));
    });
    let gap = node.querySelector(':scope > .seg-gap');
    if (!gap) { gap = el('span', 'seg seg-gap'); node.append(gap); }
    style(gap, 'width', (scale > 0 && extra ? extra.amount / scale * 100 : 0).toFixed(3) + '%');
    attr(gap, 'title', extra ? extra.label + ': ' + dollars.format(extra.amount) : '');
  }
  function renderPreview(current, active) {
    if (!preview) return;
    const cur = {}; const pro = {};
    current.rows.forEach(item => { cur[familyOf(item.type)] = (cur[familyOf(item.type)] || 0) + (item.amount || 0); });
    if (active) active.items.forEach(item => { pro[familyOf(item.type)] = (pro[familyOf(item.type)] || 0) + (item.amount || 0); });
    const hasCurrent = current.total > 0;
    const hasProposal = Boolean(active) && !proposedSection.hidden;
    preview.classList.toggle('pv-empty', !hasCurrent);
    preview.classList.toggle('pv-nopro', !hasProposal);
    const proTotal = hasProposal ? active.total : 0;
    const scale = Math.max(current.total, proTotal);
    bar($('pvCur'), cur, scale, hasProposal && proTotal > current.total ? { amount: proTotal - current.total, label: 'New money' } : null);
    bar($('pvPro'), hasProposal ? pro : {}, scale, hasProposal && proTotal < current.total ? { amount: current.total - proTotal, label: 'Left as cash' } : null);
    put($('pvCurV'), hasCurrent ? dollars.format(current.total) : '—');
    put($('pvProV'), hasProposal ? dollars.format(proTotal) : '—');
    put($('pvName'), hasProposal ? active.name : hasCurrent ? 'Proposal not started' : 'Waiting for holdings');

    const legend = $('pvLegend');
    FAMILIES.forEach(family => {
      let item = legend.querySelector(':scope > [data-f="' + family.key + '"]');
      if (!item) {
        item = el('li', 'pv-li'); item.dataset.f = family.key;
        item.append(el('i', 'sw-f'), el('span', 'pv-fam', family.name), el('span', 'pv-a'), el('span', 'pv-d'));
        legend.append(item);
      }
      const a = cur[family.key] || 0; const b = pro[family.key] || 0;
      const show = a > 0 || (hasProposal && b > 0);
      item.hidden = !show;
      if (!show) return;
      put(item.children[2], dollars.format(a) + (hasProposal ? ' → ' + dollars.format(b) : ''));
      const d = hasProposal ? b - a : 0;
      put(item.children[3], hasProposal && d !== 0 ? signed(d) : hasProposal ? 'no change' : '');
      item.dataset.trend = d > 0 ? 'up' : d < 0 ? 'down' : 'flat';
    });
    const foot = $('pvFoot');
    if (hasProposal) {
      const net = proTotal - current.total;
      put(foot, active.changed + ' of ' + active.items.length + ' rows changed · ' + dollars.format(active.sold) + ' sold · ' + dollars.format(active.bought) + ' bought'
        + (net ? ' · ' + (net > 0 ? 'new money ' : 'left as cash ') + dollars.format(Math.abs(net)) : ''));
    } else {
      put(foot, hasCurrent ? current.rows.length + (current.rows.length === 1 ? ' holding' : ' holdings') + ' entered. Continue to proposals to compare.' : 'Import a client or add holdings to see the allocation.');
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
      ? rows.find(row => row.cells[0] && row.cells[0].textContent.trim() === 'Full proposal (PI) · ' + suggestedName)
      : null;
    const picked = suggestedRow || backtestPick;
    const col = prefix => heads.findIndex(text => text.startsWith(prefix));
    const wealthCols = heads.map((text, index) => (text.startsWith('Wealth at') ? index : -1)).filter(index => index >= 0);
    const lastWealth = wealthCols.length ? wealthCols[wealthCols.length - 1] : -1;
    const age = lastWealth >= 0 ? (heads[lastWealth].match(/\d+/) || [''])[0] : '';
    const metrics = [
      ['Day-1 cost', col('Day-1 cost'), 'main'],
      ['Break-even', col('Break-even'), 'main'],
      [heads[heads.findIndex(text => text.endsWith('net CAGR'))], heads.findIndex(text => text.endsWith('net CAGR')), 'main'],
      [heads[col('Max drawdown')], col('Max drawdown'), 'main'],
      [age ? 'Wealth at ' + age + ', after inflation' : 'Wealth, after inflation', lastWealth, 'sub']
    ].filter(([, index]) => index >= 0);
    const same = picked === current;
    const backtestKeeps = backtestPick === current;
    const name = cellText(picked.cells[0], 'main');
    // nothing picked means the server neither recommended a proposal nor said to retain: a review, not a keep
    const badge = backtestPick.dataset.review ? 'Needs review'
      : !backtestKeeps ? 'Recommended' : current.classList.contains('picked') ? 'Retain current' : 'Needs review';
    const key = name + '|' + badge + '|' + metrics.map(([, index, part]) => cellText(picked.cells[index], part) + '/' + cellText(current.cells[index], part)).join('|');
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
      const [scale, unit] = value >= 1e9 ? [1e9, 'B'] : value >= 1e6 ? [1e6, 'M'] : value >= 1e3 ? [1e3, 'K'] : [1, ''];
      const short = value / scale;
      return match[1] + '$' + (unit ? short.toFixed(short >= 100 ? 0 : short >= 10 ? 1 : 2) : String(value)) + unit;
    };
    metrics.forEach(([label, index, part]) => {
      // a tile fits a short value: "Not within horizon" (break-even never reached) becomes "Never"
      const show = text => (part === 'sub' ? shortMoney(text) : text === 'Not within horizon' ? 'Never' : text);
      const tile = el('div', 'sc-tile');
      const full = cellText(picked.cells[index], part);
      const value = el('b', 'sc-v', show(full));
      if (show(full) !== full) value.title = full === 'Not within horizon'
        ? 'The day-1 cost is not paid back within the planning horizon' : full;  // the full text on hover
      tile.append(el('span', 'sc-k', label), value);
      if (!same) tile.append(el('span', 'sc-was', 'Current ' + show(cellText(current.cells[index], part))));
      grid.append(tile);
    });
    score.replaceChildren(head, grid);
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
      const t = Math.min(1, (now - began) / 900);
      node.textContent = t === 1 ? text : fmt(target * (1 - Math.pow(1 - t, 3)));
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
  function celebrate(grid, same) {
    grid.querySelectorAll('.sc-v').forEach(countUp);
    if (reduceMotion) return;
    resultsSection.classList.remove('reveal');
    void resultsSection.offsetWidth;            // restart the CSS reveal
    resultsSection.classList.add('reveal');
    if (same) return;
    const badge = score.querySelector('.sc-badge');
    const verdict = resultsSection.querySelector('.verdict');
    if (!badge || !verdict) return;
    const from = badge.getBoundingClientRect(); const box = verdict.getBoundingClientRect();
    const burst = el('span', 'burst');
    burst.style.left = (from.left - box.left + from.width / 2) + 'px';
    burst.style.top = (from.top - box.top + from.height / 2) + 'px';
    for (let i = 0; i < 18; i += 1) {
      const bit = el('i');
      const angle = (i / 18) * Math.PI * 2 + Math.random() * .4;
      const dist = 60 + Math.random() * 90;
      bit.style.setProperty('--x', Math.cos(angle) * dist + 'px');
      bit.style.setProperty('--y', Math.sin(angle) * dist + 'px');
      bit.style.setProperty('--r', (Math.random() * 360 - 180) + 'deg');
      burst.append(bit);
    }
    verdict.append(burst);
    setTimeout(() => burst.remove(), 1100);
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
  function headerRun() {
    if (!barRun) return;
    const run = $('run');
    barRun.hidden = proposedSection.hidden;
    barRun.disabled = Boolean(run && run.disabled);
  }
  const heroImport = $('heroImport');
  if (heroImport) heroImport.addEventListener('click', () => $('import').click());

  /* ---------- 12. risk score control ---------- */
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
      const ends = el('div', 'risk-ends');
      ends.setAttribute('aria-hidden', 'true');
      ends.append(el('span', '', 'Very cautious'), el('span', '', 'Very aggressive'));
      label.append(seg, ends);
    }
    const v = num(input.value);
    Array.from(seg.children).forEach((button, index) => {
      button.classList.toggle('on', v === index + 1);
      button.classList.toggle('fill', v !== null && index + 1 < v);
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
    'Strategy':               'The portfolio being compared: Current (CI) is existing holdings; Full proposal (PI) is all proposed changes; Selective (RI) applies only model-approved changes.',
    'Current (CI)':           'The client\'s existing portfolio, used as the comparison starting point.',
    'Full proposal (PI)':     'The complete proposed portfolio, including all changes in this option.',
    'Selective (RI)':         'A version of the proposal that applies only selected changes.',
    'Day-1 cost':             'The estimated one-time costs and taxes applied when making the change.',
    'Net start':              'The amount left invested after the modeled day-one costs.',
    'Break-even':             'How long the proposal took to catch up with the current portfolio after the modeled transition costs.',
    'net CAGR':               'The annualized growth rate after the costs included in this analysis. Smoothed over the period; does not show year-to-year ups and downs.',
    'CAGR':                   'The average yearly compounded growth rate over this period. It smooths returns and does not show year-to-year ups and downs.',
    'Annualized return':      'The average yearly compounded growth rate over this period. It smooths returns and does not show year-to-year ups and downs.',
    'Net CAGR':               'The annualized growth rate after the costs included in this analysis.',
    'Cumulative return':      'The total percentage gain or loss over the full period, without converting it to a yearly rate.',
    'Annualized volatility':  'A measure of how much returns varied. Higher volatility means returns moved around more; it does not show whether the investment gained or lost.',
    'Max drawdown':           'The largest peak-to-trough decline during the period. It describes the worst historical fall shown, not the maximum possible loss.',
    'Ending value':           'The portfolio value at the end of the displayed period.',
    'Funds spending':         'Whether the simulated portfolio can cover modeled spending through age 90 in this scenario. Depends on assumptions; not a guarantee.',
    'Probability of funding': 'The share of simulated outcomes where the portfolio covers modeled spending through age 90. It depends on the assumptions and is not a guarantee.',
    'Average age of first shortfall': 'The average age when modeled spending first exceeded available money, among simulations with a shortfall.',
    'Meets liquidity reserve':'Whether the money available after modeled costs meets the minimum reserve entered above.',
    'Day-1 liquidity':        'The estimated amount available immediately after modeled transition costs are applied.',
    'Wealth at':              'Projected portfolio value at this age, in today\'s dollars (adjusted for inflation). Illustrative only, not a guarantee.',
    'Verdict':                'From how often the proposal ends ahead of the current portfolio after tax: Switch at 65% or more of simulations, Leans switch above 50%, Leans keep from 35% to 50% (or when the money runs out more often), Keep at 35% or less. Needs cost basis: a holding it sells has no cost basis, so its tax is understated. Review the results and client circumstances before deciding.',
    'Recommendation':         'A summary from the model\'s rules and assumptions. Review the results and client circumstances before making a decision.',
    'Proposal':               'The proposed portfolio option being compared here.',
    'Action':                 'What the model recommends doing with this holding.',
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

  /* ---------- scheduler ---------- */
  let frame = 0;
  function refresh() {
    frame = 0;
    const current = readCurrent();
    moneyViews();
    weights(current);
    const active = proposalPanels(current);
    renderPreview(current, active);
    verdictLine();
    renderScore();
    riskControl();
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
