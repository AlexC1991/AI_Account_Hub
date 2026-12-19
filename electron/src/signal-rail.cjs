// Hub-styled Signal Rail notification cards: the Electron twin of
// ai_account_hub/ui/signal_rail.py. Each card is a small transparent window that
// never takes focus, stacked next to the tray (up to three at once).
const { BrowserWindow, ipcMain, screen } = require('electron');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const file = path.join(__dirname, 'toast.html');
const url = pathToFileURL(file).href;
// The window includes ten pixels of shadow space around the 340px card. Each card reports
// its own height once drawn (meters and a next-best line make some taller).
const WIDTH = 360;
const START_HEIGHT = 200;
const MAX_VISIBLE = 3;
const STACK_GAP = 6;
const MARGIN = 8;

function createSignalRail({anchor, theme, onActivate, onButton}) {
  const toasts = [];

  function geometry() {
    const bounds = anchor?.();
    const point = bounds?.width ? {x:bounds.x + Math.round(bounds.width / 2), y:bounds.y + Math.round(bounds.height / 2)} : null;
    const display = point ? screen.getDisplayNearestPoint(point) : screen.getPrimaryDisplay();
    const {bounds:full, workArea:area} = display;
    // Without a tray position, use the work-area corner: bottom-right on Windows.
    const right = point ? point.x >= full.x + full.width / 2 : true;
    const bottom = point ? point.y >= full.y + full.height / 2 : true;
    return {area, right, bottom};
  }

  function targets() {
    const {area, right, bottom} = geometry();
    const x = Math.max(area.x + 2, Math.min(right ? area.x + area.width - WIDTH - MARGIN : area.x + MARGIN,
      area.x + area.width - WIDTH - 2));
    let y = bottom ? area.y + area.height - MARGIN : area.y + MARGIN;
    const result = new Map();
    for (const toast of [...toasts].reverse()) {
      if (bottom) { y -= toast.height; result.set(toast, {x, y}); y -= STACK_GAP; }
      else { result.set(toast, {x, y}); y += toast.height + STACK_GAP; }
    }
    return {result, bottom};
  }

  function animate(toast, target) {
    clearInterval(toast.motion);
    if (toast.window.isDestroyed()) return;
    const [fromX, fromY] = toast.window.getPosition();
    if (fromX === target.x && fromY === target.y) return;
    const started = Date.now();
    toast.motion = setInterval(() => {
      if (toast.window.isDestroyed()) return clearInterval(toast.motion);
      const progress = Math.min(1, (Date.now() - started) / 150);
      const eased = 1 - Math.pow(1 - progress, 3);
      toast.window.setPosition(Math.round(fromX + (target.x - fromX) * eased), Math.round(fromY + (target.y - fromY) * eased));
      if (progress >= 1) clearInterval(toast.motion);
    }, 15);
  }

  function reposition() {
    const {result} = targets();
    for (const [toast, target] of result) if (toast.shown) animate(toast, target);
  }

  function remove(toast) {
    const index = toasts.indexOf(toast);
    if (index >= 0) toasts.splice(index, 1);
    clearInterval(toast.motion);
    if (!toast.window.isDestroyed()) toast.window.destroy();
    reposition();
  }

  ipcMain.handle('toast-command', (event, command) => {
    const toast = toasts.find((item) => !item.window.isDestroyed() && item.window.webContents === event.sender);
    if (!toast || event.senderFrame?.url !== url) return null;
    if (command === 'data') return {notification:toast.notification, theme:theme(), timeout:toast.timeout, fromBelow:toast.fromBelow};
    if (command === 'closed') remove(toast);
    if (command === 'activate') {
      remove(toast);
      onActivate(toast.notification);
    }
    const button = /^button:(\d)$/.exec(String(command));
    if (button) {
      remove(toast);
      onButton?.(toast.notification, Number(button[1]));
    }
    const size = /^size:(\d{2,3})$/.exec(String(command));
    if (size) {
      toast.height = Math.max(80, Math.min(420, Number(size[1]) + 20));
      const {result} = targets();
      for (const [item, target] of result) {
        if (item === toast) toast.window.setBounds({...target, width:WIDTH, height:toast.height});
        else if (item.shown) animate(item, target);
      }
      reveal(toast);
    }
    return null;
  });

  function reveal(toast) {
    if (toast.shown || toast.window.isDestroyed()) return;
    toast.shown = true;
    toast.window.showInactive();
  }

  function show(notification, timeout) {
    if (!screen.getAllDisplays().length) return false;
    // Drop the oldest card first, so a burst never places a fourth window.
    while (toasts.length >= MAX_VISIBLE) remove(toasts[0]);
    const window = new BrowserWindow({
      width:WIDTH, height:START_HEIGHT, show:false, frame:false, transparent:true, resizable:false, movable:false,
      minimizable:false, maximizable:false, fullscreenable:false, skipTaskbar:true, alwaysOnTop:true,
      focusable:false, hasShadow:false, backgroundColor:'#00000000', title:'AI Account Hub notification',
      webPreferences:{sandbox:true, contextIsolation:true, nodeIntegration:false,
        preload:path.join(__dirname, 'toast-preload.cjs')}
    });
    window.setAlwaysOnTop(true, 'pop-up-menu');
    window.webContents.setWindowOpenHandler(() => ({action:'deny'}));
    window.webContents.on('will-navigate', (event) => event.preventDefault());
    const toast = {window, notification, shown:false, height:START_HEIGHT,
      timeout:timeout || (['warning', 'danger'].includes(notification.kind) ? 12_000 : 8_000)};
    toasts.push(toast);
    const {result, bottom} = targets();
    toast.fromBelow = bottom;
    for (const [item, target] of result) {
      if (item === toast) window.setBounds({...target, width:WIDTH, height:toast.height});
      else animate(item, target);
    }
    // Shown once the card has reported its height; the timer covers a card that never does.
    window.once('ready-to-show', () => setTimeout(() => reveal(toast), 1500));
    window.on('closed', () => remove(toast));
    window.loadFile(file).catch(() => remove(toast));
    return true;
  }

  function setTheme() {
    for (const toast of toasts) if (!toast.window.isDestroyed()) toast.window.webContents.send('toast-theme', theme());
  }

  function closeAll() {
    for (const toast of [...toasts]) remove(toast);
  }

  screen.on('display-metrics-changed', reposition);
  return {show, setTheme, closeAll, reposition};
}

module.exports = { createSignalRail };
