// The Qt edition's Statistics features, rebuilt on the views the bridge sends from
// core/benchmark_view.py: summary tiles, chart pairs with a metric switcher and Focus,
// Token category mix, the Model summary and Recent work tables, Normalize by, and the
// head-to-head table. Chart choices and labels follow ui/screens/statistics_metrics.py.
import { esc, amount, time, label, table, providerName, dailyLabel } from './view.js';
import { frame, plots, options } from './charts.js';

const MODEL_COLORS = ['#45a3ff','#55c47d','#e2b93f','#d47be8','#ef8354','#42b8c5','#8b9bea','#df6c88','#82b05a','#bd8b62','#7ac6a6','#b58ce2'];
const METRIC_COLORS = { edits:'#45a3ff', filesChanged:'#55c47d', fileTouches:'#55c47d', tests:'#e2b93f', commands:'#d47be8',
  taskTokenMinimum:'#45b8ce', taskTokenQ1:'#55c47d', taskTokenMedian:'#e2b93f', taskTokenQ3:'#d47be8', taskTokenMaximum:'#ef8354',
  durationMinimum:'#45b8ce', durationQ1:'#55c47d', durationMedian:'#e2b93f', durationQ3:'#d47be8', durationMaximum:'#ef8354' };
const METRIC_LABELS = { edits:'Edits', filesChanged:'Unique files', fileTouches:'File touches', tests:'Tests', commands:'Commands',
  taskTokenMinimum:'Minimum', taskTokenQ1:'Q1', taskTokenMedian:'Median', taskTokenQ3:'Q3', taskTokenMaximum:'Maximum',
  durationMinimum:'Minimum', durationQ1:'Q1', durationMedian:'Median', durationQ3:'Q3', durationMaximum:'Maximum' };
const TOKEN_SEGMENTS = [['inputTokens','Input','#45b8ce'],['cachedInputTokens','Cached','#55c47d'],
  ['cacheCreationTokens','Cache write','#d8b044'],['outputTokens','Output','#e77f52'],['unclassifiedTokens','Unclassified','#84909a']];

// [option, title, caption, kind, metric, segments]
const LINE = [
  ['Work tokens','Work tokens over time','Non-cache tokens (excludes cache re-reads)','line','workTokens',[]],
  ['Completed tasks','Completed tasks over time','Completed work recorded for each model','line','completedTasks',[]],
  ['5h limit burn','5h limit burn over time','Measured intervals; gaps are days without snapshots','line','shortBurn',[]],
  ['Weekly limit burn','Weekly limit burn over time','Reset decreases excluded; gaps are unobserved days','line','weeklyBurn',[]],
  ['Edits','Edit activity over time','Observed edit operations by model','line','edits',[]],
  ['File touches','File touches over time','Changed-file operations; repeat touches remain visible','line','fileTouches',[]],
  ['Tests','Test activity over time','Observed test commands by model','line','tests',[]],
  ['Commands','Command activity over time','Observed command activity by model','line','commands',[]],
  ['Active time','Active task time over time','Time recorded in model sessions','line','activeMs',[]]
];
const BAR = [
  ['Completed work','Completed work','Task completions by used model','bar','completedTasks',[]],
  ['Work tokens by model','Work tokens by model','Non-cache tokens; cache re-reads excluded','bar','workTokens',[]],
  ['5h limit burn','5h limit burn by model','Measured percentage-point movement','bar','shortBurn',[]],
  ['Weekly limit burn','Weekly limit burn by model','Reset decreases and long gaps excluded','bar','weeklyBurn',[]],
  ['Token category mix','Token category mix','Output includes provider-reported reasoning where separately exposed','stack','totalTokens',[]],
  ['Engineering activity','Engineering activity bundle','Edits, file touches, tests and commands remain separate','multi_bar','',['edits','fileTouches','tests','commands']],
  ['Tokens per task','Work tokens per completed task','Task-attributed non-cache resources per completion','bar','tokensPerTask',[]],
  ['Tasks per 1M tokens','Tasks per 1M work tokens','Observed completions normalized by task-attributed non-cache tokens','bar','tasksPerMillion',[]],
  ['Task token quartiles','Task work-token distribution','Minimum, quartiles, median and maximum','multi_bar','',['taskTokenMinimum','taskTokenQ1','taskTokenMedian','taskTokenQ3','taskTokenMaximum']],
  ['Task duration quartiles','Task duration distribution','Observed task-span quartiles','multi_bar','',['durationMinimum','durationQ1','durationMedian','durationQ3','durationMaximum']]
];
const pickViews = (list, names) => list.filter((row) => names.includes(row[0]));
const COMPARE_BAR = [
  ['Work tokens','workTokens','Non-cache totals from zero; differences use the baseline'],['Completed tasks','completedTasks','Completed work totals from zero'],
  ['Edits','edits','Observed edit totals from zero'],['File touches','fileTouches','Changed-file operations from zero'],
  ['Tests','tests','Observed test totals from zero'],['Commands','commands','Observed command totals from zero'],
  ['Active time','activeMs','Recorded session time from zero'],['5h limit burn','shortBurn','Measured percentage-point movement from zero'],
  ['Weekly limit burn','weeklyBurn','Measured percentage-point movement from zero'],
  ['Tokens per task','tokensPerTask','Task-attributed non-cache resources per completion'],
  ['Tasks per 1M','tasksPerMillion','Completion density from task-attributed non-cache tokens']
].map(([option,metric,caption]) => [option,(option === 'Tasks per 1M' ? 'Tasks per 1M work tokens' : option === 'Tokens per task' ?
  'Work tokens per completed task' : option + ' by model'),caption,'bar',metric,[]]);
