// Limits: every allowance at a glance, then the selected allowance's history and pace.
import { dateText, empty, esc, label, external, localDay, table, left, providers, providerName, amount } from './view.js';
import { section, colors } from './charts.js';
import { allowanceState, currentQuotas, quotaTitle } from './quota.js';
import { planSection } from './plans.js';

const number = new Intl.NumberFormat(undefined,{maximumFractionDigits:1});
const dollars = new Intl.NumberFormat(undefined,{style:'currency',currency:'USD'});
const percent = (value) => value == null ? '—' : number.format(value) + '%';
const points = (value) => number.format(value) + ' pp';
const HOUR = 3_600_000, DAY = 24 * HOUR;

/** "3d 4h", "2h 15m", "12m" */
export function span(ms) {
  if (!(ms > 0)) return 'now';
  const minutes = Math.round(ms / 60_000);
  if (minutes < 60) return minutes + 'm';
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return hours + 'h' + (minutes % 60 ? ' ' + (minutes % 60) + 'm' : '');
  return Math.floor(hours / 24) + 'd' + (hours % 24 ? ' ' + (hours % 24) + 'h' : '');
}

/** Plain names: "5-hour session", "Weekly · all models", "Weekly · Opus". */
function meterName(meter) {
  const title = quotaTitle(meter.window,meter.name,meter.account.provider);
  if (meter.window === 'short' && /^5h$/i.test(title)) return '5-hour session';
  if (meter.account.provider === 'grok' && meter.window === 'weekly') {
    return meter.account.grokUsage?.period === 'monthly' ? 'Monthly · shared with Grok Bot' : 'Weekly · shared with Grok Bot';
  }
  return title;
}

/** How long one cycle of this allowance lasts, for the pace estimate. */
function cycleLength(meter) {
  if (meter.account.provider === 'grok' && meter.account.grokUsage?.period === 'monthly') return 30 * DAY;
  const minutes = /^(\d+)m$/i.exec(meter.name || '')?.[1];
  if (minutes) return minutes * 60_000;
  const hours = /^(\d+)h$/i.exec(meter.name || '')?.[1];
  if (hours) return hours * HOUR;
  return meter.window === 'short' ? 5 * HOUR : 7 * DAY;
}

/** Where the current cycle is heading if use continues at the same average rate. */
function pace(meter, now = Date.now()) {
  const used = Number(meter.used), reset = Date.parse(meter.reset), at = Date.parse(meter.at) || now;
  if (!Number.isFinite(used) || !Number.isFinite(reset) || reset <= now) return {text:'—',hint:'Needs a current reading and reset time'};
  const length = cycleLength(meter);
  const start = reset - length;
  const elapsed = at - start;
  if (used >= 100) return {text:'At the limit',hint:'Available again in ' + span(reset - now),tone:'empty'};
  if (used <= 0) return {text:'Unused',hint:'Nothing used yet this cycle'};
  if (elapsed < length * 0.08) return {text:'Too early to tell',hint:'The cycle started ' + span(Math.max(0,elapsed)) + ' ago'};
  const rate = used / elapsed;
  const projected = rate * length;
  if (projected <= 100) return {text:'About ' + Math.round(projected) + '% by reset',hint:'At the average rate so far this cycle',
    tone:projected > 85 ? 'low' : ''};
  const runOut = start + 100 / rate;
  return {text:'Runs out in ' + span(runOut - now),hint:'Around ' + dateText(new Date(runOut),{weekday:'short',hour:'numeric',minute:'2-digit'}) +
    ', ' + span(reset - runOut) + ' before the reset',tone:'empty'};
}

