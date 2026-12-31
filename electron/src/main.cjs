const { app, BrowserWindow, Menu, dialog, ipcMain, nativeImage, shell } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { createTray } = require('./tray.cjs');
const { normalizeWidget } = require('./tray-model.cjs');
const { resolveAppearance } = require('./appearance.cjs');
const { createNotificationCenter } = require('./notification-center.cjs');
const { DEFAULTS: notificationDefaults, normalizeSettings: normalizeNotifications } = require('./notify-model.cjs');
const { createUpdater } = require('./updates.cjs');

const index = path.join(__dirname, 'index.html');
const icon = path.join(__dirname, 'assets', 'hub-icon.png');
let currentIcon;
let iconAccent;
let appearance;
let legacyWidget;
const demo = process.argv.includes('--demo');
const operations = new Set(['read', 'stats', 'sessions', 'community', 'community-preview',
  'community-submit', 'community-withdraw', 'community-disable', 'save-profile', 'remove-profile',
  'action', 'desktop-capture', 'open-account-link', 'link-options', 'plan-change']);
const links = {
  'grok-usage': 'https://grok.com/dashboard/usage',
  'grok-billing': 'https://grok.com/dashboard/billing',
  'grok-bot-usage': 'https://docs.grok.com/grok-bot/settings-and-notifications#usage-billing',
  'antigravity-usage': 'https://antigravity.google/docs/getting-started?tab=cli',
  'claude-usage': 'https://claude.ai/settings/usage',
  'codex-usage': 'https://chatgpt.com/codex/settings/usage',
  'dots-usage': 'https://openai.com/index/bringing-dots-to-more-people-in-chatgpt/'
};
let window;
let tray;
let notifications;
let updater;
let pending = Promise.resolve();
let analyticsPending = Promise.resolve();
let actionPending = Promise.resolve();
let sessionsPending = Promise.resolve();
const sessionWorkers = new Set();
let preferencesWrite = Promise.resolve();
let writes = 0;
let quitRequested = false;
let quitting = false;
let communityPreview = null;
let automaticSharing = false;
let preferences = {
  theme: 'hub', palette: 'hub', calendar: 'month', autoRefresh: false, closeToTray: true, minimizeToTray: true,
  ...notificationDefaults, notificationsVersion: 1,
  communitySharing: false, communityLastDay: '', communityConsentVersion: 0
};

// Launched by Windows at sign-in: start in the notification area instead of opening the window.
const startedAtLogin = process.argv.includes('--hidden');

/** Whether Windows starts the Hub at sign-in. Windows keeps this setting, so it is read rather than stored. */
function startsWithWindows() {
  if (process.platform !== 'win32' || !app.isPackaged) return false;
  return app.getLoginItemSettings({args:['--hidden']}).openAtLogin;
}

function setStartWithWindows(enabled) {
  if (process.platform !== 'win32' || !app.isPackaged) return;
  app.setLoginItemSettings({openAtLogin:enabled,args:['--hidden']});
}

function preferenceSnapshot() {
  return {...preferences,...normalizeNotifications(preferences),appVersion:app.getVersion(),updateStatus:updater?.status(),trayWidget:normalizeWidget({...legacyWidget,...preferences.trayWidget}),
    startWithWindows:startsWithWindows(),startWithWindowsAvailable:process.platform === 'win32' && app.isPackaged && !demo};
}

app.setName('AI Account Hub');
app.setAppUserModelId('com.aiaccounthub.electron');
// Settings stay in the folder earlier builds used, so renaming the app keeps them.
app.setPath('userData', path.join(app.getPath('appData'), demo ? 'AI Account Hub Electron Demo' : 'AI Account Hub Electron'));

