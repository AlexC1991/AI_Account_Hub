// Behaviour: whether a model does the work it reports, how that changes as context fills,
// week by week, and across a session. Every number comes from the recorded turns.
import { amount, dailyLabel, empty, esc, label, localDay, providerName, table, time } from './view.js';
import { section, options } from './charts.js';

const COLORS = ['#45a3ff','#55c47d','#e2b93f','#d47be8','#ef8354','#42b8c5','#8b9bea','#df6c88'];
const MIN_SAMPLE = 5;
const NO_TOOL_DETAIL = new Set(['antigravity']);
const number = new Intl.NumberFormat(undefined,{maximumFractionDigits:1});
const pct = (value) => value == null ? '—' : Math.round(value) + '%';
const sum = (rows, get) => rows.reduce((total,row) => total + (Number(get(row)) || 0),0);
const rate = (part, whole) => whole.length >= MIN_SAMPLE ? part.length * 100 / whole.length : null;
const median = (values) => {
  const sorted = values.filter((value) => value > 0).sort((a,b) => a - b);
  if (sorted.length < MIN_SAMPLE) return null;
  const middle = sorted.length / 2;
  return sorted.length % 2 ? sorted[Math.floor(middle)] : (sorted[middle - 1] + sorted[middle]) / 2;
};

const finished = (task) => task.status === 'completed';
const detailed = (task) => !NO_TOOL_DETAIL.has(task.provider);
const afterFailure = (task) => finished(task) && detailed(task) && (task.endedOnError || task.endedOnFailedTest);
const untested = (task) => finished(task) && task.edits > 0 && !task.tests;
const problem = (task) => afterFailure(task) || task.redone || task.status === 'aborted';

/** Each metric works on any set of turns and returns null when there are too few to say. */
export const METRICS = {
  problem: ['Problem turns',pct,'Turns that finished after a failure, were redone next turn, or were interrupted',
    (rows) => rate(rows.filter(problem),rows)],
  afterFailure: ['Finished after a failure',pct,'Finished turns whose last tool call or test run failed',
    (rows) => { const base = rows.filter((task) => finished(task) && detailed(task)); return rate(base.filter(afterFailure),base); }],
  untested: ['Changed code, ran no tests',pct,'Finished turns that edited files without running a test command',
    (rows) => { const base = rows.filter((task) => finished(task) && task.edits > 0); return rate(base.filter(untested),base); }],
  redone: ['Redone next turn',pct,'Turns whose edited files were edited again in the very next turn of the session',
    (rows) => { const base = rows.filter((task) => task.edits > 0); return rate(base.filter((task) => task.redone),base); }],
  interrupted: ['Interrupted by you',pct,'Turns you stopped before they finished',
    (rows) => rate(rows.filter((task) => task.status === 'aborted'),rows)],
  talkOnly: ['Answered without tools',pct,'Finished turns with no tool call at all',
    (rows) => { const base = rows.filter((task) => finished(task) && detailed(task)); return rate(base.filter((task) => !task.toolCalls),base); }],
  toolErrors: ['Tool call failure rate',pct,'Failed tool calls as a share of all tool calls',
    (rows) => { const base = rows.filter(detailed); const calls = sum(base,(task) => task.toolCalls);
      return calls >= MIN_SAMPLE * 2 ? sum(base,(task) => task.toolErrors) * 100 / calls : null; }],
  testsPassing: ['Test runs passing',pct,'Test commands that exited successfully, where the result was recorded',
    (rows) => { const known = rows.filter((task) => task.tests > 0 && (task.testsPassed > 0 || task.endedOnFailedTest));
      const runs = sum(known,(task) => task.tests); return runs >= MIN_SAMPLE ? sum(known,(task) => task.testsPassed) * 100 / runs : null; }],
  tokensPerEdit: ['Work tokens per edit',amount,'Non-cache tokens spent for each file edit',
    (rows) => { const edits = sum(rows,(task) => task.edits); return edits >= MIN_SAMPLE ? sum(rows,(task) => task.workTokens ||
      Math.max(0,(task.totalTokens || 0) - (task.cachedInputTokens || 0))) / edits : null; }],
  minutes: ['Minutes per finished turn',(value) => value == null ? '—' : time(value),'Median time from your message to the finished answer',
    (rows) => { const value = median(rows.filter(finished).map((task) => task.durationMs)); return value == null ? null : value / 60_000; }]
};
const CHART_METRICS = ['problem','afterFailure','untested','redone','interrupted','toolErrors','testsPassing','tokensPerEdit','minutes'];
const BANDS = [['Under 25%',(task) => !task.afterCompaction && task.contextFill < .25],
  ['25–50%',(task) => !task.afterCompaction && task.contextFill >= .25 && task.contextFill < .5],
  ['50–75%',(task) => !task.afterCompaction && task.contextFill >= .5 && task.contextFill < .75],
  ['Over 75%',(task) => !task.afterCompaction && task.contextFill >= .75],
  ['After a compaction',(task) => task.afterCompaction]];