function meters(stats, accounts) {
  return accounts.map((account) => {
    const history = (stats.hub.data.limits || []).filter((row) => row.profileId === account.id &&
      !(account.weeklyModelOnly && row.window === 'weekly'));
    const rows = new Map();
    const add = (row) => {
      const id = account.id + '|' + row.window + '|' + row.name.toLowerCase();
      rows.set(id,{...rows.get(id),...row,id,account});
    };
    for (const row of history) add(row);
    for (const row of currentQuotas(account)) add({...row,current:true,failed:Boolean(account.lastLimitsError)});
    const order = {short:0,weekly:1,model:2};
    const list = [...rows.values()].map((meter) => ({...meter,title:meterName(meter)}))
      .sort((a,b) => Number(!a.current) - Number(!b.current) || (order[a.window] ?? 3) - (order[b.window] ?? 3) || a.title.localeCompare(b.title));
    return {account,list};
  });
}

function providerActions(account) {
  if (account.provider === 'codex') return external('codex-usage','Codex usage page');
  if (account.provider === 'claude') return external('claude-usage','Anthropic usage page');
  if (account.provider === 'grok') return external('grok-usage','Grok usage page');
  return external('antigravity-usage','Antigravity usage guide');
}

function readAge(account) {
  if (account.lastLimitsError) return '<span class="limit-warning">Last refresh failed · ' + esc(account.lastLimitsError) + '</span>';
  const at = Date.parse(account.lastLimitsRefreshUtc);
  return Number.isFinite(at) ? 'Read ' + span(Date.now() - at) + ' ago' : 'Not read yet';
}

function meterButton(meter, selected) {
  const state = allowanceState(meter);
  const remaining = state.remaining;
  const tone = remaining == null ? '' : remaining < 10 ? 'empty' : remaining < 40 ? 'low' : '';
  const reset = Date.parse(meter.reset);
  const when = !meter.current ? 'History only · no current reading' :
    !Number.isFinite(reset) ? 'Reset time not reported' :
    reset <= Date.now() ? 'Reset time has passed · refresh to update' :
    'Resets in ' + span(reset - Date.now()) + ' · ' + dateText(meter.reset,{weekday:'short',hour:'numeric',minute:'2-digit'}) +
      (meter.estimated ? ' (estimated)' : '');
  return '<button type="button" class="allowance-meter" data-limit-id="' + esc(meter.id) + '" aria-pressed="' + selected + '">' +
    '<span class="between"><span>' + esc(meter.title) + '</span><strong class="' + tone + '">' +
    (remaining == null ? '—' : Math.round(remaining) + '% left') + '</strong></span>' +
    (remaining == null ? '' : '<progress max="100" value="' + remaining + '" class="' + tone + '" aria-hidden="true"></progress>') +
    '<small>' + esc(when) + (state.stale && meter.current ? ' · last saved reading' : '') + '</small></button>';
}

function accountCard(stats, {account,list}, selected) {
  const working = stats.hub.data.demo || Boolean(stats.hub.accounts.refreshing);
  const body = list.length ? list.map((meter) => meterButton(meter,meter === selected)).join('') :
    '<p class="caption">No allowance reading yet. Refresh this account to read it.</p>';
  return '<article class="card allowance-card"><div class="between"><h3>' + label(account.provider,account.name) + '</h3>' +
    '<small class="caption">' + esc(account.plan || providerName(account.provider)) + '</small></div>' +
    '<p class="caption">' + readAge(account) + '</p>' + body +
    '<div class="toolbar"><button type="button" data-refresh-quota="' + esc(account.id) + '"' + (working ? ' disabled' : '') +
    '>Refresh</button>' + providerActions(account) + '</div></article>';
}

