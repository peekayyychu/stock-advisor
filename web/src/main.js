import { HttpAgent } from '@ag-ui/client';
import { drawChart, formatDay, formatMoney } from './charts.js';
import './style.css';

const button = document.querySelector('#run-demo');
const status = document.querySelector('#run-status');
const results = document.querySelector('#results');
const error = document.querySelector('#run-error');
const responseCard = document.querySelector('#response-card');
const response = document.querySelector('#response');
const sampleRequest = document.querySelector('#sample-request');
const slots = {
  history: document.querySelector('#earlier'),
  forecast: document.querySelector('#next'),
};
const graphs = new Map();

button.addEventListener('click', runDemo);

async function runDemo() {
  resetResults();
  const messages = new Map();
  let failed = false;
  button.disabled = true;
  results.setAttribute('aria-busy', 'true');
  setStatus('Running…', 'running');

  try {
    const agent = new HttpAgent({
      url: new URL('/chat', window.location.href).href,
      threadId: crypto.randomUUID(),
      initialMessages: [{ id: crypto.randomUUID(), role: 'user', content: sampleRequest.textContent }],
    });
    await agent.runAgent({}, {
      onCustomEvent({ event }) {
        if (event.name === 'stock_widget' && isStockWidget(event.value)) {
          showWidget(event.value);
        }
      },
      onTextMessageContentEvent({ event }) {
        let message = messages.get(event.messageId);
        if (!message) {
          message = document.createElement('p');
          messages.set(event.messageId, message);
          response.append(message);
        }
        responseCard.hidden = false;
        message.append(document.createTextNode(event.delta));
      },
      onRunErrorEvent() {
        failed = true;
        showRunError();
      },
    });
    if (!failed) setStatus('Complete', 'complete');
  } catch {
    failed = true;
    showRunError();
  } finally {
    if (!graphs.has('history')) {
      setPlaceholder(slots.history, failed ? 'Run the demo again to load daily closes.' : 'Daily closes are unavailable.');
    }
    if (!graphs.has('forecast')) {
      const note = failed ? 'Run the demo again to load a forecast.' : 'Forecast unavailable. See the response for details.';
      setPlaceholder(slots.forecast, note);
    }
    results.setAttribute('aria-busy', 'false');
    button.disabled = false;
  }
}

function resetResults() {
  for (const graph of graphs.values()) graph.destroy();
  graphs.clear();
  response.replaceChildren();
  responseCard.hidden = true;
  error.hidden = true;
  setPlaceholder(slots.history, 'Loading daily closes…');
  setPlaceholder(slots.forecast, 'Loading forecast…');
}

function showRunError() {
  setStatus('Connection problem', 'error');
  error.textContent = 'The demo run could not finish. Check that the chat service is running and try again.';
  error.hidden = false;
}

function setStatus(message, state) {
  status.textContent = message;
  status.dataset.state = state;
}

function setPlaceholder(slot, message) {
  slot.replaceChildren(element('p', 'placeholder', message));
}

function isStockWidget(widget) {
  const isDate = (value) => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)
    && Number.isFinite(Date.parse(value));
  if (!widget || widget.currency !== 'INR' || !Object.hasOwn(slots, widget.type)) return false;
  if (!Array.isArray(widget.closes) || !widget.closes.length) return false;
  if (!widget.closes.every((item) => item && isDate(item.date) && Number.isFinite(item.close))) return false;
  if (widget.missing_dates && !(Array.isArray(widget.missing_dates) && widget.missing_dates.every(isDate))) return false;
  return widget.type === 'history' || (
    Array.isArray(widget.bands) && widget.bands.length > 0
    && widget.bands.every((item) => item && isDate(item.date)
      && [item.lower, item.middle, item.upper].every(Number.isFinite)
      && item.lower <= item.middle && item.middle <= item.upper)
  );
}

function showWidget(widget) {
  const forecast = widget.type === 'forecast';
  const slot = slots[widget.type];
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

  graphs.get(widget.type)?.destroy();
  slot.replaceChildren(summary, area, legend, ...notes, table);
  graphs.set(widget.type, drawChart(canvas, widget));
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