export const CHART_VIEWS = {
  overview: [pickViews(LINE,['Work tokens','Completed tasks','5h limit burn','Weekly limit burn']),
    pickViews(BAR,['Completed work','Work tokens by model','5h limit burn','Weekly limit burn'])],
  models: [pickViews(LINE,['Work tokens','Completed tasks','Active time']),
    pickViews(BAR,['Token category mix','Tokens per task','Tasks per 1M tokens','Task token quartiles','Task duration quartiles'])],
  productivity: [pickViews(LINE,['Edits','File touches','Tests','Commands','Active time','5h limit burn','Weekly limit burn']),
    pickViews(BAR,['Engineering activity','5h limit burn','Weekly limit burn','Tokens per task','Tasks per 1M tokens'])],
  compare: [pickViews(LINE,['Work tokens','Completed tasks','Edits','File touches','Tests','Commands','Active time','5h limit burn','Weekly limit burn']),
    COMPARE_BAR]
};

const count = new Intl.NumberFormat(undefined,{maximumFractionDigits:1}).format;
const num = (value) => Number(value) || 0;
export const points = (value) => value == null ? 'Not exposed' : count(value) + ' pp';
export const duration = (ms) => ms == null ? 'Not exposed' : time(num(ms) / 60_000);
const tokens = (value) => amount(num(value));
function formatter(metric) {
  if (/Burn$/.test(metric)) return (value) => count(value) + ' pp';
  if (metric === 'activeMs' || metric.startsWith('duration')) return (value) => time(value / 60_000);
  if (/Tokens|tokensPerTask|taskToken/.test(metric)) return amount;
  return count;
}
// A group's value for one chart metric; null when the provider does not expose it.
// Providers whose logs carry no tool detail: edits, files, tests and commands are unknown, not zero.
const NO_TOOL_DETAIL = new Set(['antigravity']);
const TOOL_METRICS = ['edits','filesChanged','fileTouches','tests','commands'];
const toolDetail = (group) => !NO_TOOL_DETAIL.has(group.provider);
function metricValue(group, metric) {
  if (TOOL_METRICS.includes(metric) && !toolDetail(group)) return null;
  if (metric === 'tokensPerTask') return group.normalized?.tokensPerCompletedTask ?? null;
  if (metric === 'tasksPerMillion') return group.normalized?.tasksPerMillionTokens ?? null;
  if (metric.startsWith('taskToken') || metric.startsWith('duration')) {
    const box = metric.startsWith('taskToken') ? group.taskTokenDistribution : group.durationDistribution;
    const field = {Minimum:'minimum',Q1:'q1',Median:'median',Q3:'q3',Maximum:'maximum'}[metric.replace(/^(taskToken|duration)/,'')];
    return box?.[field] ?? null;
  }
  if (metric === 'shortBurn' && !num(group.shortBurnObservations)) return null;
  if (metric === 'weeklyBurn' && !num(group.weeklyBurnObservations)) return null;
  if (metric === 'activeMs' && !num(group.durationObservations)) return null;
  if (['workTokens','completedTasks','edits','filesChanged','fileTouches','tests','commands'].includes(metric) && !num(group.taskObservations)) return null;
  return num(group[metric]);
}
function dayValue(bucket, metric) {
  if (!bucket) return null;
  if (metric === 'shortBurn' && !num(bucket.shortBurnObservations)) return null;
  if (metric === 'weeklyBurn' && !num(bucket.weeklyBurnObservations)) return null;
  return num(bucket[metric === 'totalTokens' ? 'tokens' : metric]);
}
const groupLabel = (group) => group.modelLabel || group.modelName || 'Model';

