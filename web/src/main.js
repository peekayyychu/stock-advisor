import { HttpAgent } from '@ag-ui/client';
import { isStockWidget, renderStockWidget } from './widgets.js';
import './widgets.css';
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
          const { type } = event.value;
          graphs.get(type)?.destroy();
          graphs.set(type, renderStockWidget(slots[type], event.value));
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

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}
