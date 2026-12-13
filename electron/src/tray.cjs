const { BrowserWindow, Menu, Tray, ipcMain, screen } = require('electron');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { normalizeWidget, rankedProfiles, menuLine } = require('./tray-model.cjs');

const panelFile = path.join(__dirname,'tray.html');
const panelUrl = pathToFileURL(panelFile).href;
const popupFields = [
  'id','name','provider','plan','state','countdown','shortLimitUsedPercent',
  'weeklyLimitUsedPercent','weeklyModelOnly','observedQuotaWindows'
];

function createTray({icon, demo, openDashboard, openAccount, refresh, readProfiles, openSettings, setAutoRefresh, quit}) {
  const tray = new Tray(icon.resize({width:22,height:22}));
  let panel;
  let loading;
  let activation = 0;
  let lastBlur = 0;
  let anchor;
  let contentHeight = 370;
  let menuKey;
  let poll;
  let profileRevision = 0;
  let state = {demo, profiles:[], refreshing:false, busy:false, loaded:false,
    opening:0, widget:normalizeWidget(), reselect:false};
  const dismiss = () => {
    activation += 1;
    clearInterval(poll);
    panel?.hide();
  };
  async function readLocal(opening,reselect) {
    if (state.busy || demo) return;
    const revision = profileRevision;
    const result = await readProfiles();
    if (panel?.isVisible() && state.opening === opening && profileRevision === revision && !state.busy && result.ok) {
      update({profiles:result.data,reselect});
    }
  }
  const refreshAccounts = () => {
    if (state.demo || state.refreshing || state.busy || !state.profiles.length) return;
    refresh();
  };
  const restore = () => {
    dismiss();
    openDashboard();
  };
  const settings = (page) => { restore(); openSettings(page); };
  const launch = (id) => {
    if (demo || state.busy || !rankedProfiles(state.profiles,state.widget)
      .some((row) => row.id === id && row.state === 'ready')) return;
    dismiss();
    openAccount(id);
  };

  function place() {
    const point = anchor?.width ? {x:anchor.x + Math.round(anchor.width/2),y:anchor.y + Math.round(anchor.height/2)} :
      anchor || screen.getCursorScreenPoint();
    const {bounds,workArea:area} = screen.getDisplayNearestPoint(point);
    const width = Math.min(state.widget.trayWidgetWidth,area.width - 16);
    const height = Math.min(contentHeight,area.height - 16);
    const right = point.x >= bounds.x + bounds.width / 2;
    const bottom = point.y >= bounds.y + bounds.height / 2;
    const x = right ? area.x + area.width - width - 8 : area.x + 8;
    const y = bottom ? area.y + area.height - height - 8 : area.y + 8;
    panel.setBounds({x,y,width,height});
  }

  async function show(bounds = tray.getBounds()) {
    const request = ++activation;
    if (!panel) {
      panel = new BrowserWindow({
        title:'AI Account Hub · Best Next', width:state.widget.trayWidgetWidth, height:contentHeight, show:false, frame:false,
        skipTaskbar:true, alwaysOnTop:true, resizable:false, minimizable:false, maximizable:false,
        backgroundColor:'#181818', icon,
        webPreferences:{sandbox:true,contextIsolation:true, nodeIntegration:false,
          preload:path.join(__dirname,'tray-preload.cjs')}
      });
      panel.webContents.setWindowOpenHandler(() => ({action:'deny'}));
      panel.webContents.on('will-navigate',(event) => event.preventDefault());
      panel.on('blur',() => {
        if (!panel?.isVisible()) return;
        lastBlur = Date.now();
        dismiss();
      });
      panel.on('closed',() => { clearInterval(poll); panel = null; loading = null; });
      loading = panel.loadFile(panelFile);
    }
    await loading;
    if (!panel || panel.isDestroyed() || request !== activation) return;
    anchor = bounds?.width ? bounds : screen.getCursorScreenPoint();
    state = {...state,opening:state.opening + 1,reselect:false};
    place();
    panel.webContents.send('tray-update',state);
    panel.show();
    const opening = state.opening;
    const sync = (reselect) => readLocal(opening,reselect).catch(() => {});
    sync(true);
    clearInterval(poll);
    poll = setInterval(() => sync(false),15_000);
  }

  ipcMain.handle('tray-command',(event,command,id) => {
    if (event.sender !== panel?.webContents || event.senderFrame?.url !== panelUrl) return;
    if (command === 'state') return state;
    if (command === 'dismiss') dismiss();
    if (command === 'dashboard') restore();
    if (command === 'refresh' && state.widget.trayShowRefresh) refreshAccounts();
    if (command === 'desktop') launch(id);
    if (command === 'size' && Number.isInteger(id) && id >= 50 && id <= 900 && contentHeight !== id) {
      contentHeight = id;
      if (panel.isVisible()) place();
    }
  });
  tray.setToolTip('AI Account Hub');
  const openPanel = (anchor) => show(anchor).catch((error) => console.error(error));
  tray.on('click',(_event,bounds) => {
    if (panel?.isVisible()) dismiss();
    else if (Date.now() - lastBlur > 600) openPanel(bounds);
  });
  tray.on('double-click',restore);
  function updateMenu() {
    const ranked = rankedProfiles(state.profiles,state.widget);
    const best = ranked[0]?.name || (state.profiles.length ? 'no visible accounts' : 'no accounts yet');
    if (state.loaded) tray.setToolTip('AI Account Hub - ' + state.profiles.filter((row) => row.state === 'ready').length +
      '/' + state.profiles.length + ' ready');
    const lines = ranked.map((row) => ({id:row.id,label:menuLine(row).replaceAll('&','&&'),
      enabled:row.state === 'ready' && !demo && !state.busy}));
    const auto = Boolean(state.preferences?.autoRefresh) && !demo;
    const canRefresh = !demo && !state.refreshing && !state.busy && state.profiles.length > 0;
    const key = JSON.stringify([best,lines,auto,canRefresh]);
    if (key === menuKey) return;
    menuKey = key;
    tray.setContextMenu(Menu.buildFromTemplate([
      {label:'Best next: ' + best.replaceAll('&','&&'),enabled:false},
      ...lines.map(({id,label,enabled}) => ({label,enabled,click:() => launch(id)})),
      {type:'separator'},
      {label:'Open AI Account Hub',click:restore},
      {label:'Show Best Next',click:() => openPanel()},
      {label:'Widget settings…',click:() => settings('tray-settings')},
      {label:'Notification settings…',click:() => settings('tray-notifications')},
      {type:'separator'},
      {label:'Refresh all accounts',enabled:canRefresh,click:refreshAccounts},
      {label:'Auto-refresh',type:'checkbox',checked:auto,enabled:!demo,click:(item) => setAutoRefresh(item.checked)},
      {type:'separator'},
      {label:'Exit AI Account Hub',click:quit}
    ]));
  }
  updateMenu();
  function update(change) {
    state = {...state,reselect:false,...change};
    if (change.profiles) {
      profileRevision += 1;
      state.profiles = change.profiles.filter((row) => !row.hidden).map((row) => ({
        ...Object.fromEntries(popupFields.map((key) => [key,row[key]])),active:row.active || row.trayActive
      }));
      state.loaded = true;
    }
    updateMenu();
    if (panel?.isVisible() && change.widget) place();
    if (panel && !panel.isDestroyed()) panel.webContents.send('tray-update',state);
  }
  return {
    show:() => openPanel(),
    bounds:() => tray.getBounds(),
    dismiss,update,
    setIcon(image) {
      icon = image;
      tray.setImage(image.resize({width:22,height:22}));
      panel?.setIcon(image);
    }
  };
}

module.exports = { createTray };
