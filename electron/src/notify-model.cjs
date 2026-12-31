// Account-limit notification rules. A port of the Python AccountNotificationMonitor
// (ai_account_hub/ui/account_notifications.py) plus the Electron-only events:
// optional heads-ups before a reset, sign-in and refresh problems, and the best next account.
const { capacity } = require('./tray-model.cjs');

const THRESHOLDS = [5, 10, 15, 20, 25];
const RESET_INCREASE = 25;
// Different checks in a row that must fail before a card reports a refresh problem.
const FAILED_CHECKS = 3;
const RECOVERY_HYSTERESIS = 5;
const HEADS_UP_MS = 10 * 60_000;
const MAX_SCHEDULE_MS = 8 * 24 * 3600_000;

// The names Python's provider_label() puts on each card.
const PROVIDERS = {
  codex:'Codex', claude:'Claude Code', antigravity:'Antigravity', grok:'Grok Build', grokbot:'Grok Bot'
};

const DEFAULTS = {
  notifications:true,
  notificationThreshold:15,
  notificationAccountReady:true,
  notificationLimitReached:true,
  notificationResetHeadsUp:false,
  notificationProblems:true,
  notificationUpdates:true,
  autoUpdate:true,
  notificationQuietHours:false,
  notificationQuietStart:22,
  notificationQuietEnd:7,
  notificationMutedProviders:[]
};
const BOOLEAN_KEYS = Object.keys(DEFAULTS).filter((key) => typeof DEFAULTS[key] === 'boolean');

function settingBool(value, fallback) {
  if (typeof value === 'boolean') return value;
  if (typeof value === 'string') {
    const text = value.trim().toLowerCase();
    if (['1','true','yes','on'].includes(text)) return true;
    if (['0','false','no','off'].includes(text)) return false;
  }
  if (typeof value === 'number' && Number.isFinite(value)) return Boolean(value);
  return fallback;
}

function hour(value, fallback) {
  const number = Number(value);
  return Number.isInteger(number) && number >= 0 && number <= 23 ? number : fallback;
}

function normalizeSettings(raw) {
  const source = raw && typeof raw === 'object' ? raw : {};
  const settings = {...DEFAULTS};
  for (const key of BOOLEAN_KEYS) settings[key] = settingBool(source[key], DEFAULTS[key]);
  const requested = Number(source.notificationThreshold);
  settings.notificationThreshold = Number.isFinite(requested) ?
    THRESHOLDS.reduce((best, value) => Math.abs(value - requested) < Math.abs(best - requested) ? value : best) :
    DEFAULTS.notificationThreshold;
  settings.notificationQuietStart = hour(source.notificationQuietStart, DEFAULTS.notificationQuietStart);
  settings.notificationQuietEnd = hour(source.notificationQuietEnd, DEFAULTS.notificationQuietEnd);
  settings.notificationMutedProviders = Array.isArray(source.notificationMutedProviders) ?
    [...new Set(source.notificationMutedProviders.filter((key) => Object.hasOwn(PROVIDERS, key)))] : [];
  return settings;
}

function inQuietHours(settings, date = new Date()) {
  if (!settings.notificationQuietHours) return false;
  const {notificationQuietStart:start, notificationQuietEnd:end} = settings;
  if (start === end) return false;
  const now = date.getHours();
  return start < end ? now >= start && now < end : now >= start || now < end;
}

/** Python's format_countdown(): "3d 04h", "2h 05m", "12m", "<1m", or "" for a time that has passed. */
function untilText(target, now = Date.now()) {
  const time = typeof target === 'number' ? target : Date.parse(target || '');
  if (!Number.isFinite(time)) return '';
  const seconds = (time - now) / 1000;
  if (seconds <= 0) return '';
  const pad = (value) => String(value).padStart(2, '0');
  const days = Math.floor(seconds / 86400);
  if (days >= 1) return days + 'd ' + pad(Math.floor((seconds % 86400) / 3600)) + 'h';
  const hours = Math.floor(seconds / 3600), minutes = Math.floor((seconds % 3600) / 60);
  if (hours >= 1) return hours + 'h ' + pad(minutes) + 'm';
  return minutes >= 1 ? minutes + 'm' : '<1m';
}