/** Chart spec for one Qt chart choice over a list of groups. */
export function chartSpec(choice, groups, days) {
  const [, , , kind, metric, segments] = choice;
  const shown = groups.slice(0, 12);
  const labels = shown.map(groupLabel);
  if (kind === 'line') {
    return { labels:days, mode:'line', format:formatter(metric), series:shown.slice(0,8).map((group,index) => ({
      label:groupLabel(group), color:MODEL_COLORS[index], values:days.map((day) => dayValue(group.days?.[day],metric)) })) };
  }
  if (kind === 'stack') {
    return { labels, mode:'stack', format:amount, series:TOKEN_SEGMENTS.map(([field,name,color]) =>
      ({ label:name, color, values:shown.map((group) => num(group[field])) })) };
  }
  if (kind === 'multi_bar') {
    return { labels, format:formatter(segments[0]), series:segments.map((field) => ({ label:METRIC_LABELS[field], color:METRIC_COLORS[field],
      values:shown.map((group) => metricValue(group,field)) })) };
  }
  // One bar per model, each in its own color.
  return { labels, sparse:true, format:formatter(metric), series:shown.map((group,index) => ({ label:groupLabel(group),
    color:MODEL_COLORS[index % MODEL_COLORS.length], values:shown.map((_,at) => at === index ? metricValue(group,metric) : null) })) };
}

// The window's Content-Security-Policy forbids inline style attributes; colors are applied from script.
const legend = (series) => '<div class="legend">' + series.map((row) => '<span class="legend-item"><i data-swatch="' +
  esc(row.color) + '"></i>' + esc(row.label) + '</span>').join('') + '</div>';
export function paintSwatches(root) {
  for (const swatch of root?.querySelectorAll('[data-swatch]') || []) swatch.style.background = swatch.dataset.swatch;
}

/** The two-chart row Qt shows on each page: line on the left (3/5), bar on the right (2/5). */
export function chartPair(stats, section, groups, captionSuffix = '') {
  const days = stats.daysOf();
  stats.focusSpecs ||= {};
  const panes = CHART_VIEWS[section].map((choices, pane) => {
    const key = 'chart:' + section + ':' + pane;
    const index = Math.max(0, choices.findIndex((row) => row[0] === stats[key]));
    const choice = choices[index];
    const spec = chartSpec(choice, groups, days);
    stats.focusSpecs[key] = { title:choice[1], spec };
    const selector = '<select data-control="' + key + '" aria-label="Chart metric">' +
      options(choices.map((row) => [row[0],row[0]]), choice[0]) + '</select>';
    const hasData = spec.series.some((row) => row.values.some((value) => value != null && value !== 0));
    return '<article class="card chart-card qt-chart"><div class="between qt-chart-head"><div><h3>' + esc(choice[1]) +
      '</h3><p class="caption">' + esc(choice[2] + captionSuffix) + '</p></div><div class="toolbar">' + selector +
      '<button type="button" data-focus="' + key + '"' + (hasData ? '' : ' disabled') + '>Focus</button></div></div>' +
      (hasData ? legend(spec.series.filter((row) => row.values.some((value) => value != null))) + stats.addPlot(choice[1], spec, true) :
        '<p class="caption qt-chart-empty">No ' + esc(choice[0].toLowerCase()) + ' recorded for these models in this range.</p>') + '</article>';
  });
  return '<div class="qt-chart-pair">' + panes.join('') + '</div>';
}

