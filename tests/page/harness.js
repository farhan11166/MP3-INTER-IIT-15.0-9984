// The results page rendered in jsdom from a saved fixture (tests/page/fixture.json: the demo d305 run through the
// API handlers), plus the form flows that need no server. Run by tests/test_page_render.py; needs node and jsdom
// (NODE_PATH pointing at a folder with node_modules/jsdom). Usage: node harness.js <repo root> <fixture.json>
const { JSDOM } = require('jsdom'); const fs = require('fs');
const root = process.argv[2];
const html = fs.readFileSync(root + '/input_page/index.html', 'utf8').replace(/<script[^>]*src=[^>]*><\/script>/g, '');
const w = new JSDOM(html, { runScripts: 'outside-only', url: 'http://localhost/', pretendToBeVisual: true }).window;
w.eval("window.Charts = new Proxy({}, { get: (_, k) => k === 'redrawAll' ? () => {} : () => document.createElement('div') });");
w.eval(fs.readFileSync(root + '/input_page/app.js', 'utf8') + '\n;window.__t = { renderResults, renderComparison, addHolding, renderWithdrawal, addProposed, renderRoth, renderRecommendation, adoptSuggestion, panels, collectInputs, parseCsv, groupsFromCsv, draftFromGroup, createOption, accountCode, importedValue, showProposed, selectChoices, groupsFromJson, trimEvalAges, applyAgeRules, portfolioRequest, breakEvenText, assetName, money, signedMoney, plainDayOneNote, proposalDocument, addSuggestedProposal, handleImport };');
const fx = JSON.parse(fs.readFileSync(process.argv[3], 'utf8')); const doc = w.document;
const ok = []; const check = (n, c) => { ok.push(c); console.log((c ? 'PASS ' : 'FAIL ') + n); };
const later = (v, ms) => new Promise(r => setTimeout(() => r(v), ms));
const body = () => doc.getElementById('resultsBody').textContent, headline = () => doc.getElementById('resultsHeadline').textContent;
const h2 = () => [...doc.querySelectorAll('#resultsBody h2')].map(h => h.textContent);
(async () => {
  const comparison = later(fx.comparison, 40), scores = later(fx.scores, 20), recommendation = later(fx.recommendation, 80);
  const roth = later(fx.roth, 30), withdrawal = later(fx.withdrawal, 25);
  w.__t.renderResults(fx.payload, fx.analysis, [], { error: 'n/a' }, comparison, { options: [] }, scores, recommendation, roth, withdrawal);
  check('one headline, and it waits for the verdict (not the backtest sentence)', /Working out the verdict/.test(headline()));
  await later(null, 400);
  const fwd = h2().findIndex(t => t.startsWith('Looking forward')), back = h2().findIndex(t => t.startsWith('Looking back'));
  check('sections: forward, back, and a collapsed each-asset fold', fwd >= 0 && back > fwd && !!doc.querySelector('#resultsBody details.results-fold > summary'));
  const heads = [...doc.querySelectorAll('#resultsBody th')].map(th => th.textContent);
  check('no extrapolated wealth-at-age columns in the backtest table', !heads.some(h => /Wealth at|Funds spending/.test(h)));
  check('the backtest sentence is a note inside "Looking back", not the headline', /On real history:/.test(body()) && !/On real history/.test(headline()));
  const plain = fx.recommendation.plain && !fx.recommendation.plain.error ? fx.recommendation.plain : null;
  check('headline is the plain answer (or the lead verdict with its confidence)', plain ? headline() === plain.headline + '.' : /^(Switch to:|Keep the current portfolio).*confidence\)$/.test(headline()));
  check('lead card rendered (plain answer with its reasons, or the three checks)', !!doc.querySelector('.lead-card') && (plain ? /Our answer/.test(doc.querySelector('.lead-card').textContent) : /Projection/.test(doc.querySelector('.lead-card').textContent)));
  check('comparison card rendered with the history table', /What the simulations are drawn from/.test(body()) && /Stocks, funds and ETFs/.test(body()) && /weight on history/.test(body()));
  const sc = [...doc.querySelectorAll('.score-card')].find(card => /^Portfolio score/.test(card.textContent)).textContent;
  check('score card is the score only: ranking table and how it compares with current', /One number per portfolio/.test(sc) && /Vs\. current/.test(sc) && /higher in \d of \d test groups/.test(sc));
  check('score card explains the split, tolerance and no cap', /risk tolerance \(/.test(sc) && /50% holdings/.test(sc) && /wealth \d+%/.test(sc) && /runs out loses those points/.test(sc));
  check('holding drop-downs show return before costs and cost to leave', /before costs/.test(sc) && !/Cost to leave or enter/.test(sc));
  const wc = doc.querySelector('.withdrawal-card');
  check('withdrawal card rendered with the sustainable spending table and reasons', !!wc && /Safe spending \/ year \(lasts in 9 of 10\)/.test(wc.textContent) && wc.querySelectorAll('tbody tr').length >= 1 && /the money lasts|why the money runs out/.test(wc.textContent));
  const strat = [...doc.querySelectorAll('.strategy-notes li')].map(li => li.textContent);
  const offered = w.__t.selectChoices.assetclass.map(([code]) => code);
  check('corporate bond and other are no longer offered as holding types', !offered.includes('CORPORATE_BOND') && !offered.includes('OTHER') && offered.includes('ETF'));
  check('withdrawal card lists the other withdrawal strategies for the current portfolio in dollars', strat.length >= 2 && strat.some(t => /IRA first/.test(t)) && strat.some(t => /guardrails/i.test(t)) && strat.every(t => /\d a year|little difference/.test(t)));
  const strategySel = doc.querySelector('#income [name=withdrawal_strategy]'), ruleSel = doc.querySelector('#income [name=spending_rule]'), reserveSel = doc.querySelector('#income [name=cash_reserve]');
  check('form offers the withdrawal order, spending rule and cash reserve as selects with the conventional defaults', strategySel && strategySel.tagName === 'SELECT' && strategySel.value === 'conventional' && ruleSel && ruleSel.value === 'fixed' && reserveSel && reserveSel.value === 'spend_first' && [...strategySel.options].some(o => o.value === 'bracket_0.12'));
  check('withdrawal card leads with the suggested rate, says how spending was set and the sell order', !!wc.querySelector('.withdrawal-suggestion') && /the rate (could rise to|should come down to|is about right at)|There is room for more|That is too much|That is about right/.test(wc.textContent) && /Spending is the dollar amount entered/.test(wc.textContent) && /taxable accounts first, then traditional IRAs/.test(wc.textContent));
  const under = w.__t.renderWithdrawal(fx.withdrawal_underfunded).textContent;
  check('underfunded client: shows years short, a lower spending level and the capital needed', /years short/.test(under) && /why the money runs out/.test(under) && /more invested now|more than 3x the portfolio/.test(under));
  const rc = doc.querySelector('.roth-card');
  check('Roth card rendered with verdict, four plans and the bracket tops', !!rc && /Convert:|Keep the traditional IRA/.test(rc.textContent) && rc.querySelectorAll('tbody tr').length >= 4 && /22% up to/.test(rc.textContent));
  check('withdrawal and Roth cards render empty on status none', w.__t.renderWithdrawal({ status: 'none', note: 'x' }).textContent === '' && w.__t.renderRoth({ status: 'none' }).textContent === '');
  // the form
  w.__t.addHolding('ETF'); w.__t.addHolding('FIXED_ANNUITY');
  const rows = [...doc.querySelectorAll('#holdings .holding')];
  const acct = rows.map(r => r.querySelector('[name=account_tax_wrapper]').closest('label').hidden);
  check('account type shown for an ETF and hidden for an annuity', acct[0] === false && acct[1] === true);
  w.__t.addHolding('MONEY_MARKET');
  const cashRow = [...doc.querySelectorAll('#holdings .holding')].pop(), feeOf = r => r.querySelector('[name=advisory_fee]');
  check('no advisory fee field on any row, and no fee column header', feeOf(cashRow).closest('label').hidden && feeOf(rows[0]).closest('label').hidden && !/Fee \(%\)/.test(doc.querySelector('.ledger-head.cur').textContent));
  const wrapperCodes = w.__t.selectChoices.annuitywrapper.map(([code]) => code);
  check('annuity tax wrapper offers non-qualified, traditional IRA and Roth IRA', wrapperCodes.includes('non_qualified') && wrapperCodes.includes('qualified') && wrapperCodes.includes('qualified_roth'));
  const box = doc.createElement('div'); doc.body.append(box);
  w.__t.addProposed(box, { asset_class: 'ETF', ticker: 'VTI', account_tax_wrapper: 'TAXABLE', roth_conversion_bracket: '0.22' });
  w.__t.addProposed(box, { asset_class: 'ETF', ticker: 'VTI', account_tax_wrapper: 'TRAD_IRA', roth_conversion_bracket: '0.22' });
  const plan = [...box.querySelectorAll('[name=roth_conversion_bracket]')];
  check('Roth plan hidden and cleared on a taxable row, kept on a traditional IRA row', plan[0].closest('label').hidden && plan[0].value === '' && !plan[1].closest('label').hidden && plan[1].value === '0.22');
  const acctSel = plan[1].closest('.fields').querySelector('[name=account_tax_wrapper]');
  acctSel.value = 'ROTH_IRA'; acctSel.dispatchEvent(new w.Event('change'));
  check('changing the account away from a traditional IRA hides the plan', plan[1].closest('label').hidden && plan[1].value === '');
  const sug = { option_id: 'recommended', option_name: 'Suggested (not recommended): Trim X', holdings: [
    { replaces: 'h1', asset_class: 'SP500_INDEX', ticker: 'SP500', proposed_value: 1000, account_tax_wrapper: 'TRAD_IRA', advisory_fee: 0.01 },
    { replaces: null, asset_class: 'BOND_FUND', ticker: 'BND', proposed_value: 500, account_tax_wrapper: 'TAXABLE', expense_ratio: 0.0005 }] };
  const recCard = w.__t.renderRecommendation({ ...fx.recommendation, suggested_option: sug, suggested_is_recommended: false });
  check('recommendation card explains the suggested proposal and offers to add it', /No proposal was given, so the tool suggested one/.test(recCard.textContent) && /does not beat keeping/.test(recCard.textContent) && !!recCard.querySelector('button.adopt-suggestion'));
  const before = w.__t.panels().length;
  w.__t.adoptSuggestion(sug);
  const panel = w.__t.panels()[w.__t.panels().length - 1];
  const vals = [...panel.querySelectorAll('.holding.proposed')].map(r => [r.querySelector('[name=replaces]').value, r.querySelector('[name=asset_class]').value, r.querySelector('[name=account_tax_wrapper]').value, r.querySelector('[name=proposed_value]').value]);
  check('adopting the suggestion adds a proposal panel with its rows and accounts', w.__t.panels().length === before + 1 && vals.length >= 2 && vals[0][1] === 'SP500_INDEX' && vals[0][2] === 'TRAD_IRA' && vals[0][3] === '1000' && vals[1][1] === 'BOND_FUND');
  w.__t.showProposed();
  const editedPanels = () => w.__t.panels().filter(p => [...p.querySelectorAll('.holding.proposed')].some(r => r.dataset.pristine !== '1')).length;
  const panelsBefore = w.__t.panels().length;
  w.__t.createOption();
  const sent = w.__t.collectInputs().proposed_options.length;
  check('untouched proposal panels are dropped from the run; edited ones are sent', w.__t.panels().length === panelsBefore + 1 && sent === editedPanels() && sent < w.__t.panels().length);
  const csv = fs.readFileSync(root + '/data/sample_clients.csv', 'utf8');
  const groups = w.__t.groupsFromCsv(w.__t.parseCsv(csv));
  const notes = { untyped: 0, unreadable: 0 };
  const d0 = w.__t.draftFromGroup(groups[0], notes);
  check('CSV import maps ci_* columns and builds a proposal', groups.length >= 1 && d0.holdings.length >= 1 && d0.holdings[0].holding_id !== '' && d0.holdings[0].asset_class !== '' && d0.proposals.length === 1 && d0.proposals[0].rows.length >= 1);
  check('non-qualified wrapper is taxable; $1,200 reads as 1200', w.__t.accountCode('non-qualified') === 'TAXABLE' && w.__t.importedValue('money', '$1,200', notes) === '1200');
  const d305 = JSON.parse(fs.readFileSync(root + '/data/sample_inputs/demos/d305_traditional_ira_roth_question.json', 'utf8'));
  const dj = w.__t.draftFromGroup(w.__t.groupsFromJson(d305)[0], notes);
  check('JSON import keeps the traditional IRA account and the Roth plan on the proposal', dj.holdings[0].account_tax_wrapper === 'TRAD_IRA' && dj.proposals[0].rows[0].roth_conversion_bracket === '0.22' && dj.proposals[1].rows[0].account_tax_wrapper === 'ROTH_IRA');
  const folded = n => { const d = [...doc.querySelectorAll('details')].find(x => x.querySelector('summary') && x.querySelector('summary').textContent.startsWith(n)); return d ? d.open : null; };
  check('hidden by default: candidates, history basis, per-asset analysis', folded('Everything tried') === false && folded('The history behind') === false && folded('Analysis of each asset') === false);
  check('no per-holding projection charts and no bad-year settings', !/Compare with|Every method in numbers|Random bad years/.test(body()));
  // the portfolio's advisory fee: a block under the current holdings and one in each proposal
  const feeBox = doc.querySelector('#currentAdvisory .advisory'), set = (boxEl, name, value) => { const f = boxEl.querySelector('[name=' + name + ']'); f.value = value; f.dispatchEvent(new w.Event('change', { bubbles: true })); };
  const shownIn = boxEl => [...boxEl.querySelectorAll('label')].filter(l => !l.hidden).map(l => l.querySelector('input, select').name).join(',');
  check('advisory fee starts as none and sends nothing', shownIn(feeBox) === 'fee_type' && !('current_advisory' in w.__t.collectInputs()));
  set(feeBox, 'fee_type', 'aum'); set(feeBox, 'aum_rate', '1');
  const aumSent = w.__t.collectInputs().current_advisory;
  check('AUM fee asks for the rate and billing frequency and sends the rate as a decimal', shownIn(feeBox) === 'fee_type,aum_rate,billing_frequency' && aumSent.fee_type === 'aum' && aumSent.aum_rate === 0.01 && aumSent.billing_frequency === 'quarterly');
  set(feeBox, 'fee_type', 'retainer'); set(feeBox, 'retainer_amount', '500'); set(feeBox, 'billing_frequency', 'monthly');
  const retSent = w.__t.collectInputs().current_advisory;
  check('retainer asks for the amount per billing period', shownIn(feeBox) === 'fee_type,retainer_amount,billing_frequency' && retSent.retainer_amount === 500 && retSent.billing_frequency === 'monthly' && !('aum_rate' in retSent));
  set(feeBox, 'fee_type', 'aum_performance'); set(feeBox, 'hurdle_rate', '6'); set(feeBox, 'performance_fee_rate', '20');
  const perfSent = w.__t.collectInputs().current_advisory;
  check('performance fee adds the hurdle and the share above it', shownIn(feeBox) === 'fee_type,aum_rate,billing_frequency,hurdle_rate,performance_fee_rate' && perfSent.hurdle_rate === 0.06 && perfSent.performance_fee_rate === 0.2);
  const feePanel = w.__t.panels()[0], panelBox = feePanel && feePanel.querySelector('.advisory');
  set(panelBox, 'fee_type', 'none');
  const feeOption = w.__t.collectInputs().proposed_options.find(o => o.option_id === 'pi' + feePanel.dataset.number);
  check('a proposal has its own fee block, "same as current" by default, and sends its own choice', [...panelBox.querySelector('[name=fee_type]').options][0].value === '' && !!feeOption && feeOption.advisory.fee_type === 'none');
  const feeDraft = w.__t.draftFromGroup(w.__t.groupsFromJson({ client: {}, current_advisory: { fee_type: 'aum', aum_rate: 0.0125, billing_frequency: 'semi_annual' }, current_holdings: [], proposed_options: [{ option_id: 'pi1', advisory: { fee_type: 'retainer', retainer_amount: 900, billing_frequency: 'annual' }, holdings: [] }] })[0], notes);
  check('a client file brings its advisory fees back as field values', feeDraft.advisory.fee_type === 'aum' && feeDraft.advisory.aum_rate === '1.25' && feeDraft.advisory.billing_frequency === 'semi_annual' && feeDraft.proposals[0].advisory.retainer_amount === '900');
  // a client who is already retired: accepted by the form, evaluation ages before today dropped, cross-check retires today
  const ageField = name => doc.querySelector('#clientForm [name=' + name + ']') || doc.querySelector('[name=' + name + ']');
  ageField('current_age').value = '67'; ageField('retirement_age').value = '65'; ageField('eval_ages').value = '60, 65, 70, 80, 90';
  const droppedAges = w.__t.trimEvalAges(); w.__t.applyAgeRules();
  check('a retired client is accepted, and evaluation ages before today are dropped', ageField('retirement_age').validity.valid && droppedAges.join() === '60,65' && ageField('eval_ages').value === '70, 80, 90');
  const retiredRequest = w.__t.portfolioRequest({ client: { current_age: 67, retirement_age: 65 }, current_holdings: [], proposed_options: [] }, 23, 0.025);
  check('the cross-check projection takes a retired client as retiring today', retiredRequest.retirement.retirement_age === 67);
  check('no cost to earn back is said in words, not as 0.0 yrs', w.__t.breakEvenText(0, 0) === 'Not needed (no cost)' && w.__t.breakEvenText(500, 0) === '0.0 yrs' && w.__t.breakEvenText(500, 99) === 'Not within horizon');
  check('asset codes and a few cents below zero are not shown raw', w.__t.assetName('SP500_INDEX') === 'S&P 500 index' && w.__t.money(-0.2) === '$0' && w.__t.signedMoney(-0.2) === '$0' && w.__t.signedMoney(12) === '+$12');
  check('day-one notes are in plain words', /from the annuity is not reinvested/.test(w.__t.plainDayOneNote('$191,000 of CONTRACT money is not allocated by the PI and is held as cash')) && /nothing sold there pays for it/.test(w.__t.plainDayOneNote('TAXABLE: sale proceeds after costs cover 0.0% of the proposed purchases; each purchase is scaled down')));
  // boxes that change nothing in an account are not asked for there
  w.__t.addHolding('ETF');
  const basisRow = [...doc.querySelectorAll('#holdings .holding')].pop(), fld = n => basisRow.querySelector('[name=' + n + ']');
  const state = n => (fld(n).closest('label').hidden ? 'hidden' : fld(n).required ? 'required' : 'optional');
  const taxable = [state('cost_basis'), state('purchase_date'), state('exit_surrender_pct')].join();
  set(basisRow, 'account_tax_wrapper', 'TRAD_IRA'); const ira = [state('cost_basis'), state('purchase_date')].join();
  set(basisRow, 'account_tax_wrapper', 'ROTH_IRA'); const rothState = [state('cost_basis'), state('purchase_date')].join();
  set(basisRow, 'account_tax_wrapper', 'TAXABLE');
  check('taxable ETF needs cost basis and purchase date and has no CDSC box; a traditional IRA asks neither; a Roth keeps an optional cost basis',
    taxable === 'required,required,hidden' && ira === 'hidden,hidden' && rothState === 'optional,hidden' && state('cost_basis') === 'required');
  w.__t.addHolding('REIT'); const reitRow = [...doc.querySelectorAll('#holdings .holding')].pop();
  w.__t.addHolding('FIXED_ANNUITY'); const faRow = [...doc.querySelectorAll('#holdings .holding')].pop(), fa = n => faRow.querySelector('[name=' + n + ']');
  const nonQualified = !fa('cost_basis').closest('label').hidden && fa('cost_basis').required;
  set(faRow, 'annuity_wrapper', 'qualified');
  check('a listed REIT need not give an expense ratio; an annuity inside a traditional IRA is not asked its cost basis',
    !reitRow.querySelector('[name=expense_ratio]').required && nonQualified && fa('cost_basis').closest('label').hidden);
  // the proposal PDF of a proposal the comparison refused: one line where the figures would be, the reason first in the notes
  const twoOptions = [{ option_id: 'a', option_name: 'Breaks a rule', holdings: [] }, { option_id: 'b', option_name: 'Compared', holdings: [] }];
  const block = { name: 'Base', comparison: { 90: { difference_after_tax: 5 } }, strategies: { PI: {} } };
  const refusedRun = { payload: { ...fx.payload, proposed_options: twoOptions },
    analysis: { series: [{ option_id: 'a', unpriced_costs: { PI: ['an unpriced cost'] } }, { option_id: 'b' }], holdings: [{ message: 'a holding note' }] },
    comparison: { options: ['Compared'], refused: { 'Breaks a rule': 'Row 2: over the contribution limit' },
      plain: { Compared: { scenarios: [block] } }, overall: { Compared: { verdict: 'Keep' } },
      verdicts: { Base: { Compared: { prob_lasts: 0.9 } } }, monte_carlo: { Base: { draws: 100, CI: { prob_money_lasts: 0.9 } } } },
    switchResult: { options: [{ name: 'Compared', yearly: { summary: { periods: 10 } } }] } };
  const refusedDoc = w.__t.proposalDocument(refusedRun, 0), comparedDoc = w.__t.proposalDocument(refusedRun, 1);
  check('a refused proposal\'s report says it was not compared and gives the reason first in its notes; the compared one is untouched',
    /was not compared/.test(refusedDoc.comparison.error) && refusedDoc.historical.series.unpriced_costs.PI[0] === 'Not compared: Row 2: over the contribution limit'
    && refusedDoc.historical.issues[0].message === 'Not compared: Row 2: over the contribution limit' && refusedDoc.historical.issues.length === 2
    && !comparedDoc.comparison.error && comparedDoc.switch_replay.yearly.summary.periods === 10 && comparedDoc.historical.issues.length === 1
    && !comparedDoc.historical.series.unpriced_costs && comparedDoc.alternatives[0].verdict === undefined && comparedDoc.alternatives[1].verdict === 'Keep');
  // found in the whole-codebase check: what the page keeps, converts and sends
  const fundRequest = w.__t.portfolioRequest({ client: { current_age: 50, retirement_age: 65 }, proposed_options: [],
    current_holdings: [{ holding_id: 'h1', asset_class: 'ETF', ticker: 'SHY', current_market_value: 1000 },
      { holding_id: 'h2', asset_class: 'MONEY_MARKET', ticker: 'X', current_market_value: 1000 }] }, 20, 0.025);
  check('a fund sends its ticker with the projection request, so a bond or gold fund is modelled by what it holds',
    fundRequest.portfolios[0].holdings[0].ticker === 'SHY' && fundRequest.portfolios[0].holdings[1].ticker === undefined);
  const percentNotes = { untyped: 0, unreadable: 0 };
  check('a rate in a file is a fraction, with a % sign it is a percent, and one that cannot be read is counted',
    w.__t.importedValue('percent', '0.0075', percentNotes) === '0.75' && w.__t.importedValue('percent', '0.75%', percentNotes) === '0.75'
    && percentNotes.unreadable === 0 && w.__t.importedValue('percent', 'about one', percentNotes) === '' && percentNotes.unreadable === 1);
  w.confirm = () => true; w.Element.prototype.scrollIntoView = function () {};   // jsdom has neither; an import asks before replacing the form
  const readSample = path => { const data = JSON.parse(fs.readFileSync(root + '/data/sample_inputs/' + path, 'utf8')); return Array.isArray(data) ? data[0] : data; };
  w.__t.handleImport('d301.json', JSON.stringify(readSample('demos/d301_funded_pre_retiree.json')));
  const kept = w.__t.collectInputs();
  check('an imported Treasury holding stays a Treasury (the comparison treats it as a bond, not as cash)',
    kept.current_holdings.map(h => h.asset_class).join() === 'SP500_INDEX,TREASURY,MONEY_MARKET'
    && kept.proposed_options[1].holdings.some(h => h.asset_class === 'TREASURY'));
  const brief = readSample('demos/brief_2_3_client.json');
  w.__t.handleImport('brief.json', JSON.stringify({ ...brief, proposed_options: [] }));
  w.__t.addSuggestedProposal({ ...brief.proposed_options[0], option_name: 'Added from a suggestion' });
  const addedAnnuity = w.__t.collectInputs().proposed_options.find(o => o.option_name === 'Added from a suggestion')
    .holdings.find(h => h.asset_class === 'FIXED_ANNUITY');
  check('"Add as a proposal" shows every rate the server sent as a percent: an annuity keeps 3.25% and 10% free withdrawal',
    addedAnnuity.fixed_rate === 0.0325 && addedAnnuity.free_withdrawal_pct === 0.1);
  console.log((ok.filter(Boolean).length) + ' of ' + ok.length + ' checks passed');
  process.exit(ok.every(Boolean) ? 0 : 1);
})().catch(e => { console.log('ERROR', e.stack.split('\n').slice(0, 5).join('\n')); process.exit(1); });
