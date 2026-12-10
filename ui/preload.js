// The only bridge between the page and the desktop shell.
const { contextBridge, ipcRenderer } = require('electron');

const COMMANDS = ['listen', 'toggle-mic', 'hidden', 'shown'];

contextBridge.exposeInMainWorld('shell', {
  onCommand: (handler) => ipcRenderer.on('command', (_event, name) => {
    if (COMMANDS.includes(name)) handler(name);
  }),
  showWindow: () => ipcRenderer.send('window', true),
  hideWindow: () => ipcRenderer.send('window', false),
  setState: (state) => ipcRenderer.send('state', String(state)),
  micChanged: (on) => ipcRenderer.send('mic-changed', Boolean(on)),
});
