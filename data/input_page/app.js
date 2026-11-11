'use strict';

const form = document.querySelector('#clientForm');
const holdings = document.querySelector('#holdings');
const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });
let holdingNumber = 0;
let dirty = false;

const clientFields = [
  ['persona_id', 'Client reference', 'text', true],
  ['persona_name', 'Client name / label', 'text', true],
  ['current_age', 'Current age', 'age', true],
  ['retirement_age', 'Retirement age', 'age', false],
  ['risk_tolerance', 'Risk tolerance', 'risk', false]
];
const incomeFields = [
  ['current_earned_income', 'Current earned income / year ($)', 'money'],
  ['other_retire_income', 'Other retirement income / year ($)', 'money'],
  ['annual_income_need', 'Retirement income needed / year ($)', 'money'],
  ['min_liquidity_buffer', 'Minimum liquidity reserve ($)', 'money']
];
const holdingFields = [
  ['sleeve_id', 'Holding / sleeve reference', 'text', true],
  ['ci_asset_name', 'Current investment name', 'text', true],
  ['ci_ticker_proxy', 'Ticker / market proxy', 'text'],
  ['current_market_value', 'Current market value ($)', 'money', true],
  ['ci_expense_ratio', 'Annual expense ratio (%)', 'percent'],
  ['ci_advisory_fee', 'Annual advisory fee (%)', 'percent'],
  ['ci_exit_surrender_pct', 'Exit / surrender charge (%)', 'percent'],
  ['ci_fixed_income_rate', 'Contractual fixed income rate (%)', 'percent'],
  ['ci_is_lifetime_guaranteed', 'Lifetime income guarantee', 'boolean']
];

function createField([key, labelText, type, required = false]) {
  const label = document.createElement('label');
  label.className = 'field';
  label.append(labelText + (required ? ' *' : ''));
  const input = document.createElement(['risk', 'boolean'].includes(type) ? 'select' : 'input');
  input.name = key;
  input.required = required;
  input.dataset.type = type;
  if (input.tagName === 'SELECT') {
    const choices = type === 'risk'
      ? [['', 'Select if known'], ['CONSERVATIVE', 'Conservative'], ['MODERATE', 'Moderate'], ['AGGRESSIVE', 'Aggressive']]
      : [['', 'Unknown'], ['true', 'Yes'], ['false', 'No']];
    choices.forEach(([value, text]) => input.add(new Option(text, value)));
  } else if (type === 'text') {
    input.type = 'text';
    input.maxLength = 160;
  } else {
    input.type = 'number';
    input.min = type === 'age' ? '0' : '0';
    input.max = type === 'age' ? '120' : type === 'percent' ? '100' : '1000000000000';
    input.step = type === 'age' ? '1' : '0.01';
  }
  label.append(input);
  return label;
}

function addFields(target, definitions) {
  definitions.forEach(definition => target.append(createField(definition)));
}
addFields(document.querySelector('#identity'), clientFields);
addFields(document.querySelector('#income'), incomeFields);

function addHolding() {
  holdingNumber += 1;
  const section = document.createElement('div');
  section.className = 'holding';
  const heading = document.createElement('div');
  heading.className = 'holding-heading';
  const title = document.createElement('h3');
  title.textContent = 'Current holding ' + holdingNumber;
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'remove';
  remove.textContent = 'Remove';
  remove.setAttribute('aria-label', 'Remove current holding ' + holdingNumber);
  remove.addEventListener('click', () => {
    section.remove();
    dirty = true;
    updateSummary();
  });
  heading.append(title, remove);
  const fields = document.createElement('div');
  fields.className = 'fields';
  addFields(fields, holdingFields);
  section.append(heading, fields);
  holdings.append(section);
  dirty = true;
  updateSummary();
  fields.querySelector('input').focus();
}

function readValue(input) {
  if (input.value.trim() === '') return null;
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
    ['Risk tolerance', client.risk_tolerance],
    ['Annual income need', client.annual_income_need, true],
    ['Other retirement income', client.other_retire_income, true],
    ['Minimum liquidity', client.min_liquidity_buffer, true]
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
  return form.reportValidity();
}

document.getElementById('add').addEventListener('click', addHolding);
document.getElementById('addEmpty').addEventListener('click', addHolding);
form.addEventListener('submit', event => event.preventDefault());
form.addEventListener('input', event => {
  if (event.target.setCustomValidity) event.target.setCustomValidity('');
  dirty = true;
  setText('status', '');
  updateSummary();
});
document.getElementById('clear').addEventListener('click', () => {
  if (dirty && !confirm('Clear the client information entered on this page?')) return;
  form.reset();
  holdings.replaceChildren();
  holdingNumber = 0;
  form.querySelectorAll('input').forEach(input => input.setCustomValidity(''));
  dirty = false;
  setText('status', '');
  updateSummary();
});
document.getElementById('export').addEventListener('click', () => {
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
window.addEventListener('beforeunload', event => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = '';
  }
});
updateSummary();
