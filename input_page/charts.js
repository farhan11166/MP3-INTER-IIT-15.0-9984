'use strict';
/*
 * Small dependency-free SVG line chart for the results page.
 *
 *   const figure = Charts.line({ xs, series, ... });  container.append(figure);  Charts.redrawAll();
 *
 * Spec
 *   xs        numbers, ascending (timestamps for xKind 'date', or plain numbers)
 *   xKind     'number' (default) or 'date'
 *   xTick     (x) => axis label, number axes only (date axes label the year)
 *   xLabel    (x, i) => tooltip / table heading
 *   series    [{ id, name, color, values, band?: { lo, hi }, area?: 'zero', endLabel?: true }]
 *             color is a CSS value such as 'var(--series-1)'; a series keeps its color whatever is shown
 *   yFormat   (v) => axis label (compact);  valueFormat (v) => tooltip / table value (exact)
 *   yZero     include 0 in the y range;  baseline0  draw 0 as the baseline rule
 *   yScale    'linear' (default) or 'log' (positive values only; equal steps mean equal growth)
 *   points    [{ series, i, text, label? }] emphasised markers (e.g. break-even); label is drawn beside the marker
 *   xBands    [{ from, to, label }] lightly shaded x ranges (e.g. crash periods), clipped to the data
 *   xMarks    [{ x, label }] dashed vertical rules (e.g. "withdrawals start" at retirement)
 *   height, label (accessible name), tableStep (rows in the table view = every Nth point)
 *
 * Marks follow the dataviz spec: 2px lines, 8px end dots with a 2px surface ring, 10% area wash,
 * hairline solid grid. Every value is also in the table view; the tooltip never gates a value.
 */
