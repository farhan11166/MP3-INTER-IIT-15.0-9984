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
    // the recommended row; else the proposal under review (its costs are what to check); else the current portfolio
    const reviewed = rows.find(row => row.dataset.review);
    const picked = rows.find(row => row.classList.contains('picked')) || reviewed || current;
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
    const name = cellText(picked.cells[0], 'main');
    const key = name + '|' + metrics.map(([, index, part]) => cellText(picked.cells[index], part) + '/' + cellText(current.cells[index], part)).join('|');
    if (score.dataset.key === key) { score.hidden = false; return; }
    score.dataset.key = key;
    const head = el('div', 'sc-head');
    // nothing picked means the server neither recommended a proposal nor said to retain: a review, not a keep
    const badge = picked.dataset.review ? 'Needs review'
      : !same ? 'Recommended' : current.classList.contains('picked') ? 'Retain current' : 'Needs review';
    head.append(el('span', 'sc-badge' + (same ? ' keep' : ''), badge), el('b', 'sc-name', name));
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
    celebrate(grid, same || Boolean(picked.dataset.review));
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