const modelKey = (task) => task.provider + '|' + (task.modelId || task.modelName);
function topModels(tasks, limit = 6) {
  const groups = new Map();
  for (const task of tasks) {
    if (!task.modelId || task.modelId.startsWith('<')) continue;
    const key = modelKey(task);
    if (!groups.has(key)) groups.set(key,{key,provider:task.provider,name:task.modelName || task.modelId,rows:[]});
    groups.get(key).rows.push(task);
  }
  return [...groups.values()].sort((a,b) => b.rows.length - a.rows.length).slice(0,limit)
    .map((group,index) => ({...group,color:COLORS[index % COLORS.length]}));
}
const legend = (models) => '<div class="legend">' + models.map((model) =>
  '<span class="legend-item"><i data-swatch="' + esc(model.color) + '"></i>' + esc(model.name) + '</span>').join('') + '</div>';

/** Monday of the day's week, as a local YYYY-MM-DD day. */
function weekStart(day) {
  const date = new Date(day + 'T00:00:00');
  date.setDate(date.getDate() - ((date.getDay() + 6) % 7));
  return localDay(date);
}

function sessionRows(tasks) {
  const sessions = new Map();
  for (const task of tasks) {
    if (!task.sessionId) continue;
    const key = task.provider + '|' + task.sessionId;
    if (!sessions.has(key)) sessions.set(key,[]);
    sessions.get(key).push(task);
  }
  return [...sessions.values()].filter((turns) => turns.length >= 6).map((turns) => {
    turns.sort((a,b) => (a.sessionTurn || 0) - (b.sessionTurn || 0));
    const half = Math.floor(turns.length / 2);
    const first = turns.slice(0,half), second = turns.slice(half);
    const share = (rows) => rows.filter(problem).length * 100 / rows.length;
    const errors = (rows) => { const calls = sum(rows,(task) => task.toolCalls); return calls ? sum(rows,(task) => task.toolErrors) * 100 / calls : null; };
    const peak = Math.max(...turns.map((task) => task.contextPeak || 0));
    const window = Math.max(...turns.map((task) => task.contextWindow || 0));
    return {turns, provider:turns[0].provider, start:turns[0].startedAtUtc || turns[0].day,
      models:[...new Set(turns.map((task) => task.modelName).filter(Boolean))],
      peak, fill:window ? peak / window : null, compactions:sum(turns,(task) => task.compactions),
      before:share(first), after:share(second), errorsBefore:errors(first), errorsAfter:errors(second)};
  });
}

