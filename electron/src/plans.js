// Plans: what each subscription period gave an account — how much work it did and how far the allowance stretched.
import { esc, amount, dailyLabel, table, localDay } from './view.js';
import { colors } from './charts.js';

const COMMON_PLANS = ['Free','Pro','Plus','Max 5x','Max 20x','Team','Business','Premium','SuperGrok','Ultra'];
const ratio = (now, before) => before > 0 && now != null ? now / before : null;

function nextDay(day, offset) {
  const date = new Date(day + 'T00:00:00');
  date.setDate(date.getDate() + offset);
  return localDay(date);
}

/** Plan periods for one account, oldest first: each change runs until the next one. */
export function planPeriods(changes, accountId, today = localDay(new Date())) {
  const byDay = new Map();
  for (const change of changes.filter((row) => row.profileId === accountId).sort((a,b) => a.day.localeCompare(b.day))) {
    const prior = byDay.get(change.day);
    if (!prior || change.source === 'manual') byDay.set(change.day,change);
  }
  const periods = [];
  for (const change of byDay.values()) {
    const last = periods.at(-1);
    if (last && last.plan.toLowerCase() === change.plan.toLowerCase()) continue;
    if (last) last.to = nextDay(change.day,-1);
    periods.push({plan:change.plan,from:change.day,to:today,source:change.source});
  }
  return periods.filter((period) => period.from <= period.to);
}

/** Daily work for one account: from the session snapshot when it is loaded, otherwise saved provider totals. */
function dailyWork(stats, account) {
  const snapshot = stats.currentSnapshot();
  const days = new Map();
  const get = (day) => days.get(day) || days.set(day,{tokens:0,turns:0,completed:0,edits:0}).get(day);
  if (snapshot) {
    for (const row of snapshot.models || []) {
      if (row.profileId !== account.id) continue;
      for (const [day,bucket] of Object.entries(row.days || {}))
        get(day).tokens += Math.max(0,(bucket.totalTokens || 0) - (bucket.cachedInputTokens || 0));
    }
    for (const task of snapshot.tasks || []) {
      if (task.profileId !== account.analyticsId && !task.profileIds?.includes(account.analyticsId)) continue;
      const day = get(task.day);
      day.turns += 1;
      day.completed += task.status === 'completed' ? 1 : 0;
      day.edits += task.edits || 0;
    }
    return {days,fresh:true};
  }
  for (const row of stats.hub.data.history || []) {
    if (row.profileId !== account.id) continue;
    const day = get(row.day);
    day.tokens = Math.max(day.tokens,row.tokens || 0);
  }
  return {days,fresh:false};
}

/** The account's main weekly allowance, read over the loaded range when the snapshot carries it. */
function weeklyMeter(stats, account) {
  const rows = (stats.currentSnapshot()?.limits || stats.hub.data.limits || [])
    .filter((row) => row.profileId === account.id && row.window === 'weekly');
  return rows.sort((a,b) => b.days.length - a.days.length)[0];
}

function measure(period, range, work, meter) {
  const days = range.filter((day) => day >= period.from && day <= period.to);
  const quota = new Map((meter?.days || []).map((row) => [row.day,row]));
  const result = {...period,days:days.length,active:0,tokens:0,turns:0,completed:0,edits:0,
    readings:0,atLimit:0,endTotal:0,paired:0,drawdown:0,pairedTokens:0};
  for (const day of days) {
    const used = work.days.get(day);
    if (used && (used.tokens > 0 || used.turns > 0)) {
      result.active += 1;
      result.tokens += used.tokens;
      result.turns += used.turns;
      result.completed += used.completed;
      result.edits += used.edits;
    }
    const reading = quota.get(day);
    if (!reading) continue;
    result.readings += 1;
    result.atLimit += Number(reading.atLimit);
    result.endTotal += reading.last ?? 0;
    if (reading.pairs && reading.drawdown > 0 && used?.tokens) {
      result.paired += 1;
      result.drawdown += reading.drawdown;
      result.pairedTokens += used.tokens;
    }
  }
  const per = (value) => result.active ? value / result.active : null;
  result.tokensPerDay = per(result.tokens);
  result.turnsPerDay = per(result.turns);
  result.editsPerDay = per(result.edits);
  result.averageEnd = result.readings ? result.endTotal / result.readings : null;
  // Tokens bought by one percentage point of the weekly allowance, from days with two readings in one cycle.
  result.perPoint = result.paired >= 2 && result.drawdown >= 3 ? result.pairedTokens / result.drawdown : null;
  return result;
}

