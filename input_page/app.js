'use strict';

const form = document.querySelector('#clientForm');
const holdings = document.querySelector('#holdings');
const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });
let holdingNumber = 0;
let dirty = false;
let pendingDraft = null;
const DRAFT_KEY = 'lpl_intake_draft_v1';
const holdingsSection = document.getElementById('holdingsSection');
const continueRow = document.getElementById('continueRow');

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
const ASSET_TYPES = [
  ['EQUITY_MUTUAL_FUND', 'Equity mutual fund'], ['EQUITY_ETF', 'Equity ETF'], ['INDIVIDUAL_STOCK', 'Individual stock'],
  ['TARGET_DATE_FUND', 'Target-date fund'], ['BOND_FUND', 'Bond mutual fund / ETF'], ['TREASURY', 'US Treasury / T-bill'],
  ['CORPORATE_BOND', 'Corporate bond'], ['MUNICIPAL_BOND', 'Municipal bond'], ['FIXED_ANNUITY', 'Fixed annuity'],
  ['VARIABLE_ANNUITY', 'Variable annuity'], ['INDEXED_ANNUITY', 'Indexed annuity'], ['MONEY_MARKET', 'Money market / cash'],
  ['CD', 'Certificate of deposit'], ['REAL_ESTATE', 'Real estate / REIT fund'], ['CRYPTO', 'Crypto'],
  ['GOLD_COMMODITIES', 'Gold / commodities'], ['OTHER', 'Other']
];
const selectChoices = {
  assetclass: [['', 'Select asset type'], ...ASSET_TYPES],
  state: [['', 'Select if known'], ...STATES.map(code => [code, code])],
  filing: [['', 'Select if known'], ['SINGLE', 'Single'], ['MFJ', 'Married filing jointly'], ['MFS', 'Married filing separately'], ['HOH', 'Head of household']],
  boolean: [['', 'Unknown'], ['true', 'Yes'], ['false', 'No']]
};
const holdingFields = [
  ['asset_class', 'Investment type', 'assetclass', true],
  ['current_market_value', 'Current amount ($)', 'money', true]
];

// --- import start
const RISK_WORDS = { CONSERVATIVE: 3, MODERATE: 5, AGGRESSIVE: 8 };

function parseCsv(text) {
  const rows = [];
  let row = [];
  let cell = '';
  let quoted = false;
  const input = text.replace(/^﻿/, '');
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
    if (!groups.has(key)) groups.set(key, { client: record, holdings: [] });
    groups.get(key).holdings.push(record);
  });
  return Array.from(groups.values());
}

