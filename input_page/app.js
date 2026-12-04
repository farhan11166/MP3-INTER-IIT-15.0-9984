'use strict';

const form = document.querySelector('#clientForm');
const holdings = document.querySelector('#holdings');
const currency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });
let holdingNumber = 0;
let dirty = false;
let pendingDraft = null;
let analysisOptions = null;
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
  ['eval_ages', 'Evaluation ages', 'agelist', false],
  ['risk_tolerance', 'Risk tolerance (1 to 10)', 'score', false],
  ['state_code', 'State of residence', 'state', false],
  ['filing_status', 'Tax filing status', 'filing', false]
];
const incomeFields = [
  ['current_earned_income', 'Current earned income / year ($)', 'money'],
  ['other_retire_income', 'Other retirement income / year ($)', 'money'],
  ['social_security_income', 'Social Security benefit / year ($, today\'s dollars)', 'money'],
  ['social_security_start_age', 'Age Social Security starts (blank = 67)', 'age'],
  ['annual_income_need', 'Retirement income needed / year ($)', 'money'],
  ['min_liquidity_buffer', 'Minimum liquidity reserve ($)', 'money'],
  ['withdrawal_rate_rule', 'Planned withdrawal rate (% of the balance at retirement / year; sets the spending when the need is blank)', 'percent'],
  ['inflation_assumption', 'Inflation assumption (% / year)', 'percent'],
  ['withdrawal_strategy', 'Withdrawal order', 'strategy'],
  ['spending_rule', 'Spending rule in retirement', 'spendingrule'],
  ['cash_reserve', 'Liquidity reserve', 'cashreserve']
];
const STATES = ['AL','AK','AZ','AR','CA','CO','CT','DE','DC','FL','GA','HI','ID','IL','IN','IA','KS','KY','LA','ME','MD','MA','MI','MN','MS','MO','MT','NE','NV','NH','NJ','NM','NY','NC','ND','OH','OK','OR','PA','RI','SC','SD','TN','TX','UT','VT','VA','WA','WV','WI','WY'];
// What the holdings dropdown offers. Mutual funds and ETFs carry an expense ratio and a CDSC; annuities are fixed (FA)
// and fixed index (FIA) only.
const SUPPORTED_ASSETS = [
  ['MUTUAL_FUND', 'Mutual fund'], ['ETF', 'ETF'], ['INDIVIDUAL_STOCK', 'Individual stock'],
  ['CRYPTO', 'Crypto (coin)'], ['COMMODITY', 'Commodity benchmark'],
  ['MONEY_MARKET', 'Money market / cash'], ['REIT', 'REIT (listed REIT or REIT fund)'],
  ['FIXED_ANNUITY', 'Fixed annuity (FA)'], ['INDEXED_ANNUITY', 'Fixed index annuity (FIA)']
];
const ASSET_TYPES = [...SUPPORTED_ASSETS];
// No longer offered in the "add" list, but an older file that holds one still opens: the type shows by its plain name,
// in an "Other types" group at the end of the row's list. Corporate bonds and "other" have no history source, so the
// backtest cannot run for a client that holds one.
const REMOVED_ASSETS = [
  ['SP500_INDEX', 'S&P 500 index'], ['DJIA_INDEX', 'Dow Jones index'], ['NASDAQ_INDEX', 'Nasdaq Composite index'],
  ['RUSSELL2000_INDEX', 'Russell 2000 index'], ['BOND_FUND', 'Bond mutual fund / ETF'],
  ['MUNICIPAL_BOND', 'Municipal bond'], ['CD', 'Certificate of deposit'],
  ['GOLD_COMMODITIES', 'Gold / commodities'], ['VARIABLE_ANNUITY', 'Variable annuity'],
  ['CORPORATE_BOND', 'Corporate bond'], ['OTHER', 'Other']
];
const KNOWN_ASSETS = [...ASSET_TYPES, ...REMOVED_ASSETS];
// older sessions and files; a US Treasury / T-bill holding opens as money market / cash (both grow with the T-bill rate)
const LEGACY_ASSETS = { EQUITY_MUTUAL_FUND: 'MUTUAL_FUND', EQUITY_ETF: 'ETF', TARGET_DATE_FUND: 'MUTUAL_FUND', TREASURY: 'MONEY_MARKET',
  REAL_ESTATE: 'REIT' };
const assetCode = code => LEGACY_ASSETS[code] || code;
const TICKER_KINDS = new Set(['INDIVIDUAL_STOCK', 'MUTUAL_FUND', 'ETF', 'REIT', 'CRYPTO']);
// Kinds whose ticker box offers a dropdown of the prices saved on this computer (POST /api/stock_search).
const SEARCH_KINDS = { INDIVIDUAL_STOCK: 'stock', CRYPTO: 'crypto' };
const COMMODITIES = new Map([
  ['GOLD', 'Gold'], ['SILVER', 'Silver'], ['PLATINUM', 'Platinum'],
  ['WTI', 'WTI crude oil'], ['BRENT', 'Brent crude oil'], ['NATURAL_GAS_US', 'US natural gas'],
  ['COPPER', 'Copper'], ['ALUMINUM', 'Aluminum'], ['NICKEL', 'Nickel'], ['ZINC', 'Zinc'],
  ['CORN', 'Corn'], ['WHEAT_US_HRW', 'US hard red winter wheat'], ['SOYBEANS', 'Soybeans'],
  ['COFFEE_ARABICA', 'Arabica coffee'], ['SUGAR_WORLD', 'World sugar'], ['COCOA', 'Cocoa'], ['COTTON', 'Cotton']
]);
const commodityLabel = code => COMMODITIES.get(code) || code;
const COMMODITY_TAX_NOTE = 'The after-tax comparison requires an investable product with tax and cost terms for the commodity exposure.';
// Only precious-metal products have an after-tax model (server/compare_intake.py PRECIOUS_METALS); the other
// commodities are replayed in the history backtest only.
const PRECIOUS_METALS = new Set(['GOLD', 'SILVER', 'PLATINUM']);
const TAXABLE_WRAPPERS = new Set(['', 'TAXABLE', 'BROKERAGE', 'BANK']);

// What keeps the commodity rows out of the after-tax comparison, one line per row ([] = they can all be modelled).
// The same rules as server/compare_intake.py _commodity_terms: a precious metal, the product held or bought, and for a
// current holding in a taxable account its tax treatment on sale. A proposed row of the same metal as the holding it
// replaces is that holding's product when it names none.
function commodityGaps(payload) {
  const gaps = [];
  const byId = new Map(payload.current_holdings.map(h => [h.holding_id, h]));
  const check = (label, row, current, inherited) => {
    const metal = commodityLabel(row.commodity) || 'commodity';
    if (!PRECIOUS_METALS.has(row.commodity)) {
      gaps.push(label + ': only gold, silver and platinum products have an after-tax model; ' + metal + ' is in the history backtest only');
    } else if (!(row.commodity_product || inherited)) {
      gaps.push(label + ': enter the product name or ticker for the ' + metal + ' exposure (for example GLD)');
    } else if (current && !row.commodity_tax_treatment && TAXABLE_WRAPPERS.has(String(row.account_tax_wrapper || '').toUpperCase())) {
      gaps.push(label + ': choose its tax treatment on sale');
    }
  };
  payload.current_holdings.forEach((h, n) => {
    if (h.asset_class === 'COMMODITY' && h.current_market_value > 0) {
      check('Current holding ' + String(n + 1).padStart(2, '0') + ' (' + commodityLabel(h.commodity) + ')', h, true, '');
    }
  });
  payload.proposed_options.forEach((option, k) => option.holdings.forEach((h, n) => {
    if (h.asset_class !== 'COMMODITY' || !(h.proposed_value > 0)) return;
    const old = byId.get(h.replaces);
    const inherited = old && old.asset_class === 'COMMODITY' && old.commodity === h.commodity ? old.commodity_product : '';
    check((option.option_name || 'Proposal ' + (k + 1)) + ', row ' + (n + 1) + ' (' + commodityLabel(h.commodity) + ')', h, false, inherited);
  }));
  return gaps;
}
const selectChoices = {
  assetclass: [['', 'Select asset type'], ...ASSET_TYPES],
  commodity: [['', 'Select commodity'], ...COMMODITIES],
  commoditytax: [['', 'Select if known'], ['collectibles', 'Precious metal treated as a collectible'],
    ['standard_capital', 'Standard capital gain on shares or notes'], ['section_1256', 'Direct contract subject to Section 1256']],
  state: [['', 'Select if known'], ...STATES.map(code => [code, code])],
  filing: [['', 'Select if known'], ['SINGLE', 'Single'], ['MFJ', 'Married filing jointly'], ['MFS', 'Married filing separately'], ['HOH', 'Head of household']],
  // the engine's withdrawal settings (projections/new/projection.py CLIENT_DEFAULTS); the spending card shows the others in dollars
  strategy: [['conventional', 'Conventional: taxable, then IRA, then Roth'], ['bracket_0.12', 'Tax-aware: IRA first up to the top of the 12% bracket'],
    ['bracket_0.22', 'Tax-aware: IRA first up to the top of the 22% bracket'], ['bracket_0.24', 'Tax-aware: IRA first up to the top of the 24% bracket']],
  spendingrule: [['fixed', 'Fixed: the need, raised by inflation each year'], ['guardrails', 'Guardrails: cut 10% when the draw drifts 20% above plan, restored when it recovers']],
  feetype: [['none', 'No advisory fee'], ['aum', 'AUM-based: a % of the portfolio'], ['retainer', 'Fixed retainer (subscription)'], ['aum_performance', 'AUM-based with a performance fee']],
  feetypeproposal: [['', 'Same as the current portfolio'], ['none', 'No advisory fee'], ['aum', 'AUM-based: a % of the portfolio'], ['retainer', 'Fixed retainer (subscription)'], ['aum_performance', 'AUM-based with a performance fee']],
  billing: [['monthly', 'Monthly'], ['quarterly', 'Quarterly'], ['semi_annual', 'Semi-annually'], ['annual', 'Annually']],
  cashreserve: [['spend_first', 'Spend cash first'], ['keep_for_down_years', 'Keep the minimum liquidity reserve for years stocks fall']],
  boolean: [['', 'Unknown'], ['true', 'Yes'], ['false', 'No']],
  industry: [['', 'Select industry']], // filled from /api/industries
  stocksize: [['', 'Large (default)'], ['mid', 'Mid-size'], ['small', 'Small']],
  annuityindex: [['', 'Select index'], ['SP500', 'S&P 500'], ['DJIA', 'Dow Jones'], ['NASDAQ', 'Nasdaq Composite'], ['RUSSELL2000', 'Russell 2000']],
  payoutfrequency: [['', 'Select frequency'], ['monthly', 'Monthly'], ['quarterly', 'Quarterly'], ['semiannual', 'Twice a year'], ['annual', 'Yearly']],
  annuitywrapper: [['', 'Select'], ['non_qualified', 'Non-qualified (outside an IRA)'], ['qualified', 'Qualified: traditional IRA'], ['qualified_roth', 'Qualified: Roth IRA']],
  accounttype: [['', 'Taxable (default)'], ['TAXABLE', 'Taxable brokerage'], ['TRAD_IRA', 'Traditional IRA / 401(k)'], ['ROTH_IRA', 'Roth IRA / 401(k)']],
  rothbracket: [['', 'No conversion'], ['all', 'Convert everything now'], ['0.12', 'Fill the 12% bracket each year'], ['0.22', 'Fill the 22% bracket each year'], ['0.24', 'Fill the 24% bracket each year']],
  contractstatus: [['', 'Select'], ['accumulation', 'Accumulation (not paying out yet)'], ['annuitised', 'Annuitised (paying out)']]
};
// Contract terms, all typed in (no defaults). They appear, and are required, only for the asset types that carry them.
//   Mutual fund and ETF: the expense ratio (a yearly cost) and the CDSC (a one-time charge when sold).
//   Annuity, FA and FIA: issue date, tax wrapper, contract status, accumulation term, surrender schedule, free
//     withdrawal, payout rate (or amount) with its frequency, payout start date.
//   FA only: the guaranteed rate of compounding.  FIA only: index benchmark, cap, floor, participation rate.
// A FIA credits once a year min(max(participation x index return, floor), cap); an FA compounds at its guaranteed rate.
// The payout rate is a separate thing: what the contract pays out per payout once it is annuitised.
// Cost basis (and a stock's purchase date, for short or long term) price the tax on a sale. Current holdings only.
const FUND_FIELDS = ['expense_ratio', 'exit_surrender_pct', 'cost_basis', 'purchase_date'];
const ETF_FIELDS = ['expense_ratio', 'cost_basis', 'purchase_date'];   // an ETF is sold on the exchange: it has no CDSC
const STOCK_FIELDS = ['cost_basis', 'purchase_date'];
// the account type is the holding's own field (account_tax_wrapper, shown for every asset but annuities), so it is not a term here
const COMMODITY_SALE_TERMS = ['commodity_tax_treatment', 'commodity_exit_fee'];
const HOLDING_ONLY_TERMS = new Set(['cost_basis', 'purchase_date', ...COMMODITY_SALE_TERMS]);
const ANNUITY_COMMON = ['annuity_issue_date', 'annuity_wrapper', 'contract_status', 'annuity_term_years', 'surrender_schedule',
  'free_withdrawal_pct', 'payout_rate', 'payout_amount', 'payout_frequency', 'payout_start_date'];
// An annuity's cost basis is the premium paid: the gain above it is taxed (and penalised before 59 1/2) on a surrender.
const FIA_FIELDS = ['annuity_index', 'cap_rate', 'floor_rate', 'participation_rate', ...ANNUITY_COMMON, 'cost_basis'];
const FA_FIELDS = ['fixed_rate', ...ANNUITY_COMMON, 'cost_basis'];
// A REIT takes the fund terms: a REIT fund has an expense ratio and maybe a CDSC; for a listed REIT leave them blank.
// A coin is taxed like a stock on a sale (short or long term), so it takes the stock's cost basis and purchase date.
const CONTRACT_KINDS = { SP500_INDEX: ['cost_basis'], DJIA_INDEX: ['cost_basis'], NASDAQ_INDEX: ['cost_basis'], RUSSELL2000_INDEX: ['cost_basis'], MUTUAL_FUND: FUND_FIELDS, ETF: ETF_FIELDS, REIT: FUND_FIELDS, INDIVIDUAL_STOCK: STOCK_FIELDS, CRYPTO: STOCK_FIELDS, INDEXED_ANNUITY: FIA_FIELDS, FIXED_ANNUITY: FA_FIELDS,
  COMMODITY: [...STOCK_FIELDS, 'commodity_product', ...COMMODITY_SALE_TERMS] };
