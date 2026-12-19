// Self-update from CodeRook releases. electron-builder writes the feed address
// (build.publish in package.json) into app-update.yml; CodeRook serves latest.yml
// for every release that has the Windows installer attached.
const { app } = require('electron');

const FEED = 'https://api.coderook.com/v1/public/projects/batty-251/ai-account-hub/updates';
const FIRST_CHECK_MS = 60_000;
const CHECK_EVERY_MS = 6 * 3600_000;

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
  autoUpdater.logger = null;
  autoUpdater.autoInstallOnAppQuit = true;
  autoUpdater.setFeedURL({provider:'generic', url:FEED});
  let announced = '';
  let manual = false;

  autoUpdater.on('checking-for-update', () => set({state:'checking', message:'Checking for updates…'}));
  autoUpdater.on('update-not-available', () => {
    set({state:'current', message:'AI Account Hub ' + app.getVersion() + ' is up to date.', checkedAt:new Date().toISOString()});
    if (manual) notify({key:'update-current', title:'AI Account Hub is up to date', kind:'success',
      message:'You have the newest release (' + app.getVersion() + ').', valueText:app.getVersion(), meta:'No update needed',
      status:'Up to date', buttons:[{label:'OK', primary:true, action:{type:'dismiss'}}]}, true);
    manual = false;
  });
  autoUpdater.on('update-available', (info) => {
    const automatic = settings().autoUpdate;
    set({state:automatic ? 'downloading' : 'available', available:info.version,
      message:automatic ? 'Downloading version ' + info.version + '…' : 'Version ' + info.version + ' is available.'});
    if (!automatic && announced !== 'available:' + info.version) {
      announced = 'available:' + info.version;
      notify({key:'update-available:' + info.version, title:'Update available', kind:'info',
        message:'AI Account Hub ' + info.version + ' is ready to download.', valueText:'v' + info.version,
        meta:'Click to download', action:{type:'download-update'}, status:'Update',
        buttons:[{label:'Download', primary:true, action:{type:'download-update'}}, {label:'Later', action:{type:'dismiss'}}]}, manual);
    }
    manual = false;
  });
  autoUpdater.on('download-progress', (progress) => {
    set({state:'downloading', message:'Downloading update… ' + Math.round(progress.percent || 0) + '%'});
  });
  autoUpdater.on('update-downloaded', (info) => {
    set({state:'ready', available:info.version, message:'Version ' + info.version + ' will install when you restart.'});
    if (announced === 'ready:' + info.version) return;
    announced = 'ready:' + info.version;
    notify({key:'update-ready:' + info.version, title:'Update ready to install', kind:'success',
      message:'AI Account Hub ' + info.version + ' has downloaded.', valueText:'v' + info.version,
      percentLeft:100, meta:'Click to restart', action:{type:'install-update'}, status:'Update',
      buttons:[{label:'Restart now', primary:true, action:{type:'install-update'}}, {label:'Later', action:{type:'dismiss'}}]}, manual);
  });
  autoUpdater.on('error', (error) => {
    const message = /\b(404|409)\b/.test(String(error?.message)) ?
      'The newest release has no Windows installer attached yet.' : 'Could not check for updates.';
    set({state:'error', message});
    if (manual) notify({key:'update-error', title:'Update check failed', kind:'warning', message,
      valueText:'Update', meta:'Try again later', status:'Update',
      buttons:[{label:'OK', primary:true, action:{type:'dismiss'}}]}, true);
    manual = false;
  });

  async function check(byUser = false) {
    manual = byUser;
    autoUpdater.autoDownload = settings().autoUpdate;
    try { await autoUpdater.checkForUpdates(); }
    catch { /* reported through the error event */ }
    return status;
  }

  setTimeout(() => check(false), FIRST_CHECK_MS).unref?.();
  setInterval(() => check(false), CHECK_EVERY_MS).unref?.();

  return {
    status:() => status,
    check,
    async download() {
      set({state:'downloading', message:'Downloading update…'});
      try { await autoUpdater.downloadUpdate(); }
      catch { /* reported through the error event */ }
      return status;
    },
    install() {
      if (status.state === 'ready') setImmediate(() => autoUpdater.quitAndInstall(false, true));
    }
  };
}

module.exports = { createUpdater, FEED };