/** Open a chart larger in a dialog. */
export function focusChart(stats, key) {
  const focus = stats.focusSpecs?.[key];
  if (!focus) return;
  let dialog = document.getElementById('chart-focus');
  if (!dialog) {
    dialog = document.createElement('dialog');
    dialog.id = 'chart-focus';
    dialog.className = 'chart-focus';
    document.body.append(dialog);
    dialog.addEventListener('click', (event) => { if (event.target === dialog || event.target.closest('[data-close]')) dialog.close(); });
  }
  dialog.innerHTML = '<div class="between"><h2>' + esc(focus.title) + '</h2><button type="button" data-close>Close</button></div>' +
    legend(focus.spec.series.filter((row) => row.values.some((value) => value != null))) + frame('chart-focus-plot', focus.title, true);
  paintSwatches(dialog);
  dialog.showModal();
  const cleanup = plots(document.getElementById('chart-focus-plot'), focus.spec);
  dialog.addEventListener('close', () => cleanup?.(), { once:true });
}

/** Qt's "Usage summary": six tiles over the visible groups. */
export function summaryTiles(view) {
  const groups = view.groups;
  const input = groups.reduce((total,row) => total + num(row.inputTokens) + num(row.cachedInputTokens) + num(row.cacheCreationTokens),0);
  const cached = groups.reduce((total,row) => total + num(row.cachedInputTokens),0);
  const total = (field) => groups.reduce((sum,row) => sum + num(row[field]),0);
  const average = view.mode === 'per_provider_account';
  const note = average ? 'Provider-account mean: ' + Object.entries(view.providerAccountCounts || {}).map(([key,value]) =>
    providerName(key === 'cursor' ? 'grok' : key) + ' divided by ' + value).join(', ') : 'Combined across the selected account pool';
  const tiles = [
    ['Attributed tokens',amount(total('totalTokens')),'Provider totals attributed to used model settings · ' + note],
    ['Models used',String(view.baseGroups.length),groups.length + ' observed model/reasoning configurations'],
    ['Context reuse',input ? Math.round(cached * 100 / input) + '%' : 'Not exposed','Cached input share where the provider exposes it'],
    ['Completed tasks',total('taskObservations') ? count(total('completedTasks')) : 'Not exposed','Deduplicated completed coding tasks'],
    ['5h usage movement',total('shortBurnObservations') ? points(total('shortBurn')) : 'Not exposed','Measured between snapshots less than 20m apart'],
    ['Weekly usage movement',total('weeklyBurnObservations') ? points(total('weeklyBurn')) : 'Not exposed','Measured increases; reset decreases excluded']
  ];
  return '<section class="card qt-summary"><h3>Usage summary</h3><div class="qt-tiles">' + tiles.map(([name,value,hint]) =>
    '<div class="qt-tile" title="' + esc(hint) + '"><small>' + esc(name) + '</small><strong>' + esc(value) + '</strong><small>' +
    esc(hint) + '</small></div>').join('') + '</div></section>';
}

