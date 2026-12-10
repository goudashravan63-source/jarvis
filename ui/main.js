// Thin desktop shell: starts the Jarvis server, shows its page, adds tray and hotkey.
const { app, BrowserWindow, Menu, Tray, globalShortcut, ipcMain, nativeImage, session, shell } = require('electron');
const { spawn, spawnSync } = require('node:child_process');
const crypto = require('node:crypto');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');

const PORT = 8766;
const ORIGIN = `http://127.0.0.1:${PORT}`;
const ROOT = path.resolve(__dirname, '..');
const HOTKEY = 'Control+Shift+Space';
const LOGIN_ITEM = { path: process.execPath, args: [`"${__dirname}"`, '--hidden'] };
const token = crypto.randomBytes(32).toString('hex');

let win = null;
let orb = null;
const STATES = ['idle', 'listening', 'thinking', 'speaking'];
let tray = null;
let server = null;
let micOn = true;
let quitting = false;
let loaded = false;
let hotkeyOk = false;
let serverTail = '';

function findUv() {
  const dirs = (process.env.PATH || '').split(path.delimiter);
  dirs.push(path.join(process.env.USERPROFILE || '', '.local', 'bin'));
  return dirs.map((d) => path.join(d, 'uv.exe')).find((p) => fs.existsSync(p));
}

function portOpen() {
  return new Promise((resolve) => {
    const socket = net.connect({ host: '127.0.0.1', port: PORT });
    const end = (open) => { socket.destroy(); resolve(open); };
    socket.once('connect', () => end(true));
    socket.once('error', () => end(false));
    socket.setTimeout(500, () => end(false));
  });
}

