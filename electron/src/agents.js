import { amount, empty, esc, label, metrics, providerName, providers, table } from './view.js';
import { colors, options, section } from './charts.js';

const count = new Intl.NumberFormat().format;
const dollars = new Intl.NumberFormat(undefined,{style:'currency',currency:'USD'});
const ticks = (value) => dollars.format((value || 0) / 1e10);
const share = (part, whole) => whole ? Math.round(part / whole * 100) + '%' : '—';
const minutes = (value) => value == null ? '—' : value < 1 ? '<1m' : value.toFixed(value >= 10 ? 0 : 1) + 'm';
const MAIN = colors[0], SUB = colors[4];

function loading(stats) {
  if (stats.sessionsData) return '';
  if (stats.sessionLoading) {
    return '<section class="card empty-state"><h2>Indexing local sessions</h2><p id="session-progress" class="caption">' +
      esc(stats.sessionProgressText()) + '</p><p class="caption">Agent totals appear as soon as the logs are indexed.</p></section>';
  }
  return stats.sessionError ? empty('Agent analytics are unavailable',stats.sessionError) :
    empty('No session index loaded','Select Refresh analytics to read the local session logs.');
}

export function agentView(stats) {
  const waiting = loading(stats);
  if (waiting) return waiting;
  const rollup = stats.sessionsData.agents;
  if (!rollup || !Object.keys(rollup.providers).length) {
    return empty('No recorded agent work','Codex, Claude Code, Grok Build and Antigravity sessions appear here once their local logs are indexed.');
  }
  const keys = Object.keys(rollup.providers);
  const product = keys.includes(stats.agentProvider) ? stats.agentProvider : 'all';
  stats.agentProvider = product;
  const chosen = product === 'all' ? keys : [product];
  const total = (side, field) => chosen.reduce((sum, key) => sum + (rollup.providers[key][side][field] || 0), 0);
  const mainWork = total('main','work'), subWork = total('sub','work');
  const types = rollup.types.filter((row) => chosen.includes(row.provider));
  const busiest = types[0];
  const summary = metrics([
    ['Main agent work tokens', amount(mainWork), share(mainWork, mainWork + subWork) + ' of work · cache reads excluded'],
    ['Subagent work tokens', amount(subWork), share(subWork, mainWork + subWork) + ' of work'],
    ['Subagent runs', count(total('sub','sessions')), count(total('main','sessions')) + ' main sessions'],
    ['Busiest subagent type', busiest ? busiest.type : '—', busiest ? providerName(busiest.provider) + ' · ' +
      share(busiest.work, subWork) + ' of subagent work' : 'No subagent runs in this range']
  ]);

  const days = stats.daysOf();
  const daily = new Map(days.map((day) => [day,{main:0,sub:0,seen:false}]));
  for (const row of rollup.daily) {
    const bucket = daily.get(row.day);
    if (!bucket || !chosen.includes(row.provider)) continue;
    bucket.main += row.main;
    bucket.sub += row.sub;
    bucket.seen = true;
  }
  const values = (side) => days.map((day) => daily.get(day).seen ? daily.get(day)[side] : null);
  const legend = '<div class="legend"><span class="legend-item" data-color="0">Main agent</span>' +
    '<span class="legend-item" data-color="4">Subagents</span></div>';
  const dayChart = stats.addPlot('Work tokens per day, main agent and subagents',{
    labels:days, mode:'stack', detailFormat:(value) => count(value) + ' work tokens',
    series:[{label:'Main agent',color:MAIN,values:values('main')},{label:'Subagents',color:SUB,values:values('sub')}]
  });
  const shareChart = stats.addPlot('Share of work tokens by provider',{
    labels:keys.map(providerName), mode:'stack', high:100, format:(value) => value.toFixed(0) + '%',
    detailFormat:(value) => value.toFixed(1) + '%',
    series:['main','sub'].map((side) => ({label:side === 'main' ? 'Main agent' : 'Subagents',
      color:side === 'main' ? MAIN : SUB, values:keys.map((key) => {
        const row = rollup.providers[key];
        const whole = row.main.work + row.sub.work;
        return whole ? row[side].work / whole * 100 : null;
      })}))
  });

  const providerRows = keys.filter((key) => chosen.includes(key)).map((key) => {
    const row = rollup.providers[key];
    const costed = row.main.costSessions + row.sub.costSessions;
    return [label(key,providerName(key)), amount(row.main.work), amount(row.sub.work),
      share(row.sub.work, row.main.work + row.sub.work), count(row.sub.sessions),
      count(row.main.toolCalls + row.sub.toolCalls), costed ? ticks(row.main.cost + row.sub.cost) : '—'];
  });
  const typeRows = types.slice(0,20).map((row) => [label(row.provider,providerName(row.provider)), esc(row.type),
    count(row.runs), amount(row.work), row.medianWork == null ? '—' : amount(row.medianWork), minutes(row.medianMinutes),
    count(row.toolCalls), esc(row.models.join(', ') || '—'), row.provider === 'grok' ? ticks(row.cost) : '—']);
  stats.exportRows = [['Provider','Subagent type','Runs','Work tokens','Median work tokens per run','Median minutes','Tool calls','Models','Cost USD'],
    ...types.map((row) => [providerName(row.provider),row.type,row.runs,row.work,row.medianWork,row.medianMinutes,
      row.toolCalls,row.models.join('; '),row.provider === 'grok' ? (row.cost / 1e10).toFixed(4) : ''])];
  const controls = '<label class="toolbar">Provider <select data-control="agentProvider">' +
    options([['all','All providers'],...keys.map((key) => [key,providerName(key)])],product) + '</select></label>';
  const partial = stats.sessionsData.partial ? ' Based on sessions indexed so far.' : '';
  return summary +
    section('Main agent and subagents','Work tokens exclude cache reads. A day is counted when the work was recorded.' + partial,
      '<div class="paired"><article class="card chart-card"><h3>Work tokens per day</h3>' + legend + dayChart + '</article>' +
      '<article class="card chart-card"><h3>Share of work by provider</h3>' + legend + shareChart + '</article></div>',controls) +
    section('By provider','Cost is reported by Grok Build only.',
      table(['Provider','Main agent','Subagents','Subagent share','Subagent runs','Tool calls','Cost'],providerRows)) +
    section('Subagent types','Codex spawned threads, Claude Code Task agents, Grok Build subagents and Antigravity child conversations.',
      types.length ? table(['Provider','Type','Runs','Work tokens','Median per run','Median duration','Tool calls','Models','Cost'],typeRows) :
        '<p class="caption">No subagent runs were recorded in this range.</p>');
}
