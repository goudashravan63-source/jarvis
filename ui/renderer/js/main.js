// Page wiring: socket, conversation, action feed, confirm card, mic and playback.
// All text from the server is rendered with textContent / text nodes only.
import { createAudio } from './audio.js';
import { createCore } from './core.js';

const $ = (id) => document.getElementById(id);
const ui = {
  core: $('core'), caption: $('caption'), latency: $('latency'), feed: $('feed'), log: $('log'),
  confirm: $('confirm'), summary: $('confirm-summary'), detail: $('confirm-detail'), yes: $('confirm-yes'), no: $('confirm-no'),
  form: $('composer'), text: $('text'), send: $('send'), mic: $('mic'), micLabel: $('mic-label'),
  conn: $('st-conn'), voice: $('st-voice'), wake: $('st-wake'),
};

const token = new URLSearchParams(location.search).get('token') ?? '';
let socket = null;
let retry = 500;
let online = false;
let serverState = 'idle';
let hello = null;
let micWanted = true;
let micError = '';
let reply = null; // the assistant message currently being streamed
const confirms = []; // waiting questions, the first one is on screen
const tools = new Map();

const audio = createAudio({
  onFrame: (buffer) => {
    // Drop frames rather than queue them up if the link stalls.
    if (socket?.readyState === WebSocket.OPEN && socket.bufferedAmount < 64000) socket.send(buffer);
  },
  onMicLost: () => { micError = 'The microphone disconnected'; setMicShown(false); },
  onPlayingChange: () => refresh(),
  onDrained: () => send({ type: 'speech_done' }),
});
const core = createCore($('reactor'), ui.core, audio.levels);

function send(message) {
  if (socket?.readyState !== WebSocket.OPEN) return false;
  socket.send(JSON.stringify(message));
  return true;
}

// ---- state, caption, status ----
const shownState = () => (audio.playing ? 'speaking' : serverState);

function captionFor(state) {
  if (!online) return 'Waiting for Jarvis to start';
  if (confirms.length) return state === 'listening' && micWanted ? 'Say yes or no' : 'Waiting for your yes or no';
  if (state === 'listening') return micWanted ? 'Listening' : 'Mic is off';
  if (state === 'thinking') return 'Thinking';
  if (state === 'speaking') return 'Speaking';
  if (micError) return micError;
  if (!micWanted) return 'Mic is off. Press the core or type.';
  return hello?.wake ? 'Say “Hey Jarvis” or press the core' : 'Press the core and talk';
}

function refresh() {
  const state = shownState();
  document.body.dataset.state = state;
  document.body.dataset.online = String(online);
  core.set({ mode: state, online, alert: confirms.length > 0 });

  const caption = captionFor(state);
  if (ui.caption.textContent !== caption) ui.caption.textContent = caption;

  const busy = state === 'thinking' || state === 'speaking';
  ui.core.setAttribute('aria-label', busy ? 'Stop Jarvis' : 'Talk to Jarvis');
  ui.core.title = busy ? 'Stop (Esc)' : 'Talk to Jarvis';

  ui.conn.textContent = online ? 'Connected' : 'Reconnecting';
  ui.conn.className = online ? '' : 'bad';
  ui.voice.hidden = ui.wake.hidden = !(online && hello);
  if (hello) {
    ui.voice.textContent = { live: 'Live voice', elevenlabs: 'ElevenLabs voice' }[hello.voice]
      ?? 'System voice';
    const wakeOn = hello.wake && micWanted;
    ui.wake.textContent = wakeOn ? 'Wake word on' : 'Wake word off';
    ui.wake.className = wakeOn ? '' : 'off';
    ui.conn.title = Array.isArray(hello.providers) ? `Models: ${hello.providers.join(', ')}` : '';
  }
  ui.send.disabled = !online || !ui.text.value.trim();
}

