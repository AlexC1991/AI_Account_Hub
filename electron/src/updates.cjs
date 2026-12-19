// Self-update from CodeRook releases. electron-builder writes the feed address
// (build.publish in package.json) into app-update.yml; CodeRook serves latest.yml
// for every release that has the Windows installer attached.
//
// CodeRook's download sometimes answers 503 for a moment, and it sends no file size, so
// electron-updater can neither recover nor report progress on its own. Here a failed
// download is retried, the bar is worked out from the size latest.yml gives and the bytes
// already on disk, and every step is written to updates.log.
const { app, net } = require('electron');
const fs = require('node:fs');
const path = require('node:path');

const FEED = 'https://api.coderook.com/v1/public/projects/batty-251/ai-account-hub/updates';
const RELEASE = 'https://api.coderook.com/v1/public/projects/batty-251/ai-account-hub/releases/latest';
const FIRST_CHECK_MS = 60_000;
const CHECK_EVERY_MS = 3 * 3600_000;
const RETRY_AFTER_MS = [10_000, 30_000, 90_000];
const RETRY_LATER_MS = 30 * 60_000;
const LOG_LIMIT = 512 * 1024;

function createLog() {
  const file = path.join(app.getPath('userData'), 'logs', 'updates.log');
  const write = (level, message) => {
    try {
      fs.mkdirSync(path.dirname(file), {recursive:true});
      if (fs.existsSync(file) && fs.statSync(file).size > LOG_LIMIT) fs.renameSync(file, file + '.old');
      fs.appendFileSync(file, new Date().toISOString() + ' ' + level + ' ' + String(message?.stack || message).slice(0, 2000) + '\n');
    } catch { /* logging never stops an update */ }
  };
  return {file, info:(m) => write('INFO', m), warn:(m) => write('WARN', m), error:(m) => write('ERROR', m), debug() {}};
}