function runBackend(request, onMessage) {
  const execute = () => new Promise((resolve, reject) => {
    const executable = app.isPackaged
      ? path.join(process.resourcesPath, 'backend', 'hub-provider', 'hub-provider.exe')
      : process.env.AI_HUB_PYTHON || 'python';
    const args = app.isPackaged ? [] : [path.join(__dirname, '..', 'bridge', 'main.py')];
    if (demo) args.push('--demo');
    if (onMessage) args.push('--stream-activity');
    const env = { ...process.env, AI_HUB_ELECTRON_RUNTIME: app.isPackaged ? process.execPath : '' };
    const child = spawn(executable, args, { env, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'] });
    if (request.command === 'sessions') sessionWorkers.add(child);
    const chunks = [];
    let lineBuffer = '';
    let response;
    let size = 0;
    const timeout = setTimeout(() => {
      child.kill();
      reject(new Error('The local provider operation timed out.'));
    }, (['stats','sessions'].includes(request.command) ? 15 : 6) * 60_000);
    child.stdout.on('data', (chunk) => {
      size += chunk.length;
      if (size > 96 * 1024 * 1024) {
        child.kill();
        reject(new Error('The provider response exceeded the local buffer.'));
      } else if (!onMessage) chunks.push(chunk);
      else {
        lineBuffer += chunk.toString('utf8');
        const lines = lineBuffer.split('\n');
        lineBuffer = lines.pop();
        for (const line of lines) {
          try {
            const message = JSON.parse(line);
            if (typeof message.activity === 'string' || message.sessionProgress) {
              // A refresh names each account as it starts on it. The limit is for one account,
              // so a slow one never costs the readings of the others, which are saved at the end.
              if (request.command === 'action' && request.action === 'refresh') timeout.refresh();
              onMessage(message);
            }
            else response = message;
          } catch {
            child.kill();
            reject(new Error('The provider bridge returned an invalid response.'));
          }
        }
      }
    });
    child.on('error', (error) => reject(new Error('Could not start the provider bridge. ' + error.message)));
    child.stdin.on('error', () => {});
    child.on('close', (code) => {
      sessionWorkers.delete(child);
      clearTimeout(timeout);
      if (code !== 0) return reject(new Error('The provider bridge exited with code ' + code + '.'));
      if (onMessage) {
        if (response) return resolve(response);
        return reject(new Error('The provider bridge returned no result.'));
      }
      try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))); }
      catch { reject(new Error('The provider bridge returned an invalid response.')); }
    });
    child.stdin.end(JSON.stringify(request) + '\n');
  });
  if (request.command === 'community') return execute();
  if (request.command === 'sessions') {
    const task = sessionsPending.then(execute);
    sessionsPending = task.catch(() => {});
    return task;
  }
  if (request.command === 'stats' || request.command === 'community-preview') {
    const task = analyticsPending.then(execute);
    analyticsPending = task.catch(() => {});
    return task;
  }
  // Reads never wait: profiles.json is written atomically, so a read during a refresh sees a whole file.
  if (request.command === 'read') return execute();
  // Account actions other than refresh (Open Desktop, sign-in, status…) get their own lane, as in the
  // Python app, so a long refresh never holds them up. Each run saves only the fields it changed.
  if (request.command === 'action' && request.action !== 'refresh') {
    const task = actionPending.then(execute);
    actionPending = task.catch(() => {});
    return task;
  }
  const task = pending.then(execute);
  pending = task.catch(() => {});
  return task;
}

function send(name, id) {
  window?.webContents.send('menu-command', id ? {name,id} : name);
}

function finishWrite() {
  writes -= 1;
  if (!writes && quitRequested) app.quit();
}

function refreshIcon() {
  if (process.platform !== 'win32') return;
  const {accent} = resolveAppearance(preferences,appearance);
  if (accent === iconAccent || !/^#[0-9a-f]{6}$/i.test(accent)) return;
  const original = nativeImage.createFromPath(icon);
  const pixels = original.toBitmap();
  const red = parseInt(accent.slice(1,3),16);
  const green = parseInt(accent.slice(3,5),16);
  const blue = parseInt(accent.slice(5,7),16);
  // Windows nativeImage bitmaps store premultiplied BGRA.
  for (let offset = 0; offset < pixels.length; offset += 4) {
    const alpha = pixels[offset + 3] / 255;
    pixels[offset] = Math.round(blue * alpha);
    pixels[offset + 1] = Math.round(green * alpha);
    pixels[offset + 2] = Math.round(red * alpha);
  }
  currentIcon = nativeImage.createFromBitmap(pixels,original.getSize());
  iconAccent = accent;
  window?.setIcon(currentIcon);
  tray?.setIcon(currentIcon);
}

const consentVersion = 1;
const localDay = () => {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0,10);
};

function storePreferences() {
  const target = path.join(app.getPath('userData'), 'preferences.json');
  const content = JSON.stringify(preferences, null, 2);
  const task = preferencesWrite.then(async () => {
    await fs.mkdir(path.dirname(target), { recursive: true });
    const temporary = target + '.new';
    await fs.writeFile(temporary, content);
    await fs.rename(temporary,target);
  });
  preferencesWrite = task.catch(() => {});
  return task;
}