// ---- conversation ----
function follow(change) {
  const atEnd = ui.log.scrollHeight - ui.log.scrollTop - ui.log.clientHeight < 60;
  change();
  if (atEnd) ui.log.scrollTop = ui.log.scrollHeight;
}

function addMessage(kind, text) {
  const node = document.createElement('div');
  node.className = kind;
  node.textContent = text;
  follow(() => ui.log.append(node));
  while (ui.log.childElementCount > 200) ui.log.firstElementChild.remove();
  return node;
}

function endReply() {
  reply?.classList.remove('live');
  reply = null;
}

function addDelta(text) {
  if (!reply) reply = addMessage('jarvis live', '');
  follow(() => reply.append(document.createTextNode(text)));
}

// ---- actions ----
const STATUS_TEXT = { running: 'Running', done: 'Done', refused: 'Not run', failed: 'Failed' };

function showTool({ id, name, summary, status }) {
  let item = tools.get(id);
  if (!item) {
    item = document.createElement('li');
    const what = document.createElement('span');
    const how = document.createElement('span');
    what.className = 'what';
    how.className = 'how';
    item.append(what, how);
    tools.set(id, item);
    ui.feed.prepend(item);
    if (tools.size > 50) {
      const [oldId, oldItem] = tools.entries().next().value;
      oldItem.remove();
      tools.delete(oldId);
    }
  }
  item.dataset.status = status;
  item.title = String(name ?? '');
  item.firstChild.textContent = summary || name;
  item.lastChild.textContent = STATUS_TEXT[status] ?? status;
}

// ---- confirm card ----
let armTimer = 0;
let returnFocus = null;

function showConfirm() {
  const next = confirms[0];
  clearTimeout(armTimer);
  if (!next) {
    if (!ui.confirm.hidden) {
      ui.confirm.hidden = true;
      returnFocus?.focus();
      returnFocus = null;
    }
    refresh();
    return;
  }
  if (ui.confirm.hidden) returnFocus = document.activeElement;
  ui.summary.textContent = next.summary;
  ui.detail.textContent = next.detail ?? '';
  ui.detail.hidden = !next.detail;
  ui.confirm.hidden = false;
  // Focus the card, not a button, so a stray Enter or Space answers nothing.
  ui.confirm.focus();
  // A click already on its way must not approve something just shown.
  ui.yes.disabled = true;
  armTimer = setTimeout(() => { ui.yes.disabled = false; }, 600);
  refresh();
}

function answer(ok) {
  const current = confirms[0];
  if (!current || !send({ type: 'confirm', id: current.id, ok })) return;
  confirms.shift();
  showConfirm();
}

function closeConfirm(id) {
  const index = confirms.findIndex((c) => c.id === id);
  if (index < 0) return;
  confirms.splice(index, 1);
  if (index === 0) showConfirm();
}

ui.yes.addEventListener('click', () => answer(true));
ui.no.addEventListener('click', () => answer(false));
ui.confirm.addEventListener('keydown', (event) => {
  if (event.repeat && (event.key === 'Enter' || event.key === ' ')) event.preventDefault();
});

// ---- server messages ----
const seconds = (ms) => `${(ms / 1000).toFixed(ms < 995 ? 2 : 1)} s`;

const handlers = {
  hello: (m) => { hello = m; },
  // a conversation started or ended: bring the window up, or put it away in the tray
  awake: (m) => { if (m.on) window.shell?.showWindow(); else window.shell?.hideWindow(); },
  state: (m) => {
    serverState = m.state;
    window.shell?.setState(m.state);
    if (m.state === 'listening') endReply();
  },
  transcript: (m) => {
    endReply();
    addMessage('you', m.text); // spoken words; typed ones are added on send
    ui.latency.textContent = '';
  },
  delta: (m) => addDelta(m.text),
  done: (m) => {
    endReply();
    if (Number.isFinite(m.first_ms) && Number.isFinite(m.total_ms)) {
      ui.latency.textContent = `First words in ${seconds(m.first_ms)}, finished in ${seconds(m.total_ms)}`;
    }
  },
  speak: (m) => audio.speak(m.text, m.audio),
  speak_pcm: (m) => audio.speakPcm(m.audio),
  speak_end: () => audio.endSpeech(),
  stop_audio: () => audio.drop(),
  reminder: (m) => {
    window.shell?.showWindow();
    endReply();
    addMessage('jarvis', `Reminder: ${m.text}`);
  },
  tool: showTool,
  confirm: (m) => {
    if (confirms.some((c) => c.id === m.id)) return;
    confirms.push(m);
    if (confirms.length === 1) showConfirm();
  },
  confirm_closed: (m) => closeConfirm(m.id),
  error: (m) => { endReply(); addMessage('fault', m.message).setAttribute('role', 'alert'); },
};