const CONTRACT_FIELDS = [...new Set(Object.values(CONTRACT_KINDS).flat())];
// Cost basis and purchase date are required wherever they are asked (current holdings only); the commodity sale terms stay optional.
const OPTIONAL_TERMS = new Set(['payout_amount', ...COMMODITY_SALE_TERMS, 'commodity_product', 'exit_surrender_pct']);
const contractFields = [
  ['expense_ratio', 'Expense ratio (% a year)', 'percent', false, 'any'],
  ['exit_surrender_pct', 'CDSC: one-time charge when sold (%)', 'percent', false, 'any'],
  ['cost_basis', 'Cost basis ($ paid; needed to tax a sale)', 'money', false, 'any'],
  ['purchase_date', 'Purchase date (short or long term)', 'date'],
  ['commodity_product', 'Product name or ticker', 'text'],
  ['commodity_tax_treatment', 'Tax treatment on sale', 'commoditytax'],
  ['commodity_exit_fee', 'Product sale fee (% of proceeds)', 'percent', false, 'any'],
  ['annuity_index', 'Index benchmark', 'annuityindex'],
  ['fixed_rate', 'Guaranteed rate of compounding (% a year)', 'percent', false, 'any'],
  ['cap_rate', 'Cap: most it credits in a year (%)', 'percent', false, 'any'],
  ['floor_rate', 'Floor: guaranteed minimum in a year (%)', 'percent', false, 'any'],
  ['participation_rate', 'Participation rate: share of the index return (%)', 'percent', false, 'any'],
  ['annuity_issue_date', 'Issue date', 'date'],
  ['annuity_wrapper', 'Tax wrapper', 'annuitywrapper'],
  ['contract_status', 'Contract status', 'contractstatus'],
  ['annuity_term_years', 'Accumulation term (years)', 'years', false, '1'],
  ['surrender_schedule', 'Surrender schedule: % for contract year 1, 2, 3, … (enter 0 if none)', 'schedule'],
  ['free_withdrawal_pct', 'Free withdrawal (% of the contract a year)', 'percent', false, 'any'],
  ['payout_rate', 'Payout rate once annuitised (% of the premium per payout)', 'percent', false, 'any'],
  ['payout_amount', 'or payout amount ($ per payout)', 'money', false, 'any'],
  ['payout_frequency', 'Payout frequency', 'payoutfrequency'],
  ['payout_start_date', 'Payout start date', 'date']
];
const holdingFields = [
  ['asset_class', 'Investment type', 'assetclass', true],
  ['ticker', 'Ticker', 'ticker'],
  ['commodity', 'Commodity', 'commodity'],
  ['industry', 'Industry (ticker not found)', 'industry'],
  ['stock_size', 'Company size', 'stocksize'],
  ['current_market_value', 'Current amount ($)', 'money', true],
  ['account_tax_wrapper', 'Account type', 'accounttype'],
  ['advisory_fee', 'Advisory fee (% / year)', 'percent', false, 'any'],
  ...contractFields,
  ['holding_id', 'Holding ID (assigned automatically)', 'id']
];
const proposedFields = [
  ['asset_class', 'Proposed investment type', 'assetclass', true],
  ['ticker', 'Ticker', 'ticker'],
  ['commodity', 'Commodity', 'commodity'],
  ['industry', 'Industry (ticker not found)', 'industry'],
  ['stock_size', 'Company size', 'stocksize'],
  ['proposed_value', 'Proposed amount ($)', 'money', true],
  ['account_tax_wrapper', 'Account type', 'accounttype'],
  ['roth_conversion_bracket', 'Roth conversion plan (traditional IRA only)', 'rothbracket'],
  ['advisory_fee', 'Advisory fee (% / year)', 'percent', false, 'any'],
  ...contractFields,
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

// A CSV row is one sleeve: the current holding in ci_* columns and, when pi_* columns are filled, what it becomes.
// Plain column names (asset_class, ticker, holding_id ...) are accepted too.
const first = (record, ...keys) => { for (const k of keys) { if (record[k] !== undefined && String(record[k]).trim() !== '') return record[k]; } return undefined; };
function csvHolding(record) {
  return {
    ...record,
    holding_id: first(record, 'holding_id', 'sleeve_id'),
    asset_class: first(record, 'asset_class', 'ci_asset_class'),
    ticker: first(record, 'ticker', 'ci_ticker_proxy', 'ci_ticker'),
    advisory_fee: first(record, 'advisory_fee', 'ci_advisory_fee'),
    exit_surrender_pct: first(record, 'exit_surrender_pct', 'ci_exit_surrender_pct'),
    current_market_value: first(record, 'current_market_value', 'ci_value')
  };
}
function csvProposedRow(record) {
  const asset = first(record, 'pi_asset_class');
  if (!asset) return null;
  return {
    replaces: first(record, 'holding_id', 'sleeve_id'),
    asset_class: asset,
    ticker: first(record, 'pi_ticker_proxy', 'pi_ticker'),
    advisory_fee: first(record, 'pi_advisory_wrap_fee', 'pi_advisory_fee'),
    account_tax_wrapper: first(record, 'pi_target_wrapper', 'account_tax_wrapper'),
    transition_action: first(record, 'transition_action'),
    proposed_value: first(record, 'proposed_value', 'current_market_value', 'ci_value')
  };
}
function groupsFromCsv(records) {
  const groups = new Map();
  records.forEach(record => {
    const key = (record.persona_id || '') + '|' + (record.persona_name || '');
    if (!groups.has(key)) groups.set(key, { client: record, holdings: [], proposals: [] });
    const group = groups.get(key);
    group.holdings.push(csvHolding(record));
    const row = csvProposedRow(record);
    if (row) {
      if (!group.proposals.length) group.proposals.push({ number: 1, name: 'Proposed (from the file)', holdings: [] });
      group.proposals[0].holdings.push(row);
    }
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
      advisory: option.advisory,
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
      options: item.options,
      advisory: item.current_advisory,
      holdings: Array.isArray(item.current_holdings) ? item.current_holdings : [],
      proposals: proposalsFromItem(item)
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
  if (type === 'money') {   // "$1,200" or "1 200" in a file is 1200; anything else is reported, not dropped silently
    const cleaned = text.replace(/[$,\s]/g, '');
    if (!Number.isFinite(Number(cleaned)) || cleaned === '') { notes.unreadable += 1; return ''; }
    return cleaned;
  }
  if (type === 'agelist') return text.replace(/[|;]+/g, ', ');
  if (type === 'score') {
    const word = text.toUpperCase();
    if (RISK_WORDS[word]) { notes.risk = true; return String(RISK_WORDS[word]); }
    return Number.isFinite(Number(text)) ? text : '';
  }
  if (selectChoices[type]) {
    const code = type === 'state' || type === 'filing' ? text.toUpperCase() : text.toLowerCase().replace(/[\s-]+/g, '_');
    return selectChoices[type].some(([value]) => value === code) ? code : '';
  }
  return text;
}

function annuityImport(asset, entry, notes) {
  const shown = CONTRACT_KINDS[asset] || [];
  const choice = (name, key, fix = value => value) => {
    const value = fix(String(entry[name] ?? '').trim().toLowerCase().replace(/[\s-]+/g, '_'));
    return shown.includes(name) && selectChoices[key].some(([option]) => option && option.toLowerCase() === value) ? value : '';
  };
  const take = (name, type) => (shown.includes(name) ? importedValue(type, entry[name], notes) : '');
  const index = String(entry.annuity_index ?? '').trim().toUpperCase();
  return {
    expense_ratio: take('expense_ratio', 'percent'), exit_surrender_pct: take('exit_surrender_pct', 'percent'),
    annuity_index: shown.includes('annuity_index') && selectChoices.annuityindex.some(([value]) => value && value === index) ? index : '',
    fixed_rate: take('fixed_rate', 'percent'), cap_rate: take('cap_rate', 'percent'), floor_rate: take('floor_rate', 'percent'),
    participation_rate: take('participation_rate', 'percent'), annuity_term_years: take('annuity_term_years', 'text'),
    annuity_issue_date: take('annuity_issue_date', 'text'), payout_start_date: take('payout_start_date', 'text'),
    annuity_wrapper: choice('annuity_wrapper', 'annuitywrapper', value => (/roth/.test(value) ? 'qualified_roth'
      : /^non|^taxable/.test(value) ? 'non_qualified' : /qualified|ira|trad|401/.test(value) ? 'qualified' : value)),
    contract_status: choice('contract_status', 'contractstatus', value => value.replace('annuitized', 'annuitised')),
    surrender_schedule: take('surrender_schedule', 'text'), free_withdrawal_pct: take('free_withdrawal_pct', 'percent'),
    payout_rate: take('payout_rate', 'percent'), payout_amount: take('payout_amount', 'text'),
    payout_frequency: choice('payout_frequency', 'payoutfrequency'),
    cost_basis: take('cost_basis', 'money'), purchase_date: take('purchase_date', 'text'),
    commodity_product: take('commodity_product', 'text'),
    commodity_tax_treatment: choice('commodity_tax_treatment', 'commoditytax'),
    commodity_exit_fee: importedValue('percent',
      asset === 'COMMODITY' ? entry.commodity_exit_fee ?? entry.exit_surrender_pct : null, notes)
  };
}

// account_tax_wrapper in a file: TAXABLE, TRAD_IRA (also 401K, IRA, TRADITIONAL_IRA ...) or ROTH_IRA (ROTH, ROTH_401K)
function accountCode(value) {
  const code = String(value ?? '').trim().toUpperCase().replace(/[\s()-]+/g, '_');
  if (!code) return '';
  if (/ROTH/.test(code)) return 'ROTH_IRA';
  if (/NON_?QUALIFIED/.test(code)) return 'TAXABLE';
  if (/IRA|401|403|457|SEP|SIMPLE|PRE_TAX|QUALIFIED/.test(code)) return 'TRAD_IRA';
  return 'TAXABLE';
}
// roth_conversion_bracket in a file: "all", or a bracket rate (0.22 or 22); an object {years, bracket} from an export
function rothCode(value) {
  if (value && typeof value === 'object') value = value.bracket === null || value.bracket === undefined ? 'all' : value.bracket;
  const text = String(value ?? '').trim().toLowerCase();
  if (!text) return '';
  if (text === 'all' || text === 'now') return 'all';
  const rate = Number(text) > 1 ? Number(text) / 100 : Number(text);
  return selectChoices.rothbracket.some(([code]) => code && Number(code) === rate) ? String(rate) : '';
}

// A proposed option's holdings (the intake format: a file's proposed_options entry, or the tool's own suggestion)
// as the form's proposed rows.
function proposalRowsFromOption(option, notes) {
  return (option.holdings || []).map(entry => {
    const asset = assetCode(String(entry.asset_class ?? '').trim().toUpperCase().replace(/[\s/-]+/g, '_'));
    return {
      replaces: String(entry.replaces ?? '').trim(),
      asset_class: KNOWN_ASSETS.some(([code]) => code === asset) ? asset : '',
      ticker: TICKER_KINDS.has(asset) ? String(entry.ticker ?? '').trim() : '',
      commodity: asset === 'COMMODITY' ? String(entry.commodity ?? '').trim().toUpperCase() : '',
      industry: asset === 'INDIVIDUAL_STOCK' ? String(entry.industry ?? '').trim() : '',
      stock_size: asset === 'INDIVIDUAL_STOCK' ? String(entry.stock_size ?? entry.size ?? '').trim().toLowerCase() : '',
      advisory_fee: importedValue('percent', entry.advisory_fee, notes),
      account_tax_wrapper: accountCode(entry.account_tax_wrapper ?? entry.account),
      roth_conversion_bracket: rothCode(entry.roth_conversion_bracket ?? entry.roth_conversion),
      ...annuityImport(asset, entry, notes),
      proposed_value: importedValue('money', entry.proposed_value, notes),
      pristine: false
    };
  });
}

// Load the tool's suggested option into the form as a new proposal, so the advisor can edit it and run again.
function adoptSuggestion(option) {
  const notes = { untyped: 0, unreadable: 0 };
  const panel = createOption(option.option_name || 'Suggested by the tool');
  proposalRowsFromOption(option, notes).forEach(row => addProposed(rowsOf(panel), { ...row, asset_class: assetCode(row.asset_class) }));
  showProposed();
  setActive(panel);
  changed();
  setText('status', 'The suggestion is now a proposal in the form. Edit it if you like, then run the analysis again.');
  if (panel.scrollIntoView) panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function draftFromGroup(group, notes) {
  const client = {};
  [...clientFields, ...incomeFields].forEach(([name, , type]) => {
    client[name] = importedValue(type, group.client[name], notes);
  });
  // a file that gives a withdrawal rate and no dollar need (or says so) opens on the % choice
  const given = key => group.client[key] !== null && group.client[key] !== undefined && String(group.client[key]).trim() !== '';
  client.spending_input = group.client.spending_input === 'rate' || (!given('annual_income_need') && given('withdrawal_rate_rule')
    && !given('current_earned_income')) ? 'rate' : 'dollars';
  const entries = group.holdings.map(entry => {
    const asset = assetCode(String(entry.asset_class ?? '').trim().toUpperCase().replace(/[\s/-]+/g, '_'));
    const known = KNOWN_ASSETS.some(([code]) => code === asset);
    if (!known) notes.untyped += 1;
    return {
      holding_id: String(entry.holding_id ?? '').trim(),
      asset_class: known ? asset : '',
      ticker: known && TICKER_KINDS.has(asset) ? String(entry.ticker ?? '').trim() : '',
      commodity: asset === 'COMMODITY' ? String(entry.commodity ?? '').trim().toUpperCase() : '',
      industry: asset === 'INDIVIDUAL_STOCK' ? String(entry.industry ?? '').trim() : '',
      stock_size: asset === 'INDIVIDUAL_STOCK' ? String(entry.stock_size ?? entry.size ?? '').trim().toLowerCase() : '',
      advisory_fee: importedValue('percent', entry.advisory_fee, notes),
      account_tax_wrapper: accountCode(entry.account_tax_wrapper ?? entry.account),
      ...annuityImport(asset, entry, notes),
      current_market_value: importedValue('money', entry.current_market_value, notes)
    };
  });
  const proposals = (group.proposals || []).map(option => ({
    number: option.number,
    name: option.name,
    advisory: advisoryFromFile(option.advisory, notes),
    rows: proposalRowsFromOption(option, notes)
  }));
  return {
    client,
    options: group.options,
    notes: group.client.client_notes ? String(group.client.client_notes) : '',
    advisory: advisoryFromFile(group.advisory, notes),
    holdings: entries,
    proposals,
    unlocked: entries.length > 0,
    unlockedPi: proposals.length > 0
  };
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
  const dropped = droppedAgesNote(trimEvalAges());
  if (dropped) { message += ' ' + dropped; saveDraft(); }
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
const generateProposalButton = document.getElementById('generateProposal');
const proposalOption = document.getElementById('proposalOption');
let proposalRun = null;

const runSignature = (payload, compare) => JSON.stringify([payload, compare]);

function updateProposalDownload() {
  if (!proposalRun || resultsSection.hidden) {
    generateProposalButton.disabled = true;
    return;
  }
  const stale = proposalRun.signature !== runSignature(collectInputs(), compareSettings());
  document.getElementById('resultsStale').hidden = !stale;
  generateProposalButton.disabled = stale || !proposalRun.ready || proposalRun.downloading;
  if (stale) setText('proposalStatus', 'Run analysis again before generating a proposal.');
  else if (!proposalRun.ready) setText('proposalStatus', 'Waiting for the comparison and the switch backtest.');
  else if (!proposalRun.downloading) setText('proposalStatus', '');
}

function proposalDocument(run, index) {
  const { payload, analysis, comparison, switchResult, recommendation, scores, withdrawal, suggestedComparison } = run;
  const suggestedName = !recommendation?.plain?.suggested_name
    ? suggestedComparison?.options?.[0] || recommendation?.plain?.suggested_option?.option_name
    : undefined;
  const suggestedByDashboard = recommendation?.plain?.suggested_name || suggestedName;
  const recommendedName = suggestedByDashboard || recommendation?.lead?.winner;
  const recommendedSource = suggestedName ? suggestedComparison : comparison;
  const recommendedScenarios = recommendedSource?.plain?.[recommendedName]?.scenarios;
  const option = payload.proposed_options[index] || null;
  // the comparison leaves out a proposal it refused: line its names up with the proposals that ran
  const refusedNames = comparison?.refused || {};
  const ran = payload.proposed_options.filter(item => !((item.option_name || item.option_id) in refusedNames));
  const names = payload.proposed_options.map(item => (comparison?.options?.length === ran.length && ran.includes(item)
    ? comparison.options[ran.indexOf(item)] : undefined));
  const name = names[index];
  const other = names.find((optionName, position) => optionName && position !== index);
  const series = (analysis.series || []).find(item => item.option_id === (option?.option_id || ''));
  // the switch replay also leaves out a refused proposal: find each option by the name both analyses give it
  const byName = wanted => (wanted ? (switchResult?.options || []).find(item => item.name === wanted) : undefined);
  const switchOption = byName(name) || (switchResult?.options?.length === payload.proposed_options.length
    ? switchResult.options[index] : undefined);
  const otherSwitch = byName(other);
  // the spending the analysis used (a rate rule leaves the dollar box empty) and the plan-level advisory fee
  const need = payload.client.annual_income_need ?? comparison?.spending?.annual_income_need ?? null;
  // Export the fields the renderer uses. In particular, daily and annual paths from
  // every scenario can exceed the request limit on longer or larger portfolios.
  const reportStrategy = strategy => strategy && ({
    ages: strategy.ages, first_shortfall_age: strategy.first_shortfall_age,
    day1_charges: strategy.day1_charges
  });
  const selectedComparison = comparison?.plain?.[name];
  return {
    client: { ...payload.client, annual_income_need: need },
    current_holdings: payload.current_holdings,
    current_advisory: payload.current_advisory,
    option,
    recommendation: {
      headline: recommendation?.plain?.headline || recommendation?.lead?.headline,
      name: recommendedName,
      verdict: suggestedByDashboard ? 'Switch' : recommendation?.lead?.verdict,
      error: recommendation?.error,
      warnings: recommendation?.plain?.warnings,
      reasons: recommendation?.plain?.why,
      checks: suggestedByDashboard && suggestedByDashboard !== recommendation?.lead?.winner
        ? undefined : recommendation?.lead?.checks
    },
    scores: scores?.error ? undefined : scores,
    spending: withdrawal?.status === 'ok' ? withdrawal : undefined,
    alternatives: payload.proposed_options.map((item, position) => {
      const optionName = names[position];
      const blocks = comparison?.plain?.[optionName]?.scenarios || [];
      const base = blocks.find(block => block.name === 'Base') || blocks[0];
      const history = analysis.series?.find(row => row.option_id === item.option_id);
      return {
        name: optionName || item.option_name,
        selected: position === index,
        charges: base?.strategies?.PI?.day1_charges || history?.commodity_day1_charges,
        unpriced_costs: history?.unpriced_costs?.PI,
        checkpoints: Object.fromEntries(Object.entries(base?.comparison || {}).map(([age, result]) =>
          [age, { difference_after_tax: result.difference_after_tax }])),
        outcomes: blocks.map(({ name: scenario, comparison: checkpoints }) => ({
          scenario, checkpoints
        })),
        base_verdict: comparison?.verdicts?.[base?.name]?.[optionName],
        verdict: comparison?.overall?.[optionName]?.verdict,
        break_even_age: base?.break_even_age,
        base_after_tax_path: Object.fromEntries(Object.entries(base?.strategies?.PI?.ages || {}).map(
          ([age, values]) => [age, values.after_tax_wealth]))
      };
    }),
    historical: {
      series, notes: analysis.notes, issues: analysis.holdings,
      holdings: (analysis.asset_backtests || [])
        .filter(row => row.strategy === 'CI' || row.option_id === option?.option_id)
        .map(({ sleeve_id, strategy, chart }) => ({ sleeve_id, strategy, chart })),
      error: series ? null : 'Common-window portfolio backtest unavailable.'
    },
    comparison: selectedComparison ? {
      plain: { scenarios: selectedComparison.scenarios.map(block => ({
        name: block.name, rates: block.rates, inflation: block.inflation, comparison: block.comparison,
        break_even_age: block.break_even_age,
        strategies: { CI: reportStrategy(block.strategies?.CI), PI: reportStrategy(block.strategies?.PI) }
      })) },
      recommended: recommendedScenarios && (suggestedName || recommendedName !== name) ? {
          name: recommendedName,
          scenarios: recommendedScenarios.map(({ name: scenario, strategies, break_even_age, comparison: checkpoints }) =>
            ({ name: scenario, strategy: reportStrategy(strategies?.PI), break_even_age, checkpoints,
              prob_lasts: recommendedSource.verdicts?.[scenario]?.[recommendedName]?.prob_lasts }))
        } : undefined,
      other: other ? {
        name: other,
        scenarios: comparison.plain[other]?.scenarios.map(({ name: scenario, strategies, break_even_age }) =>
          ({ name: scenario, strategy: reportStrategy(strategies?.PI), break_even_age,
            prob_lasts: comparison.verdicts?.[scenario]?.[other]?.prob_lasts })),
        replay_summary: otherSwitch?.yearly?.summary
      } : undefined,
      overall: comparison.overall[name],
      recommended_error: suggestedComparison?.error,
      scenarios: Object.fromEntries(Object.entries(comparison.monte_carlo || {}).map(([scenario, result]) =>
        [scenario, { draws: result.draws, current: result.CI?.prob_money_lasts,
          ...comparison.verdicts?.[scenario]?.[name] }]))
    } : { error: comparison?.error || 'No after-tax proposal comparison was returned.' },
    switch_replay: {
      start: switchResult?.start, end: switchResult?.end, notes: switchResult?.notes,
      yearly: switchOption?.yearly ? {
        summary: switchOption.yearly.summary, unavailable: switchOption.yearly.unavailable
      } : undefined,
      error: switchResult?.error
    }
  };
}

async function downloadProposal() {
  updateProposalDownload();
  if (generateProposalButton.disabled) return;
  const run = proposalRun;
  run.downloading = true;
  generateProposalButton.disabled = true;
  setText('proposalStatus', 'Generating the PDF…');
  try {
    const response = await fetch('/api/client_proposal', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(proposalDocument(run, Number(proposalOption.value)))
    });
    if (!response.ok) {
      const problem = await response.json().catch(() => null);
      throw new Error(problem?.error || 'PDF generation failed (' + response.status + ').');
    }
    if (!response.headers.get('content-type')?.startsWith('application/pdf')) {
      throw new Error('The server did not return a PDF.');
    }
    const file = await response.blob();
    if (proposalRun !== run || run.signature !== runSignature(collectInputs(), compareSettings())) return;
    const url = URL.createObjectURL(file);
    const link = document.createElement('a');
    link.href = url;
    const ref = String(run.payload.client.persona_id || '').replace(/[^a-z0-9_-]/gi, '-').slice(0, 60);
    link.download = 'client-proposal' + (ref ? '-' + ref : '') + '.pdf';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    setText('proposalStatus', 'Proposal PDF downloaded.');
  } catch (error) {
    if (proposalRun === run) setText('proposalStatus', error.message);
  } finally {
    run.downloading = false;
    if (proposalRun === run) {
      if (run.signature === runSignature(collectInputs(), compareSettings())) generateProposalButton.disabled = false;
      else updateProposalDownload();
    }
  }
}

generateProposalButton.addEventListener('click', downloadProposal);

async function postJson(url, body, signal) {
  let response;
  try {
    response = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal });
  } catch (error) {   // the request never reached a server (down, blocked, offline)
    if (signal?.aborted) throw new Error('The separate recommendation comparison did not finish in time.');
    const failed = new Error('Could not reach the backend');
    failed.backend = true;
    throw failed;
  }
  let data = null;
  try { data = await response.json(); } catch (error) { /* not JSON */ }
  if (!response.ok) throw new Error((data && data.error) || 'Request failed (' + response.status + ')');
  return data;
}

const wholeDollars = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 });
// under half a dollar either way is $0: a few cents below zero used to print as "-$0"
const money = value => (value === null || value === undefined ? '—' : wholeDollars.format(Math.abs(value) < 0.5 ? 0 : value));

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
  rows.forEach(({ cells, picked, review, costs, trades }) => {
    const row = body.insertRow();
    if (picked) row.className = 'picked';
    if (review) row.dataset.review = '1';
    if (costs) row.dataset.costs = costs;   // what the day-1 cost is made of, for the explanation under the key figures
    if (trades) row.dataset.trades = trades;   // the changes a selective (RI) row makes, for the same explanation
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

function strategyLabels(payload) {
  const labels = ['Current'];
  (payload.proposed_options || []).forEach(option => {
    labels.push('Proposal · ' + option.option_name, 'Approved changes only · ' + option.option_name);
  });
  return labels;
}

function renderStrategies(payload, analysis) {
  const rows = analysis.results;
  const labels = strategyLabels(payload);
  const span = windowLabel(rows[0]?.backtest_window_years);
  // the parts of a day-1 cost, in words: "capital gains tax $18,760 + surrender charge $9,000"
  const costParts = row => [['day1_cap_gains_tax', 'tax on the gain'], ['day1_conversion_income_tax', 'income tax on the IRA money moved'],
    ['day1_early_penalty_tax', '10% early-withdrawal penalty'], ['day1_exit_surrender_cost', 'exit and surrender charges'],
    ['day1_tx_cost', 'purchase and trading costs']]
    .filter(([key]) => row[key] > 0.005).map(([key, label]) => label + ' ' + money(row[key])).join(' + ');
  Object.keys(backtestDayOneCost).forEach(key => delete backtestDayOneCost[key]);
  rows.forEach((row, index) => {   // rows are CI, then PI and RI per option; the PI row carries the full proposal's cost
    const label = labels[index] || '';
    if (label.startsWith('Proposal · ')) backtestDayOneCost[label.slice('Proposal · '.length)] = row.total_day1_friction;
  });
  // The selective version (only the approved trades) is often the whole proposal: then it is one row, not two identical
  // ones. The full proposal's row takes over the selective row's verdict, since they are the same portfolio.
  const figures = row => [row.total_day1_friction, row.net_invested_principal_day1, row.breakeven_years, row.backtest_window_net_cagr, row.backtest_window_max_drawdown]
    .map(value => (typeof value === 'number' ? value.toFixed(4) : String(value))).join('|');
  const twinOf = index => ((labels[index] || '').startsWith('Approved changes only · ') && index > 0 && (labels[index - 1] || '').startsWith('Proposal · ')
    && figures(rows[index]) === figures(rows[index - 1]) ? index - 1 : -1);
  const merged = new Set(rows.map((_, index) => twinOf(index)).filter(index => index >= 0));
  const shown = rows.map((row, index) => ({ row, index })).filter(({ index }) => twinOf(index) < 0)
    .map(({ row, index }) => (merged.has(index) && rows[index + 1].recommendation_verdict === 'RECOMMENDED'
      ? { row: { ...row, recommendation_verdict: 'RECOMMENDED' }, index } : { row, index }));
  // No verdict column: every switch / keep label on the page comes from the one decision rule (the Summary tab);
  // the backtest is evidence for it, so a row only says when its history or costs need checking.
  const caution = { HISTORY_REVIEW: 'history partly estimated', COST_REVIEW: 'some costs not priced' };
  // What the selective version (RI) of each proposal does: it makes only the changes the backtest approved and keeps
  // every other holding as it is. Keyed by the RI row's place in the results (CI, then PI and RI per proposal).
  const held = h => (h ? (h.ticker || assetName(h.asset_class) || 'holding') : '—');
  const heldValue = h => (h ? held(h) + ' ' + money(h.proposed_value ?? h.current_market_value ?? 0) : '—');
  const selective = {};
  (payload.proposed_options || []).forEach((option, at) => {
    const trades = (analysis.decisions || [])
      .filter(d => (d.option_id && d.option_id === option.option_id) || d.option_name === option.option_name)
      .filter(d => d.transition_action !== 'RET_AS_IS')
      .map(d => ({ decision: d, from: (payload.current_holdings || []).find(h => h.holding_id === d.sleeve_id),
        to: (option.holdings || []).find(h => h.replaces === d.sleeve_id) }));
    selective[2 + at * 2] = { option, trades, made: trades.filter(t => t.decision.approve_sleeve) };
  });
  const tradeList = made => made.map(t => heldValue(t.from) + ' → ' + held(t.to) + ' (' + t.decision.sleeve_id + ')').join('; ');
  const partOf = index => { const s = selective[index]; return s && s.trades.length ? s : null; };
  // a break-even of "0.0 yrs" says nothing when there was no cost to earn back, or when nothing was changed at all
  const breakEven = (row, index) => (index === 0 ? '—'
    : partOf(index) && !partOf(index).made.length ? 'Current kept'
      : row.breakeven_years >= 99 ? 'Not within horizon'
        : row.total_day1_friction < 0.005 && row.breakeven_years < 0.05
          ? (row.recommendation_verdict === 'COST_REVIEW' ? 'Costs not priced' : 'Not needed') : row.breakeven_years.toFixed(1) + ' yrs');
  const strategyCell = index => {
    const label = labels[index] || rows[index].strategy_type, s = partOf(index);
    if (!s) return label;
    return [label, !s.made.length ? 'No change approved: same as the current portfolio'
      : s.made.length === s.trades.length ? 'All ' + s.trades.length + ' proposed changes made'
        : s.made.length + ' of ' + s.trades.length + ' proposed changes made'];
  };
  const table = makeTable(
    ['Strategy', 'Day-1 cost', 'Invested after costs', 'Break-even', span + ' yearly return', 'Worst fall (' + span + ')'],
    shown.map(({ row, index }) => ({
      review: index > 0 && (row.recommendation_verdict === 'HISTORY_REVIEW' || row.recommendation_verdict === 'COST_REVIEW'),
      costs: costParts(row),
      trades: partOf(index) && partOf(index).made.length ? tradeList(partOf(index).made) : '',
      cells: [
        (() => {
          const cell = strategyCell(index), warn = index > 0 ? caution[row.recommendation_verdict] || null : null;
          return Array.isArray(cell) ? [cell[0], [cell[1], warn].filter(Boolean).join(' · ')] : [cell, warn];
        })(),
        money(row.total_day1_friction),
        money(row.net_invested_principal_day1),
        breakEven(row, index),
        pct(row.backtest_window_net_cagr),
        pct(row.backtest_window_max_drawdown)
      ]
    }))
  );
  const block = document.createElement('div');
  block.className = 'result-block';
  const title = document.createElement('h3');
  const dates = analysis.series?.[0]?.dates;
  title.textContent = dates?.length
    ? 'Strategy comparison (full backtest: ' + dates[0] + ' to ' + dates.at(-1) + ')'
    : 'Strategy comparison';
  const winner = rows.findIndex(row => row.recommendation_verdict === 'RECOMMENDED');
  const has = code => rows.some(row => row.recommendation_verdict === code);
  const sentence = (rows.length === 1
    ? 'No proposal entered, so only the current portfolio is shown.'
    : winner > 0 ? 'On past market data, ' + labels[twinOf(winner) >= 0 ? twinOf(winner) : winner] + ' did best after costs.'
      + (merged.size ? ' The selective version (only the approved trades) is the same portfolio here, so it is shown once.' : '')
      + (twinOf(winner) < 0 && partOf(winner) && partOf(winner).made.length < partOf(winner).trades.length
        ? ' Approved changes only means just the changes that passed the history check are made: ' + partOf(winner).made.length + ' of the '
          + partOf(winner).trades.length + ' proposed here (' + tradeList(partOf(winner).made) + '). Every other holding stays as it is.' : '')
      : rows[0].recommendation_verdict === 'RETAIN_CURRENT'
        ? 'On past market data, no proposal did better than the current portfolio after costs.'
        : has('HISTORY_REVIEW')
          ? 'Past data for part of this portfolio is estimated, so the history check cannot confirm the switch.'
          : has('COST_REVIEW')
            ? 'Some costs could not be priced, so the history check cannot confirm the switch.'
            : 'On past market data, no proposal was confirmed.');
  block.append(title, textBlock('p', 'result-note', 'On real history: ' + sentence + ' This is one check behind the verdict at the top, not the verdict itself.'), table);
  // each proposal's selective version, change by change: what is switched, what is kept, and why
  Object.keys(selective).map(Number).forEach(index => {
    const s = partOf(index);
    if (!s || twinOf(index) >= 0) return;
    const box = document.createElement('details');
    box.className = 'selective-trades';
    box.open = rows[index]?.recommendation_verdict === 'RECOMMENDED';
    box.append(textBlock('summary', '', 'Approved changes only · ' + s.option.option_name + ': '
      + (s.made.length ? s.made.length + ' of ' + s.trades.length + ' proposed changes are made' : 'no proposed change is approved, so the current portfolio is kept')));
    const order = [...s.trades].sort((a, b) => Number(b.decision.approve_sleeve) - Number(a.decision.approve_sleeve));
    box.append(makeTable(['Holding', 'Current', 'Proposed', 'With approved changes only', 'Why'],
      order.map(t => ({ cells: [t.decision.sleeve_id, heldValue(t.from), heldValue(t.to),
        t.decision.approve_sleeve ? 'Switched' : 'Kept as it is', reasonText(t.decision.reason)] }))));
    block.append(box);
  });
  const commodityCosts = (analysis.series || []).filter(row => row.commodity_day1_charges);
  if (commodityCosts.length) {
    const costs = document.createElement('details');
    costs.append(textBlock('summary', '', 'Estimated day-one costs by proposal'));
    costs.append(makeTable(['Proposal', 'Gain tax', 'Sale and exit fees', 'Transaction costs', 'Total known costs'],
      commodityCosts.map(row => {
        const c = row.commodity_day1_charges;
        const partial = row.unpriced_costs?.PI?.length;
        return { cells: [row.option_name,
          c.tax_capital_gains_tax == null ? 'Unpriced' : [money(c.tax_capital_gains_tax), partial ? 'Known portion' : null],
          money(c.exit_and_surrender), money(c.purchase_fees), money(c.total)] };
      })));
    block.append(costs);
  }
  return block;
}

const STRATEGY = {
  CI: { name: 'Current', shortName: 'Current', color: 'var(--series-1)' },
  PI: { name: 'Proposal', shortName: 'Proposal', color: 'var(--series-2)' },
  RI: { name: 'Approved changes only', shortName: 'Approved only', color: 'var(--series-3)' }
};

function compactMoney(value) {
  const size = Math.abs(value);
  const sign = value < 0 ? '−' : '';
  if (size >= 1e6) return sign + '$' + (size / 1e6).toFixed(size >= 1e7 ? 0 : 1).replace(/\.0$/, '') + 'M';
  if (size >= 1e3) return sign + '$' + Math.round(size / 1e3) + 'k';   // $370k: the spec's style, as roundMoney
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
  let text = name + ' starts ' + money(result.cost) + ' behind (the day-1 cost) and first gets ahead in ' + when;
  if (result.sustained < 0) text += ', but is behind again by the end of the period.';
  else if (result.sustained !== result.first) text += '. It falls behind again later and is ahead for good from ' + monthYear(xs[result.sustained])
    + ' (' + yearsBetween(xs[0], xs[result.sustained]).toFixed(1) + ' years in).';
  else text += ' and stays ahead from then on.';
  return text;
}

// Rolling backtest: a window of N years slid across all the shared history, the windows averaged (options.backtest_years).
function renderRolling(rolling) {
  const block = document.createElement('div');
  block.className = 'result-block rolling-block';
  if (rolling.unavailable) {
    block.append(textBlock('h4', 'chart-title', 'Rolling backtest'), textBlock('p', 'result-note', rolling.unavailable));
    return block;
  }
  const step = rolling.step_months;
  block.append(textBlock('h4', 'chart-title', 'Every ' + rolling.years + '-year period in the history, averaged'));
  block.append(textBlock('p', 'chart-caption', rolling.count + ' window' + (rolling.count === 1 ? '' : 's') + (rolling.thinned ? ' (thinned evenly)' : '')
    + ' from ' + rolling.first_start + ' to ' + rolling.last_end + ', sliding every ' + step + ' month' + (step === 1 ? '' : 's') + '; '
    + rolling.independent + ' of them do not overlap. Each window is a full comparison with the switch and its day-1 costs at the window start.'));
  const keys = ['CI', 'PI', 'RI'].filter(key => rolling.strategies[key]);
  const rows = keys.map(key => {
    const s = rolling.strategies[key];
    return { cells: [STRATEGY[key].name, money(s.ending_value.mean), money(s.ending_value.median), money(s.ending_value.min),
      money(s.ending_value.max), pct(s.cagr.mean), pct(s.max_drawdown.mean)] };
  });
  const gap = rolling.pi_minus_ci;
  if (gap && gap.ending_value) {
    rows.push({ picked: true, cells: ['PI minus CI', signedMoney(gap.ending_value.mean), signedMoney(gap.ending_value.median),
      signedMoney(gap.ending_value.min), signedMoney(gap.ending_value.max), pct(gap.cagr.mean), '—'] });
  }
  block.append(makeTable(['Portfolio', 'Average ending value', 'Middle ending value', 'Worst period', 'Best period', 'Average yearly return', 'Average worst fall'], rows));
  block.append(textBlock('p', 'result-note', 'The proposal beat the current portfolio in ' + percent(rolling.pi_beats_ci_share) + ' of the periods (approved changes only: '
    + percent(rolling.ri_beats_ci_share) + '). On average ' + percent(rolling.approved_share) + ' of the changes were approved in a period. '
    + 'These are averages of past periods, not a forecast, and the periods overlap, so they are not separate tests.'));
  const details = document.createElement('details');
  details.className = 'score-details';
  details.append(textBlock('summary', '', 'Every period'));
  details.append(makeTable(['Start', 'End', 'Current ends at', 'Proposal ends at', 'Selective ends at', 'Proposal minus current'],
    rolling.windows.map(w => ({ cells: [w.start, w.end, money(w.CI.ending_value), money(w.PI.ending_value), money(w.RI.ending_value),
      signedMoney(w.PI.ending_value - w.CI.ending_value)] }))));
  block.append(details);
  return block;
}

// Crash periods shaded on the history charts, so the drops have context (the spec's History 2.3).
const CRASH_BANDS = [['2007-10-31', '2009-03-31', '2008 crash'], ['2020-02-19', '2020-04-30', 'COVID 2020'], ['2022-01-03', '2022-10-14', '2022 rate shock']]
  .map(([from, to, label]) => ({ from: toMs(from), to: toMs(to), label }));

// The value-over-time chart and its controls go in `panel`; the supporting tables and charts (rolling periods, the
// metrics table, the worst-fall and difference charts) go in `more`, the History tab's collapsed details.
function renderBacktestPanel(panel, analysis, state, more = null) {
  panel.replaceChildren();
  if (more) more.replaceChildren();
  const extra = more || panel;
  const again = () => renderBacktestPanel(panel, analysis, state, more);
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
    rows.forEach((row, index) => select.add(new Option(row.option_name || 'Proposal ' + (index + 1), String(index))));
    select.value = String(state.optionIndex);
    select.addEventListener('change', () => { state.optionIndex = Number(select.value); again(); Charts.redrawAll(); });
    label.append(select);
    controls.append(label);
  }
  const proposal = rows[Math.min(state.optionIndex, rows.length - 1)];
  const windows = { ...proposal.windows, max: proposal };
  if (!windows[state.backtestWindow]?.dates) state.backtestWindow = 'max';
  const windowControls = document.createElement('div');
  windowControls.className = 'pi-tabs';
  windowControls.setAttribute('role', 'group');
  windowControls.setAttribute('aria-label', 'Backtest window');
  const unavailable = [];
  const maxYears = yearsBetween(toMs(proposal.dates[0]), toMs(proposal.dates.at(-1))).toFixed(1);
  for (const [key, label] of [['1yr', '1Y'], ['3yr', '3Y'], ['5yr', '5Y'], ['10yr', '10Y'], ['max', 'Max']]) {
    const selected = state.backtestWindow === key;
    const text = key === 'max' && !windows['10yr']?.dates ? label + ' · ' + maxYears + ' years' : label;
    const button = textBlock('button', 'pi-tab' + (selected ? ' active' : ''), text);
    button.type = 'button';
    button.setAttribute('aria-pressed', String(selected));
    button.disabled = !windows[key]?.dates;
    if (key === 'max') button.title = maxYears + ' years of shared history in this run';
    if (button.disabled) {
      button.title = windows[key]?.unavailable || 'History unavailable for this window.';
      unavailable.push(label + ' · ' + button.title);
    }
    button.addEventListener('click', () => {
      state.backtestWindow = key;
      again();
      panel.querySelector('[role="group"] button[aria-pressed="true"]')?.focus({ preventScroll: true });
      Charts.redrawAll();
    });
    windowControls.append(button);
  }
  controls.append(windowControls);

  const row = windows[state.backtestWindow];
  const dollarsLabel = document.createElement('label');
  const dollars = document.createElement('input');
  dollars.type = 'checkbox';
  dollars.disabled = !row.real?.dates.length;
  dollars.checked = state.backtestReal && !dollars.disabled;
  dollars.addEventListener('change', () => {
    state.backtestReal = dollars.checked;
    again();
    panel.querySelector('.chart-controls input[type="checkbox"]')?.focus({ preventScroll: true });
    Charts.redrawAll();
  });
  dollarsLabel.append(dollars, 'Adjust for historical inflation');
  controls.append(dollarsLabel);
  panel.append(controls);
  if (proposal.return_basis === 'mixed_price_and_total_return') {
    panel.append(textBlock('p', 'result-note', 'This comparison combines holdings measured on price changes alone (indexes, commodities) with holdings that include dividends or interest.'));
  }
  if (unavailable.length) panel.append(textBlock('p', 'result-note', unavailable.join(' ')));
  if (row.real?.note) panel.append(textBlock('p', 'result-note', row.real.note));
  if (proposal.rolling) extra.append(renderRolling(proposal.rolling));

  const active = dollars.checked ? row.real : row;
  const xs = active.dates.map(toMs);
  const values = active.values;
  const metrics = dollars.checked ? row.real.metrics : row.window_metrics;
  extra.append(textBlock('h4', 'chart-title', 'Every measure for this window'));
  extra.append(makeTable(['Strategy', 'Ending value', 'Total growth', 'Yearly return', 'Ups and downs (volatility)', 'Worst fall'],
    Object.keys(values).map(key => ({
      cells: [STRATEGY[key].name, money(metrics[key].ending_value ?? values[key].at(-1)),
        pct(metrics[key].total_return), pct(metrics[key].cagr), pct(metrics[key].volatility), pct(metrics[key].max_drawdown)]
    }))));
  const drawn = ['CI'];
  const notes = [];
  if ('PI' in values) {
    if (sameSeries(values.PI, values.CI)) notes.push('The proposal has the same history as the current portfolio here (no cost or fee difference was entered, and both are tracked by the same market series), so it is not drawn separately.');
    else drawn.push('PI');
  }
  if ('RI' in values) {
    if (sameSeries(values.RI, values.CI) || sameSeries(values.RI, values.PI || [])) notes.push('The approved-changes-only version matches another line, so it is not drawn separately.');
    else drawn.push('RI');
  }
  const base = {
    xs, xKind: 'date', yZero: false, height: 260,
    xLabel: ms => monthYear(ms), tableHeading: 'Month end', tableStep: 12
  };
  const span = monthYear(xs[0]) + ' to ' + monthYear(xs[xs.length - 1]);

  const units = dollars.checked ? 'start-date dollars' : 'nominal dollars';
  // the break-even dot sits on the proposal's own line: where it first passes the current portfolio and stays ahead
  const valuePoints = drawn.filter(key => key !== 'CI').flatMap(key => {
    const result = breakEven(values[key].map((value, index) => value - values.CI[index]), xs);
    const at = result.startsBehind ? (result.sustained > 0 ? result.sustained : result.first) : -1;
    return at > 0 ? [{ series: key, i: at, text: STRATEGY[key].name + ': day-1 cost recovered in ' + monthYear(xs[at]), label: 'costs recovered, ' + monthYear(xs[at]) }] : [];
  });
  panel.append(textBlock('h4', 'chart-title', 'What the portfolio would have been worth, ' + span + ' (after day-1 costs, ' + units + ')'));
  panel.append(Charts.line({
    ...base, label: 'Historical portfolio value', yFormat: compactMoney, valueFormat: money, points: valuePoints, xBands: CRASH_BANDS,
    series: drawn.map(key => ({ id: key, name: STRATEGY[key].name, shortName: STRATEGY[key].shortName, color: STRATEGY[key].color, values: values[key], endLabel: true }))
  }));
  panel.append(textBlock('p', 'chart-caption', 'Every line starts from the same amount; the proposal starts lower by its day-1 cost, so the cost is visible. '
    + 'Shaded: market crashes, for context.'));

  extra.append(textBlock('h4', 'chart-title', 'How far each portfolio fell from its previous high (deeper is worse)'));
  extra.append(Charts.line({
    ...base, height: 200, yZero: true, baseline0: true, label: 'Worst fall from the previous high', xBands: CRASH_BANDS,
    yFormat: v => (v * 100).toFixed(0) + '%', valueFormat: v => (v * 100).toFixed(1) + '%',
    series: drawn.map(key => ({ id: key, name: STRATEGY[key].name, shortName: STRATEGY[key].shortName, color: STRATEGY[key].color, values: drawdown(values[key]), area: 'zero', endLabel: true }))
  }));

  const nominal = row.values;
  const nominalXs = row.dates.map(toMs);
  const compared = ['PI', 'RI'].filter(key => key in nominal && !sameSeries(nominal[key], nominal.CI)
    && (key !== 'RI' || !sameSeries(nominal.RI, nominal.PI || [])));
  if (compared.length) {
    extra.append(textBlock('h4', 'chart-title', 'Proposal minus current: when is the day-1 cost recovered?'));
    const diffs = Object.fromEntries(compared.map(key => [key, nominal[key].map((value, index) => value - nominal.CI[index])]));
    const points = compared.flatMap(key => {
      const result = breakEven(diffs[key], nominalXs);
      return result.startsBehind && result.first > 0 ? [{ series: key, i: result.first, text: STRATEGY[key].name + ' catches up in ' + monthYear(nominalXs[result.first]) }] : [];
    });
    extra.append(Charts.line({
      ...base, xs: nominalXs, height: 220, yZero: true, baseline0: true, label: 'Nominal value of the proposal minus value of the current portfolio',
      yFormat: compactMoney, valueFormat: money, points,
      series: compared.map(key => ({ id: key, name: STRATEGY[key].name + ' minus current', shortName: STRATEGY[key].shortName, color: STRATEGY[key].color, values: diffs[key], endLabel: true }))
    }));
    compared.forEach(key => panel.append(textBlock('p', 'chart-caption', breakEvenSentence(STRATEGY[key].name, diffs[key], nominalXs))));
  } else if ('PI' in nominal) {
    panel.append(textBlock('p', 'chart-caption', 'Nothing to compare: the proposal and the current portfolio have identical histories in this test.'));
  } else {
    panel.append(textBlock('p', 'chart-caption', 'Add a proposal to compare it with the current portfolio.'));
  }
  notes.forEach(text => panel.append(textBlock('p', 'result-note', text)));
  [...new Set(Object.values(row.unpriced_costs || {}).flat())].forEach(text => panel.append(textBlock('p', 'result-note', text)));
  (analysis.notes || []).filter(text => /offline/i.test(text)).forEach(text => panel.append(textBlock('p', 'result-note', text)));
}

function withProjectionInputs(request, holding) {
  if (holding.advisory_fee != null) request.advisory_fee = holding.advisory_fee;
  if (holding.asset_class === 'COMMODITY') request.commodity = holding.commodity;
  if (['MUTUAL_FUND', 'ETF', 'REIT'].includes(holding.asset_class)) {
    if (holding.expense_ratio != null) request.expense_ratio = holding.expense_ratio;
    if (holding.exit_surrender_pct != null) request.exit_charge = holding.exit_surrender_pct;  // CDSC: one-time
  }
  if (holding.asset_class === 'INDEXED_ANNUITY') {
    const terms = {};
    if (holding.cap_rate != null) terms.cap = holding.cap_rate;
    if (holding.floor_rate != null) terms.floor = holding.floor_rate;
    if (holding.participation_rate != null) terms.participation = holding.participation_rate;
    if (Object.keys(terms).length) request.assumptions = terms;
  }
  if (holding.asset_class === 'FIXED_ANNUITY' && holding.fixed_rate != null) request.assumptions = { median_cagr: holding.fixed_rate };
  if (holding.asset_class === 'CRYPTO' && holding.ticker) request.ticker = holding.ticker;  // the coin's own saved prices
  if (holding.asset_class !== 'INDIVIDUAL_STOCK') return request;
  if (holding.ticker) request.ticker = holding.ticker;
  if (holding.industry) request.industry = holding.industry;
  if (holding.stock_size) request.size = holding.stock_size;
  return request;
}

function proposalProjectionHolding(holding, current) {
  const sameAsset = current?.asset_class === holding.asset_class
    && (!holding.ticker || holding.ticker.toUpperCase() === current.ticker?.toUpperCase())
    && (holding.asset_class !== 'COMMODITY' || holding.commodity === current.commodity);
  return { ...holding, advisory_fee: holding.advisory_fee ?? (sameAsset ? current.advisory_fee : null) };
}

// Where a holding's money sits, for the tax on a withdrawal (server/service.py _withdrawal_schedule): an annuity by its
// own wrapper, anything else by its account type.
function withdrawalAccount(holding) {
  if (['FIXED_ANNUITY', 'INDEXED_ANNUITY'].includes(holding.asset_class)) {
    const wrapper = String(holding.annuity_wrapper || '').toLowerCase();
    return wrapper === 'qualified_roth' ? 'ROTH_IRA' : wrapper === 'qualified' ? 'TRAD_IRA' : 'CONTRACT';
  }
  return String(holding.account_tax_wrapper || 'TAXABLE').toUpperCase();
}

function portfolioRequest(payload, years, inflation) {
  const seen = new Set();
  const currentByHoldingId = new Map(payload.current_holdings.map(holding => [holding.holding_id, holding]));
  const unique = name => {
    let candidate = name;
    for (let n = 2; seen.has(candidate); n += 1) candidate = name + ' (' + n + ')';
    seen.add(candidate);
    return candidate;
  };
  const portfolios = [{
    name: unique('Current'),
    holdings: payload.current_holdings.map(h => withProjectionInputs({ asset_type: h.asset_class, amount: h.current_market_value,
      account: withdrawalAccount(h), cost_basis: h.cost_basis }, h))
  }];
  (payload.proposed_options || []).forEach((option, index) => {
    const holdings = option.holdings.filter(h => h.asset_class && h.proposed_value > 0).map(h => {
      const current = currentByHoldingId.get(h.replaces);
      const kept = current && current.asset_class === h.asset_class && (!h.ticker || h.ticker.toUpperCase() === current.ticker?.toUpperCase());
      // a kept holding keeps its account and the gain on what is kept; a new purchase has no gain yet
      const account = withdrawalAccount({ ...(kept ? current : {}), ...h,
        account_tax_wrapper: h.account_tax_wrapper || (kept ? current.account_tax_wrapper : null),
        annuity_wrapper: h.annuity_wrapper || (kept ? current.annuity_wrapper : null) });
      const basis = kept && current.cost_basis != null && current.current_market_value
        ? current.cost_basis * Math.min(1, h.proposed_value / current.current_market_value) : h.proposed_value;
      return withProjectionInputs({ asset_type: h.asset_class, amount: h.proposed_value, account, cost_basis: basis },
        proposalProjectionHolding(h, current));
    });
    if (holdings.length) portfolios.push({ name: unique(option.option_name || 'Proposal ' + (index + 1)), option_id: option.option_id, holdings });
  });
  const { current_age, retirement_age, annual_income_need, other_retire_income, filing_status, state_code,
    social_security_income, social_security_start_age, current_earned_income } = payload.client;
  // already retired (retirement age below today's age): the cross-check projection takes spending from today
  const retiresAt = retirement_age !== null && current_age !== null ? Math.max(retirement_age, current_age) : retirement_age;
  return { years, inflation, scenario: 'base', portfolios,
    retirement: { current_age, retirement_age: retiresAt, annual_income_need, other_retire_income, filing_status, state_code,
      social_security_income, social_security_start_age, current_earned_income } };
}

function projectionHoldings(payload) {
  const currentByHoldingId = new Map(payload.current_holdings.map(holding => [holding.holding_id, holding]));
  return [...payload.current_holdings, ...payload.proposed_options.flatMap(option =>
    option.holdings.filter(h => h.asset_class === 'COMMODITY' && h.proposed_value > 0).map(h => ({
      ...proposalProjectionHolding(h, currentByHoldingId.get(h.replaces)),
      current_market_value: h.proposed_value, projectionOption: option.option_name || option.option_id
    })))];
}

// The same simulated paths as the whole-portfolio chart, after every year's retirement spending and the income tax it
// costs (server/service.py _withdrawal_schedule). Linear axis: the money can run out, and zero has no place on a log axis.
function renderAfterWithdrawalsChart(panel, payload, run, state, shown, colors) {
  const withPaths = shown.filter(p => p.after_withdrawals);
  if (!withPaths.length) return;
  const age = payload.client.current_age;
  const basis = state.real ? 'real' : 'nominal';
  panel.append(textBlock('h4', 'chart-title', 'What is left after each year’s spending and taxes: current vs proposals ('
    + (state.real ? "today's dollars" : 'nominal dollars') + ')'));
  panel.append(Charts.line({
    xs: Array.from({ length: run.years + 1 }, (_, y) => y), xKind: 'number', yScale: 'linear', yZero: true, height: 300,
    xTick: y => (age === null ? 'Year ' + y : 'Age ' + (age + y)),
    xLabel: y => (age === null ? 'Year ' + y : 'Age ' + (age + y) + ' (year ' + y + ')'),
    tableHeading: age === null ? 'Year' : 'Age', tableStep: run.years > 20 ? 5 : 2,
    yFormat: compactMoney, valueFormat: money, label: 'Projected portfolio value after withdrawals and taxes, current and proposals',
    series: shown.map((portfolio, index) => portfolio.after_withdrawals && ({
      id: 'after' + index, name: portfolio.name, shortName: portfolio.name, color: colors[index],
      // no 10th-90th band: on a linear axis its top end (good markets) squashes the medians flat
      values: portfolio.after_withdrawals.series[basis].p50, endLabel: true
    })).filter(Boolean)
  }));
  const first = withPaths[0].after_withdrawals;
  const client = payload.client;
  const lines = ['The middle path of this simpler projection. From retirement' + (client.retirement_age != null ? ' at ' + client.retirement_age : '') + ' the yearly spending'
    + (client.annual_income_need != null ? ' (' + money(client.annual_income_need) + ' in today’s dollars, rising with inflation)' : '')
    + ' and the income tax on it are taken out (' + first.filing_status + ', ' + (first.state ? first.state + ' state tax' : 'no state tax') + ').',
    'First retirement year for ' + withPaths[0].name + ': about ' + money(first.first_withdrawal_today) + ' taken out, of which ' + money(first.first_year_tax_today) + ' is tax (today’s dollars).',
    'Share of this projection’s paths with no money left by age ' + (age + run.years) + ': ' + withPaths.map(p => p.name + ' '
      + Math.round(p.after_withdrawals.prob_empty_by_end * 100) + '%').join(', ') + '.'];
  panel.append(textBlock('p', 'chart-caption', lines.join(' ')));
}

function renderPortfolioChart(panel, payload, analysis, run, state, controls) {
  if (!run) return;
  if (run.error) {
    panel.append(textBlock('p', 'result-note', 'The whole-portfolio projection could not be computed: ' + run.error));
    return;
  }
  const age = payload.client.current_age;
  const basis = state.real ? 'real' : 'nominal';
  const colors = ['var(--series-1)', 'var(--series-2)', 'var(--series-3)', 'var(--series-4)'];
  const shown = run.portfolios.slice(0, colors.length);
  const liquidityByOption = new Map((analysis.series || []).map(row => [row.option_id, row.starting_liquidity]));
  const reserve = payload.client.min_liquidity_buffer;
  panel.append(textBlock('h4', 'chart-title', 'Is there enough cash on day one?'));
  panel.append(makeTable(['Portfolio', 'Cash available on day one', 'Covers the cash reserve' + (reserve == null ? '' : ' of ' + money(reserve)) + '?'],
  run.portfolios.map((portfolio, index) => {
    const liquidity = index === 0 ? analysis.series?.[0]?.starting_liquidity?.CI
      : liquidityByOption.get(portfolio.option_id)?.PI;
    return { cells: [portfolio.name, money(liquidity), liquidity == null || reserve == null ? '—' : liquidity + 1e-7 >= reserve ? 'Yes' : 'No'] };
  })));
  // A second, simpler projection (price-only returns, no dividends). It is stricter than the after-tax simulation above
  // and can disagree with it, so it is folded away and labelled as a cross-check, not shown as a second answer.
  const second = document.createElement('details');
  second.className = 'score-details';
  second.open = !!state.secondOpen;
  second.append(textBlock('summary', '', 'Cross-check: a simpler, stricter projection (price-only returns, no dividends)'));
  second.addEventListener('toggle', () => { state.secondOpen = second.open; if (second.open) Charts.redrawAll(); });
  second.append(textBlock('p', 'result-note', 'This projection leaves out dividends and uses the S&P 500 for any index without its own long history, so the money runs out sooner here than in the main simulation above. Read it as a pessimistic check, not as the answer.'));
  if (controls) second.append(controls);
  panel.append(second);
  panel = second;
  renderAfterWithdrawalsChart(panel, payload, run, state, shown, colors);
  const growth = document.createElement('details');
  growth.className = 'score-details';
  growth.append(textBlock('summary', '', 'Growth only: the same portfolios before any spending or taxes'));
  growth.addEventListener('toggle', () => { if (growth.open) Charts.redrawAll(); });
  growth.append(textBlock('h4', 'chart-title', 'Whole portfolio, current vs proposals, growth only ('
    + (state.real ? "today's dollars" : 'nominal dollars') + ')'));
  growth.append(Charts.line({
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
  const lines = ['Simulated median: each line shows the middle outcome across the same simulated markets. '
    + 'The shaded band covers 8 in 10 outcomes for the current portfolio (base scenario, price only).'
    + (state.log ? ' The vertical axis is logarithmic.' : '')];
  if (run.portfolios.length > colors.length) lines.push('Only the first ' + colors.length + ' portfolios are drawn.');
  lines.push('Share of paths ending below the starting value: '
    + shown.map(p => p.name + ' ' + (p.prob_below_start * 100).toFixed(0) + '%').join(', ') + '.');
  growth.append(textBlock('p', 'chart-caption', lines.join(' ')));
  panel.append(growth);
  const basisByAsset = new Map();
  run.portfolios.forEach(p => p.holdings.forEach(h =>
    basisByAsset.set(h.commodity ? commodityLabel(h.commodity) : assetLabel(h.asset_type), h.basis)));
  panel.append(textBlock('p', 'result-note', 'Data basis: ' + Array.from(basisByAsset, ([label, text]) => label + ': ' + text).join('; ') + '.'));
  if (run.portfolios.some(p => p.holdings.some(h => h.commodity))) {
    panel.append(textBlock('p', 'result-note', 'Commodity simulations use the historical growth of the selected benchmarks. Product fees, futures roll and collateral returns are outside the benchmark price series.'));
  }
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

const pct = value => (value === null || value === undefined ? '—' : (value * 100).toFixed(1).replace(/^-/, '−') + '%');   // a true minus, as in the money figures
// The backtest measures CAGR and drawdown over the last 10 years, or over all the shared history when that is shorter.
function windowLabel(years) {
  if (years === null || years === undefined || years >= 9.95) return '10-yr';
  return years.toFixed(1).replace(/\.0$/, '') + '-yr';
}
const sourceLabel = text => String(text || '—').replace(/^cache:/, 'prices: ').replace(/^synthetic:.*/, 'assumed growth').replace(/^local:.*/, 'S&P 500 index')
  .replace(/^(?:[\w.-]+\/)*([^/]+)\.csv$/i, (m, file) => file.replace(/_/g, ' ').replace(/\s*Historical Data$/i, '') + ' historical data');   // data/S&P_500_Historical_Data.csv → S&P 500 historical data

function holdingHistoryTable(history) {
  // A proposal that keeps the same investment has the same past: show that history once and name the proposals,
  // instead of repeating identical rows. (A different fee changes the figures, so such a row stays.)
  const same = (a, b) => a.status === 'ok' && b.status === 'ok' && a.asset_class === b.asset_class && a.ticker === b.ticker
    && JSON.stringify(a.asset) === JSON.stringify(b.asset) && a.start === b.start && a.end === b.end
    && Math.abs(a.total_return - b.total_return) < 1e-9 && Math.abs(a.volatility - b.volatility) < 1e-9;
  const kept = [], repeats = [];
  history.forEach(row => {
    const twin = kept.find(first => same(first, row));
    if (twin) repeats.push((row.option_name || row.option_id) + ' keeps this investment, so its past is the same as '
      + (twin.strategy === 'CI' ? 'the current holding’s' : (twin.option_name || twin.option_id) + '’s') + ' and is not repeated.');
    else kept.push(row);
  });
  const wrap = document.createElement('div');
  wrap.append(holdingHistoryRows(kept));
  [...new Set(repeats)].forEach(text => wrap.append(textBlock('p', 'result-note', text)));
  if (kept.some(row => row.status === 'ok' && row.return_basis === 'price_return' && row.asset_class === 'SP500_INDEX'))
    wrap.append(textBlock('p', 'result-note', 'This table is the S&P 500 price index on its own, without dividends. Where the comparison '
      + 'below says “total return”, dividends (about 2% a year) are added so it can be set beside holdings that pay interest, which is why its return is higher.'));
  return wrap;
}

function holdingHistoryRows(history) {
  return makeTable(['Holding', 'Dates covered', 'Total growth', 'Yearly return', 'Ups and downs (volatility)',
    'Worst fall'], history.map(row => {
    const strategy = row.strategy === 'CI' ? 'Current' : row.option_name || row.option_id;
    const asset = (row.asset_class === 'COMMODITY' ? commodityLabel(row.asset.identifier) : row.ticker)
      || assetLabel(row.asset_class) || row.asset_class;
    const name = strategy + ' · ' + asset;
    if (row.windows) {
      const rows = [['Max', row], ...[[1, '1yr'], [3, '3yr'], [5, '5yr'], [10, '10yr']]
        .map(([years, key]) => [years + 'Y', row.windows[key]])];
      return rows.map(([label, window]) => ({ cells: window.unavailable
        ? [name + ' · ' + label, window.unavailable, '—', '—', '—', '—']
        : [name + ' · ' + label, window.start + ' to ' + window.end, pct(window.total_return),
          pct(window.annualized_return ?? window.cagr), pct(window.volatility), pct(window.max_drawdown)] }));
    }
    return { cells: row.status === 'ok'
      ? [name, row.start + ' to ' + row.end, pct(row.total_return), pct(row.annualized_return),
        pct(row.volatility), pct(row.max_drawdown)]
      : [name, row.message, '—', '—', '—', '—'] };
  }).flat());
}

// Why the backtest approved or refused the change to one holding, in plain words (the engine's reason codes).
const REASON_TEXT = {
  approved: 'it earned its cost back and was no riskier',
  retain_as_is: 'the proposal leaves this holding unchanged',
  insufficient_funding: 'this purchase is paid for by a sale that was not approved, so there is no money for it',
  liquidity_buffer: 'it would leave less ready cash than the client’s liquidity reserve',
  no_analytical_break_even: 'the proposed holding grew slower than the current one, so the cost is never earned back',
  break_even_exceeds_limit: 'the cost would not be earned back before the planning age',
  no_sustained_break_even_within_horizon: 'on real history it did not stay ahead of the current holding',
  drawdown_limit: 'its worst fall was larger than the current holding’s',
  sortino_below_current: 'it returned less for the losses it took than the current holding',
  lifetime_guarantee_lost: 'it gives up a lifetime income guarantee',
  unpriced_transition_costs: 'some of its costs could not be priced',
  industry_proxy_history: 'its history is an industry stand-in, not the stock itself',
  fund_proxy_history: 'part of its history is estimated',
  insufficient_shared_history: 'there is not enough shared history to compare',
  commodity_benchmark_history: 'a commodity benchmark is not the product itself'
};
const reasonText = code => REASON_TEXT[code] || String(code || '').replace(/_/g, ' ');
// What the proposal does with one holding (the engine's action codes), in words.
const ACTION_WORDS = { RET_AS_IS: 'unchanged', REBALANCE: 'changed', LIQUIDATE_AND_REBUY: 'sold and rebought',
  ROTH_CONVERSION: 'Roth conversion', SEC_1035_EXCHANGE: '1035 exchange (no tax)' };
// Time to earn a day-1 cost back. "0.0 yrs" says nothing when there was no cost, so that case says so.
const breakEvenText = (cost, years) => (years === null || years === undefined ? '—' : years >= 99 ? 'Not within horizon'
  : cost < 0.005 && years < 0.05 ? 'Not needed (no cost)' : years.toFixed(1) + ' yrs');

// The backtest of one holding: what keeping it did, and what each proposal does with it.
function assetBacktest(analysis, holding) {
  if (analysis.status === 'incomplete') return textBlock('p', 'result-note', 'The backtest could not run for this portfolio (reasons above), so there is no history to show for this holding.');
  const rows = (analysis.decisions || []).filter(row => row.sleeve_id === holding.holding_id);
  if (!rows.length) return textBlock('p', 'result-note', 'Add a proposal to compare this holding with an alternative.');
  const span = windowLabel(rows[0].observed_window_years);
  // two rows per proposal, the current holding above what replaces it, so the proposed side is never off screen
  const action = row => ACTION_WORDS[row.transition_action] || String(row.transition_action || '—').replace(/_/g, ' ').toLowerCase();
  return makeTable(
    ['Proposal', 'Side', span + ' return', 'Worst fall', 'Day-1 cost', 'Break-even', 'Verdict', 'Action', 'History used'],
    rows.flatMap(row => (row.transition_action === 'RET_AS_IS'
      // the proposal does not touch this holding: one row, not a "proposed" copy of the same figures
      ? [{ cells: [row.option_name || row.option_id, 'Unchanged in this proposal', pct(row.ci_observed_net_cagr), pct(row.ci_observed_max_drawdown),
        '$0', '—', '—', 'unchanged', sourceLabel(row.current_price_source)] }]
      : [
        { cells: [row.option_name || row.option_id, 'Current (kept)', pct(row.ci_observed_net_cagr), pct(row.ci_observed_max_drawdown),
          '$0', '—', '—', 'keep', sourceLabel(row.current_price_source)] },
        { picked: row.approve_sleeve,
          cells: ['', 'Proposed', pct(row.pi_observed_net_cagr), pct(row.pi_observed_max_drawdown),
            money(row.upfront_friction), breakEvenText(row.upfront_friction, row.breakeven_years),
            (row.approve_sleeve ? 'Switch' : 'Keep current') + ': ' + reasonText(row.reason),
            action(row), sourceLabel(row.proposed_price_source)] }
      ]))
  );
}

function renderProjectionPanel(panel, assetPanel, payload, analysis, projections, state, portfolioRun) {
  panel.replaceChildren();
  assetPanel.replaceChildren();
  const redraw = () => { renderProjectionPanel(panel, assetPanel, payload, analysis, projections, state, portfolioRun); Charts.redrawAll(); };
  const controls = document.createElement('div');
  controls.className = 'chart-controls';
  const toggle = document.createElement('label');
  const box = document.createElement('input');
  box.type = 'checkbox';
  box.checked = state.real;
  box.addEventListener('change', () => { state.real = box.checked; redraw(); });
  toggle.append(box, "Show in today's dollars");  // these two switches act on the cross-check charts
  const logLabel = document.createElement('label');
  const logBox = document.createElement('input');
  logBox.type = 'checkbox';
  logBox.checked = state.log;
  logBox.addEventListener('change', () => { state.log = logBox.checked; redraw(); });
  logLabel.append(logBox, 'Log scale (equal steps mean equal growth; easier to read over decades)');
  controls.append(toggle, logLabel);

  renderPortfolioChart(panel, payload, analysis, portfolioRun, state, controls);

  projectionHoldings(payload).forEach((holding, index) => {
    if (holding.projectionOption) return;  // a proposal's holding: its history is in the backtest table above
    const card = document.createElement('div');
    card.className = 'asset-card';
    assetPanel.append(card);
    const identity = holding.asset_class === 'COMMODITY' ? commodityLabel(holding.commodity) : holding.ticker;
    card.append(textBlock('h3', 'asset-title', 'Asset ' + (index + 1) + ' · ' + assetName(holding.asset_class)
      + (identity ? ' (' + identity + ')' : '') + ' · ' + money(holding.current_market_value)));
    card.append(textBlock('h4', 'chart-title', 'Backtest: this holding’s past, then what each proposal does with it'));
    const history = (analysis.asset_backtests || []).filter(row => row.sleeve_id === holding.holding_id);
    if (history.length) card.append(holdingHistoryTable(history));
    card.append(assetBacktest(analysis, holding));
  });

  // Sleeves that exist only in a proposal (new purchases) have no current holding to attach to.
  const known = new Set(payload.current_holdings.map(holding => holding.holding_id));
  const added = (analysis.decisions || []).filter(row => !known.has(row.sleeve_id));
  const addedHistory = (analysis.asset_backtests || []).filter(row => !known.has(row.sleeve_id));
  if (added.length || addedHistory.length) {
    const card = document.createElement('div');
    card.className = 'asset-card';
    card.append(textBlock('h3', 'asset-title', 'New purchases in the proposals'));
    if (addedHistory.length) card.append(holdingHistoryTable(addedHistory));
    if (added.length) card.append(makeTable(['Proposal', 'Bought', 'History', windowLabel(added[0].observed_window_years) + ' return', 'Worst fall', 'Day-1 cost'],
      added.map(row => ({ cells: [row.option_name || row.option_id, row.sleeve_id, sourceLabel(row.proposed_price_source),
        pct(row.pi_observed_net_cagr), pct(row.pi_observed_max_drawdown), money(row.upfront_friction)] }))));
    assetPanel.append(card);
  }
}

const ISSUE_TEXT = {
  provider_disabled: 'No history source for this asset type yet', data_missing: 'The source data for this asset is not installed',
  eligibility_unconfirmed: 'Ticker not found', unknown_identifier: 'This asset takes no ticker, or the ticker is not recognised',
  unknown_commodity: 'Commodity benchmark unavailable',
  unknown_ticker: 'Ticker not found', unsupported_exchange: 'Not listed on NYSE or Nasdaq', unsupported_security: 'Not an ordinary operating-company stock',
  missing_sic: 'No industry code on file', unclassified_sic: 'Industry code could not be classified',
  different_return_basis: 'Cannot be compared on one basis with the other holdings', partial_coverage: 'The history does not cover the requested dates',
  insufficient_history: 'Not enough history', history_gap: 'The history has a gap',
  stock_tax_inputs_required: 'Selling this holding needs its cost basis and purchase date', invalid_units: 'A rate looks like a percent, not a decimal'
};
const KIND_LABEL = { LISTED_EQUITY: 'Individual stock', FF49_INDUSTRY: 'Industry (stock stand-in)', SP500_TR: 'S&P 500 total return',
  REIT_INDEX: 'REIT (FTSE Nareit index)' };

function renderIncomplete(analysis) {
  const block = document.createElement('div');
  block.className = 'result-block';
  block.append(textBlock('h3', '', 'The backtest could not run for this portfolio'));
  block.append(textBlock('p', 'result-note', 'Every holding needs a real history to be compared. The projections below do not depend on it, so they are still shown.'));
  block.append(makeTable(['Holding', 'Why', 'Detail'], (analysis.holdings || []).map(issue => ({
    cells: [(assetLabel(issue.asset.kind) ? assetName(issue.asset.kind) : KIND_LABEL[issue.asset.kind] || issue.asset.kind) + (issue.asset.identifier ? ' · ' + issue.asset.identifier : ''),
      ISSUE_TEXT[issue.code] || issue.code, issue.message]
  }))));
  block.classList.add('issue-block');   // words, not figures: every column reads left to right
  return block;
}

function compareSettings() {
  const number = (id, fallback) => {
    const value = Number(document.getElementById(id).value);
    return Number.isFinite(value) && value > 0 ? value : fallback;
  };
  // seed 8 is the recommender's final contest (recommend/select.py: seed + 1): with one seed the comparison, the score
  // card and the answer at the top run on the same simulated markets and show the same percentages and dollars
  return { n_draws: Math.round(Math.min(500, Math.max(20, number('cmpDraws', 100)))), seed: 8 };
}

// What a verdict is called on the page. The server's "Keep" means keep the CURRENT portfolio; next to a proposal's
// name that reads as "keep this proposal", so the page says what to do with the proposal instead.
const VERDICT_WORDS = { 'Switch': 'Switch', 'Leans switch': 'Probably switch', 'Leans keep': 'Probably don’t switch',
  'Keep': 'Don’t switch', 'Needs cost basis': 'Needs cost basis' };
const verdictWord = verdict => VERDICT_WORDS[verdict] || verdict;
const VERDICT_CLASS = { 'Switch': 'switch', 'Leans switch': 'lean-switch', 'Leans keep': 'lean-keep', 'Keep': 'keep',
  'Needs cost basis': 'unsure' };
const percent = value => value === null || value === undefined ? '—' : Math.round(value * 100) + '%';

// After-tax comparison of every proposal with the current portfolio: a verdict on top of the ranking.
// Day 1: what moving from the current portfolio to each option costs on the first day (projections/new engine).
const DAY1_PARTS = [['exit_and_surrender', 'Exit & surrender'], ['purchase_fees', 'Purchase fees'],
  ['tax_capital_gains_tax', 'Capital gains tax'], ['tax_roth_conversion_tax', 'Roth conversion tax'],
  ['tax_distribution_tax', 'Distribution tax'], ['tax_early_withdrawal_penalty', 'Early-withdrawal penalty']];
const DAY1_STEPS = { sell: 'Sell', buy: 'Buy', roth_conversion: 'Roth conversion', move: 'Move between accounts', other_tax: 'Other tax' };
const accountLabel = text => String(text || '').toLowerCase().replace(/_/g, ' ');
// The projection's day-one notes in plain words (the same wording as the answer at the top; recommend/verdict.py).
const PLACES = { CONTRACT: 'the annuity', TAXABLE: 'the regular (taxable) account', TRAD_IRA: 'the IRA', ROTH_IRA: 'the Roth IRA' };
function plainDayOneNote(note) {
  let m = /^\$([\d,]+) of (\w+) money is not allocated by the PI and is held as cash/.exec(note);
  if (m) return '$' + m[1] + ' from ' + (PLACES[m[2]] || m[2]) + ' is not reinvested and would sit in cash.';
  m = /^(\w+): sale proceeds after costs cover ([\d.]+)% of the proposed purchases/.exec(note);
  if (m) {
    const place = PLACES[m[1]] || m[1];
    if (Number(m[2]) < 1) return 'A new holding is set to be held in ' + place + ', but nothing sold there pays for it, so it is not bought. '
      + 'Check the new holding’s account (for example, choose Non-qualified when it replaces an annuity held outside an IRA).';
    return 'Only ' + m[2] + '% of the new holdings in ' + place + ' can be paid for by what is sold there; each purchase is scaled down.';
  }
  m = /^(\w+): no cost basis given/.exec(note);
  if (m) return m[1] + ': no cost basis was entered, so the tax on selling it is taken as zero.';
  return note;
}

const backtestDayOneCost = {};  // option name -> the backtest's day-one cost (set by renderStrategies), to explain a gap with the simulation's
function renderDayOneCosts(comparison, payload, scenario) {
  const wrap = document.createElement('div');
  wrap.className = 'day1-costs';
  wrap.append(textBlock('h4', 'score-sub', 'What the switch costs on day one'));
  const startValue = (payload?.current_holdings || []).reduce((sum, h) => sum + (Number(h.current_market_value) || 0), 0);
  const blockFor = name => (comparison.plain[name]?.scenarios || []).find(block => block.name === scenario);
  const first = blockFor(comparison.options[0]);
  const rows = [];
  if (first) rows.push({ name: 'Current portfolio (no change)', charges: first.strategies.CI.day1_charges, notes: [] });
  comparison.options.forEach(name => {
    const block = blockFor(name);
    if (block) rows.push({ name, charges: block.strategies.PI.day1_charges, notes: block.strategies.PI.notes || [] });
  });
  if (!rows.length) {
    wrap.append(textBlock('p', 'result-note', 'No day-one costs were returned for this scenario.'));
    return wrap;
  }
  // only the kinds of cost that someone pays: six columns of $0 hide the one that matters
  const paid = DAY1_PARTS.filter(([key]) => rows.some(({ charges }) => Math.abs(charges[key] || 0) > 0.5));
  wrap.append(makeTable(['Option', ...paid.map(([, label]) => label), 'Total', 'Share of portfolio'],
    rows.map(({ name, charges }) => ({
      cells: [name, ...paid.map(([key]) => money(charges[key] || 0)), money(charges.total),
        startValue ? (100 * charges.total / startValue).toFixed(1) + '%' : '—']
    }))));
  rows.slice(1).forEach(({ name, charges, notes }) => {
    const items = charges.items || [];
    const details = document.createElement('details');
    details.className = 'score-details';
    details.append(textBlock('summary', '', name + ': each sale and purchase, ' + money(charges.total) + ' in total'));
    if (items.length) {
      details.append(makeTable(['Step', 'Account', 'Amount moved', 'Taxable gain / income', 'Fee or charge', 'Share of tax', 'Cost'],
        items.map(item => ({
          cells: [[DAY1_STEPS[item.step] || item.step, [/-new\d+$/.test(item.holding || '') ? 'new purchase' : /^cash_/.test(item.holding || '') ? 'cash left over' : item.holding, item.name && assetName(item.name)].filter(Boolean).join(' · ')],
            accountLabel(item.account).replace(' -> ', ' → '), money(item.amount), money(item.gain), money(item.charge), money(item.tax), money(item.total)],
          picked: item.total > 0.5
        }))));
    } else {
      details.append(textBlock('p', 'result-note', 'Nothing is sold or moved, so there is no day-one cost.'));
    }
    const list = document.createElement('ul');
    notes.forEach(text => list.append(textBlock('li', '', plainDayOneNote(text))));
    if (notes.length) details.append(list);
    wrap.append(details);
  });
  wrap.append(textBlock('p', 'result-note', 'The tax is the difference between the client’s first-year tax bill with the switch and without it'
    + (paid.length < DAY1_PARTS.length ? '. Kinds of cost that are $0 for every option are not shown' : '') + '.'));
  const differs = rows.slice(1).map(({ name, charges }) => [name, backtestDayOneCost[name], charges.total]).filter(([, past, here]) => past != null && Math.abs(past - here) > 1);
  if (differs.length) wrap.append(textBlock('p', 'result-note', 'The tiles at the top and the look-back section show ' + differs.map(([name, past]) => money(past) + ' for ' + name).join(', ')
    + '. They tax the sale on its own; this table also counts the rest of the year’s income (dividends, interest), which is the fuller figure.'));
  return wrap;
}

// The portfolio value by age on the scenario's steady-rate path, from the same after-tax engine as the verdict table
// (comparison.plain[option].scenarios[].strategies.{CI,PI}.yearly): growth to retirement, then spending and taxes.
function renderScenarioChart(comparison, payload, scenario) {
  const wrap = document.createElement('div');
  const blocks = comparison.options.map(name => [name, (comparison.plain[name]?.scenarios || []).find(block => block.name === scenario)]).filter(([, block]) => block);
  const path = strategy => {
    const yearly = (strategy && strategy.yearly) || [];
    return yearly.length ? [[yearly[0].age, yearly[0].wealth_start], ...yearly.map(row => [row.age + 1, row.wealth_end])] : [];
  };
  if (!blocks.length) return wrap;
  const current = path(blocks[0][1].strategies.CI);
  if (current.length < 2) return wrap;
  const colors = ['var(--series-1)', 'var(--series-2)', 'var(--series-3)', 'var(--series-4)'];
  const lines = [['Current portfolio', current], ...blocks.slice(0, 3).map(([name, block]) => [name, path(block.strategies.PI)])].filter(([, points]) => points.length === current.length);
  const short = blocks.map(([name, block]) => [name, block.strategies.PI.first_shortfall_age]);
  const currentShort = blocks[0][1].strategies.CI.first_shortfall_age;
  wrap.append(textBlock('h4', 'score-sub', 'Portfolio value by age, after spending, fees and taxes (' + scenario + ' market)'));
  wrap.append(Charts.line({
    xs: current.map(([age]) => age), xKind: 'number', yScale: 'linear', yZero: true, height: 280,
    xTick: age => 'Age ' + age, xLabel: age => 'Age ' + age, tableHeading: 'Age', tableStep: 5,
    yFormat: compactMoney, valueFormat: money, label: 'Portfolio value by age in the ' + scenario + ' market, current and proposals',
    series: lines.map(([name, points], index) => ({ id: 'scenario' + index, name, shortName: name, color: colors[index], values: points.map(([, value]) => value), endLabel: true }))
  }));
  const when = age => (age == null ? 'does not run short' : 'runs short at age ' + age);
  wrap.append(textBlock('p', 'chart-caption', 'One steady path at the ' + scenario + ' growth rate, in future dollars: it shows the shape (growth until retirement, then yearly spending), not the ups and downs. '
    + 'On this path the current portfolio ' + when(currentShort) + '; ' + short.map(([name, age]) => name + ' ' + when(age)).join('; ') + '. '
    + 'The percentages in the table above come from the simulated markets, which do include crashes.'));
  return wrap;
}

// Proposals the after-tax projection refused (server/compare_intake.py screen_payload: an IRA contribution over the
// limit, a Roth contribution above the income limit, ...). They are left out of this card; the others still run.
function refusedNote(result) {
  const refused = result && result.refused;
  if (!refused || !Object.keys(refused).length) return null;
  const box = document.createElement('div');
  box.className = 'refused-note';
  box.append(textBlock('p', 'plain-alert', Object.keys(refused).length === 1 ? 'One proposal was left out:' : 'These proposals were left out:'));
  const list = document.createElement('ul');
  Object.entries(refused).forEach(([name, why]) => list.append(textBlock('li', '', name + ': ' + why)));
  box.append(list);
  return box;
}

function renderComparison(comparison, payload) {
  // the simulation runs to the oldest evaluation age, and at least to 90 (projections/new/scenarios.py)
  const endAge = Math.max(90, ...((payload && payload.client.eval_ages) || []));
  const section = document.createElement('section');
  section.className = 'compare-card';
  section.append(textBlock('h3', 'compare-title', 'Is the client better off after switching? (after fees, costs and taxes)'));
  if (!comparison || comparison.error) {
    section.append(textBlock('p', 'result-note', 'The after-tax comparison could not run: ' + (comparison ? comparison.error : 'no result')));
    return section;
  }
  const leftOut = refusedNote(comparison);
  if (leftOut) section.append(leftOut);
  const verdictList = document.createElement('div');
  verdictList.className = 'verdict-list';
  comparison.options.forEach(name => {
    const overall = comparison.overall[name];
    const row = document.createElement('div');
    row.className = 'verdict-row';
    row.append(textBlock('span', 'cmp-badge ' + VERDICT_CLASS[overall.verdict], verdictWord(overall.verdict)), textBlock('b', '', name));
    row.append(textBlock('span', 'cmp-marks', 'In a ' + Object.entries(overall.by_scenario).map(([sc, v]) => sc.toLowerCase() + ' market: ' + verdictWord(v).toLowerCase()).join(' · ')));
    verdictList.append(row);
  });
  section.append(verdictList);
  const scenarios = Object.keys(comparison.ranking);
  const picker = document.createElement('label');
  picker.className = 'cmp-picker';
  picker.append('Market scenario ');
  const select = document.createElement('select');
  scenarios.forEach(name => select.append(new Option(name, name, false, name === 'Base')));
  picker.append(select);
  const detail = document.createElement('div');
  const draw = () => {
    const scenario = select.value, table = document.createElement('table');
    table.className = 'cmp-table';
    const head = table.createTHead().insertRow();
    ['#', 'Option', 'Verdict', 'Money lasts to ' + endAge, 'How often it is ahead of current', 'Middle difference (after tax)'].forEach(label => head.append(textBlock('th', '', label)));
    const body = table.createTBody(), notes = document.createElement('ul');
    comparison.ranking[scenario].table.forEach((row, index) => {
      const verdict = comparison.verdicts[scenario][row.name];
      const line = body.insertRow();
      [index + 1, row.name, verdict ? verdictWord(verdict.verdict) : 'Current', percent(row.prob_money_lasts), verdict ? percent(verdict.prob_ahead) : '—',
        verdict ? signedMoney(Math.round(verdict.typical_gain)) : '—'].forEach((value, column) => {
        const cell = line.insertCell();
        if (column === 2 && verdict) cell.append(textBlock('span', 'cmp-badge ' + VERDICT_CLASS[verdict.verdict], value));
        else cell.textContent = value;
      });
      if (verdict) notes.append(textBlock('li', '', row.name + ': ' + verdict.reasons.join(' ')));
    });
    detail.replaceChildren(table, notes, renderScenarioChart(comparison, payload, scenario), renderDayOneCosts(comparison, payload, scenario));
    Charts.redrawAll();
  };
  select.addEventListener('change', draw);
  draw();
  section.append(picker, detail);
  const first = comparison.monte_carlo[scenarios[0]];
  if (comparison.history && comparison.history.assets) {
    const method = document.createElement('details');
    method.className = 'score-details';
    method.append(textBlock('summary', '', 'How the simulations work, and the data behind each asset'), renderHistoryBasis(comparison.history, first.draws));
    section.append(method);
  } else {
    const settings = first.settings;
    section.append(textBlock('p', 'result-note', 'Ranked by how often the money lasts, then by profit. The current portfolio (no change) is in the list. '
      + first.draws + ' simulations; a bad year is a loss of ' + Math.round(-settings.bad_range[1] * 100) + '% to '
      + Math.round(-settings.bad_range[0] * 100) + '%, about one year in 6.6, and every equity asset has its bad years in the same years. '
      + 'Rates per scenario are the Bear, Base and Bull assumptions in the server. A missing cost basis is treated as no gain.'));
  }
  return section;
}

// What the Monte Carlo drew each asset from (comparison.history, server/history_mc.py): its data, its own spread, the mean used.
const HISTORY_NAMES = { EQUITY: 'Stocks, funds and ETFs', BOND: 'Bonds (price)', CASH: 'Cash', REAL_ESTATE: 'Real estate (REITs)', GOLD: 'Gold', CRYPTO: 'Crypto (class)' };
const historyName = key => HISTORY_NAMES[key] || (key.startsWith('STOCK:') ? key.slice(6) + ' (own prices)' : key.startsWith('CRYPTO:') ? key.slice(7) + ' (own prices)' : key);
function renderHistoryBasis(history, draws) {
  const box = document.createElement('div');
  box.append(textBlock('h4', 'score-sub', 'What the simulations are drawn from'));
  box.append(textBlock('p', 'result-note', draws + ' simulations per scenario. Each one is a run of real calendar years from ' + history.window[0] + ' to ' + history.window[1]
    + ', drawn in blocks of about ' + history.block_years + ' years, the same years for every asset, so crashes hit stocks, REITs, bonds and gold together as they did. '
    + 'Each asset keeps its own volatility, skew and worst years. Its average is its historical average, weighted by how precisely its history measures it '
    + '(a short history leans toward the scenario rate); Bear and Bull move that average by their distance from Base. '
    + 'Ranked by how often the money lasts, then by profit. A missing cost basis is treated as no gain.'));
  const basis = document.createElement('details');
  basis.className = 'score-details';
  basis.append(textBlock('summary', '', 'The history behind each asset (source, years, average, volatility, worst year)'));
  box.append(basis);
  basis.append(makeTable(['Asset', 'History', 'Average in the data', 'Average used (Base)', 'Volatility', 'Worst year', 'Years down 10%+', 'Skew'],
    Object.entries(history.assets).map(([key, a]) => ({
      cells: [historyName(key), [a.years + ' years, ' + a.from + ' to ' + a.to + (a.drawn_years && a.drawn_years < a.years ? '; drawn ' + a.drawn_from + ' to ' + a.drawn_to : ''), a.source],
        [percent1(a.history_mean), '±' + percent1(a.standard_error)], [percent1(a.mean_used), Math.round(a.weight_on_history * 100) + '% weight on history'],
        percent1(a.volatility), [percent1(a.worst_year), a.drawn_worst_year !== undefined && a.drawn_worst_year !== a.worst_year ? 'drawn years: ' + percent1(a.drawn_worst_year) : null],
        a.years_down_10pct + ' of ' + a.years, a.skew.toFixed(2)]
    }))));
  return box;
}

// Portfolio score card (POST /api/score_intake): a 0-100 score for the current portfolio and every option,
// built from a score for each holding. It is added beside the comparison and changes nothing in it.
const SCORE_PARTS = [['return', 'Return', 25], ['risk', 'Risk', 25], ['cost', 'Cost & tax', 15], ['access', 'Access to the money', 15],
  ['transition', 'Leave / enter', 10], ['concentration', 'Concentration', 10]];
const WHY_LINES = [
  ['market_difference_before_any_cost', 'Growth from the different holdings, before any cost'],
  ['fees_switch_cost_and_tax_paid_along_the_way', 'Fees, switching cost and tax paid over the years (a plus means less was paid)'],
  ['tax_owed_if_cashed_out', 'Tax due if everything were cashed out at the end (a plus means less is due)'],
  ['total', 'Total of the three lines: difference in after-tax wealth (average)']];
const WHY_MEMOS = [
  ['memo_switch_cost_paid_on_day_one', 'Exit charges and purchase fees on day one (tax on the sale is in the tax line)'],
  ['memo_extra_yearly_fees_paid', 'Extra yearly fees paid'],
  ['memo_extra_tax_paid', 'Extra tax paid']];
const oneDecimal = value => (value === null || value === undefined ? '—' : value.toFixed(1));

// What each part of a holding's score is, and the measured value behind it (for "did well on / did badly on").
const PART_FACTS = {
  return: ['Return', a => percent1(a.measures.gross_return) + ' a year before costs'],
  volatility: ['Volatility', a => percent1(a.measures.volatility) + ' a year'],
  drawdown: ['Worst fall', a => percent1(a.measures.worst_drawdown)],
  cost: ['Cost and tax', a => percent2(a.measures.yearly_cost_and_tax_drag) + ' a year'],
  access: ['Access to the money', a => a.measures.lock_up_years_left > 0 ? 'locked for ' + Math.round(a.measures.lock_up_years_left) + ' more years' : 'can be taken out any time'],
  transition: ['Cost to leave', a => percent1(a.measures.transition_cost) + ' of its value'],
  concentration: ['Concentration', a => a.measures.diversified_pool ? 'diversified fund' : percent1(a.measures.share_of_portfolio) + ' of the portfolio']
};
const percent1 = value => (value * 100).toFixed(1) + '%';
const percent2 = value => (value * 100).toFixed(2) + '%';
const describeParts = (a, parts) => parts.length
  ? parts.map(p => PART_FACTS[p.part][0] + ' ' + oneDecimal(p.points) + '/' + p.of + ' (' + PART_FACTS[p.part][1](a) + ')').join('; ')
  : '—';

// One drop-down box per holding: its rating, what it did well and badly on, and every measured parameter with its points.
let scoreTilt = 0;
function assetDropdown(a) {
  const box = document.createElement('details');
  box.className = 'asset-details';
  const head = document.createElement('summary');
  head.append(textBlock('span', 'asset-name', assetName(a.name)), textBlock('span', 'asset-meta', (a.new_purchase ? 'new purchase · ' : '') + a.account.toLowerCase().replace('_', ' ') + ' · ' + money(a.value) + ' · ' + percent(a.weight)),
    textBlock('span', 'asset-score asset-' + a.rating.toLowerCase(), a.rating + ' · ' + oneDecimal(a.score)));
  box.append(head);
  const list = (label, parts) => {
    const row = document.createElement('p');
    row.className = 'asset-line';
    row.append(textBlock('strong', '', label + ' '), parts.length ? parts.map(p => PART_FACTS[p.part][0] + ' ' + oneDecimal(p.points) + '/' + p.of
      + ' (' + PART_FACTS[p.part][1](a) + ')').join('; ') : 'nothing stands out');
    return row;
  };
  box.append(list('Did well on:', a.strengths), list('Did badly on:', a.weaknesses));
  const m = a.measures, d = a.dollars;
  const detail = {
    return: percent1(m.net_return) + ' a year after costs',
    volatility: percent1(m.volatility) + ' a year', drawdown: percent1(m.worst_drawdown) + ' worst fall',
    cost: percent2(m.yearly_cost_and_tax_drag) + ' a year (' + money(d.yearly_cost) + ' costs + ' + money(d.yearly_tax_drag) + ' tax)',
    access: m.lock_up_years_left > 0 ? 'locked for ' + Math.round(m.lock_up_years_left) + ' more years; taking it out early costs ' + percent1(m.charge_on_selling) : 'can be taken out any time, no penalty',
    transition: percent1(m.transition_cost) + ' of its value (' + money(d.cost_to_leave_or_enter) + '): ' + m.transition_is,
    concentration: m.diversified_pool ? 'diversified fund, not marked down' : percent1(m.share_of_portfolio) + ' of the portfolio'
  };
  // return and risk share 50 points, split by the client's risk tolerance (scoreTilt, set by renderScores)
  const maxima = { return: SCORE_PARTS[0][2] + scoreTilt, volatility: (25 - scoreTilt) / 2, drawdown: (25 - scoreTilt) / 2, cost: 15, access: 15, transition: 10, concentration: 10 };
  box.append(makeTable(['Parameter', 'Measured', 'Points'], ['return', 'volatility', 'drawdown', 'cost', 'access', 'transition', 'concentration'].map(key => ({
    cells: [PART_FACTS[key][0], detail[key], oneDecimal(a.points[key]) + ' / ' + (Number.isInteger(maxima[key]) ? maxima[key] : oneDecimal(maxima[key]))]
  }))));
  box.append(textBlock('p', 'result-note', 'Source of its price history: ' + a.source + '.'));
  return box;
}

function holdingDropdowns(assets) {
  const wrap = document.createElement('div');
  wrap.className = 'asset-list';
  assets.forEach(a => wrap.append(assetDropdown(a)));
  return wrap;
}

function renderScores(scores) {
  if (!scores) return document.createElement('div');
  const section = document.createElement('section');
  section.className = 'compare-card score-card';
  section.append(textBlock('h3', 'compare-title', 'Portfolio score (0 to 100)'));
  if (scores.error) {
    section.append(textBlock('p', 'result-note', 'The score could not run: ' + scores.error));
    return section;
  }
  const leftOut = refusedNote(scores);
  if (leftOut) section.append(leftOut);
  const rows = [['Current portfolio (no change)', scores.current, null], ...Object.entries(scores.options).map(([name, o]) => [name, o, o])];
  const byName = Object.fromEntries(rows.map(([name, o]) => [name, o]));
  section.append(textBlock('p', 'result-intro', 'One number per portfolio, to rank the options: half from how good each holding is, half from the simulation above. '
    + 'It is a summary, not the reason to switch; the dollars and the odds are in the sections above.'));
  section.append(makeTable(['#', 'Portfolio', 'Score', 'Range across test groups', 'Vs. current'],
    scores.ranking.map((name, index) => {
      const o = byName[name], opt = scores.options[name];
      return {
        picked: index === 0,
        cells: [index + 1, name, oneDecimal(o.score),
          oneDecimal(o.score_range[0]) + ' to ' + oneDecimal(o.score_range[1]),
          opt ? [(opt.points_above_current >= 0 ? '+' : '') + oneDecimal(opt.points_above_current),
            'higher in ' + opt.batches_better_than_current + ' of ' + opt.batches + ' test groups'] : '—']
      };
    })));
  scoreTilt = scores.settings.TOLERANCE_TILT * (scores.settings.risk_tolerance - 5) / 5;
  rows.forEach(([name, o, option]) => {
    const details = document.createElement('details');
    details.className = 'score-details';
    const d = o.simulation_detail, st = scores.settings;
    details.append(textBlock('summary', '', name + ': how its score of ' + oneDecimal(o.score) + ' is made up = ' + Math.round(st.ASSET_SHARE * 100) + '% holdings (' + oneDecimal(o.asset_part)
      + ') + ' + Math.round(st.SIMULATION_SHARE * 100) + '% simulation (' + oneDecimal(o.simulation_part) + ': lasting ' + percent(d.lasting) + ', spare income ' + percent(d.liquidity)
      + ', wealth ' + percent(d.wealth) + ')'));
    details.append(holdingDropdowns(o.assets));
    if (option) {
      details.append(textBlock('h4', 'score-sub', 'Where the difference from the current portfolio comes from (dollars at the last age, average)'));
      const list = document.createElement('ul');
      WHY_LINES.forEach(([key, label]) => list.append(textBlock('li', key === 'total' ? 'score-total' : '', label + ': ' + signedMoney(option.why[key]))));
      list.append(textBlock('li', '', 'In poor markets (the worst 1 in 10) the difference is ' + signedMoney(option.why.bad_run_total_10th_percentile)));
      WHY_MEMOS.forEach(([key, label]) => list.append(textBlock('li', 'score-memo', label + ': ' + money(option.why[key]) + ' (already counted above)')));
      details.append(list);
    }
    section.append(details);
  });
  const st = scores.settings, tol = st.risk_tolerance, tilt = st.TOLERANCE_TILT * (tol - 5) / 5;
  section.append(textBlock('p', 'result-note', 'Open a holding to see how it was rated: Strong (70 or more), Fair, or Weak (under 50). Each holding gets points out of 100 in six parts:'));
  const partList = document.createElement('ul');
  partList.className = 'score-facts';
  [['Return (' + Math.round(25 + tilt) + ' points)', 'how much it has grown per year, after its costs.'],
    ['Risk (' + Math.round(25 - tilt) + ' points)', 'how much its value swings from year to year, and its worst fall. The split between return and risk follows the client\'s risk tolerance (' + tol + '/10).'],
    ['Cost and tax (15)', 'what it costs to hold each year: fees plus tax on the income it pays.'],
    ['Access to the money (15)', 'whether the money can be taken out when needed. Full points if it can be sold any time; fewer points for every year it is still locked (an annuity in its surrender period, a CD before maturity).'],
    ['Cost to leave (10)', 'what would be lost by selling it today: surrender charges plus tax on the gain.'],
    ['Concentration (10)', 'whether too much of the portfolio sits in one single stock or coin. Funds and indexes are not marked down.']
  ].forEach(([name, what]) => partList.append(textBlock('li', '', name + ': ' + what)));
  section.append(partList);
  section.append(textBlock('p', 'result-note', 'The portfolio score is half holdings and half simulation. Holdings: the average of the holding scores, weighted by dollar value. Simulation ('
    + scores.draws + ' simulated markets): ' + Math.round(st.LASTING_SHARE * 100) + '% for how long the money lasts, ' + Math.round(st.LIQUIDITY_SHARE * 100)
    + '% for spare income at retirement, ' + Math.round(st.WEALTH_SHARE * 100) + '% for after-tax wealth at the last age. A plan whose money runs out loses those points. '
    + 'The steady range is the lowest and highest score when the simulations are split into groups. Holdings marked "assumed" have no saved prices, so their risk is the average for their type. '
    + 'The point weights are our choices, not facts.'));
  return section;
}

// Will the money last card (POST /api/withdrawal_intake): how often it lasts, the spending it can sustain, the
// withdrawal rate that means, the extra capital that would do instead, and why it runs out.
// how the yearly spending was set (server/compare_intake.py: entered, else 80% of salary, else the withdrawal rate)
const SPENDING_RULE = {
  entered: 'Spending is the dollar amount entered, raised with inflation each year.',
  salary: 'No spending was entered, so 80% of current earned income is used (a common rule of thumb), raised with inflation each year.',
  rate: 'Spending was entered as a percentage: that rate times the portfolio’s value at the start of retirement (at average returns), then raised with inflation each year.'
};
// Money comes out in this order (projections/new/assets.py withdrawal_order): taxable accounts, then tax-deferred
// (traditional IRAs and non-qualified annuities), then Roth; inside each: cash, the overweight side of the stock/bond
// mix against the age target, the underweight side, annuities last. RMDs are taken first wherever they apply.
const WITHDRAWAL_ORDER_NOTE = 'Order money is taken in: taxable accounts first, then traditional IRAs and annuities, then Roth. Inside each account: cash first, then whichever of stocks or bonds is above its target for the client\'s age, annuities last. '
  + 'Required minimum distributions always come first. The "IRA first" what-if instead fills the chosen tax bracket from the IRA each year, so low brackets are not wasted before those required withdrawals begin.';

function renderWithdrawal(out) {
  const section = document.createElement('section');
  if (!out || out.status === 'none') return section;   // nothing to project (the client is already at the last age)
  section.className = 'compare-card withdrawal-card';
  section.append(textBlock('h3', 'compare-title', 'Will the money last, and how much can safely be spent?'));
  if (out.error) {
    section.append(textBlock('p', 'result-note', 'The spending check could not run: ' + out.error));
    return section;
  }
  const leftOut = refusedNote(out);
  if (leftOut) section.append(leftOut);
  const pct1 = value => (value === null || value === undefined ? '—' : (value * 100).toFixed(1) + '%');
  if (out.suggestion) section.append(textBlock('p', 'withdrawal-suggestion', out.suggestion));
  section.append(textBlock('p', 'result-note', SPENDING_RULE[out.spending_rule] || SPENDING_RULE.entered));
  if (out.strategy_notes && out.strategy_notes.length) {
    section.append(textBlock('h4', 'strategy-title', 'What if the money were taken out differently? (current portfolio)'));
    const list = document.createElement('ul');
    list.className = 'score-facts strategy-notes';
    out.strategy_notes.forEach(text => list.append(textBlock('li', '', text)));
    section.append(list);
  }
  // the planned spending is the same in every row, so it is said once here instead of in a column
  const safeOdds = Math.round(out.target * 10) + ' of 10';
  const planned = out.portfolios[0] && out.portfolios[0].need_today;
  section.append(textBlock('p', 'result-note', (planned != null ? 'Planned spending: ' + money(planned) + ' a year in today’s dollars, the same for every row. ' : '')
    + '“Safe spending” is the most that can be spent each year with the money still reaching age ' + out.last_age + ' in ' + safeOdds
    + ' simulated markets. Rows that start “Current portfolio: what if” are the current holdings with one change to how the money is taken out.'));
  section.append(makeTable(['Portfolio', 'Chance the money lasts to ' + out.last_age, 'Runs out at (average returns)', 'Share of the portfolio taken at ' + out.retirement_age,
    'Safe spending / year (lasts in ' + safeOdds + ')', 'Change from the plan', 'Safe share to take', 'Or keep the plan and add this much now'],
    out.portfolios.map(r => ({
      picked: r.name === out.best,
      cells: [r.name, [percent(r.prob_money_lasts), r.average_failure_age === null ? null : 'runs out at ' + oneDecimal(r.average_failure_age) + ' on average'],
        r.base_runs_out_at === null ? 'lasts' : r.base_runs_out_at + ' (' + r.base_years_short + ' years short)',
        pct1(r.withdrawal_rate_now), money(r.sustainable_need_today),
        [signedMoney(r.spending_change), r.spending_change_share === null ? null : (r.spending_change_share >= 0 ? '+' : '') + Math.round(r.spending_change_share * 100) + '%'],
        pct1(r.sustainable_withdrawal_rate),
        r.extra_capital_needed === null ? 'no amount is enough'
          : r.extra_capital_needed > 0 ? [money(r.extra_capital_needed), r.capital_multiple > 4 ? Math.round(r.capital_multiple - 1) + 'x today’s portfolio' : null]
            : 'none needed']
    }))));
  out.portfolios.forEach(r => {
    const details = document.createElement('details');
    details.className = 'score-details';
    details.open = r.name === out.portfolios[0].name;
    details.append(textBlock('summary', '', r.name + ': ' + (r.prob_money_lasts >= r.target ? 'the money lasts' : 'why the money runs out')));
    const list = document.createElement('ul');
    list.className = 'score-facts';
    r.why.forEach(text => list.append(textBlock('li', '', text)));
    details.append(list);
    section.append(details);
  });
  section.append(textBlock('p', 'result-note', out.note + ' The safe share is worked out for this client and this portfolio; the well-known 4% rule is a general average and is not used. ' + WITHDRAWAL_ORDER_NOTE));
  return section;
}

// Roth conversion card (POST /api/roth_intake): converting the traditional IRA all at once, or over the years inside
// one federal bracket, against keeping it. Shown only when a current holding is in a traditional IRA.
function renderRoth(out) {
  const section = document.createElement('section');
  if (!out || out.status === 'none') return section;
  section.className = 'compare-card roth-card';
  section.append(textBlock('h3', 'compare-title', 'Roth conversion: everything now, or a bracket at a time?'));
  if (out.error) {
    section.append(textBlock('p', 'result-note', 'The Roth comparison could not run: ' + out.error));
    return section;
  }
  section.append(textBlock('p', 'roth-verdict roth-' + (out.winner ? 'convert' : 'keep'), out.winner ? 'Convert: ' + out.winner.toLowerCase() : out.verdict));
  const list = document.createElement('ul');
  list.className = 'score-facts';
  // the server writes "200,000 dollars"; the page writes $200,000 everywhere else
  const asDollars = text => text.replace(/([+\-−]?)(\d[\d,]*(?:\.\d+)?) dollars/g, (all, sign, n) => (sign === '-' ? '−' : sign) + '$' + n)
    .replace(/(^|\s)1 holding\(s\)/g, '$11 holding').replace(/holding\(s\)/g, 'holdings');
  out.reasons.forEach(text => list.append(textBlock('li', '', asDollars(text))));
  section.append(list);
  section.append(makeTable(['Plan', 'Years converting', 'Tax in year 1', 'Conversion tax in all', 'Lifetime taxes vs. no conversion',
    'After tax at ' + out.last_age + ' vs. no conversion (Base)', 'Ahead of no conversion', 'Median difference at ' + out.last_age, 'Bad run (10th percentile)', 'Money lasts'],
    out.plans.map(p => ({
      picked: p.name === out.winner,
      cells: [p.name, p.years_converting + (p.finished ? '' : ' (not finished by ' + out.last_age + ')'), money(p.tax_now), money(p.conversion_tax_total),
        signedMoney(p.lifetime_taxes_change), signedMoney(p.after_tax_wealth_change), percent(p.prob_ahead), signedMoney(p.median_change),
        signedMoney(p.bad_run_change), percent(p.prob_money_lasts)]
    }))));
  const show = out.plans.find(p => p.name === out.winner) || out.plans[1];
  if (show && show.schedule.length) {
    const details = document.createElement('details');
    details.className = 'score-details';
    details.append(textBlock('summary', '', 'Year by year: ' + show.name.toLowerCase() + ' (Base scenario, first ' + show.schedule.length + ' years)'));
    details.append(makeTable(['Age', 'Converted', 'Conversion tax that year'],
      show.schedule.map(r => ({ cells: [r.age, money(r.converted), money(r.tax)] }))));
    section.append(details);
  }
  const tops = Object.entries(out.bracket_tops_this_year).filter(([, top]) => Number.isFinite(top)).map(([rate, top]) => rate + ' up to ' + money(top)).join(', ');
  section.append(textBlock('p', 'result-note', 'Top of each federal bracket this year for ' + out.filing_status + ' filers, in taxable income after the deduction: ' + tops
    + '. "Fill the bracket" converts each year only as much as fits under that top after the year\'s other income (salary, pension, taxable Social Security, the RMD once it starts), '
    + 'so the conversion is never taxed above that rate. "Everything now" converts the whole balance in year 1, whatever brackets it climbs into. Tax is paid from cash flow and taxable holdings first. '
    + 'Compared on ' + out.draws + ' simulations drawn from real history and on the Bear, Base and Bull paths; the current portfolio keeps the traditional IRA and takes RMDs from it. '
    + 'The best plan must be ahead in at least 65% of simulations and make the money last at least as often. Annuities inside an IRA are left out. Not tax advice.'));
  return section;
}

// The one lead verdict (from POST /api/recommend_intake: rec.lead): a headline, a confidence, and the three checks behind it.
const CHECK_MARK = { supports: '✓', against: '✗', unclear: '~', unavailable: '–' };
// The plain-language answer at the top of the results (rec.plain from POST /api/recommend_intake): what we suggest
// and why in dollars, each entered proposal against keeping, whether the money lasts, and problems to fix.
function renderPlainSummary(rec) {
  const plain = rec && rec.plain;
  if (!plain || plain.error) return renderLeadVerdict(rec);
  const card = document.createElement('section');
  card.className = 'lead-card plain-card' + (plain.warnings.length ? ' plain-warn' : '');
  if (plain.suggested_name) card.dataset.suggested = plain.suggested_name;  // ui.js renderScore shows its backtest row
  card.append(textBlock('p', 'lead-kicker', 'Our answer'), textBlock('h2', 'lead-headline', plain.headline));
  setText('resultsHeadline', plain.headline + '.');
  const list = (items, className = '') => {
    const ul = document.createElement('ul');
    if (className) ul.className = className;
    items.forEach(text => ul.append(textBlock('li', '', text)));
    return ul;
  };
  card.append(list(plain.why, 'plain-why'));
  if (plain.changes.length) {
    card.append(textBlock('h3', 'plain-sub', 'What changes'), list(plain.changes));
    if (plain.suggested_option) {
      const add = document.createElement('button');
      add.type = 'button';
      add.className = 'btn line';
      add.textContent = 'Add this as a proposal';
      add.addEventListener('click', () => addSuggestedProposal(plain.suggested_option, add));
      card.append(add);
    }
  }
  if (plain.warnings.length) card.append(textBlock('h3', 'plain-sub plain-alert', 'Check before acting'), list(plain.warnings));
  if (plain.proposals.length) {
    card.append(textBlock('h3', 'plain-sub', plain.proposals.length === 1 ? 'The proposal you entered' : 'The proposals you entered'));
    plain.proposals.forEach(item => {
      const row = document.createElement('div');
      row.className = 'plain-proposal';
      const head = document.createElement('p');
      head.append(textBlock('strong', '', item.name + ': '), textBlock('span', 'plain-verdict', item.verdict + '. '), item.text);
      row.append(head);
      if (item.warnings.length) row.append(list(item.warnings, 'plain-warnings'));
      card.append(row);
    });
  }
  const lasts = plain.money_lasts;
  if (lasts) {
    card.append(textBlock('h3', 'plain-sub', 'Will the money last?'));
    const answer = document.createElement('p');
    answer.append(textBlock('strong', '', lasts.answer + '. '), lasts.text);
    card.append(answer);
    if (lasts.note) card.append(textBlock('p', 'result-note', lasts.note));
  }
  if (plain.mix) card.append(textBlock('h3', 'plain-sub', 'Is the stock and bond mix right for the client’s age?'), textBlock('p', '', plain.mix));
  if (plain.alternatives.length) card.append(textBlock('h3', 'plain-sub', 'Other options'), list(plain.alternatives));
  card.append(textBlock('p', 'result-note', 'How this was tested: ' + (plain.draws ? plain.draws + ' simulated markets' : 'many simulated markets')
    + ', each a different run of real market history with random crash years. Amounts are averages across them, after fees, '
    + 'switching costs and taxes, in today’s money. Evidence, not a guarantee. Full details are below.'));
  return card;
}

function renderLeadVerdict(rec) {
  if (!rec || rec.error || !rec.lead) {
    setText('resultsHeadline', rec && rec.error ? 'No verdict: the recommendation could not run. ' + rec.error : 'No verdict: add a proposal or let the tool look for one.');
    return document.createElement('div');
  }
  const lead = rec.lead;
  setText('resultsHeadline', lead.headline + ' (' + lead.confidence.toLowerCase() + ' confidence)');
  const banner = document.createElement('section');
  banner.className = 'lead-card lead-' + lead.verdict.toLowerCase();
  if (rec.winner && rec.winner_is_advisor_option) banner.dataset.suggested = rec.winner;  // ui.js renderScore
  const top = document.createElement('div');
  top.className = 'lead-top';
  top.append(textBlock('h2', 'lead-headline', lead.headline), textBlock('span', 'lead-confidence lead-conf-' + lead.confidence.toLowerCase(), lead.confidence + ' confidence'));
  banner.append(textBlock('p', 'lead-kicker', 'Verdict'), top, textBlock('p', 'lead-reason', lead.reason));
  const list = document.createElement('ul');
  list.className = 'lead-checks';
  lead.checks.forEach(check => {
    const item = document.createElement('li');
    item.className = 'lead-check lead-check-' + check.status;
    item.append(textBlock('span', 'lead-mark', CHECK_MARK[check.status]), textBlock('strong', '', check.name + ' '), check.detail);
    list.append(item);
  });
  banner.append(list, textBlock('p', 'result-note', lead.note + ' The sections below are the evidence behind this verdict.'));
  return banner;
}

// Recommended portfolio card (POST /api/recommend_intake): the best portfolio by score, the advisor's options and
// generated moves compared, the winner as a proposed option for the form, and its history backtest.
const yearsLabel = value => (value === null || value === undefined ? '—' : value >= 99 ? 'never' : oneDecimal(value) + ' years');
const cagr = value => (value === null || value === undefined ? '—' : (value * 100).toFixed(1) + '%');

function recommendedBacktest(backtest) {
  const box = document.createElement('div');
  box.append(textBlock('h4', 'score-sub', 'How the recommended portfolio did on real history'));
  if (!backtest) return box;
  if (backtest.unavailable || backtest.status !== 'ok') {
    const why = backtest.unavailable || (backtest.holdings || []).map(h => h.message).filter(Boolean).join(' ') || 'history is missing for a holding';
    box.append(textBlock('p', 'result-note', 'The history backtest could not run: ' + why));
    return box;
  }
  const rows = backtest.decisions.filter(d => d.transition_action !== 'RET_AS_IS');
  if (!rows.length) { box.append(textBlock('p', 'result-note', 'No holding changes, so there is nothing to replay.')); return box; }
  box.append(makeTable(['Holding changed', 'Approved on history', 'Why', 'Up-front cost', 'Pays back after', 'Current vs recommended (yearly return, whole replay)', 'Replay'],
    rows.map(d => ({ cells: [d.sleeve_id, d.approve_sleeve ? 'Yes' : 'No', reasonText(d.reason), money(d.upfront_friction),
      d.upfront_friction < 0.005 && d.breakeven_years < 0.05 ? 'no cost to pay back' : yearsLabel(d.breakeven_years),
      cagr(d.ci_observed_net_cagr) + ' vs ' + cagr(d.pi_observed_net_cagr), d.start_date + ' to ' + d.end_date] }))));
  const d = rows[0];
  box.append(makeTable(['Window', 'Current', 'Recommended'], [['1 year', 'cagr_1y'], ['3 years', 'cagr_3y'], ['5 years', 'cagr_5y'], ['10 years', 'cagr_10y']]
    .map(([label, key]) => ({ cells: [label, cagr(d['ci_' + key]), cagr(d['pi_' + key])] }))));
  box.append(textBlock('p', 'result-note', 'Yearly return of the first changed holding over each recent window, before the client\'s tax and spending. '
    + 'A window shows a dash when the shared history is shorter. Past results are evidence, not a guarantee.'));
  return box;
}

// Suggested proposals (rec.suggestions from POST /api/recommend_intake): for each goal (most money, safest income,
// lowest tax, lowest cost, best score) the best portfolio found, built from the current holdings, the generated moves
// and the advisor's own proposals; shown beside the current portfolio and the advisor's proposals.
function addSuggestedProposal(option, button) {
  showProposed();
  const panel = createOption(option.option_name);
  const percentText = value => (value === null || value === undefined ? undefined : String(Math.round(value * 1e8) / 1e6));
  option.holdings.forEach(row => addProposed(rowsOf(panel), {
    ...row, replaces: row.replaces || '', asset_class: assetCode(row.asset_class), ticker: row.ticker || '',
    advisory_fee: percentText(row.advisory_fee), expense_ratio: percentText(row.expense_ratio),
    exit_surrender_pct: percentText(row.exit_surrender_pct),
    roth_conversion_bracket: rothCode(row.roth_conversion_bracket ?? row.roth_conversion)   // the server sends {years, bracket}
  }));
  syncProposed();  // every holding the suggestion leaves alone is kept as it is
  renderTabs();
  changed();
  if (button) { button.disabled = true; button.textContent = 'Added as a proposal'; }
  panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function renderSuggestions(sug) {
  const box = document.createElement('div');
  box.className = 'suggestions';
  box.append(textBlock('h4', 'score-sub', 'Best portfolio for each goal'));
  if (!sug) return box;
  if (sug.error) {
    box.append(textBlock('p', 'result-note', 'The suggested proposals could not be worked out: ' + sug.error));
    return box;
  }
  if (!sug.table.length) {
    box.append(textBlock('p', 'result-note', sug.note || 'Nothing to suggest for this portfolio.'));
    return box;
  }
  // one line per goal: which portfolio is best at it, and how "best" is judged
  const winnerOf = goal => (sug.table.find(row => row.kind !== 'current' && row.goals.includes(goal)) || {}).name;
  box.append(makeTable(['Goal', 'Best portfolio for it', 'How it is judged'], sug.goals.map(goal => ({
    cells: [goal.title, winnerOf(goal.goal) || 'Current portfolio (nothing tried is better)', goal.means.charAt(0).toUpperCase() + goal.means.slice(1)]
  }))));
  const titles = Object.fromEntries(sug.goals.map(goal => [goal.goal, goal.title]));
  box.append(makeTable(['Portfolio', 'Best for', 'Money lasts', 'After-tax wealth vs current', 'Tax vs current',
    'Fees and switch costs vs current', 'Overall rating (0\u2013100)'], sug.table.map(row => {
    const m = row.metrics;
    return {
      picked: row.kind === 'suggested',
      cells: [[row.name, row.kind === 'current' ? 'today' : row.kind === 'advisor' ? 'advisor’s proposal' : 'suggested'],
        row.goals.map(goal => titles[goal]).join(', ') || '—', percent(m.prob_money_lasts),
        [signedMoney(m.wealth_vs_current), 'bad case (10th pct.) ' + money(m.p10_after_tax_wealth)],
        signedMoney(m.tax_vs_current),
        [signedMoney(m.costs_vs_current), 'fees ' + percent2(m.yearly_fee_rate) + ' a year' + (m.day1_cost ? ', day 1: ' + money(m.day1_cost) : '')],
        oneDecimal(m.score)]
    };
  })));
  sug.suggestions.filter(item => item.option).forEach(item => {
    const details = document.createElement('details');
    details.className = 'score-details';
    details.append(textBlock('summary', '', item.title));
    const list = document.createElement('ul');
    item.changes.forEach(text => list.append(textBlock('li', '', text)));
    details.append(list, textBlock('p', 'result-note', 'Every other holding stays as it is. Built from: '
      + item.from.map(source => source === 'generated' ? 'low-cost index moves' : source).join(', ') + '.'));
    const add = document.createElement('button');
    add.type = 'button';
    add.className = 'btn line';
    add.textContent = 'Add as a proposal';
    add.addEventListener('click', () => addSuggestedProposal(item.option, add));
    details.append(add);
    box.append(details);
  });
  box.append(textBlock('p', 'result-note', 'Wealth and tax are averages over ' + sug.draws + ' simulations at the last evaluation age, '
    + 'after fees, switch costs and taxes, against the current portfolio. Fees and switch costs are the day-1 charges plus the '
    + 'yearly fee rate on today’s money to that age. A negative tax or cost figure is a saving. '
    + 'Every suggestion except the safest income keeps the money lasting at least as often as today’s. '
    + 'Adding one creates a new proposal tab; run the analysis again to backtest it.'));
  return box;
}

function renderRecommendation(rec) {
  if (!rec) return document.createElement('div');
  const section = document.createElement('section');
  section.className = 'compare-card score-card recommend-card';
  section.append(textBlock('h3', 'compare-title', 'Recommended portfolio'));
  if (rec.error) {
    section.append(textBlock('p', 'result-note', 'The recommendation could not run: ' + rec.error));
    return section;
  }
  const leftOut = refusedNote(rec);
  if (leftOut) section.append(leftOut);
  const switching = rec.verdict === 'Switch';
  section.append(textBlock('p', 'result-note', 'The recommendation behind the verdict at the top of the results.'));
  if (rec.suggested_option) {
    const box = document.createElement('div');
    box.className = 'suggested-box';
    box.append(textBlock('p', 'suggested-note', 'No proposal was given, so the tool suggested one: ' + rec.suggested_option.option_name + '. '
      + (rec.suggested_is_recommended ? 'It beats keeping the current portfolio, and the comparison, score and replay below use it as the proposal.'
        : 'It is the best change tried, but it does not beat keeping the current portfolio; the comparison, score and replay below use it as the proposal so you can see why.')));
    const adopt = document.createElement('button');
    adopt.type = 'button';
    adopt.className = 'adopt-suggestion btn line';
    adopt.textContent = 'Add this proposal to the form';
    adopt.addEventListener('click', () => adoptSuggestion(rec.suggested_option));
    box.append(adopt);
    section.append(box);
  }
  const reasons = document.createElement('ul');
  rec.reasons.forEach(text => reasons.append(textBlock('li', '', text)));
  section.append(reasons);
  if (switching && rec.winner_moves.length) {
    section.append(textBlock('h4', 'score-sub', 'What changes'));
    const list = document.createElement('ul');
    rec.winner_moves.forEach(text => list.append(textBlock('li', '', text)));
    section.append(list);
  }
  if (rec.candidates.length) {
    const tried = document.createElement('details');
    tried.className = 'score-details';
    tried.append(textBlock('summary', '', 'Everything tried, best first (' + rec.candidates.length + (rec.candidates.length === 1 ? ' portfolio)' : ' portfolios)')));
    section.append(tried);
    tried.append(makeTable(['Portfolio', 'From', 'After tax at the last age vs. current (average)', 'Bad run (worst 1 in 10)', 'Score', 'Vs. current', 'Money lasts', 'Lasts as often as today?'],
      rec.candidates.map(c => ({
        picked: switching && c.name === rec.winner,
        cells: [[c.name, c.moves.join(' · ') || null], c.source === 'advisor' ? 'advisor' : 'generated',
          c.after_tax_gain === undefined ? '—' : signedMoney(c.after_tax_gain), c.bad_run_gain === undefined ? '—' : signedMoney(c.bad_run_gain),
          oneDecimal(c.score),
          (c.points_above_current >= 0 ? '+' : '') + oneDecimal(c.points_above_current),
          percent(c.prob_money_lasts), c.eligible ? 'yes' : 'no']
      }))));
  }
  if (rec.suggestions) section.append(renderSuggestions(rec.suggestions));
  if (switching && rec.winner_option) {
    const details = document.createElement('details');
    details.className = 'score-details';
    details.append(textBlock('summary', '', 'Proposed holdings in the form\'s format (add to proposed_options)'));
    const pre = document.createElement('pre');
    pre.className = 'json-block';
    pre.textContent = JSON.stringify(rec.winner_option, null, 2);
    details.append(pre);
    section.append(details);
    section.append(recommendedBacktest(rec.backtest));
  }
  section.append(textBlock('p', 'result-note', 'The overall rating (0 to 100) is half how good each holding is (return, risk, fees, taxes, '
    + 'how easy it is to sell) and half the simulations: how often the money lasts, the income margin and the after-tax wealth at the last age. '
    + 'A change is suggested only if it leaves more after-tax money at the last age on average (at least ' + money(rec.rule.min_money_gain)
    + ' and ' + Math.round(rec.rule.min_money_gain_share * 100) + '% of the current portfolio\'s), does not lower the rating, comes out ahead in '
    + rec.rule.min_batch_wins + ' of 5 groups of tests, and does not make the money run out more often. '
    + 'Our own changes only move money into low-cost index funds (a cheaper copy, trimming a big holding, a stock/bond mix for your age) '
    + 'or convert a traditional IRA to a Roth over the years. The limits are choices (recommend/config.py), not facts.'));
  return section;
}

// --- switch backtest start (POST /api/switch_backtest: the CI -> PI switch replayed on real history)
const SWITCH_SIDES = [['ci', 'CI'], ['pi', 'PI']];
const signedMoney = value => (value >= 0.5 ? '+' : '') + money(value);

function switchSummaryTable(section, unit) {
  const s = section.summary;
  return makeTable(['Portfolio', 'Value', 'After tax (if cashed out)', 'Yearly return', 'Worst fall', 'Worst ' + unit],
    SWITCH_SIDES.map(([, key]) => ({
      picked: key === 'PI' ? s.PI.after_tax > s.CI.after_tax : s.CI.after_tax >= s.PI.after_tax,
      cells: [STRATEGY[key].name, money(s[key].value), money(s[key].after_tax), pct(s[key].cagr), pct(s[key].max_drawdown), pct(s[key].worst_period)]
    })));
}

function switchChart(section, monthly) {
  const xs = section.rows.map(row => toMs(row.date));
  return Charts.line({
    xs, xKind: 'date', yZero: false, height: 240, tableStep: monthly ? 12 : 1,
    xLabel: ms => monthly ? monthYear(ms) : String(new Date(ms).getUTCFullYear()),
    tableHeading: monthly ? 'Month end' : 'Year end',
    label: 'After-tax value of the current portfolio and the proposal', yFormat: compactMoney, valueFormat: money,
    series: SWITCH_SIDES.map(([side, key]) => ({
      id: key, name: STRATEGY[key].name + ' after tax', shortName: STRATEGY[key].shortName, color: STRATEGY[key].color,
      values: section.rows.map(row => row[side + '_after_tax']), endLabel: true
    }))
  });
}

function switchHoldingsTable(option) {
  const rows = [['Current', option.current], ['After day 1', option.proposed]].flatMap(([side, list]) => list.map(h => {
    const name = assetName(h.name);  // a holding without a ticker is named by its asset class code
    const isNew = /-new\d+$/.test(h.id);        // new purchases get an internal id; show "new purchase" instead
    return { cells: [side, [name, isNew ? 'new purchase' : h.id], accountLabel(h.account), money(h.value), h.source] };
  }));
  return makeTable(['Portfolio', 'Holding', 'Account', 'Value', 'Grows with'], rows);
}

function renderTbillModel(model) {
  const block = document.createElement('div');
  block.append(textBlock('h4', 'chart-title', 'T-bill projection model check'));
  if (model.unavailable) {
    block.append(textBlock('p', 'result-note', model.unavailable));
    return block;
  }
  block.append(textBlock('p', 'chart-caption', 'The T-bill model was fitted only on yields known up to ' + model.fitted_to + ' (long-run mean '
    + pct(model.long_run_mean) + ', persistence ' + model.persistence.toFixed(2) + '), then compared with the yields that followed. Average miss: '
    + pct(model.error.mean_absolute) + ' a year.'));
  const fixedIds = Object.keys(model.years[0].fixed);
  block.append(makeTable(['Year', 'Actual yield', 'Model', ...fixedIds.map(id => 'Fixed rate · ' + id)],
    model.years.map(row => ({ cells: [String(row.year), pct(row.actual), pct(row.model), ...fixedIds.map(id => pct(row.fixed[id]))] }))));
  block.append(makeTable(['Rate path', '$1 grows to', 'A year'],
    model.growth.map(g => ({ cells: [g.name, '$' + g.growth.toFixed(3), pct(g.annual)] }))));
  return block;
}

// Charts of a block go into one collapsed fold, so the table leads and the charts are a click away.
function chartFold(block) {
  let fold = block.querySelector(':scope > details.chart-fold');
  if (!fold) {
    fold = document.createElement('details');
    fold.className = 'chart-fold score-details';
    fold.append(textBlock('summary', '', 'Charts'));
    block.append(fold);
  }
  return fold;
}

function renderSwitchBacktest(panel, result, state) {
  panel.replaceChildren();
  const block = document.createElement('div');
  block.className = 'result-block switch-backtest';
  panel.append(block);
  block.append(textBlock('h3', '', 'Switch backtest: the move made on a past date, replayed on real history'));
  if (!result) {
    block.append(textBlock('p', 'result-note', 'Replaying the switch on fund, index and T-bill history…'));
    return;
  }
  if (result.error) {
    block.append(textBlock('p', 'result-note', 'The switch backtest could not run: ' + result.error));
    return;
  }
  const leftOut = refusedNote(result);
  if (leftOut) block.append(leftOut);
  if (!result.options.length) {
    block.append(textBlock('p', 'result-note', 'Add a proposal to replay the switch.'));
    return;
  }
  const options = result.options;
  const index = Math.min(state.switchOption || 0, options.length - 1);
  const option = options[index];
  if (options.length > 1) {
    const controls = document.createElement('div');
    controls.className = 'chart-controls';
    const label = document.createElement('label');
    label.append('Proposal ');
    const select = document.createElement('select');
    options.forEach((item, i) => select.add(new Option(item.name, String(i))));
    select.value = String(index);
    select.addEventListener('change', () => {
      state.switchOption = Number(select.value);
      renderSwitchBacktest(panel, result, state);
      panel.querySelector('select')?.focus({ preventScroll: true });
      Charts.redrawAll();
    });
    label.append(select);
    controls.append(label);
    block.append(controls);
  }

  block.append(textBlock('p', 'chart-caption', 'Switch made on ' + result.start + ' and followed to ' + result.end
    + '. Day-1 costs: exit and surrender ' + money(option.day1_costs.exit_and_surrender) + ', purchase fees '
    + money(option.day1_costs.purchase_fees) + ', tax ' + money(option.day1_costs.tax) + ' (paid from the portfolio). '
    + 'Holdings without a history grow at the ' + result.scenario + ' scenario rate. After-tax values assume income tax of '
    + Math.round(result.income_tax * 100) + '% and capital-gains tax of ' + Math.round(result.gain_tax * 100) + '% when cashed out.'));
  block.append(switchHoldingsTable(option));
  option.notes.forEach(text => block.append(textBlock('p', 'result-note', plainDayOneNote(text))));

  if (option.yearly.unavailable) {
    block.append(textBlock('p', 'result-note', 'No yearly history for this switch: ' + option.yearly.unavailable));
  } else {
    const y = option.yearly.summary;
    block.append(textBlock('h4', 'chart-title', 'Value at every year end after the switch (after tax)'));
    chartFold(block).append(switchChart(option.yearly, false));
    block.append(switchSummaryTable(option.yearly, 'year'));
    block.append(textBlock('p', 'chart-caption', 'The proposal is ahead of the current portfolio after tax at ' + y.pi_ahead + ' of ' + y.periods
      + ' year ends, and ends ' + signedMoney(y.PI.after_tax - y.CI.after_tax) + ' versus keeping the current portfolio.'));

    block.append(textBlock('h4', 'chart-title', 'If the switch were made at a later year end (after-tax value on ' + result.end + ')'));
    block.append(makeTable(['Switch on', 'Current', 'Proposal', 'Proposal minus current'], option.later_switch.map(row => ({
      picked: row.pi_after_tax > row.ci_after_tax,
      cells: [row.switch_on, money(row.ci_after_tax), money(row.pi_after_tax), signedMoney(row.pi_after_tax - row.ci_after_tax)]
    }))));
    const wins = option.later_switch.filter(row => row.pi_after_tax > row.ci_after_tax).length;
    block.append(textBlock('p', 'chart-caption', 'Switching paid off for ' + wins + ' of ' + option.later_switch.length + ' start years.'));

    block.append(textBlock('h4', 'chart-title', 'Every month end from ' + result.monthly_start + ' (after tax)'));
    if (option.monthly.unavailable) block.append(textBlock('p', 'result-note', 'No monthly history: ' + option.monthly.unavailable));
    else {
      const m = option.monthly.summary;
      chartFold(block).append(switchChart(option.monthly, true));
      block.append(switchSummaryTable(option.monthly, 'month'));
      block.append(textBlock('p', 'chart-caption', 'The proposal is ahead after tax at ' + m.pi_ahead + ' of ' + m.periods + ' month ends.'));
    }
  }
  // the T-bill model check is method evidence: it belongs in the technical report, not on the advisor's page
  (result.notes || []).forEach(text => block.append(textBlock('p', 'result-note', text)));
}
// --- switch backtest end

// A card that is still being worked out shows a note, then draws itself when its answer arrives (a promise or a value).
function slot(source, render, waiting, className = 'result-note') {
  const holder = document.createElement('div');
  if (source && typeof source.then === 'function') {
    holder.append(textBlock('p', className, waiting));
    source.then(value => {
      if (!holder.isConnected) return; // a newer run replaced these results
      holder.replaceChildren(render(value));
      Charts.redrawAll();
    });
  } else holder.append(render(source));
  return holder;
}

// ===== Results in four tabs (Results & Proposal Display Spec, Team9984, 3 Dec 2026) =====
// Summary · History · Future · Plans. Each tab answers one question: a headline sentence with its number, then one
// table or chart; everything else sits in the tab's collapsed "Show details". Every switch / keep label comes from
// the one decision rule (POST /api/recommend_intake: rec.verdict, rec.lead), every future figure from the after-tax
// Monte Carlo (POST /api/compare_intake, Base market, the same simulated futures for every option), shown after tax
// and in today's dollars unless the label says otherwise. Nothing here computes a new result; it only arranges,
// rounds and deflates what the server returned.
const RESULT_TABS = [
  ['summary', 'Summary', 'What should the client do?'],
  ['history', 'History', 'Would the proposal have done better in the past, after all costs?'],
  ['future', 'Future', 'Will the money last, and how much is left at each age?'],
  ['plans', 'Plans', 'Which plan fits this client best, and what does each one change?']];
const SAFE_LASTS = 0.9;  // a plan is called safe when the money lasts in 9 of 10 futures (recommend/verdict.py SAFE_SHARE)
const CHECK_CLASS = { supports: 'ok', against: 'no', unclear: 'q', unavailable: 'na' };
const CHECK_SIGN = { ok: '✓', no: '✗', q: '?', na: '–' };

// $370k, $1.58M, $4,335: rounded, with the $ sign (the spec's number style)
function roundMoney(value) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  const size = Math.abs(value), sign = value < 0 ? '−' : '';
  if (size >= 1e9) return sign + '$' + (size / 1e9).toFixed(2) + 'B';
  if (size >= 1e6) return sign + '$' + (size / 1e6).toFixed(size >= 1e7 ? 1 : 2) + 'M';
  if (size >= 1e4) return sign + '$' + Math.round(size / 1e3) + 'k';
  return sign + wholeDollars.format(Math.round(size));
}
const signedRound = value => (value === null || value === undefined ? '—' : (value > 0 ? '+' : '') + roundMoney(value));
const lastsText = value => (value === null || value === undefined ? '—' : Math.round(value * 100) + '%');
const inTenths = share => Math.round(share * 10) + ' of 10';

function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  children.flat().forEach(child => { if (child !== null && child !== undefined && child !== false) node.append(child); });
  return node;
}

// A tab's collapsed "Show details": nothing in it changes the verdict.
function detailsDrawer(label = 'Show details') {
  const box = el('details', 'rt-details', el('summary', '', label));
  box.addEventListener('toggle', () => { if (box.open) Charts.redrawAll(); });
  return box;
}

// The tab strip, the highlighted "data is missing" strip under it, and one panel per tab.
function resultTabs() {
  const list = el('div', 'rt-tabs');
  list.setAttribute('role', 'tablist');
  list.setAttribute('aria-label', 'Results');
  const strip = el('div', 'rt-strip');
  strip.hidden = true;
  strip.setAttribute('role', 'status');
  const stripList = el('ul');
  strip.append(el('b', '', 'Some data is incomplete'), stripList);
  const panels = {}, buttons = {};
  RESULT_TABS.forEach(([key, name, question], index) => {
    const button = el('button', 'rt-tab', el('span', 'rt-name', name), el('i', 'rt-spin'));
    button.type = 'button';
    button.id = 'rt-tab-' + key;
    button.dataset.key = key;
    button.dataset.loading = '1';
    button.setAttribute('role', 'tab');
    button.setAttribute('aria-controls', 'rt-' + key);
    const panel = el('section', 'rt-panel', textBlock('h2', 'rt-question', question));
    panel.id = 'rt-' + key;
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', button.id);
    panel.tabIndex = 0;
    buttons[key] = button;
    panels[key] = panel;
    list.append(button);
  });
  const select = (key, focus = false) => {
    Object.entries(buttons).forEach(([k, button]) => {
      const on = k === key;
      button.setAttribute('aria-selected', String(on));
      button.tabIndex = on ? 0 : -1;
      panels[k].hidden = !on;
    });
    if (focus) buttons[key].focus();
    Charts.redrawAll();   // a chart drawn while its tab was hidden takes its real width now
  };
  list.addEventListener('click', event => {
    const button = event.target.closest('.rt-tab');
    if (button) select(button.dataset.key);
  });
  list.addEventListener('keydown', event => {
    const keys = RESULT_TABS.map(([key]) => key);
    const now = keys.indexOf(document.activeElement?.dataset?.key);
    if (now < 0) return;
    const next = { ArrowRight: now + 1, ArrowLeft: now - 1, Home: 0, End: keys.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    select(keys[(next + keys.length) % keys.length], true);
  });
  const shell = el('div', 'rt', el('div', 'rt-bar', list), strip, ...Object.values(panels));
  select('summary');
  const seen = new Set();
  return {
    shell, panels, select,
    done: key => { delete buttons[key].dataset.loading; },
    warn: text => {
      if (!text || seen.has(text)) return;
      seen.add(text);
      stripList.append(el('li', '', text));
      strip.hidden = false;
    }
  };
}

// One entry per option, the same everywhere: Keep current, each advisor proposal, and the recommended plan when the
// decision rule picked one the advisor did not enter. Wealth is after tax at the last evaluation age, in today's dollars.
function optionModel(payload, rec, comparison) {
  const client = payload.client, age0 = client.current_age;
  const inflation = client.inflation_assumption === null || client.inflation_assumption === undefined ? 0.025 : client.inflation_assumption;
  const mc = comparison && !comparison.error ? comparison.monte_carlo?.Base || null : null;
  const ages = mc ? Object.keys(mc.CI.ages).map(Number).sort((a, b) => a - b) : [];
  const last = ages.length ? ages[ages.length - 1] : Math.max(90, ...(client.eval_ages || []));
  const today = (value, age = last) => (value === null || value === undefined ? null : value / (1 + inflation) ** Math.max(0, age - age0));
  const okRec = rec && !rec.error ? rec : null;
  const suggested = okRec?.suggested_option?.option_name || null;
  // no proposal was entered: the suggested plan ran as the only proposal
  const suggestedOnly = Boolean(suggested && payload.proposed_options.length === 1 && payload.proposed_options[0].option_name === suggested);
  const winner = okRec && okRec.verdict === 'Switch' ? okRec.winner : null;
  const sugRows = okRec?.suggestions && !okRec.suggestions.error ? okRec.suggestions.table || [] : [];
  const day1Of = name => {
    const block = (comparison?.plain?.[name]?.scenarios || []).find(b => b.name === 'Base');
    return block ? block.strategies.PI.day1_charges.total : null;
  };
  // the first evaluation age from which the option's typical lead over keeping stays above zero
  const recoveredOf = name => {
    let from = null;
    ages.forEach(age => { if (mc.options[name].ages[age].pi_minus_ci.median > 0) { if (from === null) from = age; } else from = null; });
    return from;
  };
  const opts = [{
    key: '__keep', role: 'keep', name: 'Keep current', advisor: false,
    lasts: mc ? mc.CI.prob_money_lasts : sugRows[0]?.metrics?.prob_money_lasts ?? null,
    typical: mc ? today(mc.CI.ages[last].median) : null, bad: mc ? today(mc.CI.ages[last].p10) : null,
    ages: mc ? mc.CI.ages : null, day1: 0, recovered: null
  }];
  (mc ? comparison.options : []).forEach(name => {
    const o = mc.options[name];
    if (!o) return;
    const isSuggested = suggestedOnly && name === suggested;
    const isWinner = name === winner || (isSuggested && okRec.suggested_is_recommended && okRec.verdict === 'Switch');
    opts.push({
      key: name, role: isWinner ? 'rec' : isSuggested ? 'alt' : 'pi', name: isSuggested ? 'Suggested plan' : name, fullName: name, advisor: !isSuggested,
      lasts: o.prob_money_lasts, typical: today(o.ages[last].wealth.median), bad: today(o.ages[last].wealth.p10),
      ages: Object.fromEntries(ages.map(age => [age, o.ages[age].wealth])), day1: day1Of(name), recovered: recoveredOf(name),
      by: comparison.overall?.[name]?.by_scenario || null, verdict: comparison.overall?.[name]?.verdict || null
    });
  });
  if (winner && !opts.some(o => o.role === 'rec')) {
    const m = (sugRows.find(row => row.name === winner) || {}).metrics || {};
    opts.push({
      key: winner, role: 'rec', name: winner, advisor: false, lasts: m.prob_money_lasts ?? null,
      typical: okRec.winner_detail?.median_after_tax_wealth != null ? today(okRec.winner_detail.median_after_tax_wealth) : null,
      bad: m.p10_after_tax_wealth != null ? today(m.p10_after_tax_wealth) : null, day1: m.day1_cost ?? null, day1FeesOnly: true, recovered: null
    });
  }
  const keep = opts[0];
  const recommended = opts.find(o => o.role === 'rec') || (okRec ? keep : null);
  const advisors = opts.filter(o => o.advisor);
  return { opts, keep, recommended, advisors, ages, last, today, age0, inflation, mc, rec: okRec, sugRows, suggestedOnly, client };
}

// Which advisor proposal to set beside the recommended plan: the one with the most left at the end.
const bestAdvisor = model => model.advisors.filter(o => o !== model.recommended)
  .sort((a, b) => (b.typical ?? -Infinity) - (a.typical ?? -Infinity))[0] || null;

// A small table whose best cell per row is bold; rows: [label, unit, values[], better: 'max' | 'min' | null, text(value)]
function bestTable(columns, rows, className = 'rt-table') {
  const table = el('table', 'result-table ' + className);
  const head = table.createTHead().insertRow();
  head.append(el('th', '', ''));
  columns.forEach(col => head.append(el('th', col.className || '', col.head)));
  const body = table.createTBody();
  rows.forEach(([label, unit, values, better, text]) => {
    const row = body.insertRow();
    row.append(el('th', '', label, unit ? el('small', '', unit) : null));
    row.firstChild.scope = 'row';
    const numbers = values.filter(v => typeof v === 'number' && Number.isFinite(v));
    const best = better && numbers.length > 1 && new Set(numbers).size > 1 ? (better === 'max' ? Math.max(...numbers) : Math.min(...numbers)) : null;
    values.forEach((value, index) => {
      const cell = row.insertCell();
      cell.className = columns[index].className || '';
      const shown = text(value, index);
      if (Array.isArray(shown)) cell.append(...shown); else cell.textContent = shown;
      if (best !== null && value === best) cell.classList.add('is-best');
    });
  });
  return el('div', 'result-wrap', table);
}
const colClass = o => 'col-' + (o.role === 'rec' || o.role === 'rec-keep' ? 'rec' : o.role === 'keep' ? 'keep' : o.role === 'pi' ? 'pi' : 'alt');

/* ---------- Summary tab: what should the client do? ---------- */
function historyWindowsFor(analysis, name) {
  const row = (analysis.series || []).find(item => item.option_name === name);
  if (!row || !row.windows) return null;
  const won = [], lost = [];
  [['1yr', '1'], ['3yr', '3'], ['5yr', '5'], ['10yr', '10']].forEach(([key, label]) => {
    const metrics = row.windows[key]?.window_metrics;
    if (!metrics || !metrics.PI || !metrics.CI) return;
    (metrics.PI.ending_value > metrics.CI.ending_value ? won : lost).push(label);
  });
  return won.length || lost.length ? { won, lost } : null;
}
const yearsList = items => (items.length > 1 ? items.slice(0, -1).join(', ') + ' and ' + items[items.length - 1] : items[0]) + ' years';

function verdictCard(model, analysis, withdrawal, goTo) {
  const { keep, recommended, rec, last } = model;
  const lead = rec.lead || {};
  const switching = rec.verdict === 'Switch' && recommended && recommended !== keep;
  const short = (keep.lasts ?? 1) < SAFE_LASTS && (!switching || (recommended.lasts ?? 1) < SAFE_LASTS);
  const unsure = (lead.confidence || '') === 'Low';
  const tone = short || unsure ? 'amber' : switching ? 'switch' : 'keep';
  const card = el('section', 'lead-card vc vc-' + tone);
  const plainName = recommended && recommended.fullName && !recommended.advisor ? 'the suggested plan' : recommended?.name;
  const headline = switching
    ? 'Switch: ' + plainName + (short ? ', but the plan still falls short' : '')
    : 'Keep the current portfolio' + (short ? ', but the plan falls short' : '');
  const badge = short ? 'Plan falls short' : lead.confidence ? lead.confidence + ' confidence' : '';
  card.append(el('div', 'vc-top', el('p', 'vc-kicker', 'Recommendation'), badge ? el('span', 'vc-badge', badge) : null),
    el('h3', 'vc-head', headline));
  // the four rows, current against the recommended plan (or, when keeping, against the best proposal)
  const other = switching ? recommended : bestAdvisor(model);
  const rows = el('table', 'vc-rows');
  const head = rows.createTHead().insertRow();
  head.append(el('th', '', ''), el('th', '', 'Current'));
  if (other) head.append(el('th', '', ''), el('th', '', switching ? 'Recommended' : 'Best proposal'));
  const line = (label, now, then, delta) => {
    const row = rows.insertRow();
    row.append(el('th', '', label), el('td', '', now));
    if (other) row.append(el('td', 'vc-arrow', '→'), el('td', 'vc-to', then, delta ? el('small', '', ' (' + delta + ')') : null));
  };
  line('Money lasts to ' + last, lastsText(keep.lasts), other && lastsText(other.lasts));
  line('Left at ' + last + ' (today’s $)', roundMoney(keep.typical), other && roundMoney(other.typical),
    other && keep.typical !== null && other.typical !== null && Math.abs(other.typical - keep.typical) >= 500 ? signedRound(other.typical - keep.typical) : null);
  line('Cost to switch today', '$0', other && (roundMoney(other.day1) + (other.day1FeesOnly ? ' in fees' : '')));
  if (other) line('Pays for itself', '—', other.day1 !== null && other.day1 < 50 ? 'no cost to recover'
    : other.recovered ? 'by age ' + other.recovered : other.recovered === null && !other.ages ? '—' : 'never by ' + last);
  card.append(el('div', 'vc-rows-wrap', rows));
  if (short) {
    const problem = el('ul', 'vc-problem');
    const typicalGone = keep.ages && model.ages.find(age => keep.ages[age].median <= 0);
    const steady = rec.plain?.money_lasts?.runs_out_age;
    problem.append(el('li', '', typicalGone ? 'In the typical future the money is gone by age ' + typicalGone + '; it lasts to ' + last + ' in ' + lastsText(keep.lasts) + ' of futures.'
      : 'The money lasts to ' + last + ' in only ' + lastsText(keep.lasts) + ' of futures.' + (steady ? ' At steady average returns it runs out around age ' + steady + '.' : '')));
    problem.append(slot(withdrawal, out => {
      const p = out && !out.error && out.portfolios ? out.portfolios[0] : null;
      if (!p || p.sustainable_need_today == null) return el('span');
      return el('li', '', 'Spending ' + roundMoney(p.sustainable_need_today) + ' a year instead of ' + roundMoney(p.need_today)
        + ' lasts to ' + out.last_age + ' in ' + inTenths(out.target) + ' futures.');
    }, 'Working out the spending that would last…', 'vc-wait'));
    if (model.opts.every(o => (o.lasts ?? 0) < SAFE_LASTS)) problem.append(el('li', '', 'None of the proposed changes fixes this.'));
    const more = el('button', 'btn line vc-go', 'See what would make it last');
    more.type = 'button';
    more.addEventListener('click', () => goTo('future'));
    card.append(problem, more);
  }
  // the two checks behind the verdict: simulations and history (the score stays an internal tie-breaker)
  const checks = el('ul', 'vc-checks');
  const check = (mark, name, text) => checks.append(el('li', 'vc-' + mark, el('span', 'vc-mark', CHECK_SIGN[mark]), el('b', '', name), ' ' + text));
  const projection = (lead.checks || []).find(c => c.name === 'Projection');
  const backtest = (lead.checks || []).find(c => c.name === 'Backtest');
  const by = (switching ? recommended : other)?.by;
  const markets = by ? ' (' + Object.entries(by).map(([market, verdict]) => market + ': ' + verdictWord(verdict).toLowerCase()).join(' · ') + ')' : '';
  if (projection) check(CHECK_CLASS[projection.status] || 'na', 'Simulations', projection.detail.replace(/\.$/, '') + markets + '.');
  const record = switching && recommended.advisor ? historyWindowsFor(analysis, recommended.fullName || recommended.name) : null;
  if (record) check(record.lost.length ? (record.won.length ? 'q' : 'no') : 'ok', 'History',
    record.won.length ? 'would have paid off over ' + yearsList(record.won) + (record.lost.length ? ', not over ' + yearsList(record.lost) : '') + '.' : 'would not have paid off over ' + yearsList(record.lost) + '.');
  else if (backtest) check(CHECK_CLASS[backtest.status] || 'na', 'History', backtest.detail);
  card.append(checks);
  // what would change the answer: the Bear market result until a sensitivity check exists
  let change = '';
  if (switching && by) change = by.Bear && !/switch/i.test(by.Bear) ? 'markets grow slowly. In the bear case the simulations say ' + verdictWord(by.Bear).toLowerCase() + '.'
    : 'markets behave very differently from all three tested: the switch holds in bear, base and bull markets.';
  else if (!switching) {
    const bull = model.advisors.find(o => o.by && /switch/i.test(o.by.Bull || '') && !/keep/i.test(o.by.Bull || ''));
    change = bull ? 'markets grow fast. In the bull case the simulations say ' + verdictWord(bull.by.Bull).toLowerCase() + ' to ' + bull.name + '.'
      : model.advisors.length ? 'markets behave very differently from all three tested: no proposal comes out ahead even when markets grow fast.' : '';
  }
  if (change) card.append(el('p', 'vc-change', el('b', '', 'Would change if '), change));
  return { card, headline, short };
}

function clientSnapshot(payload) {
  const c = payload.client;
  const invested = payload.current_holdings.reduce((sum, h) => sum + (Number(h.current_market_value) || 0), 0);
  const filing = { SINGLE: 'Single', MFJ: 'Married filing jointly', MFS: 'Married filing separately', HOH: 'Head of household' }[c.filing_status] || c.filing_status || '—';
  const other = [];
  if (c.social_security_income) other.push('Social Security ' + roundMoney(c.social_security_income) + ' from ' + (c.social_security_start_age || 67));
  if (c.other_retire_income) other.push('other income ' + roundMoney(c.other_retire_income));
  const rows = [
    ['Age', c.current_age === null ? '—' : c.current_age + ' → retires at ' + (c.retirement_age ?? '—')],
    ['State · filing', (c.state_code || '—') + ' · ' + filing],
    ['Risk level', c.risk_tolerance ? c.risk_tolerance + ' of 10' : '—'],
    ['Yearly income need', c.annual_income_need != null ? roundMoney(c.annual_income_need) + ' (today’s $)' : 'from the withdrawal rate'],
    ['Other income', other.length ? other.join(', ') : 'none entered'],
    ['Total invested', roundMoney(invested)]];
  const list = el('dl', 'snap-list');
  rows.forEach(([k, v]) => list.append(el('dt', '', k), el('dd', '', v)));
  const edit = el('button', 'snap-edit', 'Edit inputs');
  edit.type = 'button';
  edit.addEventListener('click', () => document.getElementById('s-client')?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  return el('aside', 'snap', el('p', 'snap-k', 'Client'), list, edit);
}

function renderSummaryTab(panel, ctx, [rec, comparison]) {
  const { payload, analysis, tabs } = ctx;
  const body = el('div', 'rt-body');
  if (!rec || rec.error) {
    const why = rec && rec.error ? rec.error : 'no result';
    setText('resultsHeadline', 'No recommendation: ' + why);
    body.append(el('p', 'rt-banner rt-amber', 'The recommendation could not run: ' + why + ' The History and Future tabs still show the evidence.'));
    panel.append(body);
    return;
  }
  const model = optionModel(payload, rec, comparison);
  const banners = el('div', 'rt-banners');
  // proposals the server refused (an IRA contribution over the limit, ...) are named here, not silently missing
  const leftOut = refusedNote(comparison) || refusedNote(rec);
  if (leftOut) banners.append(leftOut);
  if (model.suggestedOnly) banners.append(el('p', 'rt-banner rt-info', 'No proposal entered; here is the best plan we found.'));
  if (model.opts.length > 1 && model.opts.every(o => o.ages && model.ages.some(age => o.ages[age].median <= 0))) {
    const age = model.ages.find(a => model.keep.ages[a].median <= 0);
    const go = el('button', 'rt-link', 'See the spending that would last');
    go.type = 'button';
    go.addEventListener('click', () => tabs.select('future'));
    banners.append(el('p', 'rt-banner rt-red', 'Money runs out by ' + age + ' in the typical future under every plan. ', go));
  }
  const basis = model.advisors.filter(o => o.verdict === 'Needs cost basis').map(o => o.name);
  if (basis.length) banners.append(el('p', 'rt-banner rt-amber', 'Enter the cost basis for the holdings that ' + basis.join(' and ') + ' sells; the switching tax is understated.'));
  const warnings = rec.plain && !rec.plain.error ? rec.plain.warnings || [] : [];
  if (warnings.length) banners.append(el('div', 'rt-banner rt-amber', el('b', '', 'Check before acting'), el('ul', '', warnings.map(text => el('li', '', text)))));
  if (banners.childElementCount) body.append(banners);
  const { card, headline } = verdictCard(model, analysis, ctx.withdrawal, key => tabs.select(key));
  setText('resultsHeadline', headline + '.');
  body.append(el('div', 'sum-grid', card, clientSnapshot(payload)));
  // 1.2: five rows, at most three columns: Keep current · Advisor's proposal · Recommended plan
  const cols = [model.keep];
  const advisor = model.recommended && model.recommended.advisor ? null : bestAdvisor(model);
  if (advisor) cols.push(advisor);
  if (model.recommended && model.recommended !== model.keep) cols.push(model.recommended);
  if (model.recommended === model.keep && !advisor && bestAdvisor(model)) cols.push(bestAdvisor(model));
  const columns = cols.map(o => ({
    className: o === model.recommended ? 'col-rec' : colClass(o),
    head: [el('span', 'col-tag', o.role === 'keep' ? (model.recommended === model.keep ? 'Recommended' : 'Today') : o.role === 'rec' ? 'Recommended' : o.advisor ? 'Advisor’s proposal' : 'Suggested'),
      el('span', 'col-name', o === model.keep ? 'Keep current' : o.name)]
  }));
  if (model.mc || model.recommended?.typical !== null) {
    body.append(el('h3', 'rt-h', 'At a glance'), bestTable(columns, [
      ['Chance the money lasts to ' + model.last, '', cols.map(o => o.lasts), 'max', lastsText],
      ['After-tax wealth at ' + model.last, 'typical, today’s $', cols.map(o => o.typical), 'max', roundMoney],
      ['Bad case at ' + model.last, '1 in 10, today’s $', cols.map(o => o.bad), 'max', roundMoney],
      ['Cost to switch today', 'tax and charges', cols.map(o => o.day1), 'min', (v, i) => (v === null ? '—' : roundMoney(v) + (cols[i].day1FeesOnly ? ' fees' : ''))],
      ['Costs recovered', 'typical future', cols.map(o => (o === model.keep ? null : o.day1 !== null && o.day1 < 50 ? 0 : o.recovered)), 'min',
        (v, i) => (cols[i] === model.keep ? '—' : v === 0 ? 'no cost to recover' : v ? 'by age ' + v : cols[i].ages ? 'never' : '—')]
    ]));
    if (cols.some(o => o.day1FeesOnly)) body.append(el('p', 'result-note', 'The suggested plan’s day-1 figure is its exit and purchase fees; the tax on what it sells is in the Plans tab.'));
  }
  // 1.3: three reasons, each one fact with a number
  const why = rec.plain && !rec.plain.error ? rec.plain.why || [] : [];
  if (why.length) body.append(el('h3', 'rt-h', 'Why'), el('ul', 'rt-reasons', why.slice(0, 3).map(text => el('li', '', text))));
  // details: the full plain-language answer and every assumption, with a way back to the form
  const details = detailsDrawer();
  if (rec.plain && !rec.plain.error) details.append(renderPlainSummary(rec));
  setText('resultsHeadline', headline + '.');   // renderPlainSummary sets its own headline; the verdict card's is the one shown
  const c = payload.client;
  const assume = el('dl', 'assume-list');
  [['Tax year', '2026 federal' + (c.state_code ? ' + ' + c.state_code + ' state' : '') + ' rules'],
    ['Filing status', c.filing_status || '—'], ['Inflation', ((model.inflation) * 100).toFixed(1) + '% a year'],
    ['Simulated futures', (comparison?.monte_carlo?.Base?.draws || rec.draws || '—') + ' runs of real market history, the same for every option'],
    ['Markets tested', 'Bear (slow growth), Base (long-run average), Bull (fast growth)'],
    ['History period', (analysis.series?.[0]?.dates || []).length ? analysis.series[0].dates[0] + ' to ' + analysis.series[0].dates.at(-1) : '—']]
    .forEach(([k, v]) => assume.append(el('dt', '', k), el('dd', '', v)));
  details.append(el('h4', 'score-sub', 'Assumptions behind these numbers'), assume);
  body.append(details);
  panel.append(body);
}

/* ---------- History tab: would the proposal have done better in the past? ---------- */
function worstFall(dates, values) {
  let peak = 0, worst = { depth: 0, from: 0, to: 0 };
  values.forEach((value, i) => {
    if (value > values[peak]) peak = i;
    const depth = value / values[peak] - 1;
    if (depth < worst.depth) worst = { depth, from: peak, to: i };
  });
  return { depth: worst.depth, from: dates[worst.from], to: dates[worst.to] };
}
function worstYear(dates, values) {
  const ends = {};
  dates.forEach((date, i) => { if (date.slice(5, 7) === '12') ends[date.slice(0, 4)] = values[i]; });
  let worst = null;
  Object.keys(ends).sort().forEach(year => {
    const before = ends[String(Number(year) - 1)];
    if (before === undefined) return;
    const change = ends[year] / before - 1;
    if (!worst || change < worst.change) worst = { year, change };
  });
  return worst;
}
const monthSpan = (a, b) => {
  const fmt = iso => monthYear(toMs(iso));
  return fmt(a) === fmt(b) ? fmt(a) : fmt(a).split(' ')[0] + (a.slice(0, 4) === b.slice(0, 4) ? '' : ' ' + a.slice(0, 4)) + '–' + fmt(b);
};

function renderHistoryTab(panel, ctx) {
  const { payload, analysis, state, switchRun, assets, tabs } = ctx;
  const body = el('div', 'rt-body');
  const details = detailsDrawer();
  panel.append(body);
  if (analysis.status === 'incomplete') {
    tabs.warn('History could not run for this portfolio (a holding has no usable history). Summary and Future do not depend on it.');
    body.append(renderIncomplete(analysis));
  } else {
    const series = analysis.series || [];
    const results = analysis.results || [];
    const start = series[0]?.values?.CI?.[0];
    // 2.1: one sentence per proposal (at most three), on the longest trailing window
    const sentences = series.slice(0, 3).map((row, i) => {
      const window = row.windows?.['10yr']?.window_metrics ? row.windows['10yr'] : row;
      const m = window.window_metrics, dates = window.dates || row.dates;
      if (!m?.PI) return null;   // no proposal: only the current portfolio was replayed
      const result = results[1 + 2 * i] || {};
      const years = yearsBetween(toMs(dates[0]), toMs(dates[dates.length - 1]));
      const gap = m.PI.ending_value - m.CI.ending_value;
      const cost = result.total_day1_friction || 0;
      const name = series.length > 1 ? row.option_name : 'the proposal';
      const text = el('p', 'rt-lede');
      text.append('Over the last ' + Math.round(years) + ' years (' + monthYear(toMs(dates[0])) + '–' + monthYear(toMs(dates[dates.length - 1])) + ') ' + name + ' would have ended ',
        el('b', '', roundMoney(Math.abs(gap)) + (gap >= 0 ? ' ahead of' : ' behind')), ' the current portfolio after all costs. ');
      // recovered = ahead of keeping for good from then on: the same point the chart marks "costs recovered"
      const xs = dates.map(toMs);
      const even = window.values?.PI && window.values?.CI ? breakEven(window.values.PI.map((value, k) => value - window.values.CI[k]), xs) : null;
      if (cost < 1 || (even && !even.startsBehind)) text.append('Switching cost nothing to recover.');
      else if (!even || even.first < 0 || even.sustained < 0) text.append('It had not recovered its ' + roundMoney(cost) + ' switching cost by the end.');
      else {
        const years = yearsBetween(xs[0], xs[even.sustained]);
        text.append('It recovered its ' + roundMoney(cost) + ' switching cost for good by ', el('b', '', monthYear(xs[even.sustained])), ' (' + (years < 0.1 ? 'under a month' : oneDecimal(years) + ' years') + ' in).');
      }
      return text;
    }).filter(Boolean);
    if (sentences.length) body.append(...sentences);
    else body.append(el('p', 'rt-lede', 'Add a proposal to replay the switch on real history.'));
    const tenAvailable = series[0]?.windows?.['10yr']?.dates;
    if (series.length && !tenAvailable) {
      const dates = series[0].dates;
      tabs.warn('History covers ' + oneDecimal(yearsBetween(toMs(dates[0]), toMs(dates.at(-1)))) + ' years (' + dates[0] + ' to ' + dates.at(-1) + ', the period every holding shares); longer periods show “not enough history”.');
    }
    // 2.2: the period table, whole portfolio, after fees, taxes and day-1 costs, all from the same starting amount
    if (series.length && series[0].values?.PI) {
      const shown = series.slice(0, 2);
      const tells = { '1yr': 'short-term hit from switching costs', '3yr': 'break-even and downside', '5yr': 'medium-term consistency', '10yr': 'long-term value' };
      const table = el('table', 'result-table rt-table period-table');
      const head = table.createTHead().insertRow();
      head.append(el('th', '', 'Period'), el('th', 'col-keep', 'Keep current'));
      shown.forEach(row => head.append(el('th', 'col-pi', row.option_name)));
      head.append(el('th', '', 'Difference'), el('th', 'col-note', 'What it tells us'));
      const tbody = table.createTBody();
      [['1yr', '1 year'], ['3yr', '3 years'], ['5yr', '5 years'], ['10yr', '10 years']].forEach(([key, label]) => {
        const tr = tbody.insertRow();
        tr.append(el('th', '', label));
        const first = shown[0].windows?.[key]?.window_metrics;
        if (!first) {
          const cell = tr.insertCell();
          cell.colSpan = shown.length + 2;
          cell.className = 'muted';
          cell.textContent = 'not enough history';
          tr.insertCell().textContent = tells[key];
          return;
        }
        const pair = metrics => [el('b', '', roundMoney(metrics.ending_value)), el('small', '', pct(metrics.cagr) + ' a year')];
        tr.append(el('td', 'col-keep', pair(first.CI)));
        shown.forEach(row => {
          const m = row.windows?.[key]?.window_metrics;
          const td = el('td', 'col-pi', m ? pair(m.PI) : 'not enough history');
          if (m && m.PI.ending_value > m.CI.ending_value) td.classList.add('is-best');
          tr.append(td);
        });
        const gap = shown[0].windows[key].window_metrics.PI.ending_value - first.CI.ending_value;
        tr.append(el('td', gap >= 0 ? 'gain' : 'loss', signedRound(gap)), el('td', 'col-note', tells[key]));
      });
      body.append(el('h3', 'rt-h', 'Trailing periods, whole portfolio'), el('div', 'result-wrap', table),
        el('p', 'result-note', 'Ending value, with the yearly return under it. Each period starts from ' + roundMoney(start) + ' and ends on ' + monthYear(toMs(series[0].dates.at(-1))) + ' for every option, after fees, taxes and day-1 costs. '
          + (shown.length > 1 ? 'The difference column is ' + shown[0].option_name + ' minus keeping.' : '')));
      if (series.length > 2) {
        const rest = el('div');
        series.slice(2).forEach(row => rest.append(el('p', 'result-note', row.option_name + ': ' + ['1yr', '3yr', '5yr', '10yr']
          .map(key => { const m = row.windows?.[key]?.window_metrics; return key.replace('yr', ' yr') + ' ' + (m ? roundMoney(m.PI.ending_value) : 'not enough history'); }).join(' · '))));
        details.append(el('h4', 'score-sub', 'The other proposals, same periods'), rest);
      }
    }
    // 2.3: one chart, value over time, with the break-even dot and the crash periods shaded
    const chart = el('div', 'rt-chart');
    const more = el('div');
    body.append(el('h3', 'rt-h', 'Value over time'), chart);
    renderBacktestPanel(chart, analysis, state, more);
    // 2.4: the risk strip, three numbers per option
    if (series.length) {
      const row = series[0];
      const window = row.windows?.['10yr']?.dates ? row.windows['10yr'] : row;
      const keys = Object.keys(window.values).filter(key => key !== 'RI' || !sameSeries(window.values.RI, window.values.PI || []));
      const strip = el('div', 'risk-strip');
      keys.forEach(key => {
        const values = window.values[key];
        const fall = worstFall(window.dates, values);
        const year = worstYear(window.dates, values);
        const m = window.window_metrics[key];
        strip.append(el('div', 'risk-card col-' + (key === 'CI' ? 'keep' : key === 'PI' ? 'pi' : 'alt'),
          el('p', 'risk-name', key === 'CI' ? 'Keep current' : key === 'PI' ? row.option_name : 'Approved changes only'),
          el('dl', '', el('dt', '', 'How much it swung in a typical year'), el('dd', '', '±' + pct(m.volatility)),
            el('dt', '', 'Worst fall from a peak'), el('dd', '', pct(fall.depth), el('small', '', ' ' + monthSpan(fall.from, fall.to))),
            el('dt', '', 'Worst single year'), el('dd', '', year ? pct(year.change) : '—', year ? el('small', '', ' ' + year.year) : null))));
      });
      body.append(el('h3', 'rt-h', 'Risk along the way'), strip);
    }
    // 2.5: the rolling result, one line
    const rolling = series.find(item => item.rolling && !item.rolling.unavailable)?.rolling;
    if (rolling) {
      const won = Math.round(rolling.pi_beats_ci_share * rolling.count);
      body.append(el('p', 'rt-roll', 'In ' + won + ' of the ' + rolling.count + ' rolling ' + rolling.years + '-year periods from ' + rolling.first_start.slice(0, 4)
        + ', the proposal ended ahead.'));
    } else if (series.length) body.append(el('p', 'rt-roll muted', 'Rolling periods (every ' + 'N-year span in the history) run when a backtest period is entered under Backtest period, just above Run analysis.'));
    // 2.6: data and method footnote
    const sources = new Map();
    (analysis.asset_backtests || []).forEach(item => {
      const name = (item.asset_class === 'COMMODITY' ? commodityLabel(item.asset?.identifier) : item.ticker) || assetLabel(item.asset_class) || item.asset_class;
      if (item.status === 'ok') sources.set(name, sourceLabel(item.source) + (item.return_basis === 'price_return' ? ', price only (dividends not included)' : ''));
    });
    const foot = el('div', 'rt-foot');
    if (series.length) foot.append(el('p', '', 'Test period: monthly, ' + monthYear(toMs(series[0].dates[0])) + ' – ' + monthYear(toMs(series[0].dates.at(-1)))
      + ', the period every holding shares. Day-1 costs are taken out at the start.'));
    if (sources.size) foot.append(el('p', '', 'Sources: ' + [...sources].map(([name, source]) => name + ': ' + source).join('; ') + '.'));
    const proxies = [...new Set((analysis.decisions || []).filter(d => /proxy|benchmark/.test(d.reason || '')).map(d => d.sleeve_id + ' (' + reasonText(d.reason) + ')'))];
    if (proxies.length) {
      foot.append(el('p', '', 'Stand-in histories: ' + proxies.join('; ') + '.'));
      tabs.warn('Part of the history is a stand-in: ' + proxies.join('; ') + '.');
    }
    foot.append(el('p', 'rt-foot-key', 'Past results are evidence for the decision, not a promise of future returns.'));
    body.append(foot);
    // details: the strategy table, the rules, the extra charts, the switch replay and each holding's own backtest
    const summary = renderStrategies(payload, analysis);
    details.append(summary);
    if (analysis.notes.length) {
      const rules = el('details', 'score-details', el('summary', '', 'How the backtest was run (tax rates, approval rule, data limits)'));
      analysis.notes.forEach(text => rules.append(textBlock('p', 'result-note', text)));
      details.append(rules);
    }
    details.append(more);
  }
  const switchPanel = el('div');
  renderSwitchBacktest(switchPanel, null, state);
  Promise.resolve(switchRun).then(result => {
    if (!switchPanel.isConnected) return;
    renderSwitchBacktest(switchPanel, result || { error: 'no result' }, state);
    Charts.redrawAll();
  });
  const eachBox = el('details', 'results-fold', textBlock('summary', 'result-heading', 'Analysis of each asset'), assets);
  eachBox.addEventListener('toggle', () => { if (eachBox.open) Charts.redrawAll(); });
  details.append(switchPanel, eachBox);
  body.append(details);
  tabs.done('history');
}

/* ---------- Future tab: will the money last (to 90, or the oldest evaluation age), and how much is left at each age? ---------- */
function wealthByAgeTable(model, cols, future) {
  const table = el('table', 'result-table rt-table age-table');
  const head = table.createTHead().insertRow();
  head.append(el('th', '', 'Age'));
  cols.forEach(o => head.append(el('th', colClass(o), o === model.keep ? 'Keep current' : o.name, el('small', '', 'typical · bad case'))));
  const body = table.createTBody();
  const retire = model.client.retirement_age;
  model.ages.forEach(age => {
    const tr = body.insertRow();
    tr.append(el('th', '', String(age), age === retire ? el('small', '', ' retires') : null));
    const value = v => (future ? v : model.today(v, age));
    cols.forEach(o => {
      const spread = o.ages[age];
      const runsOut = spread.median <= 0;
      tr.append(el('td', colClass(o) + (runsOut ? ' runs-out' : ''), runsOut ? el('b', '', 'runs out') : el('b', '', roundMoney(value(spread.median))),
        el('small', '', roundMoney(value(spread.p10)))));
    });
  });
  return el('div', 'result-wrap', table);
}

function incomeStrip(model) {
  const c = model.client;
  const need = c.annual_income_need;
  if (need === null || need === undefined) return null;
  const ages = model.ages.filter(age => c.retirement_age === null || age >= c.retirement_age);
  if (!ages.length) return null;
  const wrap = el('div', 'inc-strip');
  ages.forEach(age => {
    const social = age >= (c.social_security_start_age || 67) ? Number(c.social_security_income) || 0 : 0;
    const other = Number(c.other_retire_income) || 0;
    const sure = Math.min(need, social + other);
    const fromPortfolio = Math.max(0, need - sure);
    const bar = el('div', 'inc-bar');
    const sureSeg = el('i', 'inc-sure');
    sureSeg.style.width = (100 * sure / need) + '%';
    const restSeg = el('i', 'inc-port');
    restSeg.style.width = (100 * fromPortfolio / need) + '%';
    bar.append(sureSeg, restSeg);
    wrap.append(el('div', 'inc-row', el('b', 'inc-age', 'Age ' + age), bar,
      el('span', 'inc-text', roundMoney(sure) + ' guaranteed · ' + roundMoney(fromPortfolio) + ' from the portfolio')));
  });
  return el('div', '', wrap, el('p', 'result-note', 'Yearly need of ' + roundMoney(need) + ' in today’s dollars. Guaranteed: Social Security and other retirement income as entered; '
    + 'the rest is what the portfolio must supply. Lifetime income from an annuity would move money into the guaranteed part of the bar.'), el('div', 'inc-key',
    el('span', '', el('i', 'inc-sure'), 'Guaranteed income'), el('span', '', el('i', 'inc-port'), 'From the portfolio')));
}

function renderFutureTab(panel, ctx, [comparison, rec]) {
  const { payload, tabs } = ctx;
  const body = el('div', 'rt-body');
  panel.append(body);
  const details = detailsDrawer();
  const model = optionModel(payload, rec && !rec.error ? rec : null, comparison);
  const c = payload.client;
  // what is guaranteed from the first retirement year: Social Security only counts if it has started by then
  const benefitStarted = (Number(c.social_security_start_age) || 67) <= (Number(c.retirement_age) || 0);
  const guaranteed = (benefitStarted ? Number(c.social_security_income) || 0 : 0) + (Number(c.other_retire_income) || 0);
  if (!model.mc) {
    body.append(el('p', 'rt-lede', 'The after-tax simulation could not run: ' + (comparison?.error || 'no result') + '.'));
    tabs.warn('The after-tax simulation did not run, so the Future tab shows only the simpler projection in its details.');
  } else {
    const focus = model.recommended && model.recommended.ages ? model.recommended : model.keep;
    const others = [model.keep, ...model.advisors].filter(o => o !== focus);
    const lede = el('p', 'rt-lede');
    if (c.annual_income_need !== null && c.annual_income_need !== undefined && guaranteed >= c.annual_income_need) lede.append('Guaranteed income covers the need; the portfolio is not drawn on.');
    else lede.append('The money lasts to ' + model.last + ' in ', el('b', '', lastsText(focus.lasts)), ' of simulated futures with ' + (focus === model.keep ? 'the current portfolio' : 'the recommended plan')
      + (others.length ? ' (' + others.map(o => (o === model.keep ? 'current portfolio' : o.advisor ? (model.advisors.length > 1 ? o.name : 'advisor’s proposal') : o.name) + ': ' + lastsText(o.lasts)).join('; ') + ')' : '') + '.');
    body.append(lede);
    // 3.6: why the money doesn't last (only when under 9 in 10)
    const shortOf = Math.min(model.keep.lasts ?? 1, focus.lasts ?? 1) < SAFE_LASTS;
    const spending = slot(ctx.withdrawal, out => {
      const box = el('div');
      const card = renderWithdrawal(out);
      if (!out || out.error || !out.portfolios || !shortOf) { details.prepend(card); return box; }
      const p = out.portfolios[0];
      const why = el('section', 'why-box');
      why.append(el('h3', 'rt-h', 'Why the money doesn’t last'));
      if (p.withdrawal_rate_now !== null && p.withdrawal_rate_now !== undefined) why.append(el('p', '', 'The plan takes ' + pct(p.withdrawal_rate_now) + ' of the portfolio in the first year of retirement (age ' + out.retirement_age
        + '). A portfolio like this one sustains about ' + pct(p.sustainable_withdrawal_rate) + '.' + (p.withdrawal_rate_now > p.sustainable_withdrawal_rate ? ' The main cause is the withdrawal rate.' : '')));
      if (p.sustainable_need_today !== null && p.sustainable_need_today !== undefined) why.append(el('p', 'why-key', 'Spending up to ', el('b', '', roundMoney(p.sustainable_need_today) + ' a year'),
        ' (today’s $) lasts to ' + out.last_age + ' in ' + inTenths(out.target) + ' futures' + (p.extra_capital_needed > 0 ? '; or keep the plan and add ' + roundMoney(p.extra_capital_needed) + ' now.' : '.')));
      if (out.strategy_notes && out.strategy_notes.length) why.append(el('p', 'why-sub', 'Other levers'), el('ul', '', out.strategy_notes.slice(0, 3).map(text => el('li', '', text))));
      box.append(why);
      details.prepend(card);   // the full spending card, with its table and every strategy, is one click away
      return box;
    }, 'Working out the spending the money can sustain… (the slowest part: about a minute and a half)');
    body.append(spending);
    // 3.2: the wealth-by-age table
    const cols = [model.keep, ...model.advisors.slice(0, 3)];
    const tableBox = el('div');
    const toggle = el('label', 'rt-toggle');
    const box = el('input');
    box.type = 'checkbox';
    box.addEventListener('change', () => tableBox.replaceChildren(wealthByAgeTable(model, cols, box.checked)));
    toggle.append(box, ' Show future dollars');
    tableBox.append(wealthByAgeTable(model, cols, false));
    body.append(el('div', 'rt-h-row', el('h3', 'rt-h', 'Left at each age, after tax'), toggle), tableBox,
      el('p', 'result-note', 'Typical is the middle of the simulated futures; bad case is the 1 in 10 that did worse. Today’s dollars use the client’s ' + (model.inflation * 100).toFixed(1) + '% inflation.'));
    // 3.3: one fan chart for the whole portfolio, in today's dollars, by age
    const start = payload.current_holdings.reduce((sum, h) => sum + (Number(h.current_market_value) || 0), 0);
    const xs = [model.age0, ...model.ages.filter(age => age > model.age0)];
    const pathOf = (o, key) => xs.map((age, i) => (i === 0 ? start : model.today(o.ages[age][key], age)));
    const shown = [model.keep, ...model.advisors.slice(0, 3)];
    const colorOf = o => (o === focus ? (o === model.keep ? 'var(--series-1)' : 'var(--c-rec)') : o === model.keep ? 'var(--series-1)' : o.advisor ? 'var(--series-2)' : 'var(--series-3)');
    if (xs.length > 1) {
      body.append(el('h3', 'rt-h', 'The range of futures'));
      body.append(Charts.line({
        xs, xKind: 'number', yZero: true, height: 300, xTick: age => 'Age ' + age, xLabel: age => 'Age ' + age, tableHeading: 'Age', tableStep: 1,
        yFormat: compactMoney, valueFormat: roundMoney, label: 'After-tax portfolio value by age in today’s dollars: typical path, with the 1-in-10 to 9-in-10 range for ' + (focus === model.keep ? 'the current portfolio' : 'the recommended plan'),
        xMarks: c.retirement_age > model.age0 ? [{ x: c.retirement_age, label: 'withdrawals start' }] : [],
        series: shown.map((o, i) => ({
          id: 'fan' + i, name: o === model.keep ? 'Keep current' : o.name, shortName: o === model.keep ? 'Keep current' : o === focus ? 'Recommended' : o.name, color: colorOf(o),
          values: pathOf(o, 'median'), band: o === focus ? { lo: pathOf(o, 'p10'), hi: pathOf(o, 'p90') } : undefined, endLabel: true
        }))
      }));
      body.append(el('p', 'chart-caption', 'Marked at each evaluation age. The shaded range covers 8 in 10 futures; the line is the typical one. Starts at today’s ' + roundMoney(start) + '.'));
    }
    // 3.4: income versus need
    const income = incomeStrip(model);
    if (income) body.append(el('h3', 'rt-h', 'Income versus need'), income);
    // 3.5: the scenario row
    const scenarioOf = focus !== model.keep ? focus : model.advisors[0] || null;
    const markets = el('div', 'mkt-row');
    ['Bear', 'Base', 'Bull'].forEach(market => {
      const run = comparison.monte_carlo[market];
      if (!run) return;
      const lasts = scenarioOf ? run.options[scenarioOf.key]?.prob_money_lasts : run.CI.prob_money_lasts;
      const verdict = scenarioOf?.by?.[market];
      const cell = el('div', 'mkt mkt-' + (verdict ? VERDICT_CLASS[verdict] : 'keep'),
        el('p', 'mkt-name', market + { Bear: ' (slow growth)', Base: ' (long-run average)', Bull: ' (fast growth)' }[market]),
        el('b', 'mkt-verdict', verdict ? verdictWord(verdict) : 'Current portfolio'),
        el('p', 'mkt-lasts', 'Money lasts in ' + lastsText(lasts) + (scenarioOf ? ' (current: ' + lastsText(run.CI.prob_money_lasts) + ')' : '')));
      cell.title = market + ': stocks average about ' + pct(run.settings?.average_equity_rate) + ' a year before the history draws spread it; inflation ' + (model.inflation * 100).toFixed(1) + '% (the client’s).';
      markets.append(cell);
    });
    body.append(el('h3', 'rt-h', 'In three kinds of market' + (scenarioOf ? ': ' + (scenarioOf === focus ? 'the recommended plan' : scenarioOf.name) : '')), markets);
  }
  // details: the full comparison (verdict table, scenario picker, steady path, day-1 costs, data behind each asset)
  // and the simpler cross-check projection with the cash check
  details.append(slot(comparison, value => renderComparison(value, payload), 'Running the after-tax comparison…'), ctx.projection);
  body.append(details);
  tabs.done('future');
}

/* ---------- Plans tab: which plan fits this client best, and what does each one change? ---------- */
function movesOf(payload, option) {
  const byId = new Map(payload.current_holdings.map(h => [h.holding_id, h]));
  const name = h => (h.ticker ? h.ticker + ' ' : '') + (assetLabel(h.asset_class) || h.asset_class);
  const lines = [];
  option.holdings.forEach(p => {
    const was = byId.get(p.replaces);
    const value = Number(p.proposed_value) || 0;
    if (!was) { if (value > 0) lines.push('Buy ' + roundMoney(value) + ' of ' + name(p) + '.'); return; }
    const same = was.asset_class === p.asset_class && (was.ticker || '') === (p.ticker || '') && Math.abs((Number(was.current_market_value) || 0) - value) < 1;
    const account = (p.account_tax_wrapper || was.account_tax_wrapper || ''), from = was.account_tax_wrapper || '';
    const exchange = /1035/.test(p.transition_action || '');
    const bracket = p.roth_conversion_bracket;
    if (same && !bracket && account === from && !exchange) return;
    const sameFund = was.asset_class === p.asset_class && (was.ticker || '') === (p.ticker || '');
    if (value > 0 && exchange) { lines.push('Exchange ' + roundMoney(Number(was.current_market_value)) + ' of ' + name(was) + ' for ' + name(p) + ' (tax-free 1035 exchange).'); return; }
    if (value > 0 && sameFund && bracket) { lines.push('Convert ' + name(was) + ' to a Roth IRA' + (bracket === 'all' ? ', all of it.' : ', up to the ' + (Number(bracket) > 0 ? Math.round(Number(bracket) * 100) + '%' : bracket) + ' bracket each year.')); return; }
    if (value > 0 && sameFund && account !== from && from === 'TRAD_IRA' && account === 'ROTH_IRA') { lines.push('Convert ' + roundMoney(value) + ' of ' + name(was) + ' to a Roth IRA now.'); return; }
    if (value <= 0) lines.push('Sell ' + roundMoney(Number(was.current_market_value)) + ' of ' + name(was) + '.');
    else lines.push('Sell ' + roundMoney(Number(was.current_market_value)) + ' of ' + name(was) + ' → buy ' + roundMoney(value) + ' of ' + name(p) + '.');
  });
  return lines;
}

function renderPlansTab(panel, ctx, [rec, comparison, roth]) {
  const { payload, tabs } = ctx;
  const body = el('div', 'rt-body');
  panel.append(body);
  const details = detailsDrawer();
  if (!rec || rec.error) {
    body.append(el('p', 'rt-lede', 'No plans to compare: the recommendation could not run' + (rec && rec.error ? ': ' + rec.error : '.')));
  } else {
    const model = optionModel(payload, rec, comparison);
    const sug = rec.suggestions && !rec.suggestions.error ? rec.suggestions : null;
    const rows = (sug ? sug.table : []).slice(0, 5);
    const recName = rec.verdict === 'Switch' ? rec.winner : null;
    const titles = Object.fromEntries((sug?.goals || []).map(goal => [goal.goal, goal.title]));
    if (rows.length) {
      const isRec = row => (recName ? row.name === recName || (model.suggestedOnly && row.kind === 'suggested' && rec.suggested_is_recommended) : row.kind === 'current');
      const pick = rows.find(isRec);
      // the verdict's plan is not always one of these columns (a mix built from several): then no lead line, not "No plan."
      if (pick) body.append(el('p', 'rt-lede', pick.kind === 'current' ? 'Keeping the current portfolio' : el('b', '', pick.kind === 'advisor' ? pick.name : 'The suggested plan'),
        ' fits this client best', pick.goals.length ? ': it is best for ' + pick.goals.map(g => (titles[g] || g).toLowerCase()).join(', ') + '.' : '.'));
      const columns = rows.map(row => ({
        className: (isRec(row) ? 'col-rec' : row.kind === 'current' ? 'col-keep' : row.kind === 'advisor' ? 'col-pi' : 'col-alt'),
        head: [isRec(row) ? el('span', 'rec-badge', 'Recommended for this client') : el('span', 'col-tag', row.kind === 'current' ? 'Today' : row.kind === 'advisor' ? 'Advisor’s proposal' : 'Suggested'),
          el('span', 'col-name', row.kind === 'current' ? 'Keep current' : row.name)]
      }));
      const metric = key => rows.map(row => row.metrics?.[key] ?? null);
      // a "vs keeping" row has nothing to say about keeping itself
      const versus = key => rows.map(row => (row.kind === 'current' ? null : row.metrics?.[key] ?? null));
      body.append(bestTable(columns, [
        ['Chance the money lasts to ' + model.last, '', metric('prob_money_lasts'), 'max', lastsText],
        ['After-tax wealth at ' + model.last + ' vs keeping', 'average, today’s $', versus('wealth_vs_current').map(v => (v === null ? null : model.today(v))), 'max', signedRound],
        ['Bad-case wealth at ' + model.last, '1 in 10, today’s $', metric('p10_after_tax_wealth').map(v => (v === null ? null : model.today(v))), 'max', roundMoney],
        ['Lifetime tax vs keeping', 'today’s $', versus('tax_vs_current').map(v => (v === null ? null : model.today(v))), 'min', signedRound],
        ['Fees and switching charges vs keeping', 'to ' + model.last + ', today’s $', versus('costs_vs_current'), 'min', signedRound],
        ['Yearly fees', '% of the portfolio', metric('yearly_fee_rate'), 'min', v => (v === null ? '—' : percent2(v))],
        ['Best for', '', rows.map(row => row.goals.length), null, (v, i) => rows[i].goals.map((g, k) => { const t = titles[g] || g; return k ? t.charAt(0).toLowerCase() + t.slice(1) : t; }).join(', ') || '—']
      ], 'rt-table plans-table'));
      const missing = (sug?.goals || []).filter(goal => !rows.some(row => row.kind !== 'current' && row.goals.includes(goal.goal)));
      if (missing.length) body.append(el('p', 'result-note', missing.map(goal => goal.title + ': no plan tried beats keeping the current portfolio, so none is shown.').join(' ')));
      body.append(el('p', 'result-note', 'Every plan is tested on the same ' + (sug?.draws || rec.draws) + ' simulated futures. Each suggested plan keeps the money lasting at least as often as today’s (except the safest-income plan, which is judged on that).'));
      // 4.5: one card per plan, the recommended one open
      const cards = el('div', 'plan-cards');
      rows.filter(row => row.kind !== 'current').forEach(row => {
        const open = isRec(row);
        const card = el('details', 'plan-card ' + (open ? 'col-rec' : row.kind === 'advisor' ? 'col-pi' : 'col-alt'),
          el('summary', '', el('span', 'col-tag', open ? 'Recommended' : row.kind === 'advisor' ? 'Advisor’s proposal' : 'Suggested'), el('b', '', row.name)));
        card.open = open;
        const suggestion = (sug?.suggestions || []).find(item => item.title === row.name || item.name === row.name);
        const option = payload.proposed_options.find(o => o.option_name === row.name);
        // an advisor proposal lists its own trades; a generated plan lists the changes the search made
        const moves = option ? movesOf(payload, option) : suggestion ? suggestion.changes : [];
        card.append(el('p', 'plan-k', 'Moves'), moves.length ? el('ul', '', moves.map(text => el('li', '', text))) : el('p', 'muted', 'No holding changes.'));
        const said = rec.plain && !rec.plain.error ? (rec.plain.proposals || []).find(item => item.name === row.name) : null;
        if (said) card.append(el('p', 'plan-k', 'What it changes'), el('p', '', said.verdict + '. ' + said.text), (said.warnings || []).length ? el('ul', 'plain-warnings', said.warnings.map(text => el('li', '', text))) : '');
        else if (row.goals.length) card.append(el('p', 'plan-k', 'Why these moves'), el('p', '', 'Best of the plans tried for ' + row.goals.map(g => (titles[g] || g).toLowerCase()).join(', ') + '.'));
        if (suggestion?.option) {
          const use = el('button', 'btn line', 'Use this as a proposal');
          use.type = 'button';
          use.addEventListener('click', () => addSuggestedProposal(suggestion.option, use));
          card.append(use);
        }
        cards.append(card);
      });
      if (cards.childElementCount) body.append(el('h3', 'rt-h', 'What each plan changes'), cards);
    } else body.append(el('p', 'rt-lede', sug?.note || 'No other plans were found for this portfolio.'));
    if (rec.plain?.mix) details.append(el('h4', 'score-sub', 'Is the stock and bond mix right for the client’s age?'), el('p', '', rec.plain.mix));
    details.append(renderRecommendation(rec));
  }
  // 4.6: the Roth conversion comparison, inside a tax-smart card
  body.append(slot(roth, out => {
    if (!out || out.status === 'none') return el('span');
    return el('section', 'tax-smart', el('p', 'col-tag', 'Tax-smart'), renderRoth(out),
      el('p', 'result-note', 'Converting after 63 can raise Medicare premiums two years later (IRMAA); check the conversion years against that.'));
  }, 'Comparing Roth conversion plans…'));
  details.append(slot(ctx.scores, renderScores, 'Scoring the portfolios…'));
  body.append(details);
  tabs.done('plans');
}

function renderResults(payload, analysis, projections, portfolioRun, comparison, switchRun, scores, recommendation, roth = { status: 'none' }, withdrawal = null) {
  const body = document.getElementById('resultsBody');
  const state = { optionIndex: 0, backtestWindow: 'max', backtestReal: false, real: false, log: true, extra: {} };
  const projection = document.createElement('div');
  const assets = document.createElement('div');
  renderProjectionPanel(projection, assets, payload, analysis, projections, state, portfolioRun);
  setText('resultsHeadline', 'Working out the verdict…');
  const tabs = resultTabs();
  const ctx = { payload, analysis, state, switchRun, scores, withdrawal, projection, assets, tabs };
  // each tab fills when its own calls return; Summary never waits on History
  const fill = (key, sources, render, text) => {
    const panel = tabs.panels[key];
    const note = el('p', 'rt-wait', el('i', 'rt-spin'), text);
    panel.append(note);
    Promise.all(sources).then(values => {
      if (!panel.isConnected) return;   // a newer run replaced these results
      note.remove();
      render(panel, ctx, values);
      tabs.done(key);
      Charts.redrawAll();
    }).catch(error => {   // a tab that cannot be drawn says so instead of staying blank
      if (!panel.isConnected) return;
      note.remove();
      panel.append(el('p', 'result-note', 'This tab could not be shown: ' + (error && error.message ? error.message : error) + '.'));
      tabs.done(key);
    });
  };
  fill('summary', [recommendation, comparison], renderSummaryTab, 'Working out our answer… (the recommendation and the after-tax simulation take about 20 to 40 seconds)');
  renderHistoryTab(tabs.panels.history, ctx);
  fill('future', [comparison, recommendation], renderFutureTab, 'Running the after-tax simulation…');
  fill('plans', [recommendation, comparison, roth], renderPlansTab, 'Looking for a better plan…');
  Promise.resolve(recommendation).then(rec => { if (rec && rec.error) tabs.warn('The recommendation could not run: ' + rec.error); });
  Promise.resolve(comparison).then(value => { if (value && value.error) tabs.warn('The after-tax simulation could not run: ' + value.error); });
  body.replaceChildren(tabs.shell);
  document.getElementById('resultsStale').hidden = true;
  resultsSection.hidden = false;
  Charts.redrawAll();
}

function hideResults() {
  proposalRun = null;
  updateProposalDownload();
  resultsSection.hidden = true;
  document.getElementById('resultsBody').replaceChildren();
}

async function runAnalysis() {
  const button = document.getElementById('run');
  if (button.disabled || !validate()) return;
  button.disabled = true;
  proposalRun = null;
  updateProposalDownload();
  setText('proposalStatus', '');
  setText('status', 'Running analysis…');
  let payload = collectInputs();
  const signature = runSignature(payload, compareSettings());
  const years = projectionYears(payload.client);
  const inflation = payload.client.inflation_assumption === null ? 0.025 : payload.client.inflation_assumption;
  const compare = compareSettings();
  const holdsCommodity = payload.current_holdings.some(h => h.asset_class === 'COMMODITY' && h.current_market_value > 0)
    || payload.proposed_options.some(option => option.holdings.some(h => h.asset_class === 'COMMODITY' && h.proposed_value > 0));
  // a commodity row with a precious-metal product and its tax terms is modelled after tax like any holding; one
  // without them keeps the after-tax cards from running, and the note says which row needs what
  const gaps = commodityGaps(payload);
  const hasCommodity = gaps.length > 0;
  const taxUnavailable = { error: COMMODITY_TAX_NOTE + ' ' + gaps.join('. ') + '.' };
  let recommendRun = hasCommodity ? Promise.resolve(taxUnavailable)
    : postJson('/api/recommend_intake', { ...payload, compare, recommend: {} }).catch(error => ({ error: error.message }));
  // no proposal given: wait for the recommender's suggestion and run everything else against it as the proposal
  const NO_PROPOSAL = 'No proposal was given, and the tool found no change worth trying for these holdings. Add a proposal to compare.';
  if (!payload.proposed_options.length && !hasCommodity) {
    setText('status', 'No proposal given: looking for one to suggest…');
    const rec = await recommendRun;
    if (signature !== runSignature(collectInputs(), compareSettings())) {
      setText('status', 'Inputs changed during analysis. Run it again to refresh.');
      button.disabled = false;
      return;
    }
    recommendRun = Promise.resolve(rec);
    if (rec && rec.suggested_option) payload = { ...payload, proposed_options: [rec.suggested_option] };
  }
  const scoreRun = payload.proposed_options.length && !hasCommodity
    ? postJson('/api/score_intake', { ...payload, compare }).catch(error => ({ error: error.message }))
    : null;
  // the after-tax comparison is slow too, so it draws when it arrives; the same body as the recommender's own check, which reuses it
  const comparisonRun = hasCommodity ? Promise.resolve(taxUnavailable)
    : !payload.proposed_options.length ? Promise.resolve({ error: NO_PROPOSAL })
      : postJson('/api/compare_intake', { ...payload, compare }).catch(error => ({ error: error.message }));
  // will the money last, and what spending would: the current portfolio and every option, on the same simulated
  // markets as the answer at the top, so its "money lasts" figure is the same one
  const withdrawalRun = hasCommodity ? Promise.resolve(taxUnavailable)
    : postJson('/api/withdrawal_intake', { ...payload, withdrawal: { n_draws: compare.n_draws, seed: compare.seed } }).catch(error => ({ error: error.message }));
  // Roth conversion plans, only when a current holding sits in a traditional IRA
  const rothRun = !hasCommodity && payload.current_holdings.some(h => h.account_tax_wrapper === 'TRAD_IRA' && h.current_market_value > 0)
    ? postJson('/api/roth_intake', { ...payload, roth: { n_draws: compare.n_draws, seed: compare.seed } }).catch(error => ({ error: error.message }))
    : { status: 'none' };
  const switchRun = payload.proposed_options.length
    ? (holdsCommodity ? { error: 'The after-tax switch replay has no price history for commodity products yet. See the commodity benchmark backtest above.' }
      : postJson('/api/switch_backtest', payload).catch(error => ({ error: error.message })))
    : { options: [] };
  try {
    const [analysis, portfolioRun, ...projections] = await Promise.all([
      postJson('/api/analyze', payload),
      postJson('/api/project_portfolios', portfolioRequest(payload, years, inflation)).catch(error => ({ error: error.message })),
    ]);
    if (signature !== runSignature(collectInputs(), compareSettings())) {
      setText('status', 'Inputs changed during analysis. Run it again to refresh.');
      return;
    }
    const run = { payload, analysis, comparison: null, signature, ready: false };
    proposalRun = run;
    proposalOption.replaceChildren(...payload.proposed_options.map((option, index) => new Option(option.option_name, String(index))));
    document.getElementById('proposalPicker').hidden = payload.proposed_options.length < 2;
    renderResults(payload, analysis, projections, portfolioRun, comparisonRun, switchRun, scoreRun, recommendRun, rothRun, withdrawalRun);
    updateProposalDownload();
    const done = analysis.status === 'incomplete' ? 'Projections are ready; the backtest could not run.' : 'Analysis complete.';
    // the rest (comparison, score, verdict, switch replay) arrives on its own; the proposal PDF needs the comparison and the replay
    Promise.all([switchRun, comparisonRun, scoreRun, recommendRun, withdrawalRun]).then(
      async ([result, comparison, scores, recommendation, withdrawal]) => {
      if (proposalRun !== run) return;
      const suggested = recommendation?.plain?.suggested_option;
      if (suggested && !recommendation.plain.suggested_name && !hasCommodity) {
        setText('proposalStatus', 'Checking the generated recommendation across scenarios…');
        run.suggestedComparison = await postJson('/api/compare_intake', {
          ...payload, compare, proposed_options: [suggested]
        }, AbortSignal.timeout(120000)).catch(error => ({ error: error.message }));
        if (proposalRun !== run) return;
      }
      run.switchResult = result;
      run.comparison = comparison;
      run.scores = scores;
      run.recommendation = recommendation;
      run.withdrawal = withdrawal;
      run.ready = true;
      updateProposalDownload();
      setText('status', done);
    });
    setText('status', 'The main results are ready. The verdict, comparison and score are still being worked out…');
    resultsSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) {
    setText('status', error && error.backend ? BACKEND_HINT : 'Analysis failed: ' + error.message);
  } finally {
    button.disabled = false;
  }
}
// --- analysis end

function createField([key, labelText, type, required = false, step]) {
  const label = document.createElement('label');
  label.className = 'field';
  label.append(labelText + (required ? ' *' : ''));
  const input = document.createElement(selectChoices[type] ? 'select' : 'input');
  input.name = key;
  input.required = required;
  input.dataset.type = type;
  if (input.tagName === 'SELECT') {
    selectChoices[type].forEach(([value, text]) => input.add(new Option(text, value)));
  } else if (type === 'date') {
    input.type = 'date';
  } else if (type === 'text' || type === 'agelist' || type === 'id' || type === 'ticker' || type === 'schedule') {
    input.type = 'text';
    input.maxLength = type === 'ticker' ? 20 : 160;
    if (type === 'ticker') {
      input.placeholder = 'e.g. AAPL, VFIAX, VTI, BTC';
      input.autocomplete = 'off';
      input.spellcheck = false;
      const note = document.createElement('small');
      note.className = 'ticker-note';
      label.append(input, note);
      return label;
    }
    if (type === 'id') input.readOnly = true;
    if (type === 'agelist') input.placeholder = 'e.g. 60, 70, 80, 90';
    if (type === 'schedule') input.placeholder = 'e.g. 7, 6, 5, 4, 3, 2, 1';
  } else {
    input.type = 'number';
    input.min = type === 'score' || type === 'years' ? '1' : type === 'age' ? '18' : '0';
    input.max = type === 'age' ? '120' : type === 'score' ? '10' : type === 'years' ? '100'
      : type === 'percent' ? (key === 'participation_rate' ? '300' : '100') : '1000000000000';
    input.step = step ?? (['age', 'score'].includes(type) ? '1' : '0.01');
  }
  label.append(input);
  return label;
}

function addFields(target, definitions) {
  definitions.forEach(definition => target.append(createField(definition)));
}

// --- The portfolio's advisory fee: one block for the current portfolio and one in each proposal. It is a fee on the
// whole portfolio, not on a holding: a % of the assets under management, a fixed retainer, or the % plus a
// performance fee above a hurdle rate. A proposal left on "same" pays what the current portfolio pays.
const ADVISORY_FIELDS = [
  ['aum_rate', 'AUM fee (% of the portfolio / year)', 'percent'],
  ['retainer_amount', 'Retainer ($ per billing period)', 'money'],
  ['billing_frequency', 'Billed', 'billing'],
  ['hurdle_rate', 'Hurdle rate (% / year)', 'percent'],
  ['performance_fee_rate', 'Performance fee (% of the return above the hurdle)', 'percent']
];
const ADVISORY_SHOWN = {
  aum: ['aum_rate', 'billing_frequency'],
  retainer: ['retainer_amount', 'billing_frequency'],
  aum_performance: ['aum_rate', 'billing_frequency', 'hurdle_rate', 'performance_fee_rate']
};
const ADVISORY_NOTES = {
  aum: 'Charged on the value of the whole portfolio. Billing more often than yearly takes a part of the rate each time.',
  retainer: 'The same dollar amount each billing period whatever the portfolio is worth, raised by inflation over the years.',
  aum_performance: 'The AUM fee, plus once a year the performance fee on the return above the hurdle. With a 6% hurdle and an 8% year the fee is charged on the 2%.'
};

function syncAdvisory(box) {
  const kind = box.querySelector('[name="fee_type"]').value;
  const shown = ADVISORY_SHOWN[kind] || [];
  ADVISORY_FIELDS.forEach(([name]) => {
    const input = box.querySelector('[name="' + name + '"]');
    input.closest('label').hidden = !shown.includes(name);
    input.required = shown.includes(name) && input.tagName !== 'SELECT';
    input.disabled = !shown.includes(name);   // a hidden box must not block Run with a value the user cannot see
  });
  box.querySelector('.advisory-note').textContent = ADVISORY_NOTES[kind] || '';
}

function createAdvisory(proposal) {
  const box = document.createElement('div');
  box.className = 'advisory';
  const type = createField(['fee_type', proposal ? 'Advisory fee for this proposal' : 'Advisory fee on the current portfolio', proposal ? 'feetypeproposal' : 'feetype']);
  const fields = document.createElement('div');
  fields.className = 'advisory-fields';
  fields.append(type);
  addFields(fields, ADVISORY_FIELDS);
  fields.querySelector('[name="billing_frequency"]').value = 'quarterly';
  fields.querySelector('[name="aum_rate"]').max = '10';   // the server's ceiling (backtest/advisory.py MAX_AUM_RATE)
  const note = document.createElement('p');
  note.className = 'advisory-note hint';
  box.append(fields, note);
  box.addEventListener('change', () => syncAdvisory(box));
  syncAdvisory(box);
  return box;
}

// What the request carries: null for no fee (current) or "same as current" (a proposal).
function readAdvisory(box) {
  if (!box) return null;
  const kind = box.querySelector('[name="fee_type"]').value;
  if (!kind || (kind === 'none' && !box.closest('.pi-option'))) return null;
  const fee = { fee_type: kind };
  (ADVISORY_SHOWN[kind] || []).forEach(name => { fee[name] = readValue(box.querySelector('[name="' + name + '"]')); });
  return fee;
}

// The raw field values, for the saved session.
function advisoryValues(box) {
  const values = {};
  if (box) box.querySelectorAll('input, select').forEach(field => { values[field.name] = field.value; });
  return values;
}

function fillAdvisory(box, values) {
  if (!box) return;
  Object.entries(values || {}).forEach(([name, value]) => {
    const field = box.querySelector('[name="' + name + '"]');
    if (field && value !== '' && value != null) field.value = value;
  });
  syncAdvisory(box);
}

// A fee object from a client file (rates as decimals) as field values (rates as percentages).
function advisoryFromFile(fee, notes) {
  if (!fee || typeof fee !== 'object') return {};
  const values = { fee_type: importedValue('feetype', fee.fee_type, notes) };
  ADVISORY_FIELDS.forEach(([name, , type]) => { values[name] = importedValue(type, fee[name], notes); });
  return values;
}

// A holding row's contract terms (expense ratio, CDSC, annuity terms) go in their own labeled block under the row,
// so they do not land in the row's table columns as unlabeled boxes.
// They fold away (a <details> under the row) so a long annuity contract does not push the ledger apart; the summary
// line says how many are still to fill (ui.js), and the box opens itself when a field in it is needed.
function groupTerms(fields) {
  const box = document.createElement('details');
  box.className = 'terms-box';
  const summary = document.createElement('summary');
  summary.className = 'terms-sum';
  const title = document.createElement('span');
  title.className = 'terms-title';
  title.textContent = 'Contract terms';
  summary.append(title);
  const terms = document.createElement('div');
  terms.className = 'terms';
  CONTRACT_FIELDS.forEach(name => terms.append(fields.querySelector('[name="' + name + '"]').closest('label')));
  box.append(summary, terms);
  fields.append(box);
  return box;
}
addFields(document.querySelector('#identity'), clientFields);
addFields(document.querySelector('#income'), incomeFields);

const currentAdvisory = createAdvisory(false);
document.getElementById('currentAdvisory').append(currentAdvisory);

// --- client defaults: filled into blank fields as real, editable values tagged "default" (the tag goes once the
// advisor edits the field). Personal facts (name, ages, state, incomes) have none. The same value then reaches every
// part of the backend, instead of each falling back to its own guess.
const CLIENT_DEFAULTS = {
  risk_tolerance: () => '5',                       // the middle of the scale; the backtest used 5 when blank
  filing_status: () => 'SINGLE',                   // the tax rates assumed Single when blank
  other_retire_income: () => '0',
  social_security_start_age: () => '67',           // full retirement age for anyone born 1960 or later
  withdrawal_rate_rule: () => '4',                 // the classic sustainable withdrawal rate, in %
  withdrawal_strategy: () => 'conventional',       // taxable, then IRA, then Roth (the engine's default)
  spending_rule: () => 'fixed',
  cash_reserve: () => 'spend_first',
  inflation_assumption: () => '2.5',               // the backend's DEFAULT_INFLATION, in %
  // derived from other fields, and kept in step with them while still a default
  retirement_age: get => String(get('current_age') && Number(get('current_age')) >= 65 ? Number(get('current_age')) + 1 : 65),
  eval_ages: get => {
    const retire = Number(get('retirement_age')) || 65;
    return [...new Set([retire, 70, 80, 90].filter(age => age >= retire))].sort((a, b) => a - b).join(', ');
  },
  annual_income_need: get => (get('current_earned_income') ? String(Math.round(Number(get('current_earned_income')) * 0.8)) : ''),
  min_liquidity_buffer: get => (get('annual_income_need') ? String(Math.round(Number(get('annual_income_need')) / 2)) : '')  // 6 months
};
const clientField = name => document.querySelector('#identity [name="' + name + '"], #income [name="' + name + '"]');

// Retirement spending is one box with a unit: dollars a year, or a % of the balance at retirement. Both inputs stay
// in the form (drafts, imports and defaults know them by name); only the chosen one is shown and used. The choice
// travels as client.spending_input ("dollars" or "rate") in a hidden input, so it is saved and sent with the rest.
const spendingUnit = document.createElement('select');
const spendingChoice = document.createElement('input');
function applySpendingUnit() {
  const need = clientField('annual_income_need'), rate = clientField('withdrawal_rate_rule');
  const byRate = spendingChoice.value === 'rate';
  spendingUnit.value = byRate ? 'rate' : 'dollars';
  need.closest('label').hidden = byRate;
  rate.closest('label').hidden = !byRate;
  if (byRate) {            // the dollar figure is not used: keep it blank, and stop the 80%-of-salary default refilling it
    need.value = '';
    need.dataset.edited = '1';
    delete need.dataset.defaulted;
  } else if (need.value.trim() === '') delete need.dataset.edited;   // back to dollars: the salary default may fill it
}
(function buildSpendingBox() {
  const needLabel = clientField('annual_income_need').closest('label'), rateLabel = clientField('withdrawal_rate_rule').closest('label');
  const box = document.createElement('div');
  box.className = 'spend-box';
  const head = document.createElement('label');
  head.className = 'field';
  head.append('Retirement spending / year, entered as');
  spendingUnit.id = 'spendingUnit';
  [['dollars', 'Dollars a year (today’s money)'], ['rate', '% of the balance at retirement']]
    .forEach(([value, text]) => spendingUnit.add(new Option(text, value)));
  head.append(spendingUnit);
  spendingChoice.type = 'hidden';
  spendingChoice.name = 'spending_input';
  spendingChoice.value = spendingChoice.defaultValue = 'dollars';
  needLabel.firstChild.textContent = 'Amount ($ a year)';
  rateLabel.firstChild.textContent = 'Rate (% of the balance at retirement, taken each year and raised with inflation)';
  needLabel.before(box);
  box.append(head, needLabel, rateLabel, spendingChoice);
  spendingUnit.addEventListener('change', () => {
    spendingChoice.value = spendingUnit.value;
    applySpendingUnit();
    fillDefaults();
    changed();
  });
  applySpendingUnit();
})();

// The client and income fields sit in small titled groups. Layout only: every field keeps its name, and the
// spending box (unit + amount + rate) moves as one piece.
function groupFields(container, groups) {
  container.classList.add('grouped');
  groups.forEach(([title, names, cls]) => {
    const group = document.createElement('div');
    group.className = 'fgroup' + (cls ? ' ' + cls : '');
    const head = document.createElement('p');
    head.className = 'fgroup-k';
    head.textContent = title;
    const grid = document.createElement('div');
    grid.className = 'fields';
    names.forEach(name => {
      const field = container.querySelector('[name="' + name + '"]');
      const unit = field && (field.closest('.spend-box') || field.closest('label'));
      if (unit && !grid.contains(unit)) grid.append(unit);
    });
    group.append(head, grid);
    container.append(group);
  });
}
groupFields(document.querySelector('#identity'), [
  ['The client', ['persona_id', 'persona_name']],
  ['Ages', ['current_age', 'retirement_age', 'eval_ages'], 'g-ages'],
  ['Risk and taxes', ['risk_tolerance', 'state_code', 'filing_status'], 'g-risk']
]);
groupFields(document.querySelector('#income'), [
  ['Income', ['current_earned_income', 'other_retire_income', 'social_security_income', 'social_security_start_age']],
  ['Spending in retirement', ['annual_income_need', 'min_liquidity_buffer', 'inflation_assumption'], 'g-spend'],
  ['How the money is drawn', ['withdrawal_strategy', 'spending_rule', 'cash_reserve'], 'g-draw']
]);

function forgetEdits() {
  Object.keys(CLIENT_DEFAULTS).forEach(name => { delete clientField(name).dataset.edited; delete clientField(name).dataset.defaulted; });
}

// The "default" tag sits inline after the label text, so a long label wraps around it instead of colliding.
function showDefaultTag(field) {
  const label = field.closest('label');
  let caption = label.querySelector(':scope > .field-label');
  if (!caption) {
    caption = document.createElement('span');
    caption.className = 'field-label';
    caption.append(label.firstChild);  // the label's own text node
    label.prepend(caption);
  }
  let tag = caption.querySelector('.default-tag');
  if (field.dataset.defaulted === '1' && !tag) {
    tag = document.createElement('span');
    tag.className = 'default-tag';
    tag.textContent = 'default';
    tag.title = "A suggested value. Edit it to use the client's own.";
    caption.append(tag);
  } else if (field.dataset.defaulted !== '1' && tag) tag.remove();
}

function defaultedNames() {
  return Object.keys(CLIENT_DEFAULTS).filter(name => clientField(name).dataset.defaulted === '1');
}

// Fill every blank default field, and refresh the derived ones the advisor has not edited. `marked` re-tags fields a
// saved session had as defaults.
function fillDefaults(marked = []) {
  marked.forEach(name => { if (clientField(name)) clientField(name).dataset.defaulted = '1'; });
  const get = name => clientField(name).value.trim();
  Object.entries(CLIENT_DEFAULTS).forEach(([name, value]) => {  // in order: retirement age before evaluation ages
    const field = clientField(name);
    if (field.dataset.edited === '1') return;  // typed or cleared by the advisor: left as they set it
    if (field.value.trim() !== '' && field.dataset.defaulted !== '1') return;
    const next = value(get);
    field.value = next;
    if (next === '') delete field.dataset.defaulted;
    else field.dataset.defaulted = '1';
  });
  Object.keys(CLIENT_DEFAULTS).forEach(name => showDefaultTag(clientField(name)));
}

// An asset type's name for the results: the form's label without "(from an imported file)", or the code itself.
function assetName(value) {
  return (assetLabel(value) || String(value || '')).replace(' (from an imported file)', '');
}

function assetLabel(value) {
  const match = KNOWN_ASSETS.find(([code]) => code === value);
  return match ? match[1] : '';
}

function refreshTitle(section) {
  const kind = section.querySelector('[name="asset_class"]').value;
  const selection = section.querySelector('[name="commodity"]').value;
  const label = kind === 'COMMODITY' && selection ? commodityLabel(selection) : assetLabel(kind);
  section.querySelector('h3').textContent = 'Current holding ' + section.dataset.number + (label ? ' · ' + label : '');
}

function changed() {
  dirty = true;
  syncProposed();
  updateSummary();
  saveDraft();
  updateProposalDownload();
}

function nextHoldingId() {
  const used = Array.from(holdings.querySelectorAll('[name="holding_id"]'), field => /^h(\d+)$/.exec(field.value));
  const highest = used.reduce((max, match) => (match ? Math.max(max, Number(match[1])) : max), 0);
  return 'h' + (highest + 1);
}

// --- stock ticker: shown only for an individual stock; checked against the industry map on the backend
const tickerChecks = new Map();

function lookupTicker(ticker) {
  if (!tickerChecks.has(ticker)) {
    tickerChecks.set(ticker, postJson('/api/stock_lookup', { ticker }).catch(error => {
      tickerChecks.delete(ticker);
      throw error;
    }));
  }
  return tickerChecks.get(ticker);
}

function tickerMessage(result, chosen) {
  if (result.status === 'mapped') {
    const reg = result.proxy.regression;
    // plain words for the factor loadings: "market 1.10, size −0.17, value −0.46"
    const FACTOR = { 'Mkt-RF': 'market', SMB: 'size', HML: 'value', RMW: 'profitability', CMA: 'investment', MOM: 'momentum', UMD: 'momentum' };
    const betas = Object.entries(reg.betas).map(([name, value]) => (FACTOR[name] || name) + ' ' + value.toFixed(2).replace('-', '−')).join(', ');
    const industry = String(result.industry_name || result.industry || '').toLowerCase();
    const own = result.own_history;
    return result.ticker + ' is modelled as a ' + industry + ' stock (' + betas + ') for the projection. '
      + (own ? 'The history backtest uses its own prices, ' + String(own.from).slice(0, 4) + ' to ' + String(own.to).slice(0, 4) + ' (dividends not included).'
        : 'No saved prices for it, so the history backtest uses that industry as a stand-in.');
  }
  const why = {
    not_found: 'not in the ticker list', unknown_ticker: 'not in the ticker list', no_sic: 'no industry code on file',
    missing_sic: 'no industry code on file', sic_not_in_49: 'its industry is not one of the 49',
    unsupported_exchange: 'not listed on NYSE or Nasdaq', unsupported_security: 'not an ordinary operating-company stock',
    unclassified_sic: 'its industry code could not be classified'
  };
  const head = (result.ticker || 'Ticker') + ': ' + (why[result.status] || result.status) + '. ';
  return head + (chosen ? 'Projected and tested through the ' + chosen + ' industry you picked.'
    : 'Pick an industry to project and test it through that industry, or a generic single-stock assumption is used.');
}

function setField(el, value) {
  if (el.tagName === 'SELECT' && value && !Array.from(el.options).some(option => option.value === value)) {
    const known = el.name === 'asset_class' ? KNOWN_ASSETS.find(([code]) => code === value) : null;
    let home = el;
    if (known) {   // a type no longer offered: listed under "Other types", by its plain name
      home = el.querySelector('optgroup.legacy-types');
      if (!home) {
        home = document.createElement('optgroup');
        home.className = 'legacy-types';
        home.label = 'Other types';
        el.append(home);
      }
    }
    home.append(new Option(known ? known[1] : value, value));
  }
  el.value = value;
}

function fillIndustries(select) {
  const keep = select.value;
  select.replaceChildren();
  selectChoices.industry.forEach(([value, text]) => select.add(new Option(text, value)));
  select.value = keep;
}

// the 49 industries and the size volatilities come from the backend, so the page never hard-codes them
postJson('/api/industries', {}).then(data => {
  selectChoices.industry = [['', 'Select industry'], ...data.industries.map(([tag, name]) => [tag, tag + ' — ' + name])];
  const label = { large: 'Large (default)', mid: 'Mid-size', small: 'Small' };
  selectChoices.stocksize = [['', label.large + ', ' + Math.round(data.sizes.large * 100) + '% company-specific volatility'],
    ...['mid', 'small'].map(name => [name, label[name] + ', ' + Math.round(data.sizes[name] * 100) + '% company-specific volatility'])];
  document.querySelectorAll('select[name="industry"]').forEach(fillIndustries);
  document.querySelectorAll('select[name="stock_size"]').forEach(select => {
    const keep = select.value;
    select.replaceChildren();
    selectChoices.stocksize.forEach(([value, text]) => select.add(new Option(text, value)));
    select.value = keep;
  });
}).catch(() => { /* backend not running: the industry list stays empty until the page is reloaded */ });

// The account a row's money sits in for tax: its own account type, or an annuity's wrapper. '' is taxable.
function shelter(get) {
  const kind = get('asset_class').value;
  if (kind === 'FIXED_ANNUITY' || kind === 'INDEXED_ANNUITY') {
    return { qualified: 'TRAD_IRA', qualified_roth: 'ROTH_IRA' }[get('annuity_wrapper').value] || '';
  }
  const account = get('account_tax_wrapper').value;
  return account === 'TRAD_IRA' || account === 'ROTH_IRA' ? account : '';
}

// Terms that change nothing in that account, so they are not asked for there (projections/new/assets.py take()):
// a sale inside an IRA or Roth is not taxed, so the purchase date (short or long term) and a commodity's tax
// treatment never apply; a traditional IRA is taxed in full when the money leaves, so its cost basis is never read.
// A Roth keeps the cost basis: money taken out before 59 1/2 is taxed on what is above it.
function noEffect(name, account) {
  if (!account) return false;
  if (name === 'purchase_date' || name === 'commodity_tax_treatment') return true;
  return name === 'cost_basis' && account === 'TRAD_IRA';
}

// The terms are required while the holding is kept or bought; a proposed row that sells it (amount 0) needs none.
// The payout needs a rate or an amount, so each stops being required once the other is typed.
function syncContractRequired(fields) {
  const get = name => fields.querySelector('[name="' + name + '"]');
  const kind = get('asset_class').value;
  const shown = CONTRACT_KINDS[kind] || [];
  const amount = get('proposed_value');
  const kept = !amount || Number(amount.value || 0) > 0;
  get('commodity').required = kind === 'COMMODITY' && kept;
  get('ticker').required = kind === 'CRYPTO' && kept;  // a coin is replayed and projected from its own prices
  const proposedRow = Boolean(amount);  // a proposed row hides the holding-only terms, so they cannot be required there
  const account = shelter(get);
  CONTRACT_FIELDS.forEach(name => {
    get(name).required = shown.includes(name) && kept && !OPTIONAL_TERMS.has(name)
      && !(proposedRow && HOLDING_ONLY_TERMS.has(name))
      && !noEffect(name, account)
      && !(name === 'cost_basis' && account === 'ROTH_IRA')    // only an early Roth withdrawal uses it: optional
      && !(name === 'expense_ratio' && kind === 'REIT');       // a listed REIT has none; a REIT fund gives its own
  });
  if (shown.includes('payout_rate')) {
    const hasAmount = get('payout_amount').value.trim() !== '';
    get('payout_rate').required = kept && !hasAmount;
  }
  refreshMissing();
}

function syncTicker(fields) {
  const get = name => fields.querySelector('[name="' + name + '"]');
  const box = name => get(name).closest('label');
  const input = get('ticker');
  const industry = get('industry');
  const size = get('stock_size');
  const note = box('ticker').querySelector('.ticker-note');
  const kind = get('asset_class').value;
  box('commodity').hidden = kind !== 'COMMODITY';
  if (kind !== 'COMMODITY') get('commodity').value = '';
  box('ticker').hidden = !TICKER_KINDS.has(kind);
  const annuity = CONTRACT_KINDS[kind] || [];  // the contract's terms: shown only for the types that carry them
  const proposedRow = Boolean(get('proposed_value'));  // cost basis and purchase date belong to the current holding
  const contract = kind === 'FIXED_ANNUITY' || kind === 'INDEXED_ANNUITY';  // an annuity's wrapper is its own term
  box('account_tax_wrapper').hidden = contract;
  if (contract) get('account_tax_wrapper').value = '';
  box('advisory_fee').hidden = true;   // no advisory fee is asked for on the page; an imported or restored value still travels
  if (get('roth_conversion_bracket')) {   // a conversion plan only makes sense on a traditional IRA holding
    const hidePlan = contract || get('account_tax_wrapper').value !== 'TRAD_IRA';
    box('roth_conversion_bracket').hidden = hidePlan;
    if (hidePlan) get('roth_conversion_bracket').value = '';
  }
  const account = shelter(get);
  CONTRACT_FIELDS.forEach(name => {
    const unused = !annuity.includes(name) || noEffect(name, account);
    box(name).hidden = unused || (proposedRow && HOLDING_ONLY_TERMS.has(name));
    if (unused) get(name).value = '';
  });
  syncContractRequired(fields);
  // industry and company size depend on what the ticker lookup says
  box('industry').hidden = box('stock_size').hidden = true;
  if (kind !== 'INDIVIDUAL_STOCK') {
    industry.value = size.value = '';
    if (!TICKER_KINDS.has(kind)) input.value = '';
    note.textContent = kind === 'REIT' ? 'A REIT fund (VNQ, VGSLX) replays its own returns; a listed REIT (O, PLD) or a blank ticker follows the FTSE Nareit REIT index.'
      : kind === 'CRYPTO' ? 'The coin symbol, for example BTC or ETH. Start typing to pick from the coins saved in data/crypto.'
      : TICKER_KINDS.has(kind) ? 'The fund ticker, for example ' + (kind === 'ETF' ? 'VTI.' : 'VFIAX.') : '';
    return;
  }
  const ticker = input.value.trim();
  if (!ticker) {
    industry.value = size.value = '';
    note.textContent = 'Enter the ticker to project and test this stock through its industry.';
    return;
  }
  note.textContent = 'Checking…';
  lookupTicker(ticker).then(result => {
    if (input.value.trim() !== ticker) return;
    const mapped = result.status === 'mapped';
    if (mapped) industry.value = size.value = '';
    box('industry').hidden = box('stock_size').hidden = mapped;
    note.textContent = tickerMessage(result, industry.value);
  }, error => {
    if (input.value.trim() === ticker) note.textContent = error && error.name === 'TypeError' ? BACKEND_HINT : error.message;
  });
}

// --- ticker search: a dropdown of the stocks saved in data/stocks or the coins in data/crypto (POST /api/stock_search),
// for stock and crypto holdings.
// Typing still works for any ticker; the list only makes the saved ones quick to pick.
function attachTickerSearch(fields) {
  const input = fields.querySelector('[name="ticker"]'), kindSelect = fields.querySelector('[name="asset_class"]');
  if (!input || input.dataset.search) return;
  input.dataset.search = '1';
  const list = document.createElement('ul');
  list.className = 'ticker-list';
  list.id = 'ticker-list-' + (attachTickerSearch.count = (attachTickerSearch.count || 0) + 1);
  list.setAttribute('role', 'listbox');
  list.hidden = true;
  input.after(list);
  list.addEventListener('mousedown', event => event.preventDefault());  // a click on the scrollbar must not blur the input
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-controls', list.id);
  input.setAttribute('aria-expanded', 'false');
  let results = [], active = -1, token = 0, timer = null;
  const close = () => {
    list.hidden = true;
    active = -1;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  };
  const highlight = index => {
    active = index;
    [...list.children].forEach((item, i) => {
      item.classList.toggle('active', i === index);
      item.setAttribute('aria-selected', String(i === index));
      if (i === index) {
        input.setAttribute('aria-activedescendant', item.id);
        if (item.scrollIntoView) item.scrollIntoView({ block: 'nearest' });
      }
    });
  };
  const choose = row => {
    input.value = row.ticker;
    close();
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));  // the existing handler checks the ticker and updates the page
  };
  const place = () => {  // the row is the positioned parent, so line the list up under the input
    const room = (input.offsetParent ? input.offsetParent.clientWidth : 360) - input.offsetLeft;
    list.style.left = input.offsetLeft + 'px';
    list.style.top = input.offsetTop + input.offsetHeight + 4 + 'px';
    list.style.width = Math.max(input.offsetWidth, Math.min(360, room)) + 'px';
  };
  const draw = (answer, typed) => {
    results = answer.results;
    list.replaceChildren();
    if (!results.length) {
      if (!answer.total) return close();  // nothing saved on this computer: behave as before
      list.append(textBlock('li', 'ticker-empty', answer.kind === 'crypto'
        ? typed + ' is not among the ' + answer.total.toLocaleString('en-US') + ' saved coins. Save it with: python -m investing_data.crypto --symbols ' + typed
        : typed + ' is not among the ' + answer.total.toLocaleString('en-US') + ' saved stocks. It will be looked up as typed.'));
    }
    results.forEach((row, i) => {
      const item = document.createElement('li');
      item.id = list.id + '-' + i;
      item.setAttribute('role', 'option');
      item.append(textBlock('b', 'ticker-sym', row.ticker), textBlock('span', 'ticker-name', row.name),
        textBlock('small', 'ticker-ex', row.exchange));
      item.addEventListener('mousedown', event => { event.preventDefault(); choose(row); });  // before the input loses focus
      list.append(item);
    });
    if (answer.matches > results.length) {
      list.append(textBlock('li', 'ticker-more', (answer.matches - results.length) + ' more: keep typing to narrow it down'));
    }
    place();
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    highlight(results.length ? 0 : -1);
  };
  const search = () => {
    const typed = input.value.trim();
    const kind = SEARCH_KINDS[kindSelect.value];
    if (!kind || !typed) return close();
    const mine = ++token;
    postJson('/api/stock_search', { q: typed, limit: 8, kind }).then(answer => {
      if (mine === token && document.activeElement === input) draw({ ...answer, kind }, typed.toUpperCase());
    }, () => { if (mine === token) close(); });  // the server is not reachable or has no list: leave the field alone
  };
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 150); });
  input.addEventListener('focus', () => { if (input.value.trim()) search(); });
  input.addEventListener('blur', () => { token++; clearTimeout(timer); close(); });
  kindSelect.addEventListener('change', close);
  input.addEventListener('keydown', event => {
    if (list.hidden || !results.length) return;
    if (event.key === 'ArrowDown') { event.preventDefault(); highlight((active + 1) % results.length); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); highlight((active - 1 + results.length) % results.length); }
    else if (event.key === 'Enter' && active >= 0) { event.preventDefault(); choose(results[active]); }
    else if (event.key === 'Escape') { event.preventDefault(); close(); }
  });
}