async function submitDaily() {
  if (demo || automaticSharing || preferences.communitySharing !== true ||
      preferences.communityConsentVersion !== consentVersion || preferences.communityLastDay === localDay()) return;
  automaticSharing = true;
  try {
    const preview = await runBackend({ command:'community-preview' });
    if (!preview.ok || preferences.communitySharing !== true) return;
    writes += 1;
    try {
      const result = await runBackend({ command:'community-submit', payload:preview.data });
      if (result.ok && result.data?.accepted !== false) {
        preferences.communityLastDay = localDay();
        await storePreferences();
      } else if (normalizeNotifications(preferences).notificationProblems) {
        notifications?.deliver({key:'community-' + localDay(), title:'Community contribution not sent', kind:'warning',
          message:String(result.error || 'The Community service did not accept today\'s aggregate.').slice(0,160),
          valueText:'Retry', meta:'Tries again later'});
      }
    } finally { finishWrite(); }
  } finally { automaticSharing = false; }
}

/** 1.4.1 > 1.4.0, comparing each number in turn. */
function newerVersion(a, b) {
  const x = String(a).split('.').map(Number), y = String(b).split('.').map(Number);
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
}

/** An update card stays only while its version is newer than the one running. */
function keepNotification(entry) {
  const card = entry?.card || {};
  if (card.status !== 'Update' && !/^Update (ready|available)/.test(entry?.title || '')) return true;
  const version = (String(card.key || '').match(/^update-(?:ready|available):(.+)$/) || [])[1] ||
    (String(card.valueText || '') + ' ' + String(entry.message || '')).match(/\d+\.\d+\.\d+/)?.[0];
  return !version || newerVersion(version, app.getVersion());
}

/** A Signal Rail card or native toast was clicked. */
function activateNotification(item) {
  const action = item?.action || {type:'open'};
  if (action.type === 'install-update') {
    // With nothing downloaded (the card outlived its download, say) Restart opens the update window instead of doing nothing.
    if (updater?.status().state === 'ready') return updater.install();
    openWindow();
    send('check-updates');
    return;
  }
  if (action.type === 'download-update') {
    updater?.download();
    openWindow();
    send('show-update');
    return;
  }
  openWindow();
  if (action.type === 'account' && action.id) send('notification-account', String(action.id));
}

/** A card button: run what it names. Account actions go to the window, which owns the accounts. */
function notificationAction(action) {
  if (action.type === 'desktop') return send('tray-desktop', action.id);
  if (action.type === 'refresh') return send('notification-refresh', action.id);
  if (action.type === 'login') {
    openWindow();
    return send('notification-login', action.id);
  }
  activateNotification({action});
}

function notificationTheme() {
  return {appearance, preferences:{theme:preferences.theme, palette:preferences.palette}};
}

function startNotifications() {
  notifications = createNotificationCenter({
    userData:app.getPath('userData'), icon, demo,
    anchor:() => tray?.bounds(),
    theme:notificationTheme,
    settings:() => preferences,
    onActivate:activateNotification,
    onAction:notificationAction,
    onHistory:() => window?.webContents.send('notification-history-changed'),
    refreshAccount:(id) => send('notification-refresh', id),
    keep:keepNotification
  });
  updater = createUpdater({demo, settings:() => normalizeNotifications(preferences),
    notify:(item, manual) => {
      if (manual || normalizeNotifications(preferences).notificationUpdates) notifications.deliver(item, {force:manual});
    },
    onStatus:(status) => window?.webContents.send('update-status', status)});
}

function openWindow() {
  tray?.dismiss();
  if (window) {
    window.wasOpened = true;
    if (window.isMinimized()) window.restore();
    window.show();
    window.focus();
    return;
  }
  window = new BrowserWindow({
    width: 1500, height: 920, minWidth: 740, minHeight: 520,
    title: 'AI Account Hub', backgroundColor: '#181818', icon:currentIcon || icon, show: false,
    webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false,
      preload: path.join(__dirname, 'preload.cjs') }
  });
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  window.webContents.on('will-navigate', (event) => event.preventDefault());
  window.webContents.session.setPermissionRequestHandler((_contents, _permission, respond) => respond(false));
  window.webContents.session.setPermissionCheckHandler(() => false);
  // A sign-in launch stays in the notification area; the window still loads so Auto Refresh runs.
  window.once('ready-to-show', () => { if (!(startedAtLogin && tray && !window.wasOpened)) window.show(); });
  window.on('minimize', () => {
    if (tray && preferences.minimizeToTray) window.hide();
  });
  window.on('close',(event) => {
    if (tray && preferences.closeToTray && !quitting) {
      event.preventDefault();
      window.hide();
    }
  });
  window.on('closed', () => {
    window = null;
    if (!quitting && process.platform !== 'darwin') app.quit();
  });
  window.loadFile(index);
}

