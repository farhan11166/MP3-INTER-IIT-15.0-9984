'use strict';

const form = document.querySelector('#clientForm');
const holdings = document.querySelector('#holdings');
const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });
let holdingNumber = 0;
let dirty = false;
let pendingDraft = null;
let intakeProviders = [];
let assetDetailsNumber = 0;
let analysisOptions = {};
const importedDetails = new WeakMap();
const importedDetailLabels = {
  purchase_date: 'Purchase date', distribution_tax_by_year: 'Year-end distribution tax drag',
  account_tax_wrapper: 'Tax wrapper', cost_basis: 'Cost basis', gain_term: 'Holding term',
  advisory_fee: 'Annual advisory fee', expense_ratio: 'Annual expense ratio', expense_in_price: 'Expense included in returns',
  tax_drag_turnover_pct: 'Turnover tax drag', exit_surrender_pct: 'Exit charge', liquidity_lockup_yrs: 'Liquidity lockup years',
  transition_action: 'Transition action', tx_flat_fee: 'Transaction fee', tx_slippage_bps: 'Slippage (basis points)',
  early_penalty_rate: 'Early penalty rate', contract_fee: 'Annual contract fee', fixed_rate: 'Fixed rate', rider_fee: 'Rider fee',
  me_fee: 'Mortality and expense fee', payout_rate: 'Payout rate', is_lifetime_guaranteed: 'Lifetime guarantee'
};
const DRAFT_KEY = 'lpl_intake_draft_v1';
const holdingsSection = document.getElementById('holdingsSection');
const continueRow = document.getElementById('continueRow');
const proposed = document.querySelector('#proposed');
const proposedSection = document.getElementById('proposedSection');
const continuePiRow = document.getElementById('continuePiRow');

const clientFields = [
  ['persona_id', 'Client reference', 'text', true],
  ['persona_name', 'Client name / label', 'text', true],
  ['current_age', 'Current age', 'age', true],
  ['retirement_age', 'Retirement age', 'age', false],
  ['eval_ages', 'Evaluation ages (comma separated, e.g. 60, 70, 80, 90)', 'agelist', false],
  ['risk_tolerance', 'Risk tolerance score (1 = very cautious, 10 = very aggressive)', 'score', false],
  ['state_code', 'State of residence', 'state', false],
  ['filing_status', 'Tax filing status', 'filing', false]
];
const incomeFields = [
  ['current_earned_income', 'Current earned income / year ($)', 'money'],
  ['other_retire_income', 'Other retirement income / year ($)', 'money'],
  ['annual_income_need', 'Retirement income needed / year ($)', 'money'],
  ['min_liquidity_buffer', 'Minimum liquidity reserve ($)', 'money'],
  ['withdrawal_rate_rule', 'Planned withdrawal rate (% of portfolio / year)', 'percent'],
  ['inflation_assumption', 'Inflation assumption (% / year)', 'percent']
];
const STATES = ['AL','AK','AZ','AR','CA','CO','CT','DE','DC','FL','GA','HI','ID','IL','IN','IA','KS','KY','LA','ME','MD','MA','MI','MN','MS','MO','MT','NE','NV','NH','NJ','NM','NY','NC','ND','OH','OK','OR','PA','RI','SC','SD','TN','TX','UT','VT','VA','WA','WV','WI','WY'];
const LEGACY_ASSET_TYPES = [
  ['EQUITY_MUTUAL_FUND', 'Equity mutual fund'], ['EQUITY_ETF', 'Equity ETF'], ['INDIVIDUAL_STOCK', 'Individual stock'],
  ['TARGET_DATE_FUND', 'Target-date fund'], ['BOND_FUND', 'Bond mutual fund / ETF'], ['TREASURY', 'US Treasury / T-bill'],
  ['CORPORATE_BOND', 'Corporate bond'], ['MUNICIPAL_BOND', 'Municipal bond'], ['FIXED_ANNUITY', 'Fixed annuity'],
  ['VARIABLE_ANNUITY', 'Variable annuity'], ['INDEXED_ANNUITY', 'Indexed annuity'], ['MONEY_MARKET', 'Money market / cash'],
  ['CD', 'Certificate of deposit'], ['REAL_ESTATE', 'Real estate / REIT fund'], ['CRYPTO', 'Crypto'],
  ['GOLD_COMMODITIES', 'Gold / commodities'], ['OTHER', 'Other']
];
const EQUITY_ASSET_TYPES = [
  ['SP500_INDEX', 'S&P 500 price index'],
  ['FF49_INDUSTRY', 'Fama–French industry portfolio'],
  ['LISTED_EQUITY', 'US listed stock (industry proxy)'],
  ['MUTUAL_FUND', 'Mutual fund share class'], ['ETF', 'Exchange-traded fund']
];
const selectChoices = {
  assetclass: [['', 'Select asset type']],
  state: [['', 'Select if known'], ...STATES.map(code => [code, code])],
  filing: [['', 'Select if known'], ['SINGLE', 'Single'], ['MFJ', 'Married filing jointly'], ['MFS', 'Married filing separately'], ['HOH', 'Head of household']],
  boolean: [['', 'Unknown'], ['true', 'Yes'], ['false', 'No']],
  wrapper: [['', 'Default (taxable brokerage)'], ['TAXABLE_BROKERAGE', 'Taxable brokerage'], ['ROTH_IRA', 'Roth IRA'],
    ['TRAD_IRA', 'Traditional IRA']],
  gainTerm: [['', 'Use purchase date if supplied'], ['short', 'Short-term'], ['long', 'Long-term']]
};
const taxRateFields = [
  ['stock_short_term_rate', 'Short-term capital gains rate (%)', 'percent'],
  ['stock_long_term_rate', 'Long-term capital gains rate (%)', 'percent'],
  ['stock_effective_niit', 'Effective net investment income tax rate (%)', 'percent']
];
const holdingTaxFields = [
  ['account_tax_wrapper', 'Account type', 'wrapper'],
  ['cost_basis', 'Cost basis ($)', 'money'],
  ['gain_term', 'Holding term for gains', 'gainTerm']
];
const holdingFields = [
  ['asset_class', 'Investment type', 'assetclass', true],
  ['current_market_value', 'Current amount ($)', 'money', true],
  ['holding_id', 'Holding ID (assigned automatically)', 'id']
];
const proposedFields = [
  ['asset_class', 'Proposed investment type', 'assetclass', true],
  ['proposed_value', 'Proposed amount ($)', 'money', true],
  ['replaces', 'Replaces current holding', 'id']
];

// --- import start
const RISK_WORDS = { CONSERVATIVE: 3, MODERATE: 5, AGGRESSIVE: 8 };

function parseCsv(text) {
  const rows = [];
  let row = [];
  let cell = '';
  let quoted = false;
  const input = text.replace(/^\uFEFF/, '');
  const endRow = () => {
    row.push(cell);
    cell = '';
    if (row.some(value => value.trim() !== '')) rows.push(row);
    row = [];
  };
  for (let i = 0; i < input.length; i += 1) {
    const char = input[i];
    if (quoted) {
      if (char === '"') {
        if (input[i + 1] === '"') { cell += '"'; i += 1; } else quoted = false;
      } else cell += char;
    } else if (char === '"') quoted = true;
    else if (char === ',') { row.push(cell); cell = ''; }
    else if (char === '\n' || char === '\r') {
      if (char === '\r' && input[i + 1] === '\n') i += 1;
      endRow();
    } else cell += char;
  }
  endRow();
  if (!rows.length) return [];
  const header = rows[0].map(name => name.trim());
  return rows.slice(1).map(values => Object.fromEntries(header.map((name, index) => [name, (values[index] ?? '').trim()])));
}

function groupsFromCsv(records) {
  const groups = new Map();
  records.forEach(record => {
    const key = (record.persona_id || '') + '|' + (record.persona_name || '');
    if (!groups.has(key)) groups.set(key, { client: record, holdings: [], proposals: [] });
    groups.get(key).holdings.push(record);
  });
  return Array.from(groups.values());
}

function proposalsFromItem(item) {
  let options = [];
  if (Array.isArray(item.proposed_options)) options = item.proposed_options;
  else if (Array.isArray(item.proposed_holdings) && item.proposed_holdings.length) options = [{ holdings: item.proposed_holdings }];
  return options.map(option => {
    const match = /^pi(\d+)$/.exec(String(option.option_id ?? ''));
    return {
      number: match ? Number(match[1]) : undefined,
      name: String(option.option_name ?? '').trim(),
      holdings: Array.isArray(option.holdings) ? option.holdings : []
    };
  });
}

function groupsFromJson(data) {
  const items = Array.isArray(data) ? data : [data];
  return items.map(item => {
    if (!item || typeof item.client !== 'object' || item.client === null) throw new Error('Missing "client" object.');
    return {
      client: item.client,
      holdings: Array.isArray(item.current_holdings) ? item.current_holdings : [],
      proposals: proposalsFromItem(item),
      options: item.options && typeof item.options === 'object' && !Array.isArray(item.options) ? item.options : {}
    };
  });
}

function importedValue(type, raw, notes) {
  if (raw === null || raw === undefined) return '';
  if (Array.isArray(raw)) raw = raw.join(', ');
  const text = String(raw).trim();
  if (text === '') return '';
  if (type === 'percent') {
    const number = Number(text);
    return Number.isFinite(number) ? String(Math.round(number * 1e8) / 1e6) : '';
  }
  if (type === 'agelist') return text.replace(/[|;]+/g, ', ');
  if (type === 'score') {
    const word = text.toUpperCase();
    if (RISK_WORDS[word]) { notes.risk = true; return String(RISK_WORDS[word]); }
    return Number.isFinite(Number(text)) ? text : '';
  }
  if (type === 'state' || type === 'filing') {
    const code = text.toUpperCase();
    return selectChoices[type].some(([value]) => value === code) ? code : '';
  }
  return text;
}