export function behaviourView(stats) {
  const tasks = stats.taskRows();
  if (!tasks.length) return empty(stats.loading ? 'Reading local sessions…' : 'No recorded turns in this range',
    stats.loading ? 'The Behaviour page appears when the session scan finishes.' : 'Choose another account or a longer date range.');
  const models = topModels(tasks);
  const metricKey = CHART_METRICS.includes(stats.behaviourMetric) ? stats.behaviourMetric : 'problem';
  stats.behaviourMetric = metricKey;
  const [metricName, metricFormat, metricHint, measure] = METRICS[metricKey];
  const metricControl = '<label class="toolbar">Measure <select data-control="behaviourMetric">' +
    options(CHART_METRICS.map((key) => [key,METRICS[key][0]]),metricKey) + '</select></label>';

  // 1. Did it do the work?
  const tile = (key) => {
    const [name, format, hint, compute] = METRICS[key];
    return '<div class="card"><small>' + esc(name) + '</small><strong>' + esc(format(compute(tasks))) + '</strong><small>' + esc(hint) + '</small></div>';
  };
  const tiles = '<div class="metrics five">' + ['problem','afterFailure','untested','redone','interrupted'].map(tile).join('') + '</div>';
  const columns = ['afterFailure','untested','redone','interrupted','talkOnly','toolErrors','testsPassing'];
  const rows = models.map((model) => [label(model.provider,model.name),String(model.rows.length),
    ...columns.map((key) => { const value = METRICS[key][3](model.rows); return value == null ? '<span class="caption" title="Too few turns to say">—</span>' : esc(METRICS[key][1](value)); })]);
  const bars = stats.addPlot('Problem signals by model',{
    labels:models.map((model) => model.name), format:pct,
    series:['afterFailure','untested','redone','interrupted'].map((key,index) => ({label:METRICS[key][0],color:COLORS[index],
      values:models.map((model) => METRICS[key][3](model.rows))}))
  },true);
  const barLegend = '<div class="legend">' + ['afterFailure','untested','redone','interrupted'].map((key,index) =>
    '<span class="legend-item"><i data-swatch="' + COLORS[index] + '"></i>' + esc(METRICS[key][0]) + '</span>').join('') + '</div>';
  const work = section('Did it do the work?','Signals that a model reported a turn as done without the work holding up. Lower is better.',
    tiles + '<article class="card chart-card">' + barLegend + bars + '</article>' +
    table(['Model','Turns',...columns.map((key) => METRICS[key][0])],rows));

  // 2. Long context
  const withContext = tasks.filter((task) => task.contextFill != null);
  const estimated = [...new Set(withContext.filter((task) => task.windowEstimated).map((task) => task.modelName))];
  const contextModels = models.filter((model) => model.rows.some((task) => task.contextFill != null));
  const bandRows = (rows, index) => rows.filter((task) => task.contextFill != null && BANDS[index][1](task));
  const contextChart = contextModels.length ? stats.addPlot(metricName + ' by how full the context was',{
    labels:BANDS.map(([name]) => name), mode:'line', format:metricFormat,
    series:contextModels.map((model) => ({label:model.name,color:model.color,values:BANDS.map((_,index) => measure(bandRows(model.rows,index)))})),
    tooltipDetails:(index) => ['Turns: ' + contextModels.map((model) => model.name + ' ' + bandRows(model.rows,index).length).join(', ')]
  },true) : '<p class="caption">No turn in this range recorded its context size.</p>';
  const counts = table(['Model',...BANDS.map(([name]) => name)],contextModels.map((model) =>
    [label(model.provider,model.name),...BANDS.map((_,index) => String(bandRows(model.rows,index).length))]));
  const context = section('Long context','How each model does as its context fills. A line that climbs means it gets worse with more context. ' +
    'Context is measured when the turn starts' + (estimated.length ? '; window estimated for ' + estimated.join(', ') : '') + '.',
    '<article class="card chart-card"><h3>' + esc(metricName) + '</h3><p class="caption">' + esc(metricHint) +
    '. Bands with fewer than ' + MIN_SAMPLE + ' turns are left out.</p>' + legend(contextModels) + contextChart + '</article>' +
    '<details class="card section"><summary>Turns in each band</summary>' + counts + '</details>',metricControl);

  // 3. Over time
  const days = stats.daysOf();
  const weekly = days.length > 14;
  const buckets = [...new Set(days.map((day) => weekly ? weekStart(day) : day))];
  const bucketOf = (task) => weekly ? weekStart(task.day) : task.day;
  const firstSeen = models.map((model) => ({model,day:model.rows.reduce((first,task) => task.day < first ? task.day : first,'9999')}))
    .filter(({day}) => day > days[Math.min(days.length - 1,2)]);
  const trend = stats.addPlot(metricName + (weekly ? ' by week' : ' by day'),{
    labels:buckets, mode:'line', format:metricFormat,
    series:models.map((model) => ({label:model.name,color:model.color,values:buckets.map((bucket) => measure(model.rows.filter((task) => bucketOf(task) === bucket)))})),
    tooltipDetails:(index) => ['Turns: ' + models.map((model) => model.name + ' ' + model.rows.filter((task) => bucketOf(task) === buckets[index]).length).join(', ')]
  },true);
  const arrivals = firstSeen.length ? ' First seen in this range: ' + firstSeen.map(({model,day}) => model.name + ' (' + dailyLabel(day) + ')').join(', ') + '.' : '';
  const overTime = section('Over time','Whether a model is getting better or worse' + (weekly ? ', week by week' : ', day by day') + '.' + arrivals,
    '<article class="card chart-card"><h3>' + esc(metricName) + '</h3><p class="caption">' + esc(metricHint) + '.</p>' +
    legend(models) + trend + '</article>',metricControl);

  // 4. Sessions
  const sessions = sessionRows(tasks);
  const worse = sessions.filter((row) => row.after - row.before >= 10);
  const better = sessions.filter((row) => row.before - row.after >= 10);
  const change = (before, after) => before == null || after == null ? '—' : Math.round(before) + '% → ' + Math.round(after) + '%';
  const sessionTable = sessions.length ? table(['Started','Models','Turns','Peak context','Compactions','Problem turns, first half → second','Tool failures, first half → second'],
    sessions.sort((a,b) => String(b.start).localeCompare(String(a.start))).slice(0,30).map((row) => [
      esc(dailyLabel(String(row.start).slice(0,10))),label(row.provider,row.models.join(', ') || providerName(row.provider)),String(row.turns.length),
      row.peak ? amount(row.peak) + (row.fill != null ? ' · ' + Math.round(row.fill * 100) + '%' : '') : '—',String(row.compactions),
      '<span class="' + (row.after - row.before >= 10 ? 'trend-worse' : row.before - row.after >= 10 ? 'trend-better' : '') + '">' + change(row.before,row.after) + '</span>',
      change(row.errorsBefore,row.errorsAfter)])) : '<p class="caption">No session in this range had six or more turns.</p>';
  const sessionSummary = sessions.length ? '<div class="metrics three">' +
    '<div class="card"><small>Long sessions</small><strong>' + sessions.length + '</strong><small>Sessions with six or more turns</small></div>' +
    '<div class="card"><small>Got worse in the second half</small><strong>' + worse.length + '</strong><small>Problem turns up by 10 points or more</small></div>' +
    '<div class="card"><small>Got better in the second half</small><strong>' + better.length + '</strong><small>Problem turns down by 10 points or more</small></div></div>' : '';
  const sessionsBlock = section('Sessions','Whether long sessions wear down. Each session is split into its first and second half of turns.',
    sessionSummary + sessionTable);

  stats.exportRows = [['Model','Turns',...columns.map((key) => METRICS[key][0])],
    ...models.map((model) => [model.name,model.rows.length,...columns.map((key) => {
      const value = METRICS[key][3](model.rows);
      return value == null ? '' : number.format(value);
    })])];
  return work + context + overTime + sessionsBlock;
}
