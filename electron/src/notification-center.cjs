// Owns every Hub notification: account rules, reset timers, problems and updates.
// Signal Rail cards are the primary surface; a native Windows toast is used only
// when a card cannot be shown, as in the Python app.
const { Notification } = require('electron');
const fs = require('node:fs/promises');
const path = require('node:path');
const {
  NotificationMonitor, normalizeSettings, inQuietHours, plannedResets, headsUpNotification, HEADS_UP_MS
} = require('./notify-model.cjs');
const { createSignalRail } = require('./signal-rail.cjs');

const HISTORY_LIMIT = 50;
const REPEAT_COOLDOWN_MS = 10 * 60_000;
// Reads after a reset, until one shows the new window: providers can report the old one for a while.
const RESET_READS_MS = [5_000, 2 * 60_000, 6 * 60_000];

const SNOOZE_MS = 3600_000;
const ACTION_TYPES = new Set(['account', 'open', 'desktop', 'login', 'refresh', 'snooze', 'dismiss', 'download-update', 'install-update']);

/** A card's button action, checked: only known types, with a short string account id where one is needed. */
function cleanAction(action) {
  if (!action || !ACTION_TYPES.has(action.type)) return null;
  const id = typeof action.id === 'string' ? action.id.slice(0, 400) : '';
  if (['account', 'desktop', 'login', 'refresh', 'snooze'].includes(action.type) && !id) return null;
  return id ? {type:action.type, id} : {type:action.type};
}