function draftFromGroup(group, notes) {
  const client = {};
  [...clientFields, ...incomeFields].forEach(([name, , type]) => {
    client[name] = importedValue(type, group.client[name], notes);
  });
  const entries = group.holdings.map(entry => {
    const asset = String(entry.asset_class ?? '').trim().toUpperCase().replace(/[\s/-]+/g, '_');
    if (!asset) notes.untyped += 1;
    return {
      holding_id: String(entry.holding_id ?? '').trim(),
      asset_class: asset,
      current_market_value: importedValue('money', entry.current_market_value, notes),
      ...importedAssetDetails(entry),
      ...retainedDetails(entry)
    };
  });
  const proposals = (group.proposals || []).map(option => ({
    number: option.number,
    name: option.name,
    rows: option.holdings.map(entry => {
      const asset = String(entry.asset_class ?? '').trim().toUpperCase().replace(/[\s/-]+/g, '_');
      return {
        replaces: String(entry.replaces ?? '').trim(),
        asset_class: asset,
        proposed_value: importedValue('money', entry.proposed_value, notes),
        ...importedAssetDetails(entry),
        ...retainedDetails(entry),
        pristine: false
      };
    })
  }));
  return {
    client,
    notes: group.client.client_notes ? String(group.client.client_notes) : '',
    holdings: entries,
    proposals,
    analysisOptions: group.options,
    analysisStart: group.options?.start,
    analysisEnd: group.options?.end,
    unlocked: entries.length > 0,
    unlockedPi: proposals.length > 0
  };
}

function importedAssetDetails(entry) {
  return {
    ticker: String(entry.ticker ?? entry.identifier ?? entry.ticker_proxy ?? '').trim(),
    mode: String(entry.mode ?? '').trim(),
    industry: String(entry.industry ?? '').trim(),
    stock_size: String(entry.stock_size ?? entry.size ?? '').trim(),
    confirmed_us_common_stock: entry.confirmed_us_common_stock === true || entry.confirmed_us_common_stock === 'true'
  };
}

function retainedDetails(entry) {
  return Object.fromEntries(Object.keys(importedDetailLabels)
    .filter(key => (['number', 'string', 'boolean'].includes(typeof entry[key]) && entry[key] !== '') ||
      (key === 'distribution_tax_by_year' && entry[key] && typeof entry[key] === 'object' && !Array.isArray(entry[key])))
    .map(key => [key, entry[key]]));
}

function loadGroup(group) {
  if (!isEmptyDraft(snapshot()) && !confirm('Replace the current entries with the imported client?')) return;
  const notes = { risk: false, untyped: 0 };
  const draft = draftFromGroup(group, notes);
  pendingDraft = null;
  document.getElementById('restore').hidden = true;
  document.getElementById('importPick').hidden = true;
  applyDraft(draft);
  saveDraft();
  let message = 'Imported ' + (draft.client.persona_name || draft.client.persona_id || 'client') + ' with ' + draft.holdings.length + ' holding(s).';
  if (notes.untyped) message += ' ' + notes.untyped + ' holding(s) need an investment type selected.';
  if (notes.risk) message += ' Risk words were converted to scores (Conservative 3, Moderate 5, Aggressive 8); please review.';
  setText('status', message);
}

let importGroups = [];

function handleImport(fileName, text) {
  let groups;
  try {
    const trimmed = text.trim();
    const isJson = /\.json$/i.test(fileName) || (!/\.csv$/i.test(fileName) && /^[\[{]/.test(trimmed));
    groups = isJson ? groupsFromJson(JSON.parse(trimmed)) : groupsFromCsv(parseCsv(text));
  } catch (error) {
    setText('status', 'Could not read that file: ' + error.message);
    return;
  }
  if (!groups.length) {
    setText('status', 'No client data found in that file.');
    return;
  }
  if (groups.length === 1) {
    loadGroup(groups[0]);
    return;
  }
  importGroups = groups;
  const select = document.getElementById('importSelect');
  select.replaceChildren();
  groups.forEach((group, index) => {
    const label = [group.client.persona_id, group.client.persona_name].filter(Boolean).join(' · ') || 'Client ' + (index + 1);
    select.add(new Option(label + ' (' + group.holdings.length + ' holdings)', String(index)));
  });
  document.getElementById('importPick').hidden = false;
}
// --- import end

// --- analysis start (calls the Python backend: python -m server)
const BACKEND_HINT = 'Could not reach the backend. Start it with "python -m server" and open http://127.0.0.1:8000 in your browser.';
const resultsSection = document.getElementById('resultsSection');

async function postJson(url, body) {
  const response = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  let data = null;
  try { data = await response.json(); } catch (error) { /* not JSON */ }
  if (!response.ok) throw new Error((data && data.error) || 'Request failed (' + response.status + ')');
  return data;
}

const wholeDollars = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 });
const money = value => (value === null || value === undefined ? '—' : wholeDollars.format(value));

function projectionYears(client) {
  const ages = Array.isArray(client.eval_ages) ? client.eval_ages : [];
  const target = ages.length ? Math.max(...ages) : 90;
  const years = client.current_age === null ? 20 : target - client.current_age;
  return Math.min(40, Math.max(5, years));
}

function makeTable(headers, rows) {
  const wrap = document.createElement('div');
  wrap.className = 'result-wrap';
  const table = document.createElement('table');
  table.className = 'result-table';
  const head = table.createTHead().insertRow();
  headers.forEach(text => { const cell = document.createElement('th'); cell.textContent = text; head.append(cell); });
  const body = table.createTBody();
  rows.forEach(({ cells, picked }) => {
    const row = body.insertRow();
    if (picked) row.className = 'picked';
    cells.forEach(cell => {
      const td = row.insertCell();
      const [main, sub] = Array.isArray(cell) ? cell : [cell, null];
      td.textContent = main;
      if (sub) { const small = document.createElement('small'); small.textContent = sub; td.append(small); }
    });
  });
  wrap.append(table);
  return wrap;
}

function holdingNames(entries) {
  return [...new Set(entries.map(entry => entry.ticker || assetLabel(entry.asset_class)).filter(Boolean))].join(' + ');
}

function proposalLabel(payload, option, index) {
  const allocations = new Map(payload.current_holdings.map(entry => [entry.holding_id, entry]));
  const purchases = [];
  (option.holdings || []).forEach(entry => {
    if (entry.transition_action === 'RET_AS_IS') return;
    if (entry.replaces) {
      const current = allocations.get(entry.replaces);
      const value = entry.proposed_value ?? current?.current_market_value;
      if (value > 0) allocations.set(entry.replaces, { ...current, ...entry });
      else allocations.delete(entry.replaces);
    } else if (entry.proposed_value > 0) purchases.push(entry);
  });
  const names = holdingNames([...allocations.values(), ...purchases]);
  return 'Proposal ' + (index + 1) + (names ? ' · ' + names : ' · Cash');
}

function strategyLabels(payload, proposals) {
  const labels = ['Current (CI) · ' + holdingNames(payload.current_holdings)];
  proposals.forEach((name, index) => {
    labels.push('Full proposal (PI) · ' + name, 'Selective (RI) · Proposal ' + (index + 1));
  });
  return labels;
}

function renderStrategies(payload, analysis, proposals) {
  const rows = analysis.results;
  const labels = strategyLabels(payload, proposals);
  const ages = [60, 70, 80, 90].filter(age => rows.some(row => Number.isFinite(row['net_wealth_age_' + age + '_nominal'])));
  const hasSpendingProjection = rows.some(row => Number.isFinite(row.survival_prob_age_90));
  const chartRows = analysis.series || [];
  const windowMetrics = [chartRows[0]?.window_metrics?.CI, ...chartRows.filter(row => row.option_id)
    .flatMap(row => [row.window_metrics?.PI, row.window_metrics?.RI])];
  const percentText = value => Number.isFinite(value) ? (100 * value).toFixed(1) + '%' : '—';
  const verdict = { RECOMMENDED: 'Recommended', RETAIN_CURRENT: 'Retain current', COST_REVIEW: 'Costs need review',
    HISTORY_REVIEW: 'Uses modeled returns', NOT_SELECTED: '—' };
  const table = makeTable(
    ['Strategy', 'Known day-1 costs', 'Ending balance', 'Break-even', 'Annualized return after costs', 'Max drawdown',
      ...ages.map(age => 'Wealth at ' + age + ' (real)'), ...(hasSpendingProjection ? ['Funds spending to 90'] : []), 'Verdict'],
    rows.map((row, index) => ({
      picked: row.recommendation_verdict === 'RECOMMENDED' || (index === 0 && row.recommendation_verdict === 'RETAIN_CURRENT'),
      cells: [
        [labels[index] || row.strategy_type,
          index > 0 && payload.proposed_options[Math.floor((index - 1) / 2)]?.option_name
            ? 'Saved name · ' + payload.proposed_options[Math.floor((index - 1) / 2)].option_name : null],
        money(row.total_day1_friction),
        money(chartRows[index === 0 ? 0 : Math.floor((index - 1) / 2)]?.values[row.strategy_type]?.at(-1)),
        row.unpriced_costs ? 'Costs need review' : index === 0 || !Number.isFinite(row.breakeven_years) ? '—' : (row.breakeven_years >= 99 ? 'Not within horizon' : row.breakeven_years.toFixed(1) + ' yrs'),
        percentText(windowMetrics[index]?.cagr),
        percentText(windowMetrics[index]?.max_drawdown),
        ...ages.map(age => [money(row['net_wealth_age_' + age + '_nominal']), money(row['net_wealth_age_' + age + '_real']) + ' real']),
        ...(hasSpendingProjection ? [Number.isFinite(row.survival_prob_age_90) ? (row.survival_prob_age_90 >= 1 ? 'Yes' : 'No') : '—'] : []),
        verdict[row.recommendation_verdict] || row.recommendation_verdict || '—'
      ]
    }))
  );
  const block = document.createElement('div');
  block.className = 'result-block';
  const title = document.createElement('h3');
  const dates = analysis.series?.[0]?.dates;
  title.textContent = dates?.length ? 'Strategy comparison (backtest ' + dates[0] + ' to ' + dates[dates.length - 1] + ')'
    : 'Strategy comparison';
  block.append(title, table);
  const winner = rows.findIndex(row => row.recommendation_verdict === 'RECOMMENDED');
  const needsReview = rows.some(row => row.unpriced_costs);
  const usesProxy = rows.some(row => row.recommendation_verdict === 'HISTORY_REVIEW');
  setText('resultsHeadline', rows.length === 1
    ? 'No proposal entered, so only the current portfolio is shown.'
    : needsReview ? 'Historical results are available. Review the missing costs before relying on the affected proposals.'
      : winner > 0 ? 'Best after costs on this backtest: ' + labels[winner] + '.'
      : usesProxy ? 'Some proposals use modeled returns and require review.'
      : 'Retain the current portfolio: no proposal beat it after costs on this backtest.');
  return block;
}

