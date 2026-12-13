// Owns every Hub notification: account rules, reset timers, problems and updates.
// Signal Rail cards are the primary surface; a native Windows toast is used only
// when a card cannot be shown, as in the Python app.
const { Notification } = require('electron');
const fs = require('node:fs/promises');
const path = require('node:path');
const {
  NotificationMonitor, normalizeSettings, inQuietHours, plannedResets, resetNotification, HEADS_UP_MS
} = require('./notify-model.cjs');
const { createSignalRail } = require('./signal-rail.cjs');

const HISTORY_LIMIT = 50;
const REPEAT_COOLDOWN_MS = 10 * 60_000;

function createNotificationCenter({userData, icon, demo, anchor, theme, settings, onActivate, onHistory, refreshAccount}) {
  const monitor = new NotificationMonitor(settings());
  const rail = createSignalRail({anchor, theme, onActivate});
  const historyFile = path.join(userData, 'notification-history.json');
  const recent = new Map();
  const timers = new Map();
  let history = [];
  let historyWrite = Promise.resolve();

  fs.readFile(historyFile, 'utf8').then((text) => {
    const saved = JSON.parse(text);
    if (Array.isArray(saved)) history = saved.slice(0, HISTORY_LIMIT).concat(history).slice(0, HISTORY_LIMIT);
  }).catch(() => {});

  function remember(item) {
    history = [{at:new Date().toISOString(), title:item.title, message:item.message, kind:item.kind,
      account:item.accountName || '', provider:item.providerLabel || '', delivered:item.delivered}, ...history].slice(0, HISTORY_LIMIT);
    const content = JSON.stringify(history);
    historyWrite = historyWrite.then(() => fs.writeFile(historyFile, content)).catch(() => {});
    onHistory?.();
  }

  function native(item) {
    if (!Notification.isSupported()) return false;
    const toast = new Notification({
      title:item.title,
      subtitle:item.accountName,
      body:[item.accountName && item.accountName !== 'AI Account Hub' ? item.accountName : '', item.message,
        item.valueText ? item.valueText + (item.meta ? ' · ' + item.meta : '') : item.meta].filter(Boolean).join('\n').slice(0, 300),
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
      if (notification.provider && current.notificationMutedProviders.includes(notification.provider)) return false;
      const key = notification.key || notification.title + '|' + notification.message;
      const last = recent.get(key);
      if (last && Date.now() - last < REPEAT_COOLDOWN_MS) return false;
      recent.set(key, Date.now());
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

  function schedule(profiles) {
    const current = normalizeSettings(settings());
    const plans = current.notifications && current.notificationResetTimers && !demo ? plannedResets(profiles, current) : [];
    const wanted = new Set();
    for (const plan of plans) {
      wanted.add(plan.key);
      if (timers.has(plan.key)) continue;
      const handles = [];
      const now = Date.now();
      if (current.notificationResetHeadsUp && plan.at - now > HEADS_UP_MS + 30_000) {
        handles.push(setTimeout(() => deliver(resetNotification(plan, true)), plan.at - now - HEADS_UP_MS));
      }
      handles.push(setTimeout(() => {
        timers.delete(plan.key);
        monitor.markReset(plan.id);
        deliver(resetNotification(plan, false));
        refreshAccount?.(plan.id);
      }, plan.at - now + 5_000));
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
        kind:'info', valueText:'Notice', meta:'AI Account Hub'}, {force:true, timeout:7000});
    },
    history:() => history,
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
