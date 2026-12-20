const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('hub', {
  provider: (request) => ipcRenderer.invoke('provider', request),
  external: (key) => ipcRenderer.invoke('external', key),
  confirm: (request) => ipcRenderer.invoke('confirm', request),
  folder: () => ipcRenderer.invoke('folder'),
  notify: (request) => ipcRenderer.invoke('notify', request),
  notificationHistory: (request = null) => ipcRenderer.invoke('notification-history', request),
  notificationAction: (action) => ipcRenderer.invoke('notification-action', action),
  updates: (request = null) => ipcRenderer.invoke('updates', request),
  onNotificationHistory: (callback) => ipcRenderer.on('notification-history-changed', () => callback()),
  onUpdateStatus: (callback) => ipcRenderer.on('update-status', (_event, status) => callback(status)),
  preferences: (request = null) => ipcRenderer.invoke('preferences', request),
  revealWindow: () => ipcRenderer.invoke('reveal-window'),
  trayActionComplete: (kind) => ipcRenderer.invoke('tray-action-complete', kind),
  export: (request) => ipcRenderer.invoke('export', request),
  onActivity: (callback) => ipcRenderer.on('provider-activity', (_event, message) => callback(message)),
  onSessionProgress: (callback) => ipcRenderer.on('session-progress', (_event, message) => callback(message)),
  onMenu: (callback) => ipcRenderer.on('menu-command', (_event, name) => callback(name))
});