(function () {
  const NS = 'http://www.w3.org/2000/svg';
  const MARGIN = { top: 14, right: 16, bottom: 30, left: 64 };
  const END_LABEL_ROOM = 112;
  let registry = [];

  function svgEl(tag, attrs, parent) {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs || {}).forEach(([key, value]) => node.setAttribute(key, value));
    if (parent) parent.append(node);
    return node;
  }

  function htmlEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function niceTicks(min, max, count) {
    if (min === max) { min -= 1; max += 1; }
    const raw = (max - min) / count;
    const magnitude = 10 ** Math.floor(Math.log10(raw));
    const norm = raw / magnitude;
    const step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * magnitude;
    const ticks = [];
    // From the last tick at or below the minimum to the first tick at or above the maximum,
    // so the axis always covers every value.
    for (let k = Math.floor(min / step); ; k += 1) {
      ticks.push(Number((k * step).toPrecision(12)));
      if (k * step >= max) break;
    }
    return ticks;
  }

  // Round values (1, 2, 5 x 10^k) inside [min, max] for a log axis, thinned so labels never crowd.
  function logTicks(min, max) {
    const within = multipliers => {
      const found = [];
      for (let power = Math.floor(Math.log10(min)); power <= Math.ceil(Math.log10(max)); power += 1) {
        multipliers.forEach(m => { const tick = m * 10 ** power; if (tick >= min && tick <= max) found.push(tick); });
      }
      return found;
    };
    let ticks = within([1, 2, 5]);
    if (ticks.length > 7) ticks = within([1]);
    if (ticks.length < 3) ticks = within([1, 2, 3, 5, 7]);
    return ticks;
  }

  function dateTicks(min, max) {
    const first = new Date(min).getUTCFullYear();
    const last = new Date(max).getUTCFullYear();
    let step = 1;
    while ((last - first) / step > 7) step += 1;
    const ticks = [];
    for (let year = first; year <= last; year += step) {
      const t = Date.UTC(year, 0, 1);
      if (t >= min - 1 && t <= max) ticks.push({ x: t, text: String(year) });
    }
    return ticks;
  }

  function nearestIndex(xs, x) {
    let lo = 0;
    let hi = xs.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (xs[mid] <= x) lo = mid; else hi = mid;
    }
    return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
  }

  function line(spec) {
    const xs = spec.xs;
    const series = spec.series;
    const hidden = new Set();
    const figure = htmlEl('figure', 'chart');
    const legend = htmlEl('div', 'chart-legend');
    const plot = htmlEl('div', 'chart-plot');
    const svg = svgEl('svg', {
      role: 'img', tabindex: '0', class: 'chart-svg',
      'aria-label': (spec.label || 'Line chart') + '. Use the left and right arrow keys to read values, or open the table view.'
    });
    const tooltip = htmlEl('div', 'chart-tooltip');
    tooltip.hidden = true;
    plot.append(svg, tooltip);

    series.forEach(item => {
      const button = htmlEl('button', 'chart-legend-item');
      button.type = 'button';
      button.setAttribute('aria-pressed', 'true');
      const key = htmlEl('span', 'chart-key');
      key.style.background = item.color;
      button.append(key, htmlEl('span', null, item.name));
      button.addEventListener('click', () => {
        if (hidden.has(item.id)) hidden.delete(item.id);
        else if (series.length - hidden.size > 1) hidden.add(item.id);
        button.setAttribute('aria-pressed', String(!hidden.has(item.id)));
        draw();
      });
      legend.append(button);
    });

    const details = htmlEl('details', 'chart-table');
    details.append(htmlEl('summary', null, 'Table view'));
    details.append(buildTable());
    if (series.length > 1) figure.append(legend);
    figure.append(plot, details);

    let cursor = null;
    let geometry = null;

    function buildTable() {
      const wrap = htmlEl('div', 'result-wrap');
      const table = htmlEl('table', 'result-table');
      const head = table.createTHead().insertRow();
      ['', ...series.map(item => item.name)].forEach((text, index) => {
        const cell = htmlEl('th', null, index === 0 ? (spec.tableHeading || '') : text);
        head.append(cell);
      });
      const body = table.createTBody();
      const step = spec.tableStep || Math.max(1, Math.ceil(xs.length / 40));
      const indices = xs.map((_, i) => i).filter(i => i % step === 0 || i === xs.length - 1);
      indices.forEach(i => {
        const row = body.insertRow();
        row.insertCell().textContent = spec.xLabel ? spec.xLabel(xs[i], i) : String(xs[i]);
        series.forEach(item => {
          const bandText = item.band ? ' (' + spec.valueFormat(item.band.lo[i]) + ' to ' + spec.valueFormat(item.band.hi[i]) + ')' : '';
          row.insertCell().textContent = spec.valueFormat(item.values[i]) + bandText;
        });
      });
      wrap.append(table);
      return wrap;
    }

    function draw() {
      svg.replaceChildren();
      tooltip.hidden = true;
      cursor = null;
      const visible = series.filter(item => !hidden.has(item.id));
      const width = Math.max(320, plot.clientWidth || 720);
      figure.drawnWidth = plot.clientWidth || 0;   // 0 while hidden: the chart is redrawn once it has a real width
      const height = spec.height || 260;
      svg.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
      svg.setAttribute('width', width);
      svg.setAttribute('height', height);

      let lo = Infinity;
      let hi = -Infinity;
      visible.forEach(item => {
        const lows = item.band ? item.band.lo : item.values;
        const highs = item.band ? item.band.hi : item.values;
        lows.forEach(v => { if (v < lo) lo = v; });
        highs.forEach(v => { if (v > hi) hi = v; });
        item.values.forEach(v => { if (v < lo) lo = v; if (v > hi) hi = v; });
      });
      if (!Number.isFinite(lo)) return;
      const isLog = spec.yScale === 'log';
      let yTicks;
      let yMin;
      let yMax;
      if (isLog) {
        lo = Math.max(lo, 1);
        yMin = lo / 1.08;
        yMax = Math.max(hi, lo * 1.5) * 1.08;
        yTicks = logTicks(yMin, yMax);
      } else {
        if (spec.yZero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
        const pad = (hi - lo) * 0.04 || 1;
        yTicks = niceTicks(spec.yZero ? lo : lo - pad, spec.yZero ? hi : hi + pad, 5);
        yMin = yTicks[0];
        yMax = yTicks[yTicks.length - 1];
      }

      const labelled = visible.filter(item => item.endLabel);
      const room = labelled.length && width >= 560 ? END_LABEL_ROOM : 0;
      const left = MARGIN.left;
      const right = width - MARGIN.right - room;
      const top = MARGIN.top;
      const bottom = height - MARGIN.bottom;
      const x0 = xs[0];
      const x1 = xs[xs.length - 1];
      const sx = x => left + (x1 === x0 ? 0 : ((x - x0) / (x1 - x0)) * (right - left));
      const sy = isLog
        ? v => bottom - ((Math.log10(Math.max(v, yMin)) - Math.log10(yMin)) / (Math.log10(yMax) - Math.log10(yMin))) * (bottom - top)
        : v => bottom - ((v - yMin) / (yMax - yMin)) * (bottom - top);

      yTicks.forEach(tick => {
        const zero = spec.baseline0 && tick === 0;
        svgEl('line', { x1: left, x2: right, y1: sy(tick), y2: sy(tick), class: zero ? 'chart-axis' : 'chart-grid' }, svg);
        svgEl('text', { x: left - 8, y: sy(tick) + 4, class: 'chart-tick', 'text-anchor': 'end' }, svg).textContent = spec.yFormat(tick);
      });
      svgEl('line', { x1: left, x2: right, y1: bottom, y2: bottom, class: 'chart-axis' }, svg);
      const xTicks = spec.xKind === 'date' ? dateTicks(x0, x1)
        : niceTicks(x0, x1, 6).filter(t => t >= x0 && t <= x1).map(t => ({ x: t, text: spec.xTick ? spec.xTick(t) : String(t) }));
      xTicks.forEach(tick => {
        svgEl('text', { x: sx(tick.x), y: bottom + 18, class: 'chart-tick', 'text-anchor': 'middle' }, svg).textContent = tick.text;
      });
      // Band labels sit on one line while they fit; one that would run into the label before it drops to a second
      // line, and if that is taken too it is left to the band's tooltip.
      const bandRows = [-Infinity, -Infinity];
      (spec.xBands || []).forEach(band => {
        const from = Math.max(band.from, x0), to = Math.min(band.to, x1);
        if (!(to > from)) return;
        const shade = svgEl('rect', { x: sx(from), y: top, width: Math.max(2, sx(to) - sx(from)), height: bottom - top, class: 'chart-shade' }, svg);
        if (band.label) {
          svgEl('title', {}, shade).textContent = band.label;
          const x = sx(from) + 4, w = band.label.length * 6.2;
          const row = bandRows.findIndex(end => x > end + 6);
          if (row < 0) return;
          bandRows[row] = x + w;
          svgEl('text', { x, y: top + 11 + row * 14, class: 'chart-shade-label' }, svg).textContent = band.label;
        }
      });
      (spec.xMarks || []).forEach(mark => {
        if (mark.x < x0 || mark.x > x1) return;
        svgEl('line', { x1: sx(mark.x), x2: sx(mark.x), y1: top, y2: bottom, class: 'chart-mark' }, svg);
        if (mark.label) svgEl('text', { x: sx(mark.x) + 5, y: top + 11, class: 'chart-mark-label' }, svg).textContent = mark.label;
      });

      visible.forEach(item => {
        const path = values => values.map((v, i) => (i ? 'L' : 'M') + sx(xs[i]).toFixed(1) + ' ' + sy(v).toFixed(1)).join('');
        if (item.band) {
          const upper = item.band.hi.map((v, i) => (i ? 'L' : 'M') + sx(xs[i]).toFixed(1) + ' ' + sy(v).toFixed(1)).join('');
          const lower = item.band.lo.map((v, i) => 'L' + sx(xs[i]).toFixed(1) + ' ' + sy(v).toFixed(1)).reverse().join('');
          svgEl('path', { d: upper + lower + 'Z', class: 'chart-wash', style: 'fill:' + item.color }, svg);
        }
        if (item.area === 'zero') {
          svgEl('path', { d: path(item.values) + 'L' + sx(x1).toFixed(1) + ' ' + sy(0).toFixed(1) + 'L' + sx(x0).toFixed(1) + ' ' + sy(0).toFixed(1) + 'Z', class: 'chart-wash', style: 'fill:' + item.color }, svg);
        }
      });
      visible.forEach(item => {
        svgEl('path', { d: item.values.map((v, i) => (i ? 'L' : 'M') + sx(xs[i]).toFixed(1) + ' ' + sy(v).toFixed(1)).join(''), class: 'chart-line', style: 'stroke:' + item.color }, svg);
      });
      visible.forEach(item => {
        const last = xs.length - 1;
        svgEl('circle', { cx: sx(xs[last]), cy: sy(item.values[last]), r: 4, class: 'chart-dot', style: 'fill:' + item.color }, svg);
      });
      (spec.points || []).forEach(point => {
        const item = visible.find(candidate => candidate.id === point.series);
        if (!item) return;
        const cx = sx(xs[point.i]), cy = sy(item.values[point.i]);
        const marker = svgEl('circle', { cx, cy, r: 5, class: 'chart-dot', style: 'fill:' + item.color }, svg);
        svgEl('title', {}, marker).textContent = point.text;
        if (point.label) {
          const toLeft = cx > (left + right) / 2;   // keep the label inside the plot
          svgEl('text', { x: toLeft ? cx - 9 : cx + 9, y: cy - 9, class: 'chart-point-label', 'text-anchor': toLeft ? 'end' : 'start' }, svg).textContent = point.label;
        }
      });

      // End labels, only where they do not collide; otherwise the legend and tooltip carry the name.
      // A long name wraps onto a second line (by words) before anything is cut; only a third line's worth ends in "…".
      let lastBottom = -Infinity;
      const maxChars = Math.max(6, Math.floor((END_LABEL_ROOM - 14) / 6));  // about 6px a character at 11px
      const wrapName = full => {
        const lines = [''];
        full.split(/\s+/).forEach(word => {
          const line = lines[lines.length - 1];
          if (!line || (line + ' ' + word).length <= maxChars) lines[lines.length - 1] = line ? line + ' ' + word : word;
          else lines.push(word);
        });
        if (lines.length > 2) { lines.length = 2; lines[1] = lines[1].slice(0, maxChars - 1).trimEnd() + '…'; }
        return lines.map(line => (line.length > maxChars ? line.slice(0, maxChars - 1) + '…' : line));
      };
      labelled.map(item => ({ item, y: sy(item.values[xs.length - 1]) })).sort((a, b) => a.y - b.y).forEach(({ item, y }) => {
        const full = item.shortName || item.name;
        const lines = wrapName(full);
        if (!room || y - 9 < lastBottom) return;
        lastBottom = y + 4 + (lines.length - 1) * 13;
        const label = svgEl('text', { x: right + 10, y: y + 4, class: 'chart-end-label' }, svg);
        lines.forEach((line, i) => { svgEl('tspan', { x: right + 10, dy: i ? 13 : 0 }, label).textContent = line; });
        if (lines.join(' ') !== full) svgEl('title', {}, label).textContent = full;
      });

      const guide = svgEl('line', { y1: top, y2: bottom, class: 'chart-guide' }, svg);
      guide.style.display = 'none';
      const dots = visible.map(item => {
        const dot = svgEl('circle', { r: 4, class: 'chart-dot', style: 'fill:' + item.color }, svg);
        dot.style.display = 'none';
        return dot;
      });
      const hit = svgEl('rect', { x: left, y: top, width: right - left, height: bottom - top, fill: 'transparent', class: 'chart-hit' }, svg);
      geometry = { left, right, top, bottom, width, sx, sy, visible, guide, dots };
      hit.addEventListener('pointermove', event => {
        const box = svg.getBoundingClientRect();
        const scale = box.width ? width / box.width : 1;
        const x = x0 + (((event.clientX - box.left) * scale - left) / (right - left)) * (x1 - x0);
        show(nearestIndex(xs, x));
      });
      hit.addEventListener('pointerleave', clear);
    }

    function show(index) {
      if (!geometry) return;
      cursor = index;
      const { sx, sy, visible, guide, dots, width } = geometry;
      const px = sx(xs[index]);
      guide.setAttribute('x1', px);
      guide.setAttribute('x2', px);
      guide.style.display = '';
      visible.forEach((item, k) => {
        dots[k].setAttribute('cx', px);
        dots[k].setAttribute('cy', sy(item.values[index]));
        dots[k].style.display = '';
      });
      tooltip.replaceChildren();
      tooltip.append(htmlEl('div', 'chart-tooltip-title', spec.xLabel ? spec.xLabel(xs[index], index) : String(xs[index])));
      visible.forEach(item => {
        const row = htmlEl('div', 'chart-tooltip-row');
        const key = htmlEl('span', 'chart-key');
        key.style.background = item.color;
        row.append(key, htmlEl('strong', null, spec.valueFormat(item.values[index])), htmlEl('span', 'chart-tooltip-name', item.name));
        tooltip.append(row);
        if (item.band) {
          tooltip.append(htmlEl('div', 'chart-tooltip-sub', 'Range: ' + spec.valueFormat(item.band.lo[index]) + ' to ' + spec.valueFormat(item.band.hi[index])));
        }
      });
      tooltip.hidden = false;
      const wide = tooltip.offsetWidth || 180;
      const placeRight = px + 14 + wide < width;
      tooltip.style.left = (placeRight ? px + 14 : Math.max(4, px - 14 - wide)) + 'px';
      tooltip.style.top = '8px';
    }

    function clear() {
      cursor = null;
      tooltip.hidden = true;
      if (geometry) {
        geometry.guide.style.display = 'none';
        geometry.dots.forEach(dot => { dot.style.display = 'none'; });
      }
    }

    svg.addEventListener('keydown', event => {
      if (event.key === 'Escape') return clear();
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      const next = cursor === null ? xs.length - 1 : cursor + (event.key === 'ArrowRight' ? 1 : -1);
      show(Math.min(xs.length - 1, Math.max(0, next)));
    });
    svg.addEventListener('blur', clear);

    figure.redraw = draw;
    registry.push(figure);
    draw();
    if (watcher) watcher.observe(plot);
    return figure;
  }

  // A chart drawn while its box is closed (a details fold, a card still loading) has no width and falls back to
  // 720px, which then stretches to whatever width the box opens at. The observer redraws it at its real width, and
  // again whenever the column changes (the results rail, a narrower window).
  const watcher = typeof ResizeObserver === 'function' ? new ResizeObserver(entries => {
    entries.forEach(entry => {
      const figure = entry.target.closest('figure.chart');
      const width = entry.contentRect.width;
      if (figure && figure.redraw && figure.isConnected && width > 0 && Math.abs(width - (figure.drawnWidth || 0)) > 1) figure.redraw();
    });
  }) : null;

  let timer = null;
  function redrawAll() {
    registry = registry.filter(figure => figure.isConnected);
    registry.forEach(figure => figure.redraw());
  }
  window.addEventListener('resize', () => {
    clearTimeout(timer);
    timer = setTimeout(redrawAll, 150);
  });

  window.Charts = { line, redrawAll, niceTicks, logTicks };
})();