function wireTicker(fields) {
  const amount = fields.querySelector('[name="proposed_value"]');
  if (amount) amount.addEventListener('input', () => syncContractRequired(fields));
  fields.querySelector('[name="payout_amount"]').addEventListener('input', () => syncContractRequired(fields));
  fields.querySelector('[name="annuity_wrapper"]').addEventListener('change', () => syncTicker(fields));
  fields.querySelector('[name="asset_class"]').addEventListener('change', () => syncTicker(fields));
  fields.querySelector('[name="ticker"]').addEventListener('change', () => { syncTicker(fields); changed(); });
  fields.querySelector('[name="industry"]').addEventListener('change', () => syncTicker(fields));
  fields.querySelector('[name="account_tax_wrapper"]').addEventListener('change', () => syncTicker(fields));
  attachTickerSearch(fields);
  syncTicker(fields);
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
  const termsBox = groupTerms(fields);
  if (!values) termsBox.open = true;   // a holding added by hand: its terms are the next thing to fill
  section.append(heading, fields);
  holdings.append(section);
  const named = name => fields.querySelector('[name="' + name + '"]');
  if (values) {
    Object.entries(values).forEach(([name, value]) => { if (named(name)) setField(named(name), value); });
  } else {
    named('asset_class').value = assetClass;
  }
  wireTicker(fields);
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
    const amount = section.querySelector('[name="current_market_value"]').value;
    map.set(id, {
      asset_class: section.querySelector('[name="asset_class"]').value,
      commodity: section.querySelector('[name="commodity"]').value,
      ticker: section.querySelector('[name="ticker"]').value,
      industry: section.querySelector('[name="industry"]').value,
      stock_size: section.querySelector('[name="stock_size"]').value,
      advisory_fee: section.querySelector('[name="advisory_fee"]').value,
      account_tax_wrapper: section.querySelector('[name="account_tax_wrapper"]').value,
      ...Object.fromEntries(CONTRACT_FIELDS.map(name => [name, section.querySelector('[name="' + name + '"]').value])),
      value: amount
    });
  });
  return map;
}