function groupsFromJson(data) {
  const items = Array.isArray(data) ? data : [data];
  return items.map(item => {
    if (!item || typeof item.client !== 'object' || item.client === null) throw new Error('Missing "client" object.');
    return { client: item.client, holdings: Array.isArray(item.current_holdings) ? item.current_holdings : [] };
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
    const known = ASSET_TYPES.some(([code]) => code === asset);
    if (!known) notes.untyped += 1;
    return { asset_class: known ? asset : '', current_market_value: importedValue('money', entry.current_market_value, notes) };
  });
  return { client, notes: group.client.client_notes ? String(group.client.client_notes) : '', holdings: entries, unlocked: entries.length > 0 };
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
  } else if (type === 'text' || type === 'agelist') {
    input.type = 'text';
    input.maxLength = 160;
    if (type === 'agelist') input.placeholder = 'e.g. 60, 70, 80, 90';
  } else {
    input.type = 'number';
    input.min = type === 'score' ? '1' : '0';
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

function assetLabel(value) {
  const match = ASSET_TYPES.find(([code]) => code === value);
  return match ? match[1] : '';
}

function refreshTitle(section) {
  const label = assetLabel(section.querySelector('[name="asset_class"]').value);
  section.querySelector('h3').textContent = 'Current holding ' + section.dataset.number + (label ? ' · ' + label : '');
}

function changed() {
  dirty = true;
  updateSummary();
  saveDraft();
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
  section.append(heading, fields);
  holdings.append(section);
  const named = name => fields.querySelector('[name="' + name + '"]');
  if (values) {
    Object.entries(values).forEach(([name, value]) => { if (named(name)) named(name).value = value; });
  } else {
    named('asset_class').value = assetClass;
  }
  refreshTitle(section);
  if (!values) {
    changed();
    named('current_market_value').focus();
  }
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
  if (input.value.trim() === '') return null;
  if (input.dataset.type === 'agelist') return parseAges(input.value);
  if (input.dataset.type === 'boolean') return input.value === 'true';
  if (input.type === 'number') {
    return input.dataset.type === 'percent' ? Number(input.value) / 100 : Number(input.value);
  }
  return input.value.trim();
}

function collectInputs() {
  const client = {};
  document.querySelectorAll('#identity input, #identity select, #income input').forEach(input => {
    client[input.name] = readValue(input);
  });
  client.client_notes = form.elements.client_notes.value.trim() || null;
  const currentHoldings = Array.from(holdings.children, section => {
    const holding = {};
    section.querySelectorAll('input, select').forEach(input => {
      holding[input.name] = readValue(input);
    });
    return holding;
  });
  return { schema_version: 1, currency: 'USD', client, current_holdings: currentHoldings };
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
    if (input.required && !input.value.trim()) input.setCustomValidity('Enter this information before exporting.');
    if (input.name === 'sleeve_id' && input.value.trim()) {
      const identifier = input.value.trim();
      if (identifiers.has(identifier)) input.setCustomValidity('Use a unique reference for each holding.');
      identifiers.add(identifier);
    }
  });
  applyAgeRules();
  return form.reportValidity();
}

function buildAddSelect(label) {
  const select = document.createElement('select');
  select.setAttribute('aria-label', label);
  select.add(new Option('+ Add a holding…', ''));
  ASSET_TYPES.forEach(([value, text]) => select.add(new Option(text, value)));
  select.addEventListener('change', () => {
    if (!select.value) return;
    addHolding(select.value);
    select.value = '';
  });
  return select;
}
document.getElementById('addSlot').append(buildAddSelect('Add a current holding by type'));
document.getElementById('emptySlot').append(buildAddSelect('Add the first current holding by type'));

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
  const entries = Array.from(holdings.children, section => {
    const entry = {};
    section.querySelectorAll('input, select').forEach(field => { entry[field.name] = field.value; });
    return entry;
  });
  return { client, notes: form.elements.client_notes.value, holdings: entries, unlocked: !holdingsSection.hidden };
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
  holdingNumber = 0;
  Object.entries(draft.client).forEach(([name, value]) => {
    const field = document.querySelector('#identity [name="' + name + '"], #income [name="' + name + '"]');
    if (field) field.value = value;
  });
  form.elements.client_notes.value = draft.notes || '';
  draft.holdings.forEach(entry => addHolding('', entry));
  if (draft.unlocked || draft.holdings.length) showHoldings();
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
document.getElementById('continue').addEventListener('click', () => {
  if (!personaValid()) return;
  showHoldings();
  saveDraft();
  holdingsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
});
form.addEventListener('submit', event => event.preventDefault());
form.addEventListener('input', event => {
  if (event.target.setCustomValidity) event.target.setCustomValidity('');
  const section = event.target.closest('.holding');
  if (section && event.target.name === 'asset_class') refreshTitle(section);
  setText('status', '');
  changed();
});
document.getElementById('clear').addEventListener('click', () => {
  if (dirty && !confirm('Clear the client information entered on this page?')) return;
  form.reset();
  holdings.replaceChildren();
  holdingNumber = 0;
  form.querySelectorAll('input').forEach(input => input.setCustomValidity(''));
  holdingsSection.hidden = true;
  continueRow.hidden = false;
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