const exposed = (group, field, text) => num(group[field]) ? text : 'Not exposed';
/** Qt's 13-column Model summary: totals per base model, reasoning settings listed. */
export function modelSummary(groups) {
  const rows = groups.map((group) => {
    const input = num(group.inputTokens) + num(group.cachedInputTokens) + num(group.cacheCreationTokens);
    const reasoning = (group.reasoningVariants || []).map((row) => row.name || 'Default').join(', ') ||
      group.reasoningEffortName || 'Default';
    const tasks = num(group.taskObservations) > 0;
    const tools = tasks && toolDetail(group);
    const provider = group.provider === 'cursor' ? 'grok' : group.provider;
    return [label(provider,group.modelName || group.modelLabel || 'Model'), esc(reasoning), tokens(group.totalTokens),
      tasks ? tokens(group.workTokens) : 'Not exposed', input ? Math.round(num(group.cachedInputTokens) * 100 / input) + '%' : 'Not exposed',
      tasks ? count(num(group.completedTasks)) : 'Not exposed', tools ? count(num(group.edits)) : 'Not exposed',
      tools ? count(num(group.filesChanged)) : 'Not exposed', tools ? count(num(group.tests)) : 'Not exposed',
      tools ? count(num(group.commands)) : 'Not exposed', exposed(group,'durationObservations',duration(group.activeMs)),
      exposed(group,'shortBurnObservations',points(group.shortBurn)), exposed(group,'weeklyBurnObservations',points(group.weeklyBurn))];
  });
  return table(['Model','Reasoning','Attributed tokens','Work tokens','Cache reuse','Tasks','Edits','Unique files','Tests',
    'Commands','Active','5h burn','Weekly burn'], rows);
}

/** Qt's "Recent observed work": numeric activity only. */
export function recentWork(journal, groups) {
  const keys = new Set(groups.map((group) => group.filterKey));
  const labels = new Set(groups.map((group) => group.modelLabel));
  const rows = journal.filter((row) => keys.has(row.filterKey) || labels.has(row.modelLabel)).map((row) => [
    esc(dailyLabel(row.day)), esc((row.modelName || row.modelLabel) + (row.reasoningEffortName ? ' · ' + row.reasoningEffortName : '')),
    esc(row.activityShape || '—'), esc(String(row.status || '').replace(/_/g,' ').replace(/^\w/,(char) => char.toUpperCase())),
    tokens(row.tokens), duration(row.activeMs), count(num(row.edits)), count(num(row.files)), num(row.tests) + ' / ' + num(row.commands)]);
  return rows.length ? table(['Day','Model','Shape','Status','Task tokens','Active','Edits','Files','Tests / commands'], rows) :
    '<p class="caption">No recorded tasks for these models in this range.</p>';
}

const BASES = [['raw','Raw totals'],['perMillionTokens','Per 1M work tokens'],['perTenWeeklyPoints','Per 10 weekly points'],['perActiveHour','Per active hour']];
/** Qt's "Normalize by" panel for one base model. */
export function densityPanel(stats, groups) {
  if (!groups.length) return '';
  const chosen = groups.find((group) => group.filterKey === stats.densityModel) || groups[0];
  const basis = BASES.some(([key]) => key === stats.densityBasis) ? stats.densityBasis : 'raw';
  const work = num(chosen.taskObservations) > 0;
  let values;
  if (basis === 'raw') {
    const show = (value) => work ? count(num(value)) : 'Not exposed';
    const tool = (value) => toolDetail(chosen) ? show(value) : 'Not exposed';
    values = [['Work tokens',work ? tokens(chosen.workTokens) : 'Not exposed'],['Completed tasks',show(chosen.completedTasks)],
      ['Edits',tool(chosen.edits)],['Unique files',tool(chosen.filesChanged)],['Tests',tool(chosen.tests)],['Commands',tool(chosen.commands)],
      ['Lines changed',work && toolDetail(chosen) ? count(num(chosen.linesAdded) + num(chosen.linesDeleted)) : 'Not exposed'],
      ['Active time',num(chosen.durationObservations) ? duration(chosen.activeMs) : 'Not exposed']];
  } else {
    const scaled = chosen.normalized?.[basis] || {};
    const show = (value) => value == null ? 'Not exposed' : count(value);
    values = [['Work tokens','Basis'],['Completed tasks',show(scaled.tasks)],['Edits',show(scaled.edits)],['Unique files',show(scaled.files)],
      ['Tests',show(scaled.tests)],['Commands',show(scaled.commands)],['Lines changed',show(scaled.lines)],['Active time','—']];
  }
  return '<section class="card qt-density"><div class="toolbar"><label>Selected model <select data-control="densityModel">' +
    options(groups.map((group) => [group.filterKey,group.modelName || group.modelLabel]),chosen.filterKey) +
    '</select></label><small class="caption">' + esc(chosen.workScope || '') + '</small><label>Normalize by <select data-control="densityBasis">' +
    options(BASES,basis) + '</select></label></div><div class="qt-tiles">' + values.map(([name,value]) =>
      '<div class="qt-tile"><small>' + esc(name) + '</small><strong>' + esc(value) + '</strong></div>').join('') + '</div></section>';
}