function refreshProposedTitle(row) {
  const id = row.querySelector('[name="replaces"]').value;
  const kind = row.querySelector('[name="asset_class"]').value;
  const selection = row.querySelector('[name="commodity"]').value;
  const label = kind === 'COMMODITY' && selection ? commodityLabel(selection) : assetLabel(kind);
  const title = row.querySelector('h3');
  if (!id) {
    title.textContent = 'New purchase' + (label ? ' · ' + label : '');
    return;
  }
  const current = currentById().get(id);
  const was = current ? (commodityLabel(current.commodity) || assetLabel(current.asset_class))
    + (current.value !== '' ? ', ' + currency.format(Number(current.value)) : '') : '';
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
  return Array.from(rowsOf(panel).children, row => {
    const entry = {};
    row.querySelectorAll('input, select').forEach(input => {
      entry[input.name] = readValue(input);
    });
    return entry;
  });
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
  panel.append(head, createAdvisory(true), rows);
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
  const termsBox = groupTerms(fields);
  if (focus) termsBox.open = true;
  row.append(heading, fields);
  container.append(row);
  ['asset_class', 'ticker', 'commodity', 'industry', 'stock_size', 'advisory_fee', 'account_tax_wrapper', 'roth_conversion_bracket', ...CONTRACT_FIELDS, 'proposed_value', 'replaces'].forEach(name => {
    if (values[name] !== undefined) setField(fields.querySelector('[name="' + name + '"]'), values[name]);
  });
  wireTicker(fields);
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
        row.querySelector('[name="asset_class"]').value = current.get(id).asset_class;
        row.querySelector('[name="ticker"]').value = current.get(id).ticker;
        row.querySelector('[name="commodity"]').value = current.get(id).commodity;
        setField(row.querySelector('[name="industry"]'), current.get(id).industry);
        row.querySelector('[name="stock_size"]').value = current.get(id).stock_size;
        row.querySelector('[name="advisory_fee"]').value = current.get(id).advisory_fee;
        setField(row.querySelector('[name="account_tax_wrapper"]'), current.get(id).account_tax_wrapper);
        CONTRACT_FIELDS.forEach(name => { setField(row.querySelector('[name="' + name + '"]'), current.get(id)[name]); });
        row.querySelector('[name="proposed_value"]').value = current.get(id).value;
        syncTicker(row.querySelector('.fields'));
      }
    });
    current.forEach((entry, id) => {
      if (!kept.has(id)) addProposed(container, {
        replaces: id, asset_class: entry.asset_class, ticker: entry.ticker, commodity: entry.commodity,
        industry: entry.industry, stock_size: entry.stock_size, advisory_fee: entry.advisory_fee, account_tax_wrapper: entry.account_tax_wrapper,
        ...Object.fromEntries(CONTRACT_FIELDS.map(name => [name, entry[name]])), proposed_value: entry.value
      }, { pristine: true });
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
  refreshMissing();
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
  // a retirement age at or below the current age is a client who is already retired: allowed, and analysed as retired today
  if (evaluation.value.trim() !== '') {
    const ages = parseAges(evaluation.value);
    const floor = retireAt !== null ? retireAt : age;
    if (!ages) evaluation.setCustomValidity('Enter whole ages separated by commas, e.g. 60, 70, 80, 90.');
    else if (ages.some(a => a > 120)) evaluation.setCustomValidity('Evaluation ages must be 120 or less.');
    // ages below the retirement age are not an error: trimEvalAges drops them when the field is left or the form is run
  }
}

// Evaluation ages below the retirement age (the current age when no retirement age is entered) are dropped, not
// rejected: a client file often carries 60, 70, 80, 90 with retirement at 65. Returns the ages it dropped. It runs
// when a field is left, on import and before a run, never while typing (a half-typed "7" would vanish).
function trimEvalAges() {
  const field = name => form.elements[name];
  const evaluation = field('eval_ages');
  const ages = evaluation.value.trim() === '' ? null : parseAges(evaluation.value);
  if (!ages) return [];
  const retireAt = field('retirement_age').value === '' ? null : Number(field('retirement_age').value);
  const age = field('current_age').value === '' ? null : Number(field('current_age').value);
  // the first age that can be evaluated: the retirement age, or today's age for a client who is already past it
  const floor = retireAt !== null && age !== null ? Math.max(retireAt, age) : retireAt !== null ? retireAt : age;
  if (floor === null || !Number.isFinite(floor)) return [];
  const dropped = ages.filter(a => a < floor);
  if (!dropped.length) return [];
  const kept = ages.filter(a => a >= floor);
  // nothing left: fall back to the usual checkpoints from that age on
  evaluation.value = (kept.length ? kept : [...new Set([floor, 70, 80, 90].filter(a => a >= floor))].sort((a, b) => a - b)).join(', ');
  return dropped;
}
function droppedAgesNote(dropped) {
  if (!dropped.length) return '';
  const retireAt = form.elements.retirement_age.value, age = form.elements.current_age.value;
  const retired = retireAt !== '' && age !== '' && Number(age) > Number(retireAt);
  return 'Evaluation age' + (dropped.length > 1 ? 's ' : ' ') + dropped.join(', ') + (dropped.length > 1 ? ' were' : ' was') + ' dropped: below the '
    + (retired ? 'current age of ' + age : retireAt !== '' ? 'retirement age of ' + retireAt : 'current age') + '.';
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
  document.querySelectorAll('#identity input, #identity select, #income input, #income select').forEach(input => {
    client[input.name] = readValue(input);
  });
  if (client.spending_input === 'rate') client.annual_income_need = null;   // spending comes from the rate
  client.client_notes = form.elements.client_notes.value.trim() || null;
  const currentHoldings = Array.from(holdings.children, section => {
    const holding = {};
    section.querySelectorAll('input, select').forEach(input => {
      holding[input.name] = readValue(input);
    });
    return holding;
  });
  // a panel whose rows are all untouched copies of the current holdings is not a proposal: with none, the tool suggests one
  // (the same holdings under a different advisory fee are a proposal too)
  const edited = panel => Array.from(rowsOf(panel).children).some(row => row.dataset.pristine !== '1')
    || readAdvisory(panel.querySelector('.advisory')) !== null;
  const proposedOptions = panels().filter(edited).map(panel => {
    const fee = readAdvisory(panel.querySelector('.advisory'));
    return {
      option_id: 'pi' + panel.dataset.number,
      option_name: panelName(panel),
      holdings: panelHoldings(panel),
      ...(fee ? { advisory: fee } : {})
    };
  });
  const currentFee = readAdvisory(currentAdvisory);
  // the backtest period box adds backtest_years and rolling_step_months; blank years means the standard windows only
  const options = { ...(analysisOptions || {}) };
  delete options.backtest_years;
  delete options.rolling_step_months;
  const years = Number(document.getElementById('btYears').value), step = Number(document.getElementById('btStep').value);
  if (Number.isInteger(years) && years >= 1) {
    options.backtest_years = Math.min(50, years);
    options.rolling_step_months = Number.isInteger(step) && step >= 1 ? Math.min(60, step) : 12;
  }
  return {
    schema_version: 3, currency: 'USD', client, ...(currentFee ? { current_advisory: currentFee } : {}),
    current_holdings: currentHoldings, proposed_options: proposedOptions,
    ...(Object.keys(options).length ? { options } : {})
  };
}

function setText(id, value) {
  document.getElementById(id).textContent = value;
}

function updateSummary() {
  const { client, current_holdings: entries } = collectInputs();
  // The header names the client only once there is one: no placeholder chip before that.
  document.querySelector('.who').hidden = !client.persona_name && !client.persona_id;
  setText('summaryName', client.persona_name || client.persona_id || '');
  setText('summaryId', client.persona_name ? client.persona_id || '' : '');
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
      : (difference > 0 ? currency.format(difference) + ' more than current (new money needed)' : currency.format(-difference) + ' less than current (left as cash)'));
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
    ['Social Security benefit', client.social_security_income, true],
    ['Social Security starts at', client.social_security_start_age],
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
  refreshMissing();
}