function createNotificationCenter({userData, icon, demo, anchor, theme, settings, onActivate, onAction, onHistory, refreshAccount,
  keep = () => true}) {
  const monitor = new NotificationMonitor(settings());
  const snoozed = new Map();
  const runAction = (action, item) => {
    const clean = cleanAction(action);
    if (!clean || clean.type === 'dismiss') return;
    if (clean.type === 'snooze') snoozed.set(clean.id, Date.now() + SNOOZE_MS);
    else onAction(clean, item);
  };
  const rail = createSignalRail({anchor, theme, onActivate,
    onButton:(item, index) => runAction(item.buttons?.[index]?.action, item)});
  const historyFile = path.join(userData, 'notification-history.json');
  const recent = new Map();
  const timers = new Map();
  const resetReads = new Map();
  let latestPlans = new Map();
  let history = [];
  let historyWrite = Promise.resolve();

  fs.readFile(historyFile, 'utf8').then((text) => {
    const saved = JSON.parse(text);
    if (Array.isArray(saved)) history = saved.slice(0, HISTORY_LIMIT).concat(history).slice(0, HISTORY_LIMIT);
    prune();
  }).catch(() => {});

  function save() {
    const content = JSON.stringify(history);
    historyWrite = historyWrite.then(() => fs.writeFile(historyFile, content)).catch(() => {});
    onHistory?.();
  }

  /** Drops entries that no longer apply, such as an update card for a version that is now installed. */
  function prune() {
    const kept = history.filter((entry) => keep(entry));
    if (kept.length === history.length) return;
    history = kept;
    save();
  }

  function remember(item) {
    // `card` keeps everything the sidebar needs to draw the same card again.
    const card = {key:item.key || '', title:item.title, message:item.message, kind:item.kind, provider:item.provider || '',
      providerLabel:item.providerLabel || '', accountName:item.accountName || '', profileId:item.profileId || '',
      valueText:item.valueText || '', meta:item.meta || '', status:item.status || '', plan:item.plan || '',
      windows:item.windows || null, next:item.next || null, buttons:Array.isArray(item.buttons) ? item.buttons.slice(0, 2) : []};
    history = [{at:new Date().toISOString(), title:item.title, message:item.message, kind:item.kind,
      account:item.accountName || '', provider:item.providerLabel || '', delivered:item.delivered, card}, ...history].slice(0, HISTORY_LIMIT);
    save();
  }

  function native(item) {
    if (!Notification.isSupported()) return false;
    const toast = new Notification({
      title:item.title,
      subtitle:item.accountName,
      // Python's fallback (QSystemTrayIcon.showMessage) carries only the title and message.
      body:String(item.message || '').slice(0, 300),
      icon,
      urgency:item.kind === 'danger' ? 'critical' : 'normal',
      timeoutType:['warning', 'danger'].includes(item.kind) ? 'never' : 'default'
    });
    toast.on('click', () => onActivate(item));
    toast.show();
    return true;
  }

  /** Show one notification, applying the user's filters. `force` is the settings test. */
  function deliver(item, {force = false, timeout} = {}) {
    const current = normalizeSettings(settings());
    const notification = {kind:'info', accountName:'AI Account Hub', providerLabel:'AI Account Hub', provider:'',
      valueText:'', percentLeft:null, meta:'', action:{type:'open'}, ...item};
    if (!force) {
      if (demo || !current.notifications) return false;
      const until = snoozed.get(notification.profileId);
      if (until && until > Date.now() && /^low:/.test(notification.key || '')) return false;
      if (notification.provider && current.notificationMutedProviders.includes(notification.provider)) return false;
      // Python's account cards (ready, limit, low) repeat-guard themselves with latches, so only
      // the Electron-only cards are held back from repeating within ten minutes.
      const key = notification.key || notification.title + '|' + notification.message;
      if (!/^(ready|limit|low):/.test(key)) {
        const last = recent.get(key);
        if (last && Date.now() - last < REPEAT_COOLDOWN_MS) return false;
        recent.set(key, Date.now());
      }
      if (inQuietHours(current)) {
        remember({...notification, delivered:false});
        return false;
      }
    }
    let shown = false;
    try { shown = rail.show(notification, timeout); }
    catch (error) { console.error('Signal Rail could not be shown.', error); }
    if (!shown) shown = native(notification);
    remember({...notification, delivered:shown});
    return shown;
  }

  /** A limit's reset time has come: read the account again, quietly. The reading decides on a card. */
  function readAfterReset(plan, attempt = 0) {
    if (attempt && !monitor.awaitingReset(plan)) return resetReads.delete(plan.key);
    refreshAccount?.(plan.id);
    if (attempt + 1 >= RESET_READS_MS.length) return resetReads.delete(plan.key);
    resetReads.set(plan.key, setTimeout(() => readAfterReset(plan, attempt + 1),
      RESET_READS_MS[attempt + 1] - RESET_READS_MS[attempt]));
  }

  function schedule(profiles) {
    const current = normalizeSettings(settings());
    const plans = current.notifications && !demo ? plannedResets(profiles, current) : [];
    const wanted = new Set();
    latestPlans = new Map(plans.map((plan) => [plan.key, plan]));
    for (const plan of plans) {
      wanted.add(plan.key);
      if (timers.has(plan.key) || resetReads.has(plan.key)) continue;
      const handles = [];
      const now = Date.now();
      if (current.notificationResetHeadsUp && plan.at - now > HEADS_UP_MS + 30_000) {
        handles.push(setTimeout(() => {
          const latest = latestPlans.get(plan.key) || plan;
          if (!latest.blocked) deliver(headsUpNotification(latest));
        }, plan.at - now - HEADS_UP_MS));
      }
      handles.push(setTimeout(() => {
        timers.delete(plan.key);
        readAfterReset(plan);
      }, plan.at - now + RESET_READS_MS[0]));
      timers.set(plan.key, handles);
    }
    for (const [key, handles] of timers) {
      if (wanted.has(key)) continue;
      handles.forEach(clearTimeout);
      timers.delete(key);
    }
  }

  return {
    /** Every fresh profile list (dashboard read or tray status) passes through here. */
    observe(profiles) {
      if (!Array.isArray(profiles)) return;
      const active = profiles.filter((row) => row.active || row.trayActive).map((row) => row.id);
      for (const item of monitor.evaluate(profiles, active)) deliver(item);
      schedule(profiles);
    },
    applySettings(next) {
      monitor.applySettings(next);
    },
    deliver,
    test() {
      return deliver({title:'AI Account Hub notifications', message:'Signal Rail notifications are working.',
        kind:'info', valueText:'Notice', meta:'AI Account Hub', status:'Test',
        buttons:[{label:'OK', primary:true, action:{type:'dismiss'}}]}, {force:true, timeout:7000});
    },
    /** A button pressed on a card in the sidebar. */
    runAction(action) {
      runAction(action, null);
    },
    history:() => history,
    prune,
    /** Removes one entry, named by its time: Later on a card in the sidebar. */
    forget(at) {
      const kept = history.filter((entry) => entry.at !== at);
      if (kept.length === history.length) return;
      history = kept;
      save();
    },
    clearHistory() {
      history = [];
      historyWrite = historyWrite.then(() => fs.writeFile(historyFile, '[]')).catch(() => {});
      onHistory?.();
    },
    setTheme:() => rail.setTheme(),
    reposition:() => rail.reposition(),
    closeAll:() => rail.closeAll()
  };
}

module.exports = { createNotificationCenter };