function change(now, before, format) {
  const value = ratio(now,before);
  if (value == null) return '';
  const shift = value >= 0.95 && value <= 1.05 ? 'about the same' : (value >= 10 ? Math.round(value) : value.toFixed(value < 1 ? 2 : 1)) + '×';
  return '<strong>' + format(now) + '</strong> against ' + format(before) + ' (' + shift + ')';
}

function verdict(now, before, fresh) {
  const lines = [
    ['Tokens per 1% of the weekly allowance',change(now.perPoint,before.perPoint,amount)],
    [(fresh ? 'Fresh tokens' : 'Tokens') + ' per active day',change(now.tokensPerDay,before.tokensPerDay,amount)],
    ['Turns per active day',fresh ? change(now.turnsPerDay,before.turnsPerDay,(value) => value.toFixed(1)) : ''],
    ['Edits per active day',fresh ? change(now.editsPerDay,before.editsPerDay,(value) => value.toFixed(1)) : ''],
    ['Days at the limit',now.readings && before.readings ? '<strong>' + now.atLimit + ' of ' + now.readings + '</strong> against ' +
      before.atLimit + ' of ' + before.readings : '']
  ].filter(([,text]) => text);
  if (!lines.length) return '';
  return '<div class="plan-verdict"><h4>' + esc(now.plan) + ' compared with ' + esc(before.plan) + '</h4><ul>' +
    lines.map(([name,text]) => '<li><span>' + esc(name) + '</span><span>' + text + '</span></li>').join('') + '</ul></div>';
}

function editor(stats, account, periods, changes) {
  const own = changes.filter((row) => row.profileId === account.id).sort((a,b) => b.day.localeCompare(a.day));
  const list = own.length ? '<ul class="plan-changes">' + own.map((row) => '<li><span>' + esc(dailyLabel(row.day)) + ' · ' +
    esc(row.plan) + ' <small class="caption">' + (row.source === 'manual' ? 'entered' : 'detected on refresh') + '</small></span>' +
    '<button type="button" class="ghost" data-plan-remove="' + esc(row.day) + '" data-plan-account="' + esc(account.id) +
    '" aria-label="Remove the ' + esc(row.plan) + ' change on ' + esc(dailyLabel(row.day)) + '">Remove</button></li>').join('') + '</ul>' : '';
  return '<details class="card plan-editor"' + (periods.length && !stats.planError ? '' : ' open') + '><summary>Plan changes for ' + esc(account.name) + '</summary>' +
    '<p class="caption">Enter the day each plan started. Plans the provider reports are added on refresh.</p>' + list +
    '<form class="toolbar" data-plan-form="' + esc(account.id) + '"><label>Started <input type="date" name="day" required max="' +
    localDay(new Date()) + '"></label><label>Plan <input name="plan" required list="plan-names" maxlength="40" placeholder="Max 5x"></label>' +
    '<datalist id="plan-names">' + COMMON_PLANS.map((plan) => '<option value="' + plan + '">').join('') + '</datalist>' +
    '<button type="submit">Add plan change</button></form>' +
    (stats.planError ? '<p class="limit-warning" role="alert">' + esc(stats.planError) + '</p>' : '') + '</details>';
}