function validate() {
  const identifiers = new Set();
  form.querySelectorAll('input').forEach(input => {
    input.setCustomValidity('');
    if (input.required && !input.value.trim()) input.setCustomValidity('Enter this information before continuing.');
    if (input.name === 'holding_id' && input.value.trim()) {
      const identifier = input.value.trim();
      if (identifiers.has(identifier)) input.setCustomValidity('Each holding needs a unique ID.');
      identifiers.add(identifier);
    }
  });
  const droppedAges = droppedAgesNote(trimEvalAges());
  if (droppedAges) setText('status', droppedAges);
  applyAgeRules();
  const invalid = form.querySelector(':invalid');
  const owner = invalid ? invalid.closest('.pi-option') : null;
  if (owner && owner.hidden) setActive(owner);
  return form.reportValidity();
}

// --- required fields: listed beside Run analysis (and outlined in the form) while still empty, so the advisor
// sees what is missing before running rather than after.
function isShown(input) {
  const label = input.closest('label');
  if (label && label.hidden) return false;
  // an inactive proposal tab is hidden but still sent with the analysis, so its fields still count
  for (let node = input.closest('[hidden]'); node; node = node.parentElement && node.parentElement.closest('[hidden]')) {
    if (!node.classList.contains('pi-option')) return false;
  }
  return true;
}

