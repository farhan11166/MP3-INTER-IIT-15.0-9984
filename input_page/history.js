'use strict';

// Standalone historical replay uses the same provider list as the client intake.
(() => {
  const replayForm = document.getElementById('historyForm');
  const assetArea = document.getElementById('historyAssets');
  const run = document.getElementById('historyRun');
  const compare = document.getElementById('historyCompare');
  const resultArea = document.getElementById('historyResults');
  const status = document.getElementById('historyStatus');
  const fundOptions = document.getElementById('fundHistoryOptions');
  const longestOption = document.getElementById('longestHistoryOption');
  const model = document.getElementById('equityModel');
  const modelStatus = document.getElementById('modelStatus');
  const modelResults = document.getElementById('modelResults');
  const fitButton = document.getElementById('fitModel');
  const forecastForm = document.getElementById('forecastForm');
  const forecastButton = document.getElementById('runForecast');
  const percent = new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: 2 });
  const precisePercent = new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: 4 });
  const axisCurrency = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', notation: 'compact', maximumSignificantDigits: 4 });
  const decimal = new Intl.NumberFormat('en-US', { maximumFractionDigits: 3 });
  const basisLabels = { price_return: 'Price return (excludes dividends)', total_return: 'Total return' };
  let primary;
  let second;
  let busy = false;

  function notice(message, error = false) {
    status.setAttribute('role', error ? 'alert' : 'status');
    status.textContent = message;
  }

  function labelControl(text, control) {
    const label = textBlock('label', 'field', text);
    label.append(control);
    return label;
  }

  function assetFields(title, providers, id) {
    const fieldset = document.createElement('fieldset');
    fieldset.id = id;
    fieldset.append(textBlock('legend', '', title));
    const fields = document.createElement('div');
    fields.className = 'fields';
    const kind = document.createElement('select');
    providers.forEach(provider => kind.add(new Option(provider.label, provider.kind)));
    const detail = document.createElement('div');
    fields.append(labelControl('Series', kind), detail);
    fieldset.append(fields);
    let identifier;
    let confirmation;
    let fundMode;

    function render() {
      detail.replaceChildren();
      identifier = null;
      confirmation = null;
      fundMode = null;
      const provider = providers.find(item => item.kind === kind.value);
      if (kind.value === 'FF49_INDUSTRY') {
        identifier = document.createElement('select');
        provider.identifiers?.forEach(item => {
          const value = typeof item === 'string' ? item : item.identifier;
          const label = typeof item === 'string' ? provider.identifier_labels?.[item] || item : item.label || value;
          identifier.add(new Option(label, value));
        });
        if (Array.from(identifier.options).some(option => option.value === 'Softw')) identifier.value = 'Softw';
        detail.append(labelControl('Industry', identifier));
      } else if (kind.value === 'LISTED_EQUITY') {
        identifier = document.createElement('input');
        identifier.required = !fieldset.disabled;
        identifier.maxLength = 20;
        identifier.placeholder = 'e.g. MSFT';
        identifier.autocapitalize = 'characters';
        confirmation = document.createElement('input');
        confirmation.type = 'checkbox';
        confirmation.required = !fieldset.disabled;
        identifier.addEventListener('input', () => { confirmation.checked = false; });
        const confirmLabel = textBlock('label', 'asset-confirm', '');
        confirmLabel.append(confirmation, 'I verified this ticker is a US common stock listed on NYSE or Nasdaq.');
        fundMode = document.createElement('select');
        const labels = {industry_proxy: 'Industry proxy', actual: 'Ticker-level returns'};
        provider.modes.forEach(mode => fundMode.add(new Option(labels[mode] || mode, mode)));
        fundMode.addEventListener('change', () => {
          if (id === 'historyPrimary') {
            updateModelControls();
            modelResults.replaceChildren();
            modelStatus.textContent = '';
          }
        });
        detail.append(labelControl('Ticker', identifier), labelControl('History', fundMode), confirmLabel);
      } else if (kind.value !== 'SP500_INDEX') {
        identifier = document.createElement('input');
        identifier.required = !fieldset.disabled;
        identifier.placeholder = kind.value === 'ETF' ? 'e.g. VOO' : kind.value === 'MUTUAL_FUND' ? 'e.g. VFIAX' : '';
        fundMode = document.createElement('select');
        const labels = {observed: 'Reported returns', backcast: 'Earlier proxy + reported returns', holdings_proxy: 'Holdings estimate'};
        provider.modes.forEach(mode => fundMode.add(new Option(labels[mode] || mode, mode)));
        fundMode.addEventListener('change', updateFundOptions);
        detail.append(labelControl(['ETF','MUTUAL_FUND'].includes(kind.value) ? 'Ticker or SEC Class ID' : 'Identifier', identifier),
          labelControl('History', fundMode));
      } else {
        detail.append(textBlock('p', 'hint', 'Price index. Dividend payments are excluded.'));
      }
    }

    function payload() {
      const asset = { kind: kind.value, mode: kind.value === 'LISTED_EQUITY' ? 'industry_proxy' : 'observed' };
      asset.identifier = identifier ? identifier.value.trim() : 'SP500';
      if (fundMode) asset.mode = fundMode.value;
      if (confirmation) asset.confirmed_us_common_stock = confirmation.checked;
      return asset;
    }

    kind.addEventListener('change', () => {
      render();
      updateFundOptions();
      if (id === 'historyPrimary') {
        updateModelControls();
        modelResults.replaceChildren();
        modelStatus.textContent = '';
      }
    });
    if (id === 'historyComparison' && providers.length > 1) kind.selectedIndex = 1;
    render();
    return { fieldset, kind, payload, render };
  }

  function updateFundOptions() {
    if (!primary || !second) return;
    const comparing = !second.fieldset.hidden;
    const isReportedFund = asset => ['MUTUAL_FUND', 'ETF'].includes(asset.kind) && asset.mode === 'observed';
    fundOptions.hidden = !isReportedFund(primary.payload()) || (comparing && !isReportedFund(second.payload()));
    longestOption.hidden = comparing;
    const { start, end, history_longest } = replayForm.elements;
    const automatic = !fundOptions.hidden && !comparing && history_longest.checked;
    start.disabled = end.disabled = automatic;
  }

  function caption(asset) {
    if (asset.kind === 'SP500_INDEX') return 'S&P 500 Index';
    if (asset.kind === 'LISTED_EQUITY') return asset.identifier + (asset.mode === 'actual' ? ' · ticker-level returns' : ' · industry proxy');
    if (['MUTUAL_FUND', 'ETF'].includes(asset.kind)) return asset.identifier + ' · ' + asset.kind.replace('_', ' ').toLowerCase();
    return asset.identifier + ' · industry portfolio';
  }

  function metricList(metrics) {
    const list = document.createElement('dl');
    list.className = 'history-summary';
    metrics.forEach(([label, value, formatter]) => {
      const item = document.createElement('div');
      item.append(textBlock('dt', '', label), textBlock('dd', '', Number.isFinite(value) ? formatter.format(value) : '—'));
      list.append(item);
    });
    return list;
  }

  function sourceText(source) {
    if (typeof source === 'string') return source;
    if (!source) return '';
    return [...new Set([source.label, source.publisher, source.file, source.path, source.id]
      .filter(value => typeof value === 'string' && value))].join(' · ');
  }

  function renderResult(result) {
    const block = document.createElement('article');
    block.className = 'history-result';
    const title = caption(result.asset);
    block.append(textBlock('h3', '', title));
    if (result.status !== 'ok') {
      block.append(textBlock('p', 'history-meta', result.message || 'Historical data is unavailable for this request.'));
      return block;
    }
    block.append(textBlock('p', 'history-meta',
      [basisLabels[result.return_basis] || result.return_basis, result.frequency + ' observations', result.start + ' to ' + result.end].join(' · ')));
    const source = sourceText(result.source);
    if (source) block.append(textBlock('p', 'history-meta', 'Source · ' + source));
    if (result.mapping) {
      const mapping = result.mapping;
      const values = [mapping.cik && 'CIK ' + mapping.cik, mapping.sic && 'SIC ' + mapping.sic,
        mapping.class_id, mapping.share_name, mapping.valuation_basis, mapping.industry_name || mapping.industry].filter(Boolean);
      if (values.length) block.append(textBlock('p', 'history-meta', values.join(' · ')));
    }
    const metrics = result.metrics;
    block.append(metricList([
      ['Ending balance', metrics.ending_value, currency],
      ['Total return', metrics.total_return, percent],
      ['CAGR', metrics.cagr, percent],
      ['Annualized volatility', metrics.volatility, percent],
      ['Maximum drawdown', metrics.max_drawdown, percent]
    ]));
    const details = document.createElement('details');
    details.className = 'chart-table';
    details.append(textBlock('summary', '', 'Show every observation'));
    details.addEventListener('toggle', () => {
      if (!details.open || details.children.length > 1) return;
      details.append(makeTable(['Date', 'Period return', 'Balance'], result.path.map(row => ({
        cells: [row.date, Number.isFinite(row.period_return) ? percent.format(row.period_return) : '—', currency.format(row.value)]
      }))));
    });
    block.append(Charts.line({
      xs: result.path.map(row => toMs(row.date)), xKind: 'date', xLabel: date => new Date(date).toISOString().slice(0, 10),
      yFormat: value => axisCurrency.format(value), valueFormat: value => currency.format(value), label: 'Historical balance for ' + title,
      series: [{ id: 'balance', name: title, color: 'var(--series-1)', values: result.path.map(row => row.value) }],
      detailTable: details
    }));
    return block;
  }

  function renderResponse(response) {
    resultArea.replaceChildren();
    const results = response.results || [];
    results.forEach(result => resultArea.append(renderResult(result)));
    (response.notes || []).forEach(note => resultArea.append(textBlock('p', 'result-note', note)));
    if (response.comparison_status === 'comparable' && Number.isFinite(response.ending_value_difference)) {
      const label = 'Ending balance difference (' + results[0].asset.identifier + ' minus ' + results[1].asset.identifier + ')';
      resultArea.append(metricList([[label, response.ending_value_difference, currency]]));
    }
    Charts.redrawAll();
  }

  compare.addEventListener('click', () => {
    const adding = second.fieldset.hidden;
    second.fieldset.hidden = !adding;
    second.fieldset.disabled = !adding;
    if (adding) second.render();
    updateFundOptions();
    compare.setAttribute('aria-expanded', String(adding));
    compare.textContent = adding ? 'Remove comparison' : 'Add comparison';
  });

  replayForm.elements.history_longest.addEventListener('change', updateFundOptions);

  replayForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy || !primary) return;
    const { start, end, amount, history_frequency } = replayForm.elements;
    const longest = start.disabled;
    if (!longest && start.value >= end.value) {
      notice('Choose an end date after the start date.', true);
      return;
    }
    const payload = { asset: primary.payload(), amount: amount.valueAsNumber };
    if (longest) payload.longest = true;
    else Object.assign(payload, { start: start.value, end: end.value });
    if (!fundOptions.hidden) payload.frequency = history_frequency.value;
    if (!second.fieldset.hidden) payload.comparison = second.payload();
    busy = true;
    run.disabled = true;
    resultArea.replaceChildren();
    notice('Replaying historical returns…');
    try {
      const response = await postJson('/api/history', payload);
      renderResponse(response);
      notice(response.status === 'ok' ? 'Replay complete.' : 'Some historical data is unavailable for this request.');
    } catch (error) {
      notice(error.name === 'TypeError' ? BACKEND_HINT : error.message, true);
    } finally {
      busy = false;
      run.disabled = false;
    }
  });

  function updateModelControls() {
    const selected = primary.payload();
    model.hidden = selected.kind !== 'FF49_INDUSTRY' && selected.mode !== 'industry_proxy';
    const addedRisk = document.getElementById('concentrationField');
    addedRisk.hidden = primary.kind.value !== 'LISTED_EQUITY';
    forecastForm.elements.concentration.disabled = addedRisk.hidden;
    const benchmark = document.getElementById('benchmarkAssumptions');
    benchmark.hidden = forecastForm.elements.years.valueAsNumber <= 5;
    benchmark.querySelectorAll('input, select').forEach(input => { input.required = !benchmark.hidden; });
  }

  function renderFit(response) {
    const fit = response.fit;
    const data = response.evaluation;
    modelResults.append(textBlock('h3', '', 'Fama–French three-factor fit · ' + caption(response.asset)));
    modelResults.append(textBlock('p', 'history-meta', 'Training period · ' + fit.training_start + ' to ' + fit.training_end));
    modelResults.append(metricList([
      ['Training months', fit.observations, decimal], ['Monthly alpha', fit.alpha, precisePercent], ['Market beta', fit.beta_market, decimal],
      ['Size beta (SMB)', fit.beta_smb, decimal], ['Value beta (HML)', fit.beta_hml, decimal],
      ['R²', fit.r_squared, decimal], ['Monthly residual volatility', fit.residual_monthly_std, percent]
    ]));
    if (!data) return;
    modelResults.append(textBlock('h3', '', 'Expanding-window forecast evaluation'));
    modelResults.append(metricList([
      ['Months evaluated', Array.isArray(data.observations) ? data.observations.length : data.observations, decimal],
      ['Mean absolute monthly error', data.mean_absolute_error, percent],
      ['Monthly RMSE', data.root_mean_squared_error, percent],
      ['Ending balance error', data.ending_balance_error, currency],
      ['Historical max drawdown', data.actual_max_drawdown, percent]
    ]));
    modelResults.append(textBlock('p', 'result-note', 'The walk-forward forecast compounds expected returns. Its path does not measure downside risk.'));
    if (data.information_vintage) modelResults.append(textBlock('p', 'result-note', data.information_vintage));
  }

  function renderForecast(response) {
    const path = response.path;
    const last = path[path.length - 1];
    const assumptions = response.assumptions;
    const title = caption(response.asset);
    modelResults.append(textBlock('h3', '', 'Simulated balances · ' + title));
    modelResults.append(textBlock('p', 'history-meta', 'Ending balances in ' + last.month.slice(0, 7) + '. The shaded band spans the 10th to 90th percentiles.'));
    modelResults.append(metricList([
      ['10th percentile', last.p10, currency], ['Median', last.p50, currency], ['90th percentile', last.p90, currency]
    ]));
    modelResults.append(Charts.line({
      xs: path.map(row => toMs(row.month)), xKind: 'date', xLabel: monthYear,
      tableHeading: 'Month', tableStep: 12, yFormat: value => axisCurrency.format(value), valueFormat: value => currency.format(value),
      label: 'Simulated balances for ' + title,
      series: [{ id: 'forecast', name: 'Median and 10th to 90th percentile range', color: 'var(--series-1)',
        values: path.map(row => row.p50), band: { lo: path.map(row => row.p10), hi: path.map(row => row.p90) } }]
    }));
    const lines = ['Forecast alpha is set to zero.'];
    if (assumptions.concentration_annual_volatility > 0) lines.push(
      'Added stock volatility: ' + percent.format(assumptions.concentration_annual_volatility) + ' per year.');
    if (Number.isFinite(assumptions.benchmark_annual_return)) lines.push(
      'Years after year five taper over ' + assumptions.taper_months + ' months to a ' +
      percent.format(assumptions.benchmark_annual_return) + ' benchmark return per year (' +
      (basisLabels[assumptions.benchmark_basis] || assumptions.benchmark_basis) + ').');
    if (assumptions.information_vintage) lines.push(assumptions.information_vintage);
    modelResults.append(textBlock('p', 'result-note', lines.join(' ')));
  }

  async function runModel(route, extra, render, progress) {
    const fields = [...primary.fieldset.querySelectorAll('input, select'), replayForm.elements.end];
    const invalid = fields.find(field => !field.checkValidity());
    if (invalid) {
      invalid.reportValidity();
      return;
    }
    const asset = primary.payload();
    if (!asset.identifier) {
      modelStatus.textContent = 'Enter the ticker or industry above.';
      return;
    }
    fitButton.disabled = forecastButton.disabled = true;
    modelResults.replaceChildren();
    modelStatus.textContent = progress;
    try {
      const response = await postJson(route, { asset, as_of: replayForm.elements.end.value, ...extra });
      if (response.status !== 'ok') {
        modelStatus.textContent = response.message || 'The model is unavailable for this series.';
        return;
      }
      render(response);
      (response.notes || []).forEach(note => modelResults.append(textBlock('p', 'result-note', note)));
      modelStatus.textContent = '';
      Charts.redrawAll();
    } catch (error) {
      modelStatus.textContent = error.name === 'TypeError' ? BACKEND_HINT : error.message;
    } finally {
      fitButton.disabled = forecastButton.disabled = false;
    }
  }

  fitButton.addEventListener('click', () => runModel('/api/model', {}, renderFit, 'Fitting and evaluating the model…'));
  forecastForm.elements.years.addEventListener('input', updateModelControls);
  forecastForm.addEventListener('submit', event => {
    event.preventDefault();
    const amount = replayForm.elements.amount;
    if (!amount.reportValidity()) return;
    const fields = forecastForm.elements;
    const payload = { amount: amount.valueAsNumber, years: fields.years.valueAsNumber };
    if (!fields.concentration.disabled && fields.concentration.value !== '') {
      payload.concentration_annual_volatility = fields.concentration.valueAsNumber / 100;
    }
    if (payload.years > 5) {
      payload.benchmark_annual_return = fields.benchmark_return.valueAsNumber / 100;
      payload.benchmark_basis = fields.benchmark_basis.value;
      payload.taper_months = fields.taper_months.valueAsNumber;
    }
    runModel('/api/forecast', payload, renderForecast, 'Simulating forecast balances…');
  });

  async function initialize() {
    try {
      const response = await fetch('/api/capabilities');
      if (!response.ok) throw new Error(BACKEND_HINT);
      const { providers } = await response.json();
      setIntakeProviders(providers);
      const available = providers.filter(provider => provider.available && provider.modes.length);
      if (!available.length) {
        notice(providers.map(provider => provider.reason).filter(Boolean).join(' ') || 'No historical data sources are available.', true);
        return;
      }
      primary = assetFields('Primary series', available, 'historyPrimary');
      second = assetFields('Comparison series', available, 'historyComparison');
      second.fieldset.hidden = true;
      second.fieldset.disabled = true;
      assetArea.append(primary.fieldset, second.fieldset);
      updateModelControls();
      run.disabled = false;
      compare.disabled = false;
      notice('');
    } catch (error) {
      notice(BACKEND_HINT, true);
    }
  }

  initialize();
})();