/** Grok Build and Grok Bot draw on one allowance; split each day's use by whether Grok Build ran. */
function grokSplit(stats, selected, days, observed) {
  if (selected.account.provider !== 'grok') return '';
  const snapshot = stats.currentSnapshot();
  if (!snapshot) {
    if (!stats.loading && !stats.error) setTimeout(() => stats.load());
    return '<article class="card"><h3>Grok Build and Grok Bot</h3><p class="caption">' +
      (stats.loading ? 'Reading Grok Build sessions…' : 'Grok Build sessions are not read yet.') + '</p></article>';
  }
  const ids = new Set([selected.account.analyticsId]);
  const tasks = (snapshot.tasks || []).filter((task) => task.provider === 'grok' && (ids.has(task.profileId) || !task.profileId));
  const work = new Map();
  let cost = 0;
  for (const task of tasks) {
    work.set(task.day,(work.get(task.day) || 0) + (task.totalTokens || 0));
    cost += task.costUsd || 0;
  }
  const withBuild = days.map((day) => observed.has(day) && work.get(day) ? observed.get(day) : null);
  const without = days.map((day) => observed.has(day) && !work.get(day) ? observed.get(day) : null);
  const other = without.reduce((sum,value) => sum + (value || 0),0);
  const chart = observed.size ? stats.addPlot('Allowance used on days with and without Grok Build',{
    labels:days, sparse:true, format:points,
    series:[{label:'Days with Grok Build',color:colors[1],values:withBuild},{label:'Days without Grok Build',color:colors[3],values:without}],
    tooltipDetails:(index) => [work.get(days[index]) ? amount(work.get(days[index])) + ' Grok Build tokens' : 'No Grok Build work recorded']
  }) : '<p class="caption">Appears once two readings of the allowance are taken on the same day.</p>';
  return '<article class="card chart-card"><h3>Grok Build and Grok Bot</h3><p class="caption">Grok Bot keeps no local history. ' +
    'Allowance used on days without Grok Build work is likely Grok Bot. ' + (observed.size ? points(other) + ' used on those days. ' : '') +
    'Grok Build cost in this range: ' + dollars.format(cost) + '.</p>' +
    (observed.size ? '<div class="legend"><span class="legend-item" data-color="1" data-series="Days with Grok Build">Days with Grok Build</span>' +
      '<span class="legend-item" data-color="3" data-series="Days without Grok Build">Days without Grok Build</span></div>' : '') + chart +
    '<div class="toolbar">' + external('grok-bot-usage','Grok Bot usage and resets') + '</div></article>';
}