function buildMenu() {
  const item = (label, name, accelerator) => ({ label, accelerator, click: () => send(name) });
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: 'File', submenu: [item('Add account', 'add', 'Ctrl+N'), item('Reload', 'reload', 'Ctrl+R'),
      item('Refresh all', 'refresh'), { type: 'separator' }, item('Settings…', 'settings', 'Ctrl+,'),
      { type: 'separator' }, { role: 'quit' }] },
    { label: 'Edit', submenu: [{ role: 'undo' }, { role: 'redo' }, { type: 'separator' },
      { role: 'cut' }, { role: 'copy' }, { role: 'paste' }, { role: 'selectAll' }] },
    { label: 'Window', submenu: [item('Accounts', 'accounts'), item('Statistics', 'statistics'),
      { id:'best-next',label:'Best Next',click:() => tray ? tray.show() : send('best') },
      { id:'tray-widget-settings',label:'Best Next widget settings…',click:() => send('tray-settings') },
      { role: 'minimize' }, { role: 'zoom' }] },
    { label: 'Theme', submenu: [
      item('Dark', 'dark'), item('Light', 'light'), item('High contrast', 'contrast')] },
    { label: 'Help', submenu: [item('Check for updates…', 'check-updates'), { type: 'separator' },
      item('Best next account', 'best'), { label: 'About AI Account Hub ' + app.getVersion(), enabled: false }] }
  ]));
}

function handle(name, callback) {
  ipcMain.handle(name, async (event, argument) => {
    if (event.sender !== window?.webContents || event.senderFrame?.url !== pathToFileURL(index).href) {
      return { ok: false, error: 'This request must originate in the Hub window.' };
    }
    try { return await callback(argument); }
    catch (error) { return { ok: false, error: error.message }; }
  });
}

function refreshProblem(message) {
  if (!normalizeNotifications(preferences).notificationProblems) return;
  notifications?.deliver({key:'refresh-failed', title:'Account refresh failed', kind:'warning',
    message:String(message || 'The provider bridge did not answer.').slice(0,160), valueText:'Error', meta:'Open the activity log'});
}