/** The plan comparison for the account behind the selected allowance. */
export function planSection(stats, account) {
  const changes = stats.hub.data.planChanges || [];
  const periods = planPeriods(changes,account.id);
  const range = stats.daysOf();
  const work = dailyWork(stats,account);
  if (!work.fresh && !stats.loading && !stats.error && stats.linked().some((row) => stats.hasSessions(row))) setTimeout(() => stats.load());
  const meter = weeklyMeter(stats,account);
  if (periods.length && periods[0].from > range[0]) periods.unshift({plan:'Plan not recorded',from:range[0],to:nextDay(periods[0].from,-1),unknown:true});
  const shown = periods.map((period) => measure(period,range,work,meter)).filter((row) => row.days > 0 && (row.active || row.readings || !row.unknown));
  const head = '<p class="caption">' + (work.fresh ? 'Tokens leave out cache reads, so the plans compare on new work.' :
    stats.loading ? 'Reading sessions for turns and edits…' : 'Saved provider totals, including cached tokens.') + '</p>';
  if (!periods.length) return '<article class="card"><h3>Plans</h3><p class="caption">No plan change is recorded for ' + esc(account.name) +
    ' yet. Add the day each plan started to compare how much each one let you do.</p></article>' + editor(stats,account,periods,changes);
  const earlier = periods.find((period) => !period.unknown);
  const note = earlier && earlier.from < range[0] && periods.length > 1 && shown.length < periods.length ?
    '<p class="caption">Some plans started before this range. Choose a longer range to include them.</p>' : '';
  const known = shown.filter((row) => !row.unknown);
  const pairs = known.slice(1).map((row,index) => verdict(row,known[index],work.fresh)).filter(Boolean);
  const rows = shown.map((row) => [
    '<span class="swatch-label"><i data-swatch="' + colors[shown.indexOf(row) % colors.length] + '"></i>' + esc(row.plan) + '</span>',
    esc(dailyLabel(row.from)) + ' – ' + (row.to === localDay(new Date()) ? 'now' : esc(dailyLabel(row.to))),
    row.active + ' of ' + row.days,
    row.tokensPerDay == null ? '—' : amount(row.tokensPerDay),
    work.fresh ? (row.turnsPerDay == null ? '—' : row.turnsPerDay.toFixed(1)) : '—',
    work.fresh ? (row.editsPerDay == null ? '—' : row.editsPerDay.toFixed(1)) : '—',
    row.averageEnd == null ? '—' : Math.round(row.averageEnd) + '%',
    row.readings ? row.atLimit + ' of ' + row.readings : '—',
    row.perPoint == null ? '—' : amount(row.perPoint)
  ]);
  const comparison = table(['Plan','Dates','Active days','Tokens / active day','Turns / day','Edits / day',
    'Weekly used at day end','Days at the limit','Tokens per 1% of weekly'],rows);
  const labels = range.filter((day) => shown.some((row) => day >= row.from && day <= row.to));
  const chart = labels.length ? stats.addPlot('Daily tokens for ' + account.name + ' by plan',{
    labels, sparse:true,
    series:shown.map((row,index) => ({label:row.plan,color:colors[index % colors.length],
      values:labels.map((day) => day >= row.from && day <= row.to ? work.days.get(day)?.tokens || null : null)})),
    tooltipDetails:(index) => {
      const day = work.days.get(labels[index]);
      return day && work.fresh ? [day.turns + ' turns', day.edits + ' edits'] : [];
    }
  },true) : '';
  const legend = '<div class="legend">' + shown.map((row,index) => '<span class="legend-item" data-color="' + (index % colors.length) +
    '" data-series="' + esc(row.plan) + '">' + esc(row.plan) + '</span>').join('') + '</div>';
  stats.exportRows.push([],['Plan','From','To','Active days','Days','Tokens per active day','Turns per active day','Edits per active day',
    'Weekly used at day end (%)','Days at the limit','Read days','Tokens per 1% of weekly'],
  ...shown.map((row) => [row.plan,row.from,row.to,row.active,row.days,Math.round(row.tokensPerDay || 0),row.turnsPerDay ?? '',
    row.editsPerDay ?? '',row.averageEnd == null ? '' : Math.round(row.averageEnd),row.atLimit,row.readings,Math.round(row.perPoint || 0)]));
  return '<article class="card section plan-compare"><h3>Plans for ' + esc(account.name) + '</h3>' + head +
    (pairs.length ? '<div class="plan-verdicts">' + pairs.join('') + '</div>' : '<p class="caption">A comparison appears once two plans each have activity in this range.</p>') +
    note + comparison + '<p class="caption">Tokens per 1% of weekly is how many tokens one percentage point of the weekly allowance covered, ' +
    'from days with two readings in the same cycle. Higher means the plan stretched further.</p></article>' +
    '<article class="card chart-card"><h3>Daily tokens by plan</h3>' + legend + chart + '</article>' + editor(stats,account,periods,changes);
}

