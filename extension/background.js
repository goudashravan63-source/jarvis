// Waits for Jarvis on this computer and does what it asks in one tab.
const ADDRESS = "ws://127.0.0.1:8767/";
let socket = null;
let connecting = false;

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const getTab = async () => (await chrome.storage.session.get("tab")).tab;
const setTab = (tab) => chrome.storage.session.set({ tab });

async function currentTab() {
  const saved = await getTab();
  if (saved) {
    const tab = await chrome.tabs.get(saved).catch(() => null);
    if (tab) return tab;
  }
  const [active] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return active;
}

async function loaded(id) {
  await sleep(500);
  for (let tries = 0; tries < 60; tries++) {
    if ((await chrome.tabs.get(id)).status === "complete") break;
    await sleep(250);
  }
}

// only web pages: never settings pages, and never Jarvis's own window
const readable = (url) => /^https?:/.test(url || "") && !/^https?:\/\/(127\.0\.0\.1|localhost)/.test(url);

async function inPage(id, func, arg) {
  await chrome.scripting.executeScript({ target: { tabId: id }, files: ["page.js"] });
  const [frame] = await chrome.scripting.executeScript({ target: { tabId: id }, func, args: [arg] });
  return frame.result;
}

const methods = {
  async observe() {
    const tab = await currentTab();
    if (!tab || !readable(tab.url)) return { url: "", title: "Empty tab", text: "", elements: [] };
    await setTab(tab.id); // stay on this tab even if the owner switches to another
    return inPage(tab.id, () => window.__jarvis.snapshot(), null);
  },
  async goto({ url }) {
    if (!/^https?:/.test(url)) throw new Error("only web pages");
    const saved = await getTab();
    const old = saved && (await chrome.tabs.get(saved).catch(() => null));
    const tab = old
      ? await chrome.tabs.update(old.id, { url, active: true })
      : await chrome.tabs.create({ url, active: true });
    await setTab(tab.id);
    await loaded(tab.id);
    return {};
  },
  async act(action) {
    const tab = await currentTab();
    if (!tab || !readable(tab.url)) throw new Error("no web page open");
    await setTab(tab.id);
    await inPage(tab.id, (a) => window.__jarvis.act(a), action);
    await loaded((await getTab()) || tab.id);
    return {};
  },
  async reset() {
    await chrome.storage.session.remove("tab");
    return {};
  },
};

// a link that opens a new tab: carry on there
chrome.tabs.onCreated.addListener(async (tab) => {
  if (tab.openerTabId && tab.openerTabId === (await getTab())) await setTab(tab.id);
});

// several events start this at once: only one of them may dial
async function connect() {
  if (connecting || (socket && socket.readyState <= WebSocket.OPEN)) return;
  connecting = true;
  try {
    const { token } = await (await fetch(chrome.runtime.getURL("token.json"))).json();
    listen(new WebSocket(`${ADDRESS}?token=${token}`));
  } catch {
    // Jarvis has not run yet
  } finally {
    connecting = false;
  }
}

function listen(ws) {
  socket = ws;
  ws.onmessage = async (event) => {
    const { id, method, params } = JSON.parse(event.data);
    let reply;
    try {
      if (!Object.hasOwn(methods, method)) throw new Error("unknown method");
      reply = { id, result: await methods[method](params || {}) };
    } catch (error) {
      reply = { id, error: String(error.message || error) };
    }
    ws.send(JSON.stringify(reply));
  };
}

// traffic keeps the worker awake; the alarm wakes it to reconnect after Jarvis restarts
setInterval(() => socket?.readyState === WebSocket.OPEN && socket.send("{}"), 20000);
chrome.alarms.create("connect", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(connect);
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
connect();
