import { drawChart, formatDay, formatMoney } from './charts.js';

export function isStockWidget(widget) {
  const isDate = (value) => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)
    && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().startsWith(value);
  if (
    !widget || typeof widget.ticker !== 'string' || !widget.ticker || widget.currency !== 'INR'
    || !['history', 'forecast'].includes(widget.type)
  ) return false;
  if (!Array.isArray(widget.closes) || !widget.closes.length) return false;
  if (!widget.closes.every((item) => item && isDate(item.date) && Number.isFinite(item.close))) return false;
  if (widget.data_through != null && !isDate(widget.data_through)) return false;
  if (widget.missing_dates != null && !(Array.isArray(widget.missing_dates) && widget.missing_dates.every(isDate))) return false;
  return widget.type === 'history' || (
    Array.isArray(widget.bands) && widget.bands.length > 0
    && widget.bands.every((item) => item && isDate(item.date)
      && [item.lower, item.middle, item.upper].every(Number.isFinite)
      && item.lower <= item.middle && item.middle <= item.upper)
  );
}

export function renderStockWidget(slot, widget) {
  const forecast = widget.type === 'forecast';
  const points = forecast ? widget.bands : widget.closes;
  const first = points[0];
  const last = points.at(-1);
  const dateRange = first.date === last.date
    ? formatDay(first.date) : `${formatDay(first.date)} to ${formatDay(last.date)}`;
  const price = forecast ? last.middle : last.close;
  const priceLabel = forecast ? (widget.series_labels?.middle || 'Middle estimate') : 'Last verified close';
  const value = element('strong', 'summary-value', formatMoney(price));
  const context = element('p', 'summary-context', `${priceLabel} · ${formatDay(last.date)}`);
  const summary = element('div', 'summary');
  summary.append(value, context);

  if (forecast && points.length === 1) {
    const bounds = `${formatMoney(last.lower)} to ${formatMoney(last.upper)}`;
    summary.append(element('p', 'summary-range', bounds));
  }

  const area = element('div', 'chart-area');
  const canvas = document.createElement('canvas');
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', `${forecast ? 'Forecast range' : 'Daily closes'} for ${dateRange} in Indian rupees. See chart values below.`);
  area.append(canvas);

  const legend = element('ul', 'legend');
  legend.append(legendItem(widget.series_labels?.closes || 'Verified closes', 'close'));
  if (forecast) {
    legend.append(legendItem(priceLabel, 'estimate'), legendItem(widget.series_labels?.range || 'Forecast range', 'range'));
  }
  const notes = makeNotes(widget, forecast);
  const table = buildValueTable(points, forecast);

  slot.replaceChildren(summary, area, legend, ...notes, table);
  return drawChart(canvas, widget);
}

function legendItem(label, kind) {
  const item = element('li', 'legend-item', label);
  const sample = element('span', `legend-mark legend-mark-${kind}`);
  sample.setAttribute('aria-hidden', 'true');
  item.prepend(sample);
  return item;
}

function makeNotes(widget, forecast) {
  const notes = [];
  if (forecast) {
    if (widget.data_through) notes.push(`Uses verified closes through ${formatDay(widget.data_through)}.`);
    if (widget.coverage_note) notes.push(widget.coverage_note);
    if (widget.stale) notes.push('The most recent completed close is overdue.');
    if (widget.range_explanation) notes.push(widget.range_explanation);
  } else {
    if (widget.missing_dates?.length) notes.push(`Missing closes on ${widget.missing_dates.map((day) => formatDay(day)).join(', ')}.`);
    if (widget.starts_before_saved_history) notes.push('The requested range starts before saved history.');
    if (widget.calendar_coverage_limited) notes.push('The exchange calendar covers only part of the requested range.');
    if (widget.today_close_pending) notes.push('Today’s verified close is pending.');
  }
  return notes.map((note) => element('p', 'chart-note', note));
}

function buildValueTable(points, forecast) {
  const details = element('details', 'values');
  const summary = element('summary', '', 'Chart values');
  const scroll = element('div', 'table-scroll');
  const table = document.createElement('table');
  const heading = table.createTHead().insertRow();
  const columns = forecast ? ['Trading date', 'Lower', 'Estimate', 'Upper'] : ['Trading date', 'Close'];
  for (const label of columns) {
    const header = element('th', '', label);
    header.scope = 'col';
    heading.append(header);
  }
  const body = table.createTBody();
  for (const point of points) {
    const row = body.insertRow();
    row.insertCell().textContent = formatDay(point.date);
    const amounts = forecast ? [point.lower, point.middle, point.upper] : [point.close];
    for (const amount of amounts) row.insertCell().textContent = formatMoney(amount);
  }
  scroll.append(table);
  details.append(summary, scroll);
  return details;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}
