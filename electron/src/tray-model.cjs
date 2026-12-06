const widgetToggles = {
  trayShowProviderPlan:'Show provider and plan', trayShowWeekly:'Show weekly limit',
  trayShowSession:'Show 5-hour limit', trayShowRefresh:'Show Refresh button',
  trayShowDashboard:'Show Open dashboard button'
};

function normalizeWidget(raw = {}) {
  const integer = (value,fallback) => {
    if (typeof value === 'number' && Number.isFinite(value)) return Math.trunc(value);
    return typeof value === 'string' && /^[+-]?\d+$/.test(value.trim()) ? Number(value) : fallback;
  };
  const list = (value) => [...new Set((Array.isArray(value) ? value : [value])
    .filter((item) => typeof item === 'string').map((item) => item.trim()).filter((item) => item.length && item.length <= 4096))];
  const width = integer(raw.trayWidgetWidth,320);
  const show = (value) => typeof value === 'string' ? !['0','false','no','off'].includes(value.trim().toLowerCase()) :
    value !== false && value !== 0;
  return {
    trayWidgetWidth:width <= 310 ? 300 : width <= 340 ? 320 : 360,
    trayNextAccounts:Math.max(0,Math.min(3,integer(raw.trayNextAccounts,2))),
    ...Object.fromEntries(Object.keys(widgetToggles).map((key) => [key,show(raw[key])])),
    trayExcludedProviders:[...new Set(list(raw.trayExcludedProviders).map((key) =>
      key.toLowerCase() === 'cursor' ? 'grok' : key.toLowerCase()))],
    trayExcludedAccounts:list(raw.trayExcludedAccounts)
  };
}

function capacity(account) {
  const remaining = (window) => {
    const raw = account[window + 'LimitUsedPercent'];
    if (account.observedQuotaWindows && !account.observedQuotaWindows.includes(window)) return null;
    const value = typeof raw === 'string' ? raw.replaceAll('%','').trim() : raw;
    if (value === '' || value == null || !Number.isFinite(Number(value))) return null;
    return Math.max(0,Math.min(100,100 - Number(value)));
  };
  const weekly = account.weeklyModelOnly ? null : remaining('weekly');
  const session = remaining('short');
  const known = [weekly,session].filter((value) => value !== null);
  return {weekly,session,usable:known.length ? Math.min(...known) : -1};
}

const stateOrder = ['error','login','not_ready','checking','idle','ready'];

function rankedProfiles(profiles,widget) {
  return profiles.filter((row) => !row.hidden && !widget.trayExcludedProviders.includes(row.provider) &&
    !widget.trayExcludedAccounts.includes(row.id)).map((row) => {
    const {weekly,session,usable} = capacity(row);
    const score = [stateOrder.indexOf(row.state),Number(row.state === 'ready' && !row.active),
      usable,weekly ?? -1,session ?? -1];
    return {row,score};
  }).sort((a,b) => {
    for (const [index,value] of a.score.entries()) {
      if (value !== b.score[index]) return b.score[index] - value;
    }
    return a.row.name.localeCompare(b.row.name,undefined,{sensitivity:'base'});
  }).map(({row}) => row);
}

function status(account) {
  if (account.state === 'ready') return account.active ? ['In use','inuse'] : ['Ready','ready'];
  const countdown = String(account.countdown || '').trim();
  const clock = /^(\d+):(\d{2}):\d{2}$/.exec(countdown);
  const timeLeft = clock ? Number(clock[1]) ? Number(clock[1]) + 'h ' + clock[2] + 'm' :
    Number(clock[2]) + 'm' : countdown;
  const text = {not_ready:'Not Ready',idle:'Idle',checking:'Checking',login:'Login required',error:'Error'}[account.state] || 'Idle';
  return [account.state === 'not_ready' && timeLeft ? text + ' ' + timeLeft : text,account.state];
}

const percent = (value) => value === null ? 'Not exposed' : Math.round(value) + '%';

function menuLine(account) {
  const [text] = status(account);
  const ready = account.state === 'ready';
  const {weekly,session} = capacity(account);
  const parts = [text];
  if (ready && session !== null) parts.push('5h ' + percent(session));
  if (ready && weekly !== null) parts.push('wk ' + percent(weekly));
  return (ready ? '● ' : '○ ') + account.name + ' — ' + parts.join(' · ');
}

module.exports = {widgetToggles,normalizeWidget,capacity,rankedProfiles,status,percent,menuLine};