export function limitView(stats) {
  const accounts = stats.accounts();
  if (!accounts.length) return empty('No linked accounts','Link an account in Accounts to see its allowances.');
  const groups = meters(stats,accounts);
  const all = groups.flatMap((group) => group.list);
  const selected = all.find((meter) => meter.id === stats.limitId) || all.find((meter) => meter.current) || all[0];
  stats.limitId = selected?.id;
  const cards = '<div class="allowance-grid">' + groups.map((group) => accountCard(stats,group,selected)).join('') + '</div>';
  const top = section('Allowances','Select an allowance to see its history and where this cycle is heading.',cards);
  if (!selected) return top;

  const times = stats.daysOf();
  const dates = new Set(times);
  const days = new Map((selected.days || []).filter((row) => dates.has(row.day)).map((row) => [row.day,row]));
  const totals = {drawdown:0,atLimit:0,resets:0,pairs:0};
  for (const day of days.values()) {
    totals.drawdown += day.pairs ? day.drawdown : 0;
    totals.pairs += day.pairs;
    totals.atLimit += Number(day.atLimit);
    totals.resets += day.resets;
  }
  const state = allowanceState(selected);
  const reset = Date.parse(selected.reset);
  const forecast = pace(selected);
  const tiles = [
    ['Left now',selected.current ? percent(state.remaining) : '—',selected.current ? (state.stale ? 'Last saved reading · ' : '') + dateText(selected.at) : 'No current reading',
      state.remaining != null && state.remaining < 10 ? 'empty' : state.remaining != null && state.remaining < 40 ? 'low' : ''],
    ['Resets in',Number.isFinite(reset) && reset > Date.now() ? span(reset - Date.now()) : '—',
      Number.isFinite(reset) ? dateText(selected.reset) + (selected.estimated ? ' · estimated' : '') : 'Not reported'],
    ['This cycle',forecast.text,forecast.hint,forecast.tone || ''],
    ['Days at the limit',days.size ? totals.atLimit + ' of ' + days.size : '—',days.size ? 'Days with readings in the last ' + stats.days + ' days' : 'No saved readings in this range']
  ];
  const summary = '<div class="metrics">' + tiles.map(([name,value,hint,tone]) => '<div class="card"><small>' + esc(name) +
    '</small><strong class="' + tone + '">' + esc(value) + '</strong><small>' + esc(hint) + '</small></div>').join('') + '</div>';

  const color = providers[selected.account.provider].color;
  const level = days.size ? stats.addPlot('Allowance used at the end of each day for ' + selected.title,{
    labels:times, mode:'line', high:100, format:(value) => Math.round(value) + '%',
    series:[{label:'Used at end of day',color,values:times.map((day) => days.has(day) ? days.get(day).last ?? null : null),
      resets:new Set(times.map((day,index) => days.get(day)?.resets ? index : -1).filter((index) => index >= 0))}],
    tooltipDetails:(index) => {
      const day = days.get(times[index]);
      return day ? ['Highest ' + Math.round(day.peak ?? day.last ?? 0) + '%', day.resets ? 'Reset during the day' : '',
        day.atLimit ? 'Reached the limit' : ''].filter(Boolean) : ['No reading'];
    }
  },true) : '<p class="caption">No saved readings for this allowance in this range. Readings are saved each time the account refreshes.</p>';
  const movement = totals.pairs ? stats.addPlot('Allowance used per day for ' + selected.title,{
    labels:times, format:points,
    series:[{label:'Used',color,values:times.map((day) => days.get(day)?.pairs ? days.get(day).drawdown : null)}],
    tooltipDetails:(index) => {
      const day = days.get(times[index]);
      return day ? [day.samples + ' readings'] : ['No reading'];
    }
  },true) : '<p class="caption">Needs two readings of the same cycle on one day. Turn on Auto Refresh to collect them.</p>';
  const observed = new Map([...days.values()].filter((row) => row.pairs).map((row) => [row.day,row.drawdown]));
  const charts = '<div class="paired"><article class="card chart-card"><h3>How full the allowance was</h3>' +
    '<p class="caption">Percent used at the last reading of each day. Dashed lines mark resets.</p>' + level + '</article>' +
    '<article class="card chart-card"><h3>Used each day</h3><p class="caption">' +
    (totals.pairs ? points(totals.drawdown) + ' used across ' + observed.size + ' days with comparable readings.' :
      'Percentage points used between readings.') + '</p>' + movement + '</article></div>';

  const recent = (selected.recent || []).filter((row) => dates.has(localDay(new Date(row.at)))).reverse();
  const readings = recent.length ? '<details class="card section quota-observations"><summary>Recent readings (' + recent.length + ')</summary>' +
    table(['Read at','Left','Used since previous reading','Event'],recent.map((row) =>
      [esc(dateText(row.at)),percent(left(row.used)),row.change === null ? '—' : '+' + points(row.change),esc(row.event || '—')])) +
    '</details>' : '';
  const grants = selected.account.resetCreditsAvailable;
  stats.exportRows = [['Account','Allowance','Date','Used at end of day','Highest used','Used that day (pp)','Readings','At limit','Resets'],
    ...[...days.values()].map((day) => [selected.account.name,selected.title,day.day,day.last ?? '',day.peak ?? '',
      day.pairs ? day.drawdown : '',day.samples,day.atLimit ? 'Yes' : 'No',day.resets])];
  return top + section(selected.title,selected.account.name + ' · ' + providerName(selected.account.provider) +
      (grants == null || grants === '' ? '' : ' · reset credits available: ' + grants),
    summary + charts + grokSplit(stats,selected,times,observed) + readings) +
    section('Plans','What each plan let ' + selected.account.name + ' do: work per day and how far the weekly allowance stretched.',
      planSection(stats,selected.account));
}