// A plain message page for "starting" and for failures. All text is escaped.
function notice(title, body = '') {
  const escape = (s) => s.replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  const html = `<!DOCTYPE html><meta charset="utf-8"><title>Jarvis</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<body style="background:#05070d;color:#dce8f5;font:15px/1.6 'Segoe UI',sans-serif;display:grid;place-content:center;min-height:90vh;margin:0;padding:0 32px">
<h1 style="font-weight:400;font-size:20px;margin:0 0 8px">${escape(title)}</h1>
<pre style="color:#8393ab;font:13px/1.5 Consolas,monospace;white-space:pre-wrap;max-width:80ch;margin:0">${escape(body)}</pre>`;
  loaded = false;
  win?.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`).catch(() => {});
}

function fail(title, body) {
  console.error(`${title}: ${body}`);
  notice(title, body);
  showWindow();
}

async function startServer() {
  if (await portOpen()) {
    fail(`Port ${PORT} is already in use`, 'Another Jarvis is probably still running.\nClose it, then start Jarvis again.');
    return;
  }
  const uv = findUv();
  if (!uv) {
    fail('uv was not found', 'Install uv, or add it to PATH, then start Jarvis again.');
    return;
  }

  const log = fs.createWriteStream(path.join(app.getPath('userData'), 'server.log'));
  log.on('error', () => {});
  const keep = (chunk) => {
    // The server prints its address; the token must not end up in the log or on screen.
    const text = String(chunk).replaceAll(token, '***');
    if (log.writable) log.write(text);
    serverTail = (serverTail + text).slice(-2000);
  };

  server = spawn(uv, ['run', 'python', '-m', 'app'], {
    cwd: ROOT,
    env: { ...process.env, JARVIS_TOKEN: token, JARVIS_UI_PORT: String(PORT), PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8' },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const child = server;
  child.stdout.on('data', keep);
  child.stderr.on('data', keep);
  child.on('error', (error) => keep(String(error)));
  child.on('close', (code) => {
    log.end();
    if (server === child) server = null;
    if (!quitting) fail('The Jarvis server stopped', `Exit code ${code}. Choose Quit in the tray, then start Jarvis again.\n\n${serverTail}`);
  });

  const deadline = Date.now() + 90000;
  while (!quitting && server === child && Date.now() < deadline) {
    if (await portOpen()) {
      await win.loadURL(`${ORIGIN}/?token=${token}`);
      loaded = true;
      if (!win.isVisible()) command('hidden');
      return;
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  if (!quitting && server === child) fail('Jarvis did not start in time', serverTail);
}

function stopServer() {
  if (!server?.pid) return;
  // uv starts python as a child, so the whole tree has to go.
  spawnSync('taskkill', ['/pid', String(server.pid), '/T', '/F'], { windowsHide: true });
  server = null;
}

// A small reactor icon, drawn here so there is no image file to ship.
function drawIcon(size) {
  const pixels = Buffer.alloc(size * size * 4);
  const mid = (size - 1) / 2;
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const r = Math.hypot(x - mid, y - mid) / (size / 2);
      const a = Math.atan2(y - mid, x - mid);
      let alpha = 0;
      let color = [125, 227, 255];
      if (r < 0.3) { alpha = 1; color = [225, 248, 255]; }
      else if (r > 0.45 && r < 0.72) { alpha = Math.cos(a * 8) > -0.55 ? 1 : 0.15; color = [64, 140, 255]; }
      else if (r > 0.82 && r < 0.98) alpha = 1;
      const i = (y * size + x) * 4;
      // BGRA, premultiplied
      pixels[i] = color[2] * alpha;
      pixels[i + 1] = color[1] * alpha;
      pixels[i + 2] = color[0] * alpha;
      pixels[i + 3] = 255 * alpha;
    }
  }
  return nativeImage.createFromBitmap(pixels, { width: size, height: size });
}

function command(name) {
  if (win && loaded) win.webContents.send('command', name);
}

function showWindow() {
  if (!win) return;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

// A small always-on-top light that shows what Jarvis is doing, even with the window put away.
function createOrb() {
  const { screen } = require('electron');
  const area = screen.getPrimaryDisplay().workArea;
  const size = 88;
  orb = new BrowserWindow({
    width: size,
    height: size,
    x: area.x + area.width - size - 12,
    y: area.y + area.height - size - 12,
    frame: false,
    transparent: true,
    resizable: false,
    maximizable: false,
    fullscreenable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    show: false, // only seen while Jarvis is busy with you
    focusable: false, // never takes the keyboard from what the owner is typing in
    title: 'Jarvis orb',
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  orb.setAlwaysOnTop(true, 'screen-saver');
  orb.webContents.on('did-navigate-in-page', (_event, url) => { if (url.endsWith('#show')) showWindow(); });
  orb.on('closed', () => { orb = null; });
  orb.loadFile(path.join(__dirname, 'orb.html'));
}

function setOrbState(state) {
  if (orb && STATES.includes(state)) {
    if (state === 'idle') orb.hide();
    else orb.showInactive();
    orb.webContents.executeJavaScript(`document.body.dataset.state = ${JSON.stringify(state)}`).catch(() => {});
  }
}

function buildMenu() {
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Show Jarvis', click: showWindow, accelerator: hotkeyOk ? HOTKEY : undefined, registerAccelerator: false },
    {
      label: 'Floating orb',
      type: 'checkbox',
      checked: Boolean(orb),
      click: (item) => { if (item.checked) createOrb(); else orb?.destroy(); },
    },
    { label: 'Microphone', type: 'checkbox', checked: micOn, click: () => command('toggle-mic') },
    {
      label: 'Start with Windows',
      type: 'checkbox',
      checked: app.getLoginItemSettings(LOGIN_ITEM).openAtLogin,
      click: (item) => { app.setLoginItemSettings({ ...LOGIN_ITEM, openAtLogin: item.checked }); buildMenu(); },
    },
    { type: 'separator' },
    { label: 'Quit', click: () => app.quit() },
  ]));
}

function lockDown() {
  const ours = (url) => { try { return new URL(url).origin === ORIGIN; } catch { return false; } };
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback, details) => {
    const types = details.mediaTypes ?? [];
    callback(permission === 'media' && ours(details.requestingUrl) && types.length > 0 && types.every((t) => t === 'audio'));
  });
  session.defaultSession.setPermissionCheckHandler((_wc, permission, origin, details) =>
    permission === 'media' && details.mediaType !== 'video' && ours(origin));
  app.on('web-contents-created', (_event, contents) => {
    const block = (event) => { if (!ours(event.url)) event.preventDefault(); };
    contents.on('will-navigate', block);
    contents.on('will-redirect', block);
    contents.setWindowOpenHandler(() => ({ action: 'deny' }));
  });
}

function createWindow() {
  win = new BrowserWindow({
    width: 1280,
    height: 800,
    minWidth: 420,
    minHeight: 560,
    show: false,
    title: 'Jarvis',
    icon: drawIcon(64),
    backgroundColor: '#05070d',
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: false, // the mic and voice keep working while hidden
    },
  });
  win.removeMenu();
  win.on('close', (event) => {
    if (quitting) return;
    event.preventDefault();
    win.hide();
  });
  win.on('hide', () => command('hidden'));
  win.on('minimize', () => command('hidden'));
  win.on('show', () => command('shown'));
  win.on('restore', () => command('shown'));
}

app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');
app.setAppUserModelId('jarvis.desktop');

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', showWindow);
  app.on('before-quit', () => { quitting = true; });
  app.on('will-quit', () => { globalShortcut.unregisterAll(); stopServer(); });
  app.on('window-all-closed', () => app.quit());
  process.on('exit', stopServer);

  app.whenReady().then(() => {
    lockDown();
    createWindow();
    createOrb();
    // one-time switch, so "start with Windows" can be turned on without opening the menu
    if (process.argv.includes('--enable-autostart')) app.setLoginItemSettings({ ...LOGIN_ITEM, openAtLogin: true });
    hotkeyOk = globalShortcut.register(HOTKEY, () => { showWindow(); command('listen'); });
    tray = new Tray(drawIcon(32));
    tray.setToolTip(hotkeyOk ? 'Jarvis (Ctrl+Shift+Space)' : 'Jarvis (hotkey is taken by another app)');
    tray.on('click', showWindow);
    buildMenu();
    ipcMain.on('window', (event, show) => {
      if (event.sender !== win.webContents) return;
      // appear without taking the keyboard away from what the owner is using
      if (show === true) { if (!win.isVisible()) win.showInactive(); }
      else win.hide();
    });
    ipcMain.on('state', (event, state) => {
      if (event.sender === win.webContents) setOrbState(state);
    });
    ipcMain.on('mic-changed', (event, on) => {
      if (event.sender !== win.webContents) return;
      micOn = Boolean(on);
      buildMenu();
    });
    notice('Starting Jarvis');
    startServer().catch((error) => fail('Jarvis could not start', String(error)));
  });
}