/** The ready countdown exactly as Python's ready_countdown() gives it, or "" when there is none. */
function countdownText(raw) {
  const text = String(raw ?? '').trim();
  return ['', '-', '—', 'now'].includes(text) ? '' : text;
}

function isoTime(value) {
  const time = Date.parse(value || '');
  return Number.isFinite(time) ? time : null;
}

function snapshot(row) {
  const {weekly, session} = capacity(row);
  return {
    id:String(row.id),
    name:String(row.name || 'Account'),
    provider:Object.hasOwn(PROVIDERS, row.provider) ? row.provider : '',
    providerLabel:row.provider === 'claude' && row.claudeProfileType === 'desktop' ? 'Claude Desktop' :
      PROVIDERS[row.provider] || 'AI Account Hub',
    state:String(row.state || 'idle'),
    hidden:Boolean(row.hidden),
    weekly, session,
    // Python reads the estimate first, then the provider's own reset.
    weeklyReset:isoTime(row.weeklyResetEstimateUtc) ?? isoTime(row.weeklyLimitResetUtc),
    weeklyEstimated:!isoTime(row.weeklyLimitResetUtc) && Boolean(isoTime(row.weeklyResetEstimateUtc)),
    sessionReset:isoTime(row.shortLimitResetUtc),
    cooldown:isoTime(row.cooldownUntilUtc),
    readyCountdown:countdownText(row.countdown),
    checked:String(row.lastLimitsRefreshUtc || ''),
    plan:String(row.plan || '').trim(),
    period:String(row.resetPeriod || 'weekly'),
    error:String(row.lastLimitsError || row.lastUsageError || '').trim()
  };
}

/** Both usage windows, for the card's meters. `hot` names the window the card is about. */
function windows(now, hot = '') {
  const longLabel = now.period === 'monthly' ? 'Monthly' : now.period === 'weekly' ? 'Weekly' : 'Window';
  return {
    session:now.session === null ? null : {label:'5-hour', left:now.session, reset:now.sessionReset, hot:hot.includes('session')},
    long:now.weekly === null ? null : {label:longLabel, left:now.weekly, reset:now.weeklyReset, hot:hot.includes('weekly')}
  };
}

function base(now, extra) {
  return {
    profileId:now.id, provider:now.provider, providerLabel:now.providerLabel, accountName:now.name,
    valueText:'', percentLeft:null, meta:'', action:{type:'account', id:now.id},
    plan:now.plan, windows:windows(now), next:null, buttons:[{label:'Open', action:{type:'account', id:now.id}}],
    ...extra
  };
}

/** The best ready account other than `exclude`: the one with the most left in its tighter window. */
function bestNext(snapshots, exclude) {
  let best = null;
  for (const item of snapshots.values()) {
    if (item.id === exclude || item.hidden || item.state !== 'ready') continue;
    const known = [item.weekly, item.session].filter((value) => value !== null);
    const left = known.length ? Math.min(...known) : null;
    if (left !== null && left <= 0) continue;
    if (!best || (left ?? -1) > (best.left ?? -1)) best = {id:item.id, name:item.name, left};
  }
  return best;
}

/**
 * The card's big value: always the usage left as a percentage, never a word, so every card
 * reads the same way. `which` picks a window; otherwise the tighter of the known windows.
 */
function leftText(item, which = '') {
  const value = which === 'session' ? item.session : which === 'weekly' ? item.weekly :
    [item.session, item.weekly].filter((left) => left !== null).reduce((low, left) => low === null ? left : Math.min(low, left), null);
  return value === null || value === undefined ? '—' : Math.round(value) + '%';
}

const open = (id) => ({label:'Open', action:{type:'account', id}});
const useDesktop = (id) => ({label:'Open in Desktop', primary:true, action:{type:'desktop', id}});
const shortName = (name) => String(name).replace(/\s+account$/i, '');
const switchTo = (next) => ({label:'Switch to ' + shortName(next.name), primary:true, action:{type:'desktop', id:next.id}});
const snooze = (id) => ({label:'Snooze 1h', action:{type:'snooze', id}});