function fieldCaption(input) {
  const label = input.closest('label');
  let first = label && label.firstChild;
  if (first && first.classList && first.classList.contains('field-label')) first = first.firstChild;  // a defaults label
  const text = first && first.nodeType === Node.TEXT_NODE ? first.textContent : input.name;
  return text.replace(/\s*\*\s*$/, '').trim();
}

function rowCaption(input) {
  const row = input.closest('.holding');
  if (!row) return '';
  const option = row.closest('.pi-option');
  const ticker = row.querySelector('[name="ticker"]').value.trim().toUpperCase();
  const kind = (assetLabel(row.querySelector('[name="asset_class"]').value) || 'type not chosen') + (ticker ? ' ' + ticker : '');
  if (!option) return 'Current holding ' + row.dataset.number + ' · ' + kind;
  const id = row.querySelector('[name="replaces"]').value;
  // the proposal's name only when there are several to tell apart
  return (panels().length > 1 ? panelName(option) : 'Proposal') + ' · ' + (id ? id + ' → ' + kind : 'new purchase · ' + kind);
}

function sectionCaption(input) {
  const heading = input.closest('.block') && input.closest('.block').querySelector('h2');
  return heading ? heading.textContent.trim() : 'Form';
}

// Show a needed field: open its proposal tab and its folded terms, then scroll to it.
function jumpTo(input) {
  const owner = input.closest('.pi-option');
  if (owner && owner.hidden) setActive(owner);
  const terms = input.closest('details');
  if (terms) terms.open = true;
  input.scrollIntoView({ behavior: 'smooth', block: 'center' });
  input.focus({ preventScroll: true });
}