/** The updater's download folder, from app-update.yml, as electron-updater names it. */
function pendingFolder() {
  let name = '';
  try {
    const text = fs.readFileSync(path.join(process.resourcesPath, 'app-update.yml'), 'utf8');
    name = /^updaterCacheDirName:\s*(.+)$/m.exec(text)?.[1].trim().replace(/^['"]|['"]$/g, '') || '';
  } catch { /* fall back to the name electron-builder gives this app */ }
  const base = process.env.LOCALAPPDATA || path.join(app.getPath('home'), 'AppData', 'Local');
  return path.join(base, name || 'ai-account-hub-electron-updater', 'pending');
}

/** Bytes of the installer downloaded so far: the biggest file in the pending folder. */
function bytesOnDisk(folder) {
  try {
    return Math.max(0, ...fs.readdirSync(folder).map((entry) => {
      try { return fs.statSync(path.join(folder, entry)).size; } catch { return 0; }
    }));
  } catch { return 0; }
}

function notesText(notes) {
  if (Array.isArray(notes)) return notes.map((item) => item?.note || '').filter(Boolean).join('\n\n');
  return String(notes || '').replace(/<[^>]+>/g, '').trim();
}

function createUpdater({demo, settings, notify, onStatus}) {
  let status = {state:'idle', message:'', version:app.getVersion()};
  const set = (change) => {
    status = {...status, ...change};
    onStatus?.(status);
  };
  const disabledReason = demo ? 'Updates are off in the demo.' :
    !app.isPackaged ? 'Updates apply to the installed app, not a development run.' : '';
  if (disabledReason) {
    set({state:'unavailable', message:disabledReason});
    return {status:() => status, check:async () => status, install() {}, download:async () => status};
  }

  const { autoUpdater } = require('electron-updater');
  const log = createLog();
  autoUpdater.logger = log;
  autoUpdater.autoDownload = false;
  autoUpdater.autoInstallOnAppQuit = true;
  autoUpdater.disableWebInstaller = true;
  // AI_HUB_UPDATE_FEED points a test run at a local feed; normal runs use CodeRook.
  autoUpdater.setFeedURL({provider:'generic', url:process.env.AI_HUB_UPDATE_FEED || FEED});
  const pending = pendingFolder();
  let announced = '';
  let manual = false;
  let size = 0;
  let attempts = 0;
  let downloading = false;
  let poll = null;
  let retry = null;

  const announceReady = (version) => {
    if (announced === 'ready:' + version) return;
    announced = 'ready:' + version;
    notify({key:'update-ready:' + version, title:'Update ready to install', kind:'success',
      message:'AI Account Hub ' + version + ' has downloaded. Restart to finish.', valueText:'v' + version,
      percentLeft:100, meta:'Click to restart', action:{type:'install-update'}, status:'Update',
      buttons:[{label:'Restart now', primary:true, action:{type:'install-update'}}, {label:'Later', action:{type:'dismiss'}}]}, manual);
  };

  /** Release notes: latest.yml from CodeRook carries none, so they come from the release page. */
  async function readNotes(info) {
    const given = notesText(info.releaseNotes);
    if (given) return given;
    try {
      const response = await net.fetch(RELEASE);
      const release = await response.json();
      return String(release?.notes || '').trim();
    } catch { return ''; }
  }

  function watchProgress() {
    clearInterval(poll);
    poll = setInterval(() => {
      if (status.state !== 'downloading' || !size) return;
      const transferred = Math.min(size, bytesOnDisk(pending));
      const percent = Math.min(99.5, transferred / size * 100);
      if (percent > (status.percent || 0)) set({percent, transferred, total:size, message:'Downloading update… ' + Math.round(percent) + '%'});
    }, 400);
  }

  async function download() {
    if (downloading || status.state === 'ready') return status;
    downloading = true;
    clearTimeout(retry);
    set({state:'downloading', percent:0, transferred:0, total:size, message:'Downloading update…'});
    watchProgress();
    try {
      await autoUpdater.downloadUpdate();
      attempts = 0;
    } catch (error) {
      attempts += 1;
      const wait = RETRY_AFTER_MS[attempts - 1];
      log.warn('Download attempt ' + attempts + ' failed: ' + (error?.message || error));
      if (wait) {
        set({state:'downloading', percent:undefined, message:'The download was interrupted. Trying again…'});
        retry = setTimeout(() => download(), wait);
      } else {
        attempts = 0;
        set({state:'error', percent:undefined, message:'The update could not be downloaded. It will try again in 30 minutes.'});
        retry = setTimeout(() => check(false), RETRY_LATER_MS);
      }
    } finally {
      downloading = false;
      clearInterval(poll);
    }
    return status;
  }

  autoUpdater.on('checking-for-update', () => {
    if (!['downloading', 'ready'].includes(status.state)) set({state:'checking', message:'Checking for updates…'});
  });
  autoUpdater.on('update-not-available', () => {
    set({state:'current', message:'AI Account Hub ' + app.getVersion() + ' is up to date.', checkedAt:new Date().toISOString()});
    if (manual) notify({key:'update-current', title:'AI Account Hub is up to date', kind:'success',
      message:'You have the newest release (' + app.getVersion() + ').', valueText:app.getVersion(), meta:'No update needed',
      status:'Up to date', buttons:[{label:'OK', primary:true, action:{type:'dismiss'}}]}, true);
    manual = false;
  });
  autoUpdater.on('update-available', async (info) => {
    size = Number((info.files || []).find((file) => /\.exe$/i.test(file.url))?.size) || 0;
    const notes = await readNotes(info);
    if (status.state === 'ready' && status.available === info.version) return;
    set({state:'available', available:info.version, notes, total:size, percent:undefined,
      message:'Version ' + info.version + ' is available.'});
    const automatic = settings().autoUpdate;
    if (!automatic && announced !== 'available:' + info.version) {
      announced = 'available:' + info.version;
      notify({key:'update-available:' + info.version, title:'Update available', kind:'info',
        message:'AI Account Hub ' + info.version + ' is ready to download.', valueText:'v' + info.version,
        meta:'Click to download', action:{type:'download-update'}, status:'Update',
        buttons:[{label:'Download', primary:true, action:{type:'download-update'}}, {label:'Later', action:{type:'dismiss'}}]}, manual);
    }
    manual = false;
    if (automatic) download();
  });
  autoUpdater.on('download-progress', (progress) => {
    // Only used when the server does send a size; otherwise the bytes on disk drive the bar.
    if (Number.isFinite(progress.percent) && progress.total) {
      set({state:'downloading', percent:progress.percent, transferred:progress.transferred, total:progress.total,
        message:'Downloading update… ' + Math.round(progress.percent) + '%'});
    }
  });
  autoUpdater.on('update-downloaded', (info) => {
    clearInterval(poll);
    set({state:'ready', available:info.version, percent:100, transferred:size || status.total, total:size || status.total,
      message:'Version ' + info.version + ' is ready. Restart to finish.'});
    announceReady(info.version);
  });
  autoUpdater.on('error', (error) => {
    log.error(error);
    // A download failure is handled (and retried) by download(); this covers the check itself.
    if (downloading || status.state === 'downloading') return;
    const message = /\b(404|409)\b/.test(String(error?.message)) ?
      'The newest release has no Windows installer attached yet.' : 'Could not check for updates. It will try again in 30 minutes.';
    set({state:'error', message});
    clearTimeout(retry);
    retry = setTimeout(() => check(false), RETRY_LATER_MS);
    if (manual) notify({key:'update-error', title:'Update check failed', kind:'warning', message,
      valueText:'Update', meta:'Try again later', status:'Update',
      buttons:[{label:'OK', primary:true, action:{type:'dismiss'}}]}, true);
    manual = false;
  });

  async function check(byUser = false) {
    if (downloading || status.state === 'ready') return status;
    manual = byUser;
    try { await autoUpdater.checkForUpdates(); }
    catch { /* reported through the error event */ }
    return status;
  }

  setTimeout(() => check(false), FIRST_CHECK_MS).unref?.();
  setInterval(() => check(false), CHECK_EVERY_MS).unref?.();

  return {
    status:() => status,
    check,
    download,
    install() {
      if (status.state !== 'ready') return;
      log.info('Restarting to install ' + status.available);
      // Silent install, then the new version opens by itself.
      setImmediate(() => autoUpdater.quitAndInstall(true, true));
    }
  };
}

module.exports = { createUpdater, FEED, bytesOnDisk, notesText };