class NotificationMonitor {
  constructor(settings) {
    this.settings = normalizeSettings(settings);
    this.snapshots = new Map();
    this.activeIds = new Set();
    this.lowLatches = new Set();
    // Accounts that look ready before a reading shows usage is back, with the snapshot
    // from before the reset. See readyEvent().
    this.heldReady = new Map();
    // Accounts whose latest checks failed: how many in a row, and whether a card said so.
    this.failures = new Map();
    this.initialized = false;
  }

  applySettings(settings) {
    const previous = this.settings.notificationThreshold;
    this.settings = normalizeSettings(settings);
    if (this.settings.notificationThreshold !== previous) this.lowLatches.clear();
    if (!this.settings.notifications || !this.settings.notificationAccountReady) this.heldReady.clear();
  }

  /** True while the latest reading of a reset window is still the one from before its reset. */
  awaitingReset(plan) {
    const item = this.snapshots.get(plan.id);
    if (!item || item.hidden) return false;
    if (this.heldReady.has(plan.id) && item.state === 'ready') return true;
    const at = plan.window === 'session' ? item.sessionReset : plan.window === 'weekly' ? item.weeklyReset : null;
    return at === plan.at;
  }

  evaluate(profiles, activeIds, now = Date.now()) {
    const active = new Set([...(activeIds || [])].map(String).filter(Boolean));
    const current = new Map();
    for (const row of profiles || []) {
      if (row && typeof row === 'object' && row.id) current.set(String(row.id), snapshot(row));
    }
    const threshold = this.settings.notificationThreshold;
    if (!this.initialized) {
      this.snapshots = current;
      this.activeIds = active;
      for (const id of active) {
        const item = current.get(id);
        if (!item) continue;
        for (const [label, value] of [['weekly', item.weekly], ['session', item.session]]) {
          if (value !== null && value <= threshold) this.lowLatches.add(id + ':' + label);
        }
      }
      this.initialized = true;
      return [];
    }
    const events = [];
    if (this.settings.notifications) {
      for (const [id, item] of current) {
        const before = this.snapshots.get(id);
        if (!before || item.hidden) continue;
        if (item.state === 'error') events.push(...this.failedCheck(id, item));
        else events.push(...this.accountEvents(id, before, item, active, threshold, current, now));
      }
    }
    // A failed check says nothing about usage, so the last real reading stays the one the
    // next good reading is compared with. Otherwise a limit reached in between has no card.
    const kept = new Map(current);
    for (const [id, item] of current) {
      if (item.state !== 'error') { this.failures.delete(id); continue; }
      const before = this.snapshots.get(id);
      if (before) kept.set(id, {...before, name:item.name, hidden:item.hidden});
      if (!this.activeIds.has(id)) active.delete(id);
    }
    this.snapshots = kept;
    this.activeIds = active;
    for (const id of this.failures.keys()) if (!current.has(id)) this.failures.delete(id);
    for (const id of this.heldReady.keys()) if (!current.has(id)) this.heldReady.delete(id);
    return events;
  }

  /**
   * One failed check is usually a slow moment that the next check gets past, so it has no card.
   * A problem that lasts for FAILED_CHECKS different checks has one, until a check works again.
   */
  failedCheck(id, now) {
    if (!this.settings.notificationProblems) { this.failures.delete(id); return []; }
    const failure = this.failures.get(id) || {count:0, checked:null, told:false};
    this.failures.set(id, failure);
    // The same failure is seen again by every read of the saved accounts.
    if (failure.checked === now.checked) return [];
    failure.checked = now.checked;
    failure.count += 1;
    if (failure.told || failure.count < FAILED_CHECKS) return [];
    failure.told = true;
    return [base(now, {
      key:'error:' + id, kind:'warning', title:'Account refresh problem',
      message:now.error || 'The provider reported a problem reading this account.',
      valueText:leftText(now), meta:'See activity log', status:'Problem',
      buttons:[{label:'Retry', primary:true, action:{type:'refresh', id}}, open(id)]
    })];
  }