function missingRequired() {
  return Array.from(form.querySelectorAll('input, select'))
    .filter(input => input.required && !input.value.trim() && isShown(input));
}

function refreshMissing() {
  const box = document.getElementById('missing');
  if (!box) return;
  const missing = missingRequired();
  const outline = !holdingsSection.hidden;  // no outlines on the very first step, before anything is entered
  form.querySelectorAll('.needs-value').forEach(input => {
    if (missing.includes(input) && outline) return;
    input.classList.remove('needs-value');
    if (input.dataset.autoPlaceholder) { input.placeholder = ''; delete input.dataset.autoPlaceholder; }
  });
  if (outline) {
    missing.forEach(input => {
      input.classList.add('needs-value');
      if (input.tagName === 'INPUT' && !input.placeholder) { input.placeholder = 'Required'; input.dataset.autoPlaceholder = '1'; }
    });
  }
  box.hidden = !missing.length;
  if (!missing.length) { box.replaceChildren(); return; }
  // one line per place (a holding row, a proposal row, a section), grouped under where it sits
  const required = Array.from(form.querySelectorAll('input, select')).filter(input => input.required && isShown(input));
  const groups = new Map();
  missing.forEach(input => {
    const where = rowCaption(input) || sectionCaption(input);
    if (!groups.has(where)) groups.set(where, { inputs: [], place: missingPlace(input) });
    groups.get(where).inputs.push(input);
  });
  const filled = Math.max(required.length - missing.length, 0);
  const top = document.createElement('div');
  top.className = 'ms-top';
  const copy = document.createElement('div');
  copy.className = 'ms-copy';
  const head = document.createElement('p');
  head.className = 'missing-head';
  head.append(textBlock('span', 'ms-k', 'Before the analysis can run'),
    textBlock('span', 'ms-h', (missing.length === 1 ? 'required field is still empty' : 'required fields are still empty')
      + (groups.size > 1 ? ', in ' + groups.size + ' places.' : '.')));
  const meter = document.createElement('div');
  meter.className = 'ms-meter';
  const fill = document.createElement('i');
  fill.style.width = (required.length ? filled / required.length * 100 : 0).toFixed(1) + '%';
  const track = document.createElement('span');
  track.className = 'ms-track';
  track.append(fill);
  meter.append(track, textBlock('span', 'ms-meter-t', filled + ' of ' + required.length + ' required fields filled'));
  copy.append(head, meter);
  top.append(textBlock('b', 'missing-count', String(missing.length)), copy);
  const lists = document.createElement('div');
  lists.className = 'ms-groups';
  const byScope = new Map();
  groups.forEach((group, where) => {
    const scope = group.place.scope;
    if (!byScope.has(scope)) byScope.set(scope, []);
    byScope.get(scope).push([where, group]);
  });
  byScope.forEach((entries, scope) => {
    const block = document.createElement('div');
    block.className = 'ms-group';
    block.append(textBlock('p', 'ms-gk', scope));
    const list = document.createElement('ul');
    list.className = 'missing-list';
    entries.forEach(([where, { inputs, place }]) => {
      const item = document.createElement('li');
      const jump = document.createElement('button');
      jump.type = 'button';
      jump.className = 'missing-item';
      if (place.type !== null) jump.dataset.type = place.type;
      const names = inputs.map(fieldCaption);
      jump.title = names.join('\n');
      jump.setAttribute('aria-label', where + ': ' + names.join(', '));
      const main = document.createElement('span');
      main.className = 'mi-main';
      main.append(textBlock('span', 'mi-where', place.title), textBlock('span', 'mi-sub', place.sub));
      const shown = names.slice(0, names.length > 3 ? 2 : 3).join(', ') + (names.length > 3 ? ', +' + (names.length - 2) + ' more' : '');
      jump.append(textBlock('span', 'mi-no', place.no), main, textBlock('span', 'mi-what', shown),
        textBlock('span', 'mi-n', names.length === 1 ? '1 field' : names.length + ' fields'), textBlock('span', 'mi-go', 'Fill in'));
      jump.addEventListener('click', () => jumpTo(inputs[0]));
      item.append(jump);
      list.append(item);
    });
    block.append(list);
    lists.append(block);
  });
  box.replaceChildren(top, lists);
}

