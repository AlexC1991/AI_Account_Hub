const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('hubToast', {
  command:(command) => ipcRenderer.invoke('toast-command', command),
  onTheme:(callback) => ipcRenderer.on('toast-theme', (_event, theme) => callback(theme))
});