  accountEvents(id, before, now, activeIds, threshold, all, clock) {
    const events = [];
    const active = activeIds.has(id);
    const newlyActive = active && !this.activeIds.has(id);
    const settings = this.settings;

    // An account still held was never announced as ready, so going back to "not ready" is no news.
    const wasHeld = this.heldReady.has(id);
    const ready = this.readyEvent(id, before, now, threshold);
    if (ready) events.push(ready);

    const reachedLimit = active && !wasHeld && before.state === 'ready' && now.state === 'not_ready';
    if (reachedLimit && settings.notificationLimitReached) {
      const limitNext = bestNext(all, id);
      events.push(base(now, {
        key:'limit:' + id, kind:'danger', title:'Active account limit reached',
        message:'This account is no longer ready. Choose another account.',
        valueText:'0%', percentLeft:0,
        meta:now.readyCountdown ? 'Ready in ' + now.readyCountdown : 'Switch account', status:'Limit hit',
        windows:windows(now, [now.session !== null && now.session <= 0 ? 'session' : '',
          now.weekly !== null && now.weekly <= 0 ? 'weekly' : ''].join(',')),
        next:limitNext, buttons:limitNext ? [switchTo(limitNext), open(id)] : [open(id)]
      }));
      this.lowLatches.add(id + ':weekly');
      this.lowLatches.add(id + ':session');
    } else if (active && now.state === 'ready') {
      const low = [];
      for (const [label, caption, previous, value, reset] of [
        ['session', '5-hour', before.session, now.session, now.sessionReset],
        ['weekly', 'weekly', before.weekly, now.weekly, now.weeklyReset]
      ]) {
        const key = id + ':' + label;
        if (value !== null && value > threshold + RECOVERY_HYSTERESIS) this.lowLatches.delete(key);
        const crossed = previous !== null && value !== null && previous > threshold && value <= threshold;
        if (value !== null && value <= threshold && !this.lowLatches.has(key) && (crossed || newlyActive)) {
          low.push({label, caption, value, reset});
          this.lowLatches.add(key);
        }
      }
      if (low.length) {
        const lowNext = bestNext(all, id);
        const worst = low.reduce((a, b) => b.value < a.value ? b : a);
        const percent = Math.round(worst.value);
        const [title, message] = low.length > 1 ?
          ['Account nearly exhausted', 'Both usage windows are below the warning threshold.'] :
          worst.label === 'weekly' ? ['Weekly usage running low', percent + '% remains in this weekly window.'] :
            ['5-hour limit running low', percent + '% remains in the active session.'];
        const resetIn = untilText(worst.reset, clock);
        events.push(base(now, {
          key:'low:' + id + ':' + low.map((item) => item.label).join(','), kind:'warning', title, message,
          valueText:percent + '%', percentLeft:worst.value,
          meta:resetIn ? 'Resets in ' + resetIn : 'Usage running low', status:'Running low',
          windows:windows(now, low.map((item) => item.label).join(',')), next:lowNext,
          buttons:low.length > 1 && lowNext ? [switchTo(lowNext), snooze(id)] : [snooze(id), open(id)]
        }));
      }
    }

    if (settings.notificationProblems && now.state === 'login' && before.state !== 'login') {
      events.push(base(now, {
        key:'login:' + id, kind:'danger', title:'Sign-in needed',
        message:'This account was signed out. Sign in again to keep tracking it.',
        valueText:leftText(now), meta:'Open account', status:'Signed out',
        buttons:[{label:'Sign in', primary:true, action:{type:'login', id}}, open(id)]
      }));
    }
    return events;
  }