// Where a missing field sits, for the missing-fields list: the group it goes under, a short number, a title and a
// second line. Display only.
function missingPlace(input) {
  const row = input.closest('.holding');
  if (row) {
    const option = row.closest('.pi-option');
    const type = row.querySelector('[name="asset_class"]').value;
    const ticker = row.querySelector('[name="ticker"]').value.trim().toUpperCase();
    const kind = assetLabel(type) || 'Type not chosen';
    if (!option) {
      return { scope: 'Current holdings', no: String(row.dataset.number || '').padStart(2, '0'), title: kind,
        sub: ['Current holding ' + (row.dataset.number || ''), ticker].filter(Boolean).join(' · '), type };
    }
    const id = row.querySelector('[name="replaces"]').value;
    return { scope: panels().length > 1 ? panelName(option) : 'Proposal', no: id || 'New', title: kind,
      sub: [id ? 'Replaces ' + id : 'New purchase', ticker].filter(Boolean).join(' · '), type };
  }
  const block = input.closest('.block');
  const numeral = block && block.querySelector('.n');
  const heading = sectionCaption(input);
  return { scope: 'Client and plan', no: numeral ? numeral.textContent.trim().slice(0, 2) : '—', title: heading, sub: 'Section ' + (numeral ? numeral.textContent.trim().slice(0, 2) : ''), type: null };
}

function buildAddSelect(label, onPick) {
  const select = document.createElement('select');
  select.setAttribute('aria-label', label);
  select.add(new Option('+ Add a holding…', ''));
  ASSET_TYPES.forEach(([value, text]) => select.add(new Option(text, value)));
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
  trimEvalAges();
  applyAgeRules();
  const fields = Array.from(document.querySelectorAll('#identity input, #identity select, #income input, #income select'));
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
  refreshMissing();
}

function snapshot() {
  const client = {};
  document.querySelectorAll('#identity input, #identity select, #income input, #income select').forEach(field => { client[field.name] = field.value; });
  const entries = Array.from(holdings.children, section => {
    const entry = {};
    section.querySelectorAll('input, select').forEach(field => { entry[field.name] = field.value; });
    return entry;
  });
  const proposals = panels().map(panel => ({
    number: Number(panel.dataset.number),
    name: panel.querySelector('[name="option_name"]').value,
    advisory: advisoryValues(panel.querySelector('.advisory')),
    rows: Array.from(rowsOf(panel).children, row => {
      const entry = { pristine: row.dataset.pristine === '1' };
      row.querySelectorAll('input, select').forEach(field => { entry[field.name] = field.value; });
      return entry;
    })
  }));
  return {
    client,
    options: analysisOptions,
    notes: form.elements.client_notes.value,
    advisory: advisoryValues(currentAdvisory),
    holdings: entries,
    proposals,
    activeIndex: panels().indexOf(activePanel),
    defaults: defaultedNames(),  // client fields still holding a default, so a restore keeps their tag
    unlocked: !holdingsSection.hidden,
    unlockedPi: !proposedSection.hidden
  };
}

function isEmptyDraft(draft) {
  const defaults = new Set(draft.defaults || []);  // a field that only holds its default is not the advisor's work
  return !draft.holdings.length && !draft.notes
    && Object.entries(draft.client).every(([name, value]) => value === '' || defaults.has(name));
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
  analysisOptions = draft.options || null;
  form.reset();
  const savedYears = draft.options && draft.options.backtest_years;   // the backtest period box travels in the options
  if (document.getElementById('btYears')) document.getElementById('btYears').value = savedYears || '';
  if (savedYears && document.getElementById('btStep')) document.getElementById('btStep').value = draft.options.rolling_step_months || 12;
  forgetEdits();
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
  if (spendingChoice.value !== 'rate') spendingChoice.value = 'dollars';   // an older session has no choice saved
  applySpendingUnit();                 // before the defaults, so a % entry does not get a dollar default
  fillDefaults(draft.defaults || []);  // blanks (an imported file, an older session) get the defaults
  form.elements.client_notes.value = draft.notes || '';
  currentAdvisory.querySelector('[name="billing_frequency"]').value = 'quarterly';   // form.reset() left it on the first choice
  fillAdvisory(currentAdvisory, draft.advisory);
  draft.holdings.forEach(entry => addHolding('', { ...entry, asset_class: assetCode(entry.asset_class) }));
  if (draft.unlocked || draft.holdings.length) showHoldings();
  const proposals = draft.proposals || (draft.proposed && draft.proposed.length ? [{ name: '', rows: draft.proposed }] : []);
  proposals.forEach(option => {
    const panel = createOption(option.name || '', option.number);
    fillAdvisory(panel.querySelector('.advisory'), option.advisory);
    (option.rows || []).forEach(entry => addProposed(rowsOf(panel), { ...entry, asset_class: assetCode(entry.asset_class) }));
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
  if (event.target.closest('#identity, #income')) {
    if (event.target.name in CLIENT_DEFAULTS) {  // the advisor's own value (or blank): no longer a default
      event.target.dataset.edited = '1';
      delete event.target.dataset.defaulted;
      showDefaultTag(event.target);
    }
    fillDefaults();  // derived defaults follow: income need from earned income, reserve from income need, ...
  }
  if (['current_age', 'retirement_age', 'eval_ages'].includes(event.target.name)) applyAgeRules();
  if (event.target.name === 'option_name') renderTabs();
  const section = event.target.closest('.holding');
  if (section && section.classList.contains('proposed')) {
    section.dataset.pristine = '0';
    if (['asset_class', 'commodity'].includes(event.target.name)) refreshProposedTitle(section);
  } else if (section && ['asset_class', 'commodity'].includes(event.target.name)) refreshTitle(section);
  setText('status', '');
  if (!resultsSection.hidden) document.getElementById('resultsStale').hidden = false;
  changed();
});
document.getElementById('clear').addEventListener('click', () => {
  if (!isEmptyDraft(snapshot()) && !confirm('Clear the client information entered on this page?')) return;
  analysisOptions = null;
  form.reset();
  forgetEdits();
  fillDefaults();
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
fillDefaults();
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

// leaving an age field tidies the evaluation ages (see trimEvalAges); typing never does
form.addEventListener('change', event => {
  if (!['current_age', 'retirement_age', 'eval_ages'].includes(event.target.name)) return;
  const dropped = droppedAgesNote(trimEvalAges());
  if (!dropped) return;
  setText('status', dropped);
  applyAgeRules();
  saveDraft();
});
