const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('hubTray', {
  command:(command,id) => ipcRenderer.invoke('tray-command',command,id),
  onUpdate:(callback) => ipcRenderer.on('tray-update',(_event,state) => callback(state))
});