function connect() {
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  const ws = new WebSocket(`${scheme}://${location.host}/ws?token=${encodeURIComponent(token)}`);
  socket = ws;
  ws.onopen = () => { online = true; retry = 500; refresh(); };
  ws.onmessage = (event) => {
    if (typeof event.data !== 'string') return;
    let message;
    try { message = JSON.parse(event.data); } catch { return; }
    if (Object.hasOwn(handlers, message?.type)) {
      handlers[message.type](message);
      refresh();
    }
  };
  ws.onclose = () => {
    online = false;
    serverState = 'idle';
    hello = null;
    ui.latency.textContent = '';
    audio.drop();
    endReply();
    confirms.length = 0;
    showConfirm();
    for (const item of tools.values()) {
      if (item.dataset.status !== 'running') continue;
      item.dataset.status = 'failed';
      item.lastChild.textContent = 'Connection lost';
    }
    setTimeout(connect, retry);
    retry = Math.min(retry * 2, 5000);
  };
}

// ---- controls ----
function setMicShown(on) {
  micWanted = on;
  ui.mic.setAttribute('aria-pressed', String(on));
  ui.micLabel.textContent = on ? 'Mic on' : 'Mic off';
  window.shell?.micChanged(on);
  refresh();
}

async function setMic(on) {
  micError = '';
  setMicShown(on);
  if (!on) { audio.stopMic(); return; }
  try {
    await audio.startMic();
  } catch (error) {
    console.warn('Microphone unavailable:', error.name, error.message);
    micError = error.name === 'NotAllowedError'
      ? 'Mic is blocked. Allow it in Windows privacy settings.'
      : 'No microphone found. Plug one in, then turn the mic on.';
    setMicShown(false);
  }
}

function stop() {
  audio.drop();
  send({ type: 'stop' });
  refresh();
}

function listen() {
  if (!micWanted) setMic(true);
  send({ type: 'listen' });
}

ui.core.addEventListener('click', () => {
  const state = shownState();
  if (state === 'thinking' || state === 'speaking') stop();
  else listen();
});
ui.mic.addEventListener('click', () => setMic(!micWanted));
ui.text.addEventListener('input', refresh);
ui.form.addEventListener('submit', (event) => {
  event.preventDefault();
  const text = ui.text.value.trim();
  if (!text || !send({ type: 'text', text })) return;
  endReply();
  addMessage('you', text);
  ui.log.scrollTop = ui.log.scrollHeight;
  ui.text.value = '';
  ui.latency.textContent = '';
  refresh();
});
addEventListener('keydown', (event) => {
  audio.resume();
  if (event.key !== 'Escape' || event.repeat) return;
  event.preventDefault();
  answer(false); // Escape on a question means no.
  stop();
});
addEventListener('pointerdown', () => audio.resume());

// Commands from the desktop shell (tray and global hotkey).
window.shell?.onCommand((command) => {
  if (command === 'listen') { audio.resume(); listen(); }
  else if (command === 'toggle-mic') setMic(!micWanted);
  else if (command === 'hidden') core.set({ paused: true });
  else if (command === 'shown') core.set({ paused: false });
});

refresh();
connect();
setMic(true);
