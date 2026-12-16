import { HttpAgent } from '@ag-ui/client';
import { isStockWidget, renderStockWidget } from './widgets.js';
import './widgets.css';
import './style.css';

const composer = document.querySelector('#composer');
const prompt = document.querySelector('#prompt');
const send = document.querySelector('#send-message');
const sample = document.querySelector('#sample-request');
const status = document.querySelector('#run-status');
const error = document.querySelector('#run-error');
const messages = document.querySelector('#messages');
const chartSection = document.querySelector('#charts');
const slots = {
  history: document.querySelector('#earlier'),
  forecast: document.querySelector('#next'),
};
const charts = new Map();
const threadId = crypto.randomUUID();
const history = [];

sample.addEventListener('click', () => {
  prompt.value = sample.textContent;
  prompt.focus();
});

composer.addEventListener('submit', async (event) => {
  event.preventDefault();
  const content = prompt.value.trim();
  if (send.disabled || !content) return;

  const turn = document.createElement('div');
  turn.className = 'chat-turn';
  appendMessage(turn, 'user', content);
  messages.hidden = false;
  messages.append(turn);
  scrollToLatestMessage();
  resetCharts();
  error.hidden = true;
  status.textContent = 'Waiting for Stock Advisor…';
  send.disabled = true;
  sample.disabled = true;
  prompt.value = '';
  prompt.readOnly = true;
  prompt.focus();

  const userMessage = { id: crypto.randomUUID(), role: 'user', content };
  const assistantMessages = new Map();
  let completed = false;

  try {
    const agent = new HttpAgent({
      url: new URL('/chat', window.location.href).href,
      threadId,
      initialMessages: [...history, userMessage],
    });
    await agent.runAgent({}, {
      onCustomEvent({ event }) {
        if (event.name === 'stock_widget' && isStockWidget(event.value)) {
          showChart(event.value);
        }
      },
      onTextMessageContentEvent({ event }) {
        const { messageId, delta } = event;
        const nearLatest = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 32;
        if (!assistantMessages.has(messageId)) {
          assistantMessages.set(messageId, appendMessage(turn, 'assistant', ''));
        }
        assistantMessages.get(messageId).appendData(delta);
        if (nearLatest) scrollToLatestMessage();
      },
      onRunFinishedEvent({ outcome }) {
        completed = outcome === 'success';
      },
    });
    if (completed) {
      history.push(userMessage, ...Array.from(assistantMessages, ([id, text]) => ({
        id, role: 'assistant', content: text.data,
      })));
    }
  } catch {
    completed = false;
  } finally {
    if (!completed) {
      turn.remove();
      messages.hidden = !messages.childElementCount;
      resetCharts();
      prompt.value = content;
      error.textContent = 'The reply could not finish. Check that the chat service is running, then send your message again.';
      error.hidden = false;
    }
    status.textContent = completed ? 'Reply complete' : '';
    prompt.readOnly = false;
    send.disabled = false;
    sample.disabled = false;
  }
});

function appendMessage(turn, role, content) {
  const message = document.createElement('div');
  message.className = `chat-message chat-message-${role}`;
  const speaker = document.createElement('strong');
  speaker.textContent = role === 'user' ? 'You' : 'Stock Advisor';
  const paragraph = document.createElement('p');
  const text = document.createTextNode(content);
  paragraph.append(text);
  message.append(speaker, paragraph);
  turn.append(message);
  return text;
}

function scrollToLatestMessage() {
  messages.scrollTop = messages.scrollHeight;
}

function showChart(widget) {
  const slot = slots[widget.type];
  charts.get(widget.type)?.destroy();
  slot.closest('article').hidden = false;
  chartSection.hidden = false;
  charts.set(widget.type, renderStockWidget(slot, widget));
}

function resetCharts() {
  for (const chart of charts.values()) chart.destroy();
  charts.clear();
  for (const slot of Object.values(slots)) {
    slot.replaceChildren();
    slot.closest('article').hidden = true;
  }
  chartSection.hidden = true;
}