  /**
   * One card per reset, once a reading shows the account is usable (as in the Python app).
   * An account turns "ready" as soon as its reset time passes, while the saved reading can
   * still say 0% left, and a 5-hour reset changes nothing while the weekly window is used up.
   * Both are held, and announced by the first reading with usage left in every known window.
   */
  readyEvent(id, before, now, threshold) {
    if (!this.settings.notificationAccountReady) return null;
    const held = this.heldReady.get(id);
    const baseline = held || before;
    // A reset is inferred from a large rise in percentage left, as in the Python app.
    const parts = [], values = [], hot = [];
    for (const [label, caption] of [['session', '5-hour'], ['weekly', 'weekly']]) {
      if (!didReset(baseline[label], now[label], threshold)) continue;
      parts.push(caption + ' usage is back to ' + Math.round(now[label]) + '% left');
      values.push(now[label]);
      hot.push(label);
    }
    const becameReady = ['not_ready', 'checking'].includes(before.state) && now.state === 'ready';
    if (!held && !parts.length && !becameReady) return null;
    const usedUp = [now.session, now.weekly].some((left) => left !== null && left <= 0);
    if (now.state !== 'ready' || usedUp) {
      if (!held) this.heldReady.set(id, before);
      return null;
    }
    this.heldReady.delete(id);
    const percent = values.length ? Math.max(...values) : null;
    return base(now, {
      key:'ready:' + id, kind:'success', title:'Account ready again',
      message:parts.length ? parts.join('; ') + '.' : 'This account is ready to use again.',
      valueText:percent !== null ? Math.round(percent) + '%' : leftText(now),
      percentLeft:percent, meta:'Ready to use', status:'Ready',
      windows:windows(now, hot.join(',')),
      buttons:[useDesktop(id), open(id)]
    });
  }
}

function didReset(before, after, threshold) {
  if (before === null || after === null) return false;
  return before <= Math.max(threshold, 20) && after - before >= RESET_INCREASE;
}

/**
 * Reset times worth a reminder: windows that are low (or an account that is waiting)
 * with a reset in the future. Each entry carries a stable key so a timer is set once.
 */
function plannedResets(profiles, settings, now = Date.now()) {
  const threshold = Math.max(settings.notificationThreshold, 20);
  const plans = [];
  for (const row of profiles || []) {
    if (!row?.id || row.hidden) continue;
    const item = snapshot(row);
    const waiting = item.state === 'not_ready';
    for (const [window, value, at, estimated] of [
      ['session', item.session, item.sessionReset, false],
      ['weekly', item.weekly, item.weeklyReset, item.weeklyEstimated]
    ]) {
      if (at === null || at <= now || at - now > MAX_SCHEDULE_MS) continue;
      if (!waiting && (value === null || value > threshold)) continue;
      // A reset changes nothing while the other window is used up until later.
      const [other, otherReset] = window === 'session' ? [item.weekly, item.weeklyReset] : [item.session, item.sessionReset];
      const blocked = other !== null && other <= 0 && !(otherReset !== null && otherReset <= at);
      plans.push({key:item.id + ':' + window + ':' + at, id:item.id, window, at, estimated, blocked, account:item});
    }
    if (waiting && item.cooldown && item.cooldown > now && item.cooldown - now <= MAX_SCHEDULE_MS &&
        !plans.some((plan) => plan.id === item.id && Math.abs(plan.at - item.cooldown) < 60_000)) {
      plans.push({key:item.id + ':timer:' + item.cooldown, id:item.id, window:'timer', at:item.cooldown, estimated:false, account:item});
    }
  }
  return plans;
}

/** The optional "resets soon" card. The reset itself has no card of its own: a reading confirms it first. */
function headsUpNotification(plan, now = Date.now()) {
  const label = {session:'5-hour limit', weekly:'Weekly limit', timer:'Session timer'}[plan.window];
  const item = plan.account;
  return base(item, {
    key:'heads-up:' + plan.key, kind:'info', title:label + ' resets soon',
    message:(plan.estimated ? 'The estimated reset' : 'The reset') + ' is ' + (untilText(plan.at, now) || 'moments') + ' away.',
    valueText:leftText(item, plan.window), meta:'Get ready to switch back', status:'Soon',
    windows:windows(item, plan.window === 'session' ? 'session' : plan.window === 'weekly' ? 'weekly' : ''),
    buttons:[open(item.id)]
  });
}

module.exports = {
  THRESHOLDS, DEFAULTS, PROVIDERS, HEADS_UP_MS, normalizeSettings, inQuietHours, untilText, countdownText,
  NotificationMonitor, plannedResets, headsUpNotification
};