const HEAD_METRICS = [['totalTokens','Attributed tokens',tokens],['workTokens','Work tokens',tokens],['completedTasks','Tasks',count],
  ['edits','Edits',count],['filesChanged','Unique files',count],['tests','Tests',count],['commands','Commands',count],
  ['activeMs','Active',(value) => duration(value)],['shortBurn','5h burn',points],['weeklyBurn','Weekly burn',points],
  ['tokensPerTask','Work tokens / task',tokens],['tasksPerMillion','Tasks / 1M work',count]];
/** Qt's head-to-head detail: each value with its signed difference from the first (baseline) group. */
export function headToHead(groups) {
  if (!groups.length) return '<p class="caption">Choose at least two models or reasoning settings.</p>';
  const baseline = groups[0];
  const value = (group, metric) => metric === 'totalTokens' ? num(group.totalTokens) : metricValue(group, metric);
  const rows = groups.map((group, index) => [label(group.provider === 'cursor' ? 'grok' : group.provider, group.modelName || group.modelLabel),
    esc(group.comparisonReasoning || group.reasoningEffortName || 'All reasoning'), ...HEAD_METRICS.map(([metric,,format]) => {
      const mine = value(group,metric), base = value(baseline,metric);
      if (mine == null) return 'Not exposed';
      if (index === 0 || base == null) return format(mine) + (index === 0 ? ' <small class="caption">baseline</small>' : '');
      const delta = mine - base;
      const percent = base ? ' (' + (delta >= 0 ? '+' : '') + Math.round(delta * 100 / base) + '%)' : '';
      return format(mine) + ' <small class="' + (delta === 0 ? 'caption' : 'delta') + '">' + (delta >= 0 ? '+' : '−') +
        format(Math.abs(delta)) + percent + '</small>';
    })]);
  return table(['Model','Reasoning',...HEAD_METRICS.map(([,name]) => name)], rows);
}

/** Variant groups for the Models page controls, as Qt's _model_variant_groups. */
export function variantGroups(view, model, reasoning, sort) {
  const rank = (effort) => ({'':0,low:1,medium:2,high:3,xhigh:4,ultra:5}[String(effort || '').toLowerCase()] ?? 50);
  const base = (group) => (group.provider + '|' + (group.modelId || group.modelName || '')).toLowerCase();
  const rows = view.groups.filter((group) => (model === 'all' || base(group) === model) &&
    (reasoning === 'all' || (group.reasoningEffort || '') === reasoning)).map((group) => ({...group,
    modelLabel:model !== 'all' ? group.reasoningEffortName || 'Default' : group.modelLabel}));
  if (sort === 'name') rows.sort((a,b) => (a.modelName || '').localeCompare(b.modelName || '') || rank(a.reasoningEffort) - rank(b.reasoningEffort));
  else if (sort === 'reasoning') rows.sort((a,b) => rank(a.reasoningEffort) - rank(b.reasoningEffort) || (a.modelName || '').localeCompare(b.modelName || ''));
  else rows.sort((a,b) => num(b.totalTokens) - num(a.totalTokens));
  return rows;
}
export const baseKey = (group) => (group.provider + '|' + (group.modelId || group.modelName || '')).toLowerCase();
export const reasoningRank = (effort) => ({'':0,low:1,medium:2,high:3,xhigh:4,ultra:5}[String(effort || '').toLowerCase()] ?? 50);