function wire() {
  handle('provider', async (request) => {
    if (!request || !operations.has(request.command)) throw new Error('Unknown operation.');
    const mutable = ['action', 'save-profile', 'remove-profile', 'plan-change', 'desktop-capture', 'open-account-link',
      'community-submit', 'community-withdraw'].includes(request.command);
    const refreshing = request.command === 'action' && request.action === 'refresh';
    if (mutable) writes += 1;
    const accountAction = request.command === 'action';
    if (accountAction) tray?.update(refreshing ? {refreshing:true} : {busy:true});
    try {
      if (request.command === 'community-disable') {
        preferences.communitySharing = false;
        await storePreferences();
        return { ok: true, data: { sharing: false } };
      }
      if (request.command === 'community-preview') {
        const result = await runBackend(request);
        communityPreview = result.ok ? result.data : null;
        return result;
      }
      if (request.command === 'community-submit' || request.command === 'community-withdraw') {
        if (demo) throw new Error('Community submissions are disabled in the demo.');
        const uploading = request.command === 'community-submit';
        const daily = uploading && request.daily === true;
        const payload = communityPreview;
        if (uploading && !payload) throw new Error('Preview the current submission first.');
        const result = await dialog.showMessageBox(window, {
          type: 'warning', title: uploading ? 'Share analytics' : 'Withdraw Community data',
          message: daily ? 'Send the previewed aggregate and allow daily anonymous usage submissions while this Hub runs?' :
            uploading ? 'Send the anonymous aggregate shown in the preview?' :
            'Withdraw submissions made by this installation?',
          buttons: ['Cancel', daily ? 'Enable daily sharing' : uploading ? 'Send once' : 'Withdraw'], defaultId: 0, cancelId: 0
        });
        if (result.response !== 1) return { ok: true, data: { canceled: true } };
        if (!uploading) {
          preferences.communitySharing = false;
          await storePreferences();
        }
        const response = await runBackend({ command: request.command, payload });
        if (response.ok) {
          communityPreview = null;
          if (uploading && response.data?.accepted !== false) {
            preferences.communityLastDay = localDay();
            if (daily) {
              preferences.communitySharing = true;
              preferences.communityConsentVersion = consentVersion;
            }
            await storePreferences();
          }
        }
        return response;
      }
      const response = await runBackend(request, ['action','sessions'].includes(request.command) ? (message) => {
        if (!window || window.isDestroyed()) return;
        if (request.command === 'action' && typeof message.activity === 'string') {
          window.webContents.send('provider-activity', message.activity);
        }
        if (request.command === 'sessions' && message.sessionProgress && Number.isSafeInteger(request.requestId)) {
          window.webContents.send('session-progress', {id:request.requestId,...message.sessionProgress});
        }
      } : undefined);
      if (request.command === 'read' && response.ok) {
        appearance = response.data.appearance;
        legacyWidget = response.data.trayWidget;
        refreshIcon();
        tray?.update({profiles:response.data.profiles,appearance,preferences,widget:preferenceSnapshot().trayWidget});
        notifications?.setTheme();
        notifications?.observe(response.data.profiles);
      }
      if (refreshing && !response.ok && !window?.isVisible()) refreshProblem(response.error);
      return response;
    } catch (error) {
      if (refreshing && !window?.isVisible()) refreshProblem(error.message);
      throw error;
    }
    finally {
      if (mutable) finishWrite();
    }
  });
  handle('external', async (key) => {
    if (!Object.hasOwn(links, key)) throw new Error('Unknown provider page.');
    await shell.openExternal(links[key]);
    return { ok: true };
  });
  handle('confirm', async ({ title, message, accept }) => {
    const result = await dialog.showMessageBox(window, {
      type: 'warning', title: String(title).slice(0, 100), message: String(message).slice(0, 450),
      buttons: ['Cancel', String(accept).slice(0, 40)], defaultId: 0, cancelId: 0
    });
    return { ok: true, confirmed: result.response === 1 };
  });
  handle('folder', async () => {
    const result = await dialog.showOpenDialog(window, { properties: ['openDirectory', 'createDirectory'] });
    return { ok: true, path: result.filePaths[0] || '' };
  });
  handle('preferences', async (change) => {
    if (change === null) return { ok: true, data: preferenceSnapshot() };
    if (['hub', 'dark', 'light', 'contrast'].includes(change?.theme)) preferences.theme = change.theme;
    if (typeof change?.palette === 'string' && /^[\p{L} &]{1,60}$/u.test(change.palette)) preferences.palette = change.palette;
    if (['month', 'week'].includes(change?.calendar)) preferences.calendar = change.calendar;
    if ([5, 10, 15, 20, 25].includes(change?.notificationThreshold)) {
      preferences.notificationThreshold = change.notificationThreshold;
    }
    if (['manual','name','provider','state','session','weekly','refresh'].includes(change?.accountSort)) {
      preferences.accountSort = change.accountSort;
    }
    if (['Balanced','Compact','Plan Chips','Usage First','Identity'].includes(change?.accountTemplate)) {
      preferences.accountTemplate = change.accountTemplate;
    }
    for (const key of ['accountDescending','showHiddenProfiles']) {
      if (typeof change?.[key] === 'boolean') preferences[key] = change[key];
    }
    for (const key of ['autoRefresh', 'closeToTray', 'minimizeToTray']) {
      if (typeof change?.[key] === 'boolean') preferences[key] = change[key];
    }
    if (change?.notificationDefaults === true) Object.assign(preferences, notificationDefaults);
    const notificationChange = Object.fromEntries(Object.keys(notificationDefaults)
      .filter((key) => change && Object.hasOwn(change, key)).map((key) => [key, change[key]]));
    if (Object.keys(notificationChange).length) {
      Object.assign(preferences, normalizeNotifications({...normalizeNotifications(preferences), ...notificationChange}));
    }
    notifications?.applySettings(preferences);
    if (change?.trayWidget && typeof change.trayWidget === 'object') preferences.trayWidget = normalizeWidget(change.trayWidget);
    if (typeof change?.startWithWindows === 'boolean' && !demo) setStartWithWindows(change.startWithWindows);
    await storePreferences();
    refreshIcon();
    const snapshot = preferenceSnapshot();
    tray?.update({preferences,widget:snapshot.trayWidget});
    notifications?.setTheme();
    return { ok: true, data: snapshot };
  });
  handle('reveal-window', () => { openWindow(); return {ok:true}; });
  handle('tray-action-complete', (kind) => {
    tray?.update(kind === 'refresh' ? {refreshing:false} : kind === 'action' ? {busy:false} : {busy:false,refreshing:false});
    return {ok:true};
  });
  handle('notify', async (request) => {
    if (request?.test === true) return { ok:true, shown:notifications?.test() ?? false };
    const kind = ['info','success','warning','danger'].includes(request?.kind) ? request.kind : 'info';
    const text = (value, size) => String(value ?? '').slice(0, size);
    notifications?.deliver({
      key:text(request?.key, 120) || undefined, title:text(request?.title, 80) || 'AI Account Hub', kind,
      message:text(request?.message, 220), accountName:text(request?.accountName, 80) || 'AI Account Hub',
      provider:text(request?.provider, 20), providerLabel:text(request?.providerLabel, 40) || 'AI Account Hub',
      valueText:text(request?.valueText, 12), meta:text(request?.meta, 40), status:text(request?.status, 16),
      percentLeft:Number.isFinite(request?.percentLeft) ? request.percentLeft : null,
      action:request?.profileId ? {type:'account', id:text(request.profileId, 200)} : {type:'open'},
      buttons:request?.profileId ? [{label:'Open', primary:true, action:{type:'account', id:text(request.profileId, 200)}}] : []
    });
    return { ok:true };
  });
  handle('notification-action', async (request) => {
    notifications?.runAction(request);
    return { ok:true };
  });
  handle('notification-history', async (request) => {
    if (request === 'clear') notifications?.clearHistory();
    if (request?.forget) notifications?.forget(String(request.forget));
    return { ok:true, data:notifications?.history() || [] };
  });
  handle('updates', async (request) => {
    // The update window shows the result itself, so a check from it raises no Windows card.
    if (request === 'check') await updater?.check(false);
    if (request === 'install') updater?.install();
    if (request === 'download') await updater?.download();
    return { ok:true, data:updater?.status() };
  });
  handle('export', async (request) => {
    if (!['csv', 'png'].includes(request?.type)) throw new Error('Unsupported export format.');
    const name = String(request.name || 'Statistics').replace(/[^a-z0-9 -]/gi, '').slice(0, 60) || 'Statistics';
    const result = await dialog.showSaveDialog(window, {
      defaultPath: name + '.' + request.type,
      filters: [{ name: request.type.toUpperCase(), extensions: [request.type] }]
    });
    if (result.canceled) return { ok: true, canceled: true };
    const content = request.type === 'csv' ? String(request.content || '') : Buffer.from(request.content || '', 'base64');
    await fs.writeFile(result.filePath, content);
    return { ok: true };
  });
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', openWindow);
  app.on('activate', openWindow);
  app.on('window-all-closed', () => {});
  app.on('will-quit', () => {
    for (const worker of sessionWorkers) worker.kill();
  });
  app.on('before-quit', (event) => {
    if (writes) {
      quitRequested = true;
      event.preventDefault();
    } else quitting = true;
  });
  app.whenReady().then(async () => {
    try {
      const raw = JSON.parse(await fs.readFile(path.join(app.getPath('userData'), 'preferences.json'), 'utf8'));
      // Earlier Electron builds shipped with notifications off; the Python app has them on.
      if (raw.notificationsVersion !== 1) {
        delete raw.notifications;
        raw.notificationsVersion = 1;
      }
      preferences = { ...preferences, ...raw };
    } catch {}
    wire();
    buildMenu();
    if (process.platform === 'win32') {
      try {
        refreshIcon();
        tray = createTray({icon:currentIcon || nativeImage.createFromPath(icon),demo,
          openDashboard:openWindow,quit:() => app.quit(),refresh:() => send('tray-refresh'),
          openAccount:(id) => send('tray-desktop',id),openSettings:send,
          readProfiles:async () => {
            const result = await runBackend({command:'tray-status'});
            if (result.ok) notifications?.observe(result.data);
            return result;
          },
          setAutoRefresh:(checked) => send(checked ? 'tray-auto-on' : 'tray-auto-off')});
        tray.update({preferences,widget:preferenceSnapshot().trayWidget});
      } catch (error) {
        console.error('The notification area could not be opened.',error);
      }
    }
    startNotifications();
    openWindow();
    if (!demo) {
      const checkSharing = () => submitDaily().catch(() => {});
      setTimeout(checkSharing, 45_000).unref();
      setInterval(checkSharing, 10*60_000).unref();
    }
  });
}

