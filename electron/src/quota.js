import { left } from './view.js';

function windowName(window, value) {
  const compact = String(value || '').toLowerCase().replace(/[\s-]/g,'');
  if (window === 'weekly' && ['', 'week','weekly','7d','10080m','10080min'].includes(compact)) return 'Weekly';
  if (window === 'short' && ['', '5h','5hour','5hours','300m','300min'].includes(compact)) return '5h';
  return value.trim();
}

export function quotaTitle(window, name, provider) {
  if (window === 'model') return 'Weekly · ' + name;
  if (window === 'weekly' && /^(week|weekly|7d|10080m)$/i.test(name)) {
    return {claude:'Weekly · all models',grok:'Shared weekly'}[provider] || 'Weekly';
  }
  const minutes = /^(\d+)m$/i.exec(name)?.[1];
  if (minutes) {
    if (minutes % 1440 === 0) return minutes / 1440 + '-day allowance';
    if (minutes % 60 === 0) return minutes / 60 + '-hour allowance';
    return minutes + '-minute allowance';
  }
  const hours = /^(\d+)h$/i.exec(name)?.[1];
  if (hours) return hours + '-hour allowance';
  return name;
}

export function currentQuotas(account) {
  const result = [];
  for (const window of ['short','weekly']) {
    if (window === 'weekly' && account.weeklyModelOnly) continue;
    if (account.observedQuotaWindows && !account.observedQuotaWindows.includes(window)) continue;
    const used = account[window + 'LimitUsedPercent'];
    if (left(used) === null) continue;
    const name = windowName(window,account[window + 'LimitLabel']);
    const providerReset = account[window + 'LimitResetUtc'];
    const weekly = window === 'weekly';
    const standardWeek = name === 'Weekly';
    const estimate = weekly && standardWeek ? account.weeklyResetEstimateUtc : '';
    const source = account.weeklyResetEstimateSource;
    const estimated = Boolean((!providerReset && estimate) ||
      (providerReset && weekly && account.provider === 'claude' && source !== 'claude-usage'));
    result.push({window,name,used,at:account.lastLimitsRefreshUtc,reset:providerReset || estimate,estimated});
  }
  if (!account.observedQuotaWindows || account.observedQuotaWindows.includes('model')) {
    for (const model of account.modelMeters || []) result.push({...model,window:'model'});
  }
  return result;
}

export function allowanceState(meter, now = Date.now()) {
  const remaining = left(meter.used);
  const at = Date.parse(meter.at);
  const reset = Date.parse(meter.reset);
  const age = now - at;
  const maxAge = (meter.window === 'short' ? 30 : 120) * 60_000;
  const stale = remaining !== null && (!Number.isFinite(at) || age > maxAge || reset <= now || meter.failed);
  return {remaining, stale, resetPassed: reset <= now,
    text: remaining === null ? 'No reading' : stale ? 'Last saved' : remaining === 0 ? 'At limit' : 'Available'};
}