const STRATEGY = {
  CI: { name: 'Current (CI)', shortName: 'Current', color: 'var(--series-1)' },
  PI: { name: 'Full proposal (PI)', shortName: 'Proposal', color: 'var(--series-2)' },
  RI: { name: 'Selective (RI)', shortName: 'Selective', color: 'var(--series-3)' }
};

function compactMoney(value) {
  const size = Math.abs(value);
  const sign = value < 0 ? '−' : '';
  if (size >= 1e6) return sign + '$' + (size / 1e6).toFixed(size >= 1e7 ? 0 : 1).replace(/\.0$/, '') + 'M';
  if (size >= 1e3) return sign + '$' + Math.round(size / 1e3) + 'K';
  return sign + '$' + Math.round(size);
}

const toMs = iso => Date.parse(iso + 'T00:00:00Z');
const monthYear = ms => new Date(ms).toLocaleDateString('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' });
const yearsBetween = (a, b) => (b - a) / (365.25 * 86400000);
const sameSeries = (a, b) => a.length === b.length && a.every((value, index) => Math.abs(value - b[index]) < 0.005);

function textBlock(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function drawdown(values) {
  let peak = values[0];
  return values.map(value => { peak = Math.max(peak, value); return value / peak - 1; });
}

// Where the proposal's value first catches the current portfolio, and whether it then stays ahead.
function breakEven(diff, xs) {
  if (diff[0] >= 0) return { startsBehind: false };
  const first = diff.findIndex((value, index) => index > 0 && value >= 0);
  let lastBehind = -1;
  diff.forEach((value, index) => { if (value < 0) lastBehind = index; });
  const sustained = lastBehind < diff.length - 1 ? lastBehind + 1 : -1;
  return { startsBehind: true, cost: -diff[0], first, sustained, xs };
}

function breakEvenSentence(name, diff, xs) {
  const result = breakEven(diff, xs);
  if (!result.startsBehind) return name + ' starts level with or ahead of the current portfolio, so there is no day-1 cost to recover.';
  if (result.first < 0) return name + ' starts ' + money(result.cost) + ' behind after day-1 costs and does not catch up within this window (still '
    + money(-diff[diff.length - 1]) + ' behind at the end).';
  const when = monthYear(xs[result.first]) + ' (' + yearsBetween(xs[0], xs[result.first]).toFixed(1) + ' years in)';
  let text = name + ' recovers its ' + money(result.cost) + ' day-1 cost by ' + when;
  if (result.sustained < 0) text += ', but is behind again by the end of the window.';
  else if (result.sustained !== result.first) text += ' and stays ahead from ' + monthYear(xs[result.sustained]) + '.';
  else text += ' and stays ahead afterwards.';
  return text;
}

function renderBacktestPanel(panel, analysis, state) {
  panel.replaceChildren();
  const rows = analysis.series || [];
  if (!rows.length) {
    panel.append(textBlock('p', 'result-note', 'The backend returned no history to chart.'));
    return;
  }
  const controls = document.createElement('div');
  controls.className = 'chart-controls';
  if (rows.length > 1) {
    const label = document.createElement('label');
    label.append('Proposal ');
    const select = document.createElement('select');
    rows.forEach((row, index) => select.add(new Option(state.proposals[index] || 'Proposal ' + (index + 1), String(index))));
    select.value = String(state.optionIndex);
    select.addEventListener('change', () => { state.optionIndex = Number(select.value); renderBacktestPanel(panel, analysis, state); Charts.redrawAll(); });
    label.append(select);
    controls.append(label);
  }
  if (controls.children.length) panel.append(controls);

  const row = rows[Math.min(state.optionIndex, rows.length - 1)];
  const costNotes = [...new Set(Object.values(row.unpriced_costs || {}).flat())];
  if (costNotes.length) {
    panel.append(textBlock('p', 'result-note', 'Estimated balances after known costs. ' + costNotes.join(' ')));
  }
  const first = row.dates[0];
  const last = row.dates[row.dates.length - 1];
  if (row.frequency === 'monthly' && (first !== analysis.options_used.start || last !== analysis.options_used.end)) {
    panel.append(textBlock('p', 'result-note', 'Using shared monthly history from ' + first + ' to ' + last + '.'));
  }
  const xs = row.dates.map(toMs);
  const values = row.values;
  const drawn = ['CI'];
  const notes = [];
  if ('PI' in values) {
    if (sameSeries(values.PI, values.CI)) notes.push('The full proposal and current portfolio have the same balance at every date shown.');
    else drawn.push('PI');
  }
  if ('RI' in values) {
    if (sameSeries(values.RI, values.CI) || sameSeries(values.RI, values.PI || [])) notes.push('The selective portfolio has the same balances as another strategy.');
    else drawn.push('RI');
  }
  const base = {
    xs, xKind: 'date', yZero: false, height: 260,
    xLabel: ms => monthYear(ms), tableHeading: 'Month end', tableStep: 12
  };
  const span = monthYear(xs[0]) + ' to ' + monthYear(xs[xs.length - 1]);

  panel.append(textBlock('h4', 'chart-title', 'What the portfolio would have been worth, ' + span + ' (after known day-1 costs, nominal dollars)'));
  panel.append(Charts.line({
    ...base, label: 'Historical portfolio value', yFormat: compactMoney, valueFormat: money,
    series: drawn.map(key => ({ id: key, name: STRATEGY[key].name, shortName: STRATEGY[key].shortName, color: STRATEGY[key].color, values: values[key], endLabel: true }))
  }));

  panel.append(textBlock('h4', 'chart-title', 'How far each fell from its previous high (deeper is worse)'));
  panel.append(Charts.line({
    ...base, height: 200, yZero: true, baseline0: true, label: 'Drawdown from the previous peak',
    yFormat: v => (v * 100).toFixed(0) + '%', valueFormat: v => (v * 100).toFixed(1) + '%',
    series: drawn.map(key => ({ id: key, name: STRATEGY[key].name, shortName: STRATEGY[key].shortName, color: STRATEGY[key].color, values: drawdown(values[key]), area: 'zero', endLabel: true }))
  }));

  const compared = drawn.filter(key => key !== 'CI');
  if (compared.length) {
    panel.append(textBlock('h4', 'chart-title', 'Proposal minus current: when is the day-1 cost recovered?'));
    const diffs = Object.fromEntries(compared.map(key => [key, values[key].map((value, index) => value - values.CI[index])]));
    const priced = compared.filter(key => !row.unpriced_costs?.[key]);
    const points = priced.flatMap(key => {
      const result = breakEven(diffs[key], xs);
      return result.startsBehind && result.first > 0 ? [{ series: key, i: result.first, text: STRATEGY[key].name + ' catches up in ' + monthYear(xs[result.first]) }] : [];
    });
    panel.append(Charts.line({
      ...base, height: 220, yZero: true, baseline0: true, label: 'Value of the proposal minus value of the current portfolio',
      yFormat: compactMoney, valueFormat: money, points,
      series: compared.map(key => ({ id: key, name: STRATEGY[key].name + ' minus current', shortName: STRATEGY[key].shortName, color: STRATEGY[key].color, values: diffs[key], endLabel: true }))
    }));
    priced.forEach(key =>
      panel.append(textBlock('p', 'chart-caption', breakEvenSentence(STRATEGY[key].name, diffs[key], xs))));
  } else if ('PI' in values) {
    panel.append(textBlock('p', 'chart-caption', 'Nothing to compare: the proposal and the current portfolio have identical histories in this test.'));
  } else {
    panel.append(textBlock('p', 'chart-caption', 'Add a proposal to compare it with the current portfolio.'));
  }
  notes.forEach(text => panel.append(textBlock('p', 'result-note', text)));
  panel.append(textBlock('p', 'result-note', 'The chart shows monthly balances and applies transition costs at the start.'));
}

const EXTRA_CURVES = [
  ['stress_dotcom', 'A dot-com style fall first', 'Dot-com fall'], ['stress_gfc', 'A 2008-style fall first', '2008-style fall'],
  ['stress_covid', 'A COVID-style fall first', 'COVID-style fall'], ['stress_rates2022', 'A 2022-style fall first', '2022-style fall'],
  ['replay_history', 'Historical replay (median)', 'Historical replay']
];

function fanSeries(projection, basis, extra) {
  const curves = projection.series;
  const pick = (name, q) => curves[name][basis]['p' + q];
  const out = [];
  if (curves.bootstrap_base) {
    out.push({
      id: 'sim', name: 'Simulated median (shaded: 10th to 90th)', shortName: 'Simulated', color: 'var(--series-1)',
      values: pick('bootstrap_base', 50), band: { lo: pick('bootstrap_base', 10), hi: pick('bootstrap_base', 90) }, endLabel: true
    });
  }
  const fixed = ['fixed_low', 'fixed_base', 'fixed_historical'].filter(name => curves[name]);
  const finals = fixed.map(name => pick(name, 50)[pick(name, 50).length - 1]);
  if (fixed.length && Math.max(...finals) - Math.min(...finals) < 0.005 * Math.max(...finals)) {
    out.push({ id: 'fixed', name: 'Fixed growth', shortName: 'Fixed growth', color: 'var(--series-2)', values: pick(fixed[0], 50), endLabel: true });
  } else {
    [['fixed_low', 'Fixed, low', 'var(--series-2)'], ['fixed_base', 'Fixed, base', 'var(--series-3)'], ['fixed_historical', 'Fixed, history', 'var(--series-4)']]
      .filter(([name]) => curves[name])
      .forEach(([name, label, color]) => out.push({ id: name, name: label, shortName: label, color, values: pick(name, 50), endLabel: true }));
  }
  const [, extraLabel, extraShort] = EXTRA_CURVES.find(([name]) => name === extra) || [];
  if (extra && curves[extra]) out.push({ id: extra, name: extraLabel, shortName: extraShort, color: 'var(--series-5)', values: pick(extra, 50), endLabel: true });
  return out;
}

function projectionHolding(holding, amount) {
  const stock = ['LISTED_EQUITY', 'INDIVIDUAL_STOCK'].includes(holding.asset_class);
  return { asset_type: stock ? 'INDIVIDUAL_STOCK' : holding.asset_class, amount,
    ...(stock ? { ticker: holding.ticker, industry: holding.industry, size: holding.stock_size } : {}) };
}

function portfolioRequest(payload, years, inflation) {
  const seen = new Set();
  const unique = name => {
    let candidate = name;
    for (let n = 2; seen.has(candidate); n += 1) candidate = name + ' (' + n + ')';
    seen.add(candidate);
    return candidate;
  };
  const portfolios = [{
    name: unique('Current (CI)'),
    holdings: payload.current_holdings.map(h => projectionHolding(h, h.current_market_value))
  }];
  (payload.proposed_options || []).forEach((option, index) => {
    const holdings = option.holdings.filter(h => h.asset_class && h.proposed_value > 0)
      .map(h => projectionHolding(h, h.proposed_value));
    if (holdings.length) portfolios.push({ name: unique(option.option_name || 'Proposal ' + (index + 1)), holdings });
  });
  return { years, inflation, scenario: 'base', portfolios };
}

function renderPortfolioChart(panel, payload, run, state) {
  if (!run) return;
  if (run.error) {
    panel.append(textBlock('p', 'result-note', 'The whole-portfolio projection could not be computed: ' + run.error));
    return;
  }
  const age = payload.client.current_age;
  const basis = state.real ? 'real' : 'nominal';
  const colors = ['var(--series-1)', 'var(--series-2)', 'var(--series-3)', 'var(--series-4)'];
  const shown = run.portfolios.slice(0, colors.length);
  panel.append(textBlock('h4', 'chart-title', 'Whole portfolio, current vs proposals, on the same simulated markets ('
    + (state.real ? "today's dollars" : 'nominal dollars') + ')'));
  panel.append(Charts.line({
    xs: Array.from({ length: run.years + 1 }, (_, y) => y), xKind: 'number',
    yScale: state.log ? 'log' : 'linear', yZero: !state.log, height: 300,
    xTick: y => (age === null ? 'Year ' + y : 'Age ' + (age + y)),
    xLabel: y => (age === null ? 'Year ' + y : 'Age ' + (age + y) + ' (year ' + y + ')'),
    tableHeading: age === null ? 'Year' : 'Age', tableStep: run.years > 20 ? 5 : 2,
    yFormat: compactMoney, valueFormat: money, label: 'Projected portfolio value, current and proposals',
    series: shown.map((portfolio, index) => ({
      id: 'portfolio' + index, name: portfolio.name, shortName: portfolio.name, color: colors[index],
      values: portfolio.series[basis].p50,
      band: index === 0 ? { lo: portfolio.series[basis].p10, hi: portfolio.series[basis].p90 } : undefined, endLabel: true
    }))
  }));
  const lines = ['Each line is the median on the same simulated market paths, so differences come from the holdings, not luck. '
    + 'The shaded band is the 10th to 90th percentile of the current portfolio (base scenario, price only).'
    + (state.log ? ' The vertical axis is logarithmic.' : '')];
  if (run.portfolios.length > colors.length) lines.push('Only the first ' + colors.length + ' portfolios are drawn.');
  lines.push('Share of paths ending below the starting value: '
    + shown.map(p => p.name + ' ' + (p.prob_below_start * 100).toFixed(0) + '%').join(', ') + '.');
  panel.append(textBlock('p', 'chart-caption', lines.join(' ')));
  const basisByAsset = new Map();
  run.portfolios.forEach(p => p.holdings.forEach(h => basisByAsset.set(h.asset_type, h.basis)));
  panel.append(textBlock('p', 'result-note', 'Data basis: ' + Array.from(basisByAsset, ([asset, text]) => assetLabel(asset) + ': ' + text).join('; ') + '.'));
  if (Array.from(basisByAsset.values()).includes('own history file')) {
    panel.append(textBlock('p', 'result-note', 'For assets with their own history file, the file sets the shape (volatility, how they move with the S&P 500, the crashes). '
      + 'The growth level is still the scenario rate (S&P-like types) or the asset\'s assumed median growth, unless the historical scenario is used.'));
  }
  const sample = run.sample || {};
  if (sample.own_range && Object.keys(sample.own_range).length > 1) {
    const limit = (sample.limits_start || []).join(', ');
    panel.append(textBlock('p', 'result-note', 'The simulation uses the ' + sample.months + ' months all these histories share (' + sample.start + ' to '
      + sample.end + ')' + (limit ? '; ' + limit + ' sets the start.' : '.')));
  }
  Object.entries(run.skipped || {}).forEach(([asset, reason]) => panel.append(textBlock('p', 'result-note', assetLabel(asset) + ': ' + reason + '.')));
}

function renderProjectionPanel(panel, payload, projections, state, portfolioRun) {
  panel.replaceChildren();
  if (projections.every(projection => !projection?.series)) {
    panel.append(textBlock('p', 'result-note', 'This panel displays S&P 500 scenarios when an index holding is present.'));
    projections.filter(projection => projection?.error).forEach(projection =>
      panel.append(textBlock('p', 'result-note', projection.error)));
    return;
  }
  const controls = document.createElement('div');
  controls.className = 'chart-controls';
  const toggle = document.createElement('label');
  const box = document.createElement('input');
  box.type = 'checkbox';
  box.checked = state.real;
  box.addEventListener('change', () => { state.real = box.checked; renderProjectionPanel(panel, payload, projections, state, portfolioRun); Charts.redrawAll(); });
  toggle.append(box, "Show in today's dollars");
  const logLabel = document.createElement('label');
  const logBox = document.createElement('input');
  logBox.type = 'checkbox';
  logBox.checked = state.log;
  logBox.addEventListener('change', () => { state.log = logBox.checked; renderProjectionPanel(panel, payload, projections, state, portfolioRun); Charts.redrawAll(); });
  logLabel.append(logBox, 'Log scale (equal steps mean equal growth; easier to read over decades)');
  controls.append(toggle, logLabel);
  panel.append(controls);

  renderPortfolioChart(panel, payload, portfolioRun, state);

  const age = payload.client.current_age;
  const basis = state.real ? 'real' : 'nominal';
  projections.forEach((projection, index) => {
    const holding = payload.current_holdings[index];
    if (!projection?.series) {
      if (projection?.error) panel.append(textBlock('p', 'result-note', projection.error));
      return;
    }
    const years = Array.from({ length: projection.years + 1 }, (_, y) => y);
    panel.append(textBlock('h4', 'chart-title', assetLabel(holding.asset_class) + ' · ' + money(holding.current_market_value)
      + ': where it could be (' + (state.real ? "today's dollars" : 'nominal dollars') + ')'));

    const options = EXTRA_CURVES.filter(([name]) => projection.series[name]);
    if (options.length) {
      const wrap = document.createElement('div');
      wrap.className = 'chart-controls';
      const label = document.createElement('label');
      label.append('Compare with ');
      const select = document.createElement('select');
      select.add(new Option('Nothing extra', ''));
      options.forEach(([name, text]) => select.add(new Option(text, name)));
      select.value = state.extra[index] || '';
      select.addEventListener('change', () => { state.extra[index] = select.value; renderProjectionPanel(panel, payload, projections, state, portfolioRun); Charts.redrawAll(); });
      label.append(select);
      wrap.append(label);
      panel.append(wrap);
    }

    panel.append(Charts.line({
      xs: years, xKind: 'number', yScale: state.log ? 'log' : 'linear', yZero: !state.log, height: 280,
      xTick: y => (age === null ? 'Year ' : 'Age ') + (age === null ? y : age + y),
      xLabel: y => (age === null ? 'Year ' + y : 'Age ' + (age + y) + ' (year ' + y + ')'),
      tableHeading: age === null ? 'Year' : 'Age', tableStep: projection.years > 20 ? 5 : 2,
      yFormat: compactMoney, valueFormat: money, label: 'Projected value of ' + assetLabel(holding.asset_class),
      series: fanSeries(projection, basis, state.extra[index])
    }));
    const caption = ['Basis: ' + (projection.basis || 'S&P 500 history (proxy)') + '. The shaded band is the 10th to 90th percentile of simulated paths under the base scenario; the line inside is the median.'
      + (state.log ? ' The vertical axis is logarithmic.' : '')];
    if (projection.replay) caption.push('Real history: the worst start (' + projection.replay.worst[0] + ') ended at ' + money(projection.replay.worst[1])
      + ' and the best (' + projection.replay.best[0] + ') at ' + money(projection.replay.best[1]) + ' (nominal).');
    panel.append(textBlock('p', 'chart-caption', caption.join(' ')));

    const details = document.createElement('details');
    details.className = 'chart-table';
    details.append(textBlock('summary', '', 'Every method in numbers'));
    const shown = projection.shown_years;
    const last = shown[shown.length - 1];
    const cell = (row, y) => (row['median_y' + y] === undefined ? '—' : [money(row['median_y' + y]), money(row['real_median_y' + y]) + ' real']);
    details.append(makeTable(
      ['Method', 'Basis', ...shown.map(y => 'Median, year ' + y), 'Year ' + last + ' range (10th–90th)', 'Ends below start'],
      projection.table.map(row => ({
        cells: [row.method, row.basis || '—', ...shown.map(y => cell(row, y)),
          row.final_p10 === row.final_p90 ? money(row.final_p10) : money(row.final_p10) + ' – ' + money(row.final_p90),
          (row.prob_below_start * 100).toFixed(0) + '%']
      }))
    ));
    panel.append(details);
  });

  const seen = new Set();
  [...projections.flatMap(projection => Object.entries(projection?.skipped || {}).map(([name, reason]) => 'Skipped ' + name + ': ' + reason)),
    ...projections.flatMap(projection => projection?.notes || [])].forEach(text => {
    if (seen.has(text)) return;
    seen.add(text);
    panel.append(textBlock('p', 'result-note', text));
  });
}

function renderResults(payload, analysis, projections, portfolioRun) {
  const body = document.getElementById('resultsBody');
  if (analysis.status === 'incomplete' || analysis.status === 'unavailable') {
    setText('resultsHeadline', 'Historical analysis is incomplete.');
    body.replaceChildren();
    const issues = analysis.holdings || analysis.issues || [];
    if (issues.length) {
      const list = document.createElement('ul');
      issues.forEach(issue => {
        const name = issue.asset?.identifier || issue.asset?.kind || issue.holding_id;
        list.append(textBlock('li', '', [name, issue.message].filter(Boolean).join(' · ')));
      });
      body.append(list);
    }
    (analysis.notes || []).forEach(note => body.append(textBlock('p', 'result-note', note)));
    document.getElementById('resultsStale').hidden = true;
    resultsSection.hidden = false;
    return;
  }
  const proposals = (payload.proposed_options || []).map((option, index) => proposalLabel(payload, option, index));
  const state = { optionIndex: 0, real: false, log: true, extra: {}, proposals };
  const summary = document.createElement('div');
  summary.append(renderStrategies(payload, analysis, proposals));
  (analysis.notes || []).forEach(text => summary.append(textBlock('p', 'result-note', text)));
  const backtest = document.createElement('div');
  renderBacktestPanel(backtest, analysis, state);
  const projection = document.createElement('div');
  renderProjectionPanel(projection, payload, projections, state, portfolioRun);

  const tabs = [['Summary', summary], ['Backtest', backtest], ['Projection', projection]];
  const bar = document.createElement('div');
  bar.className = 'tabs';
  bar.setAttribute('role', 'tablist');
  const buttons = tabs.map(([label, panel], index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'tab';
    button.setAttribute('role', 'tab');
    button.textContent = label;
    button.addEventListener('click', () => select(index));
    bar.append(button);
    panel.setAttribute('role', 'tabpanel');
    return button;
  });
  function select(active) {
    tabs.forEach(([, panel], index) => { panel.hidden = index !== active; buttons[index].setAttribute('aria-selected', String(index === active)); });
    Charts.redrawAll();
  }
  body.replaceChildren(bar, ...tabs.map(([, panel]) => panel));
  select(0);
  document.getElementById('resultsStale').hidden = true;
  resultsSection.hidden = false;
}

function hideResults() {
  resultsSection.hidden = true;
  document.getElementById('resultsBody').replaceChildren();
}

async function runAnalysis() {
  if (!validate()) return;
  const button = document.getElementById('run');
  button.disabled = true;
  setText('status', 'Running analysis…');
  const payload = collectInputs();
  const submitted = JSON.stringify(payload);
  const years = projectionYears(payload.client);
  const inflation = payload.client.inflation_assumption === null ? 0.025 : payload.client.inflation_assumption;
  try {
    const analysis = await postJson('/api/analyze', payload);
    const projections = analysis.status === 'incomplete' || analysis.status === 'unavailable' ? []
      : await Promise.all(payload.current_holdings.map(async holding => {
        if (!['SP500_INDEX', 'LISTED_EQUITY', 'INDIVIDUAL_STOCK'].includes(holding.asset_class)) return null;
        try {
          return await postJson('/api/project', {
            ...projectionHolding(holding, holding.current_market_value), years, inflation
          });
        } catch (error) {
          return { error: 'S&P 500 projection unavailable. ' + error.message };
        }
      }));
    const portfolioRun = analysis.status === "ok"
      ? await postJson("/api/project_portfolios", portfolioRequest(payload, years, inflation))
        .catch(error => ({ error: error.message }))
      : null;
    if (JSON.stringify(collectInputs()) !== submitted) {
      setText('status', 'Inputs changed. Run analysis again to see the updated backtest.');
      return;
    }
    renderResults(payload, analysis, projections, portfolioRun);
    setText('status', analysis.status === 'incomplete' || analysis.status === 'unavailable' ? 'Analysis incomplete.' : 'Analysis complete.');
    resultsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) {
    setText('status', error && error.name === 'TypeError' ? BACKEND_HINT : 'Analysis failed: ' + error.message);
  } finally {
    button.disabled = false;
  }
}
// --- analysis end

function createField([key, labelText, type, required = false]) {
  const label = document.createElement('label');
  label.className = 'field';
  label.append(labelText + (required ? ' *' : ''));
  const input = document.createElement(selectChoices[type] ? 'select' : 'input');
  input.name = key;
  input.required = required;
  input.dataset.type = type;
  if (input.tagName === 'SELECT') {
    selectChoices[type].forEach(([value, text]) => input.add(new Option(text, value)));
  } else if (type === 'text' || type === 'agelist' || type === 'id') {
    input.type = 'text';
    input.maxLength = 160;
    if (type === 'id') input.readOnly = true;
    if (type === 'agelist') input.placeholder = 'e.g. 60, 70, 80, 90';
  } else {
    input.type = 'number';
    input.min = type === 'score' ? '1' : type === 'age' ? '18' : '0';
    input.max = type === 'age' ? '120' : type === 'score' ? '10' : type === 'percent' ? '100' : '1000000000000';
    input.step = ['age', 'score'].includes(type) ? '1' : '0.01';
  }
  label.append(input);
  return label;
}

function addFields(target, definitions) {
  definitions.forEach(definition => target.append(createField(definition)));
}
addFields(document.querySelector('#identity'), clientFields);
addFields(document.querySelector('#income'), incomeFields);
addFields(document.getElementById('stockTaxFields'), taxRateFields);
document.querySelectorAll('#stockTaxFields input').forEach(input => { input.step = 'any'; });

function assetLabel(value) {
  const provider = intakeProviders.find(item => item.kind === value);
  if (provider) return provider.label;
  const match = [...EQUITY_ASSET_TYPES, ...LEGACY_ASSET_TYPES].find(([code]) => code === value);
  return match ? match[1] : value;
}

function enabledIntakeProviders() {
  return intakeProviders.filter(provider => provider.available && provider.modes.length);
}

function fillAssetOptions(select, value = select.value) {
  const providers = enabledIntakeProviders();
  select.options.length = 1;
  providers.forEach(provider => select.add(new Option(assetLabel(provider.kind), provider.kind)));
  if (value && !providers.some(provider => provider.kind === value)) {
    select.add(new Option(assetLabel(value) + ' · unavailable for analysis', value));
  }
  select.value = value;
}

function setIntakeProviders(providers) {
  intakeProviders = providers;
  form.querySelectorAll('.holding select[name="asset_class"], select[data-add-asset]').forEach(select => fillAssetOptions(select));
  form.querySelectorAll('.holding').forEach(refreshHoldingSource);
}

function appendHoldingSource(fields) {
  const details = document.createElement('div');
  details.className = 'holding-source';
  const label = createField(['ticker', 'Ticker', 'text']);
  const ticker = label.querySelector('input');
  const list = document.createElement('datalist');
  list.id = 'holding-industries-' + (++assetDetailsNumber);
  const mode = document.createElement('select');
  mode.name = 'mode';
  const modeLabel = textBlock('label', 'field', 'History');
  modeLabel.append(mode);
  const confirmation = document.createElement('input');
  confirmation.type = 'checkbox';
  confirmation.name = 'confirmed_us_common_stock';
  const confirmLabel = textBlock('label', 'asset-confirm', '');
  confirmLabel.append(confirmation, 'I verified this ticker is a US common stock listed on NYSE or Nasdaq.');
  const manualIndustry = createField(['industry', 'Projection industry override', 'text']);
  const stockSize = createField(['stock_size', 'Projection company size (large, mid, small)', 'text']);
  details.append(label, list, modeLabel, confirmLabel, manualIndustry, stockSize);
  fields.append(details);
}

function refreshHoldingSource(section) {
  const kind = section.querySelector('[name="asset_class"]').value;
  const source = section.querySelector('.holding-source');
  const ticker = source.querySelector('[name="ticker"]');
  const confirmation = source.querySelector('[name="confirmed_us_common_stock"]');
  const stock = kind === 'LISTED_EQUITY';
  const legacyStock = kind === 'INDIVIDUAL_STOCK';
  const industry = kind === 'FF49_INDUSTRY';
  const fund = ['MUTUAL_FUND', 'ETF'].includes(kind);
  const mode = source.querySelector('[name="mode"]');
  const selectedMode = mode.dataset.imported || mode.value;
  delete mode.dataset.imported;
  const provider = intakeProviders.find(item => item.kind === kind);
  const modeLabels = {observed: 'Reported returns', backcast: 'Earlier proxy + reported returns', holdings_proxy: 'Holdings estimate',
    industry_proxy: 'Industry proxy', actual: 'Ticker-level returns'};
  mode.replaceChildren(...(provider?.modes || []).map(key => new Option(modeLabels[key] || key, key)));
  if (provider?.modes.includes(selectedMode)) mode.value = selectedMode;
  mode.parentElement.hidden = !fund && (provider?.modes.length || 0) < 2;
  const needsIdentifier = kind !== 'SP500_INDEX' && intakeProviders.some(provider => provider.available && provider.kind === kind);
  source.hidden = !needsIdentifier && !legacyStock;
  source.querySelector('[name="industry"]').closest('label').hidden = !legacyStock;
  source.querySelector('[name="stock_size"]').closest('label').hidden = !stock && !legacyStock;
  ticker.required = needsIdentifier;
  ticker.maxLength = 20;
  ticker.placeholder = fund ? (kind === 'ETF' ? 'e.g. VOO' : 'e.g. VFIAX') : stock ? 'e.g. MSFT' : 'e.g. Softw';
  ticker.parentElement.firstChild.textContent = fund ? 'Fund ticker or Class ID *' : industry ? 'Industry code *' : 'Ticker or identifier *';
  confirmation.required = stock;
  confirmation.parentElement.hidden = !stock && !legacyStock;
  const list = source.querySelector('datalist');
  list.replaceChildren();
  if (industry) {
    const provider = intakeProviders.find(item => item.kind === kind);
    (provider?.identifiers || []).forEach(item => {
      const value = typeof item === 'string' ? item : item.identifier;
      const label = typeof item === 'string' ? provider.identifier_labels?.[item] || item : item.label || value;
      list.append(new Option(label, value));
    });
    ticker.setAttribute('list', list.id);
  } else {
    ticker.removeAttribute('list');
  }
}

function setHoldingSource(section, values) {
  const kind = section.querySelector('[name="asset_class"]');
  fillAssetOptions(kind, values.asset_class ?? kind.value);
  section.querySelector('[name="ticker"]').value = values.ticker ?? '';
  section.querySelector('[name="mode"]').dataset.imported = values.mode ?? '';
  section.querySelector('[name="industry"]').value = values.industry ?? '';
  section.querySelector('[name="stock_size"]').value = values.stock_size ?? '';
  section.querySelector('[name="confirmed_us_common_stock"]').checked = values.confirmed_us_common_stock === true;
  refreshHoldingSource(section);
}

function showImportedDetails(section, values) {
  const details = retainedDetails(values);
  importedDetails.set(section, details);
  section.querySelector('.holding-imported')?.remove();
  const readOnlyDetails = Object.entries(details).filter(([key]) => !section.querySelector('[name="' + key + '"]'));
  if (!readOnlyDetails.length) return;
  const disclosure = document.createElement('details');
  disclosure.className = 'chart-table holding-imported';
  disclosure.append(textBlock('summary', '', 'Imported account and cost details'));
  disclosure.append(makeTable(['Input', 'Value'], readOnlyDetails.map(([key, value]) => ({
    cells: [importedDetailLabels[key], typeof value === 'object' ? JSON.stringify(value) : String(value)]
  }))));
  section.append(disclosure);
}

function collectHolding(section, useRawValues = false) {
  const get = input => useRawValues && input.type !== 'checkbox' ? input.value : readValue(input);
  const entry = { ...importedDetails.get(section) };
  section.querySelectorAll('input[name], select[name]').forEach(input => { entry[input.name] = get(input); });
  if (useRawValues) return entry;
  if (entry.asset_class === 'SP500_INDEX') entry.ticker = 'SP500';
  if (entry.asset_class === 'LISTED_EQUITY' && !entry.mode) entry.mode = 'industry_proxy';
  if (!entry.mode) delete entry.mode;
  if (!entry.ticker) delete entry.ticker;
  if (!['LISTED_EQUITY', 'INDIVIDUAL_STOCK'].includes(entry.asset_class)) {
    delete entry.confirmed_us_common_stock;
    delete entry.stock_size;
  }
  if (entry.asset_class !== 'INDIVIDUAL_STOCK' || !entry.industry) delete entry.industry;
  return entry;
}

function refreshTitle(section) {
  const label = assetLabel(section.querySelector('[name="asset_class"]').value);
  section.querySelector('h3').textContent = 'Current holding ' + section.dataset.number + (label ? ' · ' + label : '');
}

function changed() {
  dirty = true;
  if (!resultsSection.hidden) {
    document.getElementById('resultsBody').replaceChildren();
    setText('resultsHeadline', '');
    document.getElementById('resultsStale').hidden = false;
  }
  syncProposed();
  updateSummary();
  saveDraft();
}

function nextHoldingId() {
  const used = Array.from(holdings.querySelectorAll('[name="holding_id"]'), field => /^h(\d+)$/.exec(field.value));
  const highest = used.reduce((max, match) => (match ? Math.max(max, Number(match[1])) : max), 0);
  return 'h' + (highest + 1);
}

function addHolding(assetClass = '', values = null) {
  holdingNumber += 1;
  const section = document.createElement('div');
  section.className = 'holding';
  section.dataset.number = holdingNumber;
  const heading = document.createElement('div');
  heading.className = 'holding-heading';
  const title = document.createElement('h3');
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'remove';
  remove.textContent = 'Remove';
  remove.setAttribute('aria-label', 'Remove current holding ' + holdingNumber);
  remove.addEventListener('click', () => {
    section.remove();
    changed();
  });
  heading.append(title, remove);
  const fields = document.createElement('div');
  fields.className = 'fields';
  addFields(fields, holdingFields);
  appendHoldingSource(fields);
  const tax = document.createElement('details');
  tax.append(textBlock('summary', '', 'Account and cost basis'));
  const taxFields = document.createElement('div');
  taxFields.className = 'fields';
  addFields(taxFields, holdingTaxFields);
  tax.append(taxFields);
  section.append(heading, fields, tax);
  holdings.append(section);
  const named = name => fields.querySelector('[name="' + name + '"]');
  if (values) {
    for (const name of ['holding_id', 'current_market_value']) {
      if (values[name] !== undefined) named(name).value = values[name];
    }
    holdingTaxFields.forEach(([name]) => {
      const input = taxFields.querySelector('[name="' + name + '"]');
      const value = values[name] ?? '';
      if (input.tagName === 'SELECT' && !Array.from(input.options).some(option => option.value === value)) {
        input.add(new Option(value, value));
      }
      input.value = value;
    });
  }
  setHoldingSource(section, values || { asset_class: assetClass });
  if (values) showImportedDetails(section, values);
  if (!named('holding_id').value) named('holding_id').value = nextHoldingId();
  refreshTitle(section);
  if (!values) {
    changed();
    named('current_market_value').focus();
  }
}

function currentById() {
  const map = new Map();
  Array.from(holdings.children).forEach(section => {
    const id = section.querySelector('[name="holding_id"]').value;
    if (!id) return;
    const entry = collectHolding(section, true);
    map.set(id, { ...entry, value: entry.current_market_value });
  });
  return map;
}

function refreshProposedTitle(row) {
  const id = row.querySelector('[name="replaces"]').value;
  const label = assetLabel(row.querySelector('[name="asset_class"]').value);
  const title = row.querySelector('h3');
  if (!id) {
    title.textContent = 'New purchase' + (label ? ' · ' + label : '');
    return;
  }
  const current = currentById().get(id);
  const was = current ? assetLabel(current.asset_class) + (current.value !== '' ? ', ' + currency.format(Number(current.value)) : '') : '';
  title.textContent = 'Proposed for ' + id + (was ? ' (currently ' + was + ')' : '');
}

let activePanel = null;

function activeRows() {
  return rowsOf(activePanel);
}

function panels() {
  return Array.from(proposed.children);
}

function rowsOf(panel) {
  return panel.querySelector('.pi-rows');
}

function panelName(panel) {
  return panel.querySelector('[name="option_name"]').value.trim() || 'Proposal ' + panel.dataset.number;
}

function panelHoldings(panel) {
  return Array.from(rowsOf(panel).children, row => collectHolding(row));
}

function renderTabs() {
  const tabs = document.getElementById('piTabs');
  tabs.replaceChildren();
  const all = panels();
  all.forEach(panel => {
    const tab = document.createElement('button');
    tab.type = 'button';
    tab.className = 'pi-tab' + (panel === activePanel ? ' active' : '');
    tab.textContent = panelName(panel);
    tab.setAttribute('aria-pressed', String(panel === activePanel));
    tab.addEventListener('click', () => setActive(panel));
    tabs.append(tab);
    panel.querySelector('.pi-remove').hidden = all.length < 2;
  });
  const add = document.createElement('button');
  add.type = 'button';
  add.className = 'pi-tab add';
  add.textContent = '+ Add proposal';
  add.addEventListener('click', () => {
    createOption();
    changed();
  });
  tabs.append(add);
}

function setActive(panel) {
  activePanel = panel;
  panels().forEach(other => { other.hidden = other !== panel; });
  renderTabs();
  updateSummary();
}

function createOption(name = '', number) {
  const used = panels().map(panel => Number(panel.dataset.number));
  const next = Math.max(0, ...used) + 1;
  const panel = document.createElement('div');
  panel.className = 'pi-option';
  panel.dataset.number = number && !used.includes(number) ? number : next;
  const head = document.createElement('div');
  head.className = 'pi-option-head';
  const label = createField(['option_name', 'Proposal name', 'text']);
  const nameInput = label.querySelector('input');
  nameInput.value = name;
  nameInput.placeholder = 'Proposal ' + panel.dataset.number;
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'remove pi-remove';
  remove.textContent = 'Remove this proposal';
  remove.addEventListener('click', () => {
    if (panels().length < 2) return;
    panel.remove();
    setActive(panels()[0]);
    changed();
  });
  head.append(label, remove);
  const rows = document.createElement('div');
  rows.className = 'pi-rows';
  panel.append(head, rows);
  proposed.append(panel);
  setActive(panel);
  return panel;
}

function addProposed(container, values, { focus = false, pristine = false } = {}) {
  const row = document.createElement('div');
  row.className = 'holding proposed';
  row.dataset.pristine = pristine || values.pristine ? '1' : '0';
  const heading = document.createElement('div');
  heading.className = 'holding-heading';
  heading.append(document.createElement('h3'));
  if (!values.replaces) {
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'remove';
    remove.textContent = 'Remove';
    remove.setAttribute('aria-label', 'Remove this new purchase');
    remove.addEventListener('click', () => {
      row.remove();
      changed();
    });
    heading.append(remove);
  }
  const fields = document.createElement('div');
  fields.className = 'fields';
  addFields(fields, proposedFields);
  appendHoldingSource(fields);
  row.append(heading, fields);
  container.append(row);
  ['proposed_value', 'replaces'].forEach(name => {
    if (values[name] !== undefined) fields.querySelector('[name="' + name + '"]').value = values[name];
  });
  setHoldingSource(row, values);
  if (!pristine && !values.pristine) showImportedDetails(row, values);
  refreshProposedTitle(row);
  if (focus) {
    changed();
    fields.querySelector('[name="proposed_value"]').focus();
  }
}

function syncProposed() {
  if (proposedSection.hidden) return;
  const current = currentById();
  panels().forEach(panel => {
    const container = rowsOf(panel);
    const kept = new Set();
    Array.from(container.children).forEach(row => {
      const id = row.querySelector('[name="replaces"]').value;
      if (!id) return;
      if (!current.has(id)) { row.remove(); return; }
      kept.add(id);
      if (row.dataset.pristine === '1') {
        const entry = current.get(id);
        setHoldingSource(row, entry);
        row.querySelector('[name="proposed_value"]').value = entry.value;
      }
    });
    current.forEach((entry, id) => {
      if (!kept.has(id)) addProposed(container, { ...entry, replaces: id, proposed_value: entry.value }, { pristine: true });
    });
    Array.from(container.children).forEach(refreshProposedTitle);
  });
}

function showProposed() {
  proposedSection.hidden = false;
  continuePiRow.hidden = true;
  if (!panels().length) createOption();
  syncProposed();
  renderTabs();
}

function parseAges(text) {
  const parts = text.split(/[,\s]+/).filter(Boolean);
  const ages = parts.map(Number);
  if (!ages.length || ages.some(age => !Number.isInteger(age))) return null;
  return [...new Set(ages)].sort((a, b) => a - b);
}

function applyAgeRules() {
  const field = name => form.elements[name];
  const retirement = field('retirement_age');
  const evaluation = field('eval_ages');
  retirement.setCustomValidity('');
  evaluation.setCustomValidity('');
  const age = field('current_age').value === '' ? null : Number(field('current_age').value);
  const retireAt = retirement.value === '' ? null : Number(retirement.value);
  if (age !== null && retireAt !== null && retireAt <= age) {
    retirement.setCustomValidity('Retirement age must be greater than current age.');
  }
  if (evaluation.value.trim() !== '') {
    const ages = parseAges(evaluation.value);
    const floor = retireAt !== null ? retireAt : age;
    if (!ages) evaluation.setCustomValidity('Enter whole ages separated by commas, e.g. 60, 70, 80, 90.');
    else if (ages.some(a => a > 120)) evaluation.setCustomValidity('Evaluation ages must be 120 or less.');
    else if (floor !== null && ages.some(a => a < floor)) {
      evaluation.setCustomValidity('Evaluation ages must be ' + (retireAt !== null ? 'at or after the retirement age.' : 'above the current age.'));
    }
  }
}

function readValue(input) {
  if (input.type === 'checkbox') return input.checked;
  if (input.value.trim() === '') return null;
  if (input.dataset.type === 'agelist') return parseAges(input.value);
  if (input.dataset.type === 'boolean') return input.value === 'true';
  if (input.type === 'number') {
    return input.dataset.type === 'percent' ? Number(input.value) / 100 : Number(input.value);
  }
  return input.value.trim();
}

function currentAnalysisOptions() {
  const options = { ...analysisOptions };
  taxRateFields.forEach(([name]) => {
    const rate = readValue(form.elements[name]);
    if (rate === null) delete options[name];
    else options[name] = rate;
  });
  return options;
}

function collectInputs() {
  const client = {};
  document.querySelectorAll('#identity input, #identity select, #income input').forEach(input => {
    client[input.name] = readValue(input);
  });
  client.client_notes = form.elements.client_notes.value.trim() || null;
  const currentHoldings = Array.from(holdings.children, section => collectHolding(section));
  const proposedOptions = panels().map(panel => ({
    option_id: 'pi' + panel.dataset.number,
    option_name: panelName(panel),
    holdings: panelHoldings(panel)
  }));
  const options = currentAnalysisOptions();
  delete options.start;
  delete options.end;
  if (form.elements.analysis_start.value) options.start = form.elements.analysis_start.value;
  if (form.elements.analysis_end.value) options.end = form.elements.analysis_end.value;
  const payload = { schema_version: 3, currency: 'USD', client, current_holdings: currentHoldings, proposed_options: proposedOptions };
  if (Object.keys(options).length) payload.options = options;
  return payload;
}

function setText(id, value) {
  document.getElementById(id).textContent = value;
}

function updateSummary() {
  const { client, current_holdings: entries } = collectInputs();
  setText('summaryName', client.persona_name || 'Client not entered');
  setText('summaryId', client.persona_id || 'Add a client reference');
  const enteredValues = entries.filter(entry => entry.current_market_value !== null);
  setText('total', enteredValues.length ? currency.format(enteredValues.reduce((sum, entry) => sum + entry.current_market_value, 0)) : '—');
  setText('count', entries.length + ' holdings entered' + (enteredValues.length < entries.length ? ' · some values missing' : ''));
  document.getElementById('empty').hidden = entries.length > 0;
  const piBox = document.getElementById('piBox');
  piBox.hidden = proposedSection.hidden;
  if (!proposedSection.hidden) {
    const piEntries = (activePanel ? panelHoldings(activePanel) : []).filter(entry => entry.proposed_value !== null);
    setText('piLabel', 'Proposed value · ' + (activePanel ? panelName(activePanel) : ''));
    const piSum = piEntries.reduce((sum, entry) => sum + entry.proposed_value, 0);
    const currentSum = enteredValues.reduce((sum, entry) => sum + entry.current_market_value, 0);
    const difference = piSum - currentSum;
    setText('piTotal', piEntries.length ? currency.format(piSum) : '—');
    setText('piDiff', Math.abs(difference) < 0.005 ? 'Matches the current portfolio value.'
      : (difference > 0 ? currency.format(difference) + ' more than current (new money needed)' : currency.format(-difference) + ' less than current'));
  }
  const summary = document.getElementById('summary');
  summary.replaceChildren();
  const rows = [
    ['Current age', client.current_age],
    ['Retirement age', client.retirement_age],
    ['Evaluation ages', client.eval_ages ? client.eval_ages.join(', ') : null],
    ['Risk score', client.risk_tolerance === null ? null : client.risk_tolerance + ' / 10'],
    ['State', client.state_code],
    ['Filing status', client.filing_status],
    ['Annual income need', client.annual_income_need, true],
    ['Other retirement income', client.other_retire_income, true],
    ['Minimum liquidity', client.min_liquidity_buffer, true],
    ['Withdrawal rate', client.withdrawal_rate_rule === null ? null : (client.withdrawal_rate_rule * 100).toFixed(2) + '%'],
    ['Inflation', client.inflation_assumption === null ? null : (client.inflation_assumption * 100).toFixed(2) + '%']
  ];
  rows.forEach(([label, value, amount]) => {
    const row = document.createElement('div');
    row.className = 'summary-line';
    const caption = document.createElement('span');
    caption.textContent = label;
    const result = document.createElement('b');
    result.textContent = value === null ? '—' : amount ? currency.format(value) : value;
    row.append(caption, result);
    summary.append(row);
  });
}

function validate() {
  const identifiers = new Set();
  form.querySelectorAll('input').forEach(input => {
    input.setCustomValidity('');
    if (input.required && input.type !== 'checkbox' && !input.value.trim()) input.setCustomValidity('Enter the required information.');
    if (input.name === 'holding_id' && input.value.trim()) {
      const identifier = input.value.trim();
      if (identifiers.has(identifier)) input.setCustomValidity('Each holding needs a unique ID.');
      identifiers.add(identifier);
    }
  });
  applyAgeRules();
  const start = form.elements.analysis_start.value;
  const end = form.elements.analysis_end.value;
  if (start && end && start >= end) form.elements.analysis_end.setCustomValidity('Choose an end date after the start date.');
  const invalid = form.querySelector(':invalid');
  const owner = invalid ? invalid.closest('.pi-option') : null;
  if (owner && owner.hidden) setActive(owner);
  return form.reportValidity();
}

function buildAddSelect(label, onPick) {
  const select = document.createElement('select');
  select.setAttribute('aria-label', label);
  select.dataset.addAsset = '';
  select.add(new Option('+ Add a holding…', ''));
  fillAssetOptions(select);
  select.addEventListener('change', () => {
    if (!select.value) return;
    onPick(select.value);
    select.value = '';
  });
  return select;
}
document.getElementById('addSlot').append(buildAddSelect('Add a current holding by type', type => addHolding(type)));
document.getElementById('emptySlot').append(buildAddSelect('Add the first current holding by type', type => addHolding(type)));
document.getElementById('addPiSlot').append(buildAddSelect('Add a new purchase by type', type => addProposed(activeRows(), { asset_class: type }, { focus: true })));

function personaValid() {
  applyAgeRules();
  const fields = Array.from(document.querySelectorAll('#identity input, #identity select, #income input'));
  const invalid = fields.find(field => !field.checkValidity());
  if (invalid) {
    invalid.reportValidity();
    return false;
  }
  return true;
}

function showHoldings() {
  holdingsSection.hidden = false;
  continueRow.hidden = true;
}

function snapshot() {
  const client = {};
  document.querySelectorAll('#identity input, #identity select, #income input').forEach(field => { client[field.name] = field.value; });
  const entries = Array.from(holdings.children, section => collectHolding(section, true));
  const proposals = panels().map(panel => ({
    number: Number(panel.dataset.number),
    name: panel.querySelector('[name="option_name"]').value,
    rows: Array.from(rowsOf(panel).children, row => ({ ...collectHolding(row, true), pristine: row.dataset.pristine === '1' }))
  }));
  return {
    client,
    notes: form.elements.client_notes.value,
    holdings: entries,
    proposals,
    analysisOptions: currentAnalysisOptions(),
    analysisStart: form.elements.analysis_start.value,
    analysisEnd: form.elements.analysis_end.value,
    activeIndex: panels().indexOf(activePanel),
    unlocked: !holdingsSection.hidden,
    unlockedPi: !proposedSection.hidden
  };
}

function isEmptyDraft(draft) {
  return !draft.holdings.length && !draft.notes && Object.values(draft.client).every(value => value === '');
}

function saveDraft() {
  if (pendingDraft) return;
  try {
    const draft = snapshot();
    if (isEmptyDraft(draft)) localStorage.removeItem(DRAFT_KEY);
    else localStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
    dirty = false;
  } catch (error) {
    /* storage unavailable: dirty stays true so leaving the page still warns */
  }
}

function applyDraft(draft) {
  form.reset();
  holdings.replaceChildren();
  proposed.replaceChildren();
  activePanel = null;
  document.getElementById('piTabs').replaceChildren();
  proposedSection.hidden = true;
  continuePiRow.hidden = false;
  hideResults();
  holdingNumber = 0;
  Object.entries(draft.client).forEach(([name, value]) => {
    const field = document.querySelector('#identity [name="' + name + '"], #income [name="' + name + '"]');
    if (field) field.value = value;
  });
  form.elements.client_notes.value = draft.notes || '';
  analysisOptions = draft.analysisOptions || {};
  taxRateFields.forEach(([name]) => {
    const rate = analysisOptions[name];
    form.elements[name].value = typeof rate === 'number' ? Number((rate * 100).toFixed(8)) : '';
  });
  form.elements.analysis_start.value = draft.analysisStart || '';
  form.elements.analysis_end.value = draft.analysisEnd || '';
  draft.holdings.forEach(entry => addHolding('', entry));
  if (draft.unlocked || draft.holdings.length) showHoldings();
  const proposals = draft.proposals || (draft.proposed && draft.proposed.length ? [{ name: '', rows: draft.proposed }] : []);
  proposals.forEach(option => {
    const panel = createOption(option.name || '', option.number);
    (option.rows || []).forEach(entry => addProposed(rowsOf(panel), entry));
  });
  if (proposals.length) setActive(panels()[Math.min(Math.max(draft.activeIndex || 0, 0), proposals.length - 1)]);
  if (draft.unlockedPi || proposals.length) showProposed();
  updateSummary();
}

document.getElementById('import').addEventListener('click', () => document.getElementById('importFile').click());
document.getElementById('importFile').addEventListener('change', async event => {
  const file = event.target.files[0];
  event.target.value = '';
  if (!file) return;
  handleImport(file.name, await file.text());
});
document.getElementById('importLoad').addEventListener('click', () => {
  const group = importGroups[Number(document.getElementById('importSelect').value)];
  if (group) loadGroup(group);
});
document.getElementById('run').addEventListener('click', runAnalysis);
document.getElementById('continuePi').addEventListener('click', () => {
  if (!holdings.children.length) {
    setText('status', 'Add at least one current holding before continuing.');
    return;
  }
  if (!validate()) return;
  showProposed();
  updateSummary();
  saveDraft();
  proposedSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
});
document.getElementById('continue').addEventListener('click', () => {
  if (!personaValid()) return;
  showHoldings();
  saveDraft();
  holdingsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
});
form.addEventListener('submit', event => event.preventDefault());
form.addEventListener('input', event => {
  if (event.target.setCustomValidity) event.target.setCustomValidity('');
  if (['current_age', 'retirement_age', 'eval_ages'].includes(event.target.name)) applyAgeRules();
  if (event.target.name === 'option_name') renderTabs();
  const section = event.target.closest('.holding');
  if (section && event.target.name === 'asset_class') {
    setHoldingSource(section, { asset_class: event.target.value });
  } else if (section && event.target.name === 'ticker') {
    section.querySelector('[name="confirmed_us_common_stock"]').checked = false;
  }
  if (section && section.classList.contains('proposed')) {
    section.dataset.pristine = '0';
    if (event.target.name === 'asset_class') refreshProposedTitle(section);
  } else if (section && event.target.name === 'asset_class') refreshTitle(section);
  setText('status', '');
  changed();
});
document.getElementById('clear').addEventListener('click', () => {
  if (!isEmptyDraft(snapshot()) && !confirm('Clear the client information entered on this page?')) return;
  form.reset();
  analysisOptions = {};
  holdings.replaceChildren();
  proposed.replaceChildren();
  activePanel = null;
  document.getElementById('piTabs').replaceChildren();
  holdingNumber = 0;
  form.querySelectorAll('input').forEach(input => input.setCustomValidity(''));
  holdingsSection.hidden = true;
  proposedSection.hidden = true;
  continuePiRow.hidden = false;
  continueRow.hidden = false;
  hideResults();
  pendingDraft = null;
  document.getElementById('restore').hidden = true;
  try { localStorage.removeItem(DRAFT_KEY); } catch (error) { /* ignore */ }
  dirty = false;
  setText('status', '');
  updateSummary();
});
document.getElementById('export').addEventListener('click', () => {
  if (holdingsSection.hidden) {
    if (personaValid()) setText('status', 'Continue to current investments and add the holdings before exporting.');
    return;
  }
  if (!validate()) return;
  const payload = collectInputs();
  const file = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(file);
  const link = document.createElement('a');
  link.href = url;
  link.download = 'client-intake.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  dirty = false;
  setText('status', 'Client inputs exported. Percentages are stored as decimal rates. Missing information is recorded as null.');
});
document.getElementById('restoreYes').addEventListener('click', () => {
  applyDraft(pendingDraft);
  pendingDraft = null;
  document.getElementById('restore').hidden = true;
  setText('status', 'Saved session restored.');
});
document.getElementById('restoreNo').addEventListener('click', () => {
  pendingDraft = null;
  document.getElementById('restore').hidden = true;
  saveDraft();
});
window.addEventListener('beforeunload', event => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = '';
  }
});
updateSummary();
try {
  const raw = localStorage.getItem(DRAFT_KEY);
  const draft = raw ? JSON.parse(raw) : null;
  if (draft && draft.client && Array.isArray(draft.holdings) && !isEmptyDraft(draft)) {
    pendingDraft = draft;
    setText('restoreText', 'A saved session was found for ' + (draft.client.persona_name || 'an unnamed client') + ' with ' + draft.holdings.length + ' holding(s).');
    document.getElementById('restore').hidden = false;
  }
} catch (error) {
  /* no saved session available */
}
