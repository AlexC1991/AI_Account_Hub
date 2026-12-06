import { amount, dateText, empty, esc, label, metrics, providerName, table } from './view.js';
import { colors, options, section } from './charts.js';

const count = new Intl.NumberFormat().format;
const quantity = (value) => value == null ? '—' : count(value);
const stamp = (value) => dateText(value,{dateStyle:'medium',timeStyle:'short'});
const shortStamp = (value) => dateText(value,{timeStyle:'short'});
const name = (row) => providerName(row.provider) + ' · ' + row.id.slice(0,8);
const info = (title, body) => '<article class="card"><h2>' + esc(title) + '</h2>' + body + '</article>';
const emptyHistory = () => empty('No recorded sessions','Session history is available for local Codex, Claude Code, Grok Build and Antigravity CLI logs. Select All linked accounts to include shared history.');

function status(stats) {
  if (stats.sessionsData) return '';
  if (stats.sessionLoading) {
    return '<section class="card empty-state"><h2>Indexing local sessions</h2><p id="session-progress" class="caption">' +
      esc(stats.sessionProgressText()) + '</p><p class="caption">Available sessions appear as soon as they are indexed.</p></section>';
  }
  return stats.sessionError ? empty('Session analytics are unavailable',stats.sessionError) :
    empty('No session index loaded','Select Refresh analytics to read the local session logs.');
}

function scopeLabel(stats,row) {
  if (row.shared) return 'Shared local history';
  return stats.linked().find((profile) => row.profileIds.includes(profile.id))?.name || 'Account unavailable';
}

export function sessionView(stats) {
  const rows = stats.sessionsData?.sessions || [];
  const loading = status(stats);
  if (loading) return loading;
  const toggle = '<label class="check"><input type="checkbox" data-control="sessionSwitches"' +
    (stats.sessionSwitches ? ' checked' : '') + '> Sessions with model switches</label>';
  if (!rows.length) return '<div class="toolbar">' + toggle + '</div>' + (stats.sessionSwitches ?
    empty('No model switches recorded','Turn off the filter to see sessions with one observed model.') : emptyHistory());
  const recent = rows.find((row) => row.id === stats.sessionId) || rows[0];
  stats.sessionId = recent.id;
  const selector = '<label class="toolbar">Session <select data-control="sessionId">' +
    options(rows.map((row) => [row.id,stamp(row.start) + ' · ' + name(row)]),recent.id) + '</select></label>';
  const source = scopeLabel(stats,recent);
  const child = recent.parent ? ' · ' + (recent.agent || 'Subagent') + ' subagent of ' + recent.parent.slice(0,8) : '';
  const max = Math.max(1,...recent.models.map((row) => row.output ?? 0));
  const modelChart = stats.addPlot('Generated tokens by model in this session',{
    labels:recent.models.map((row) => row.name),
    high:max, detailFormat:(value) => count(value) + ' tokens',
    series:recent.models.map((row,index) => ({label:row.name,color:colors[index%colors.length],
      values:recent.models.map((_,at) => index === at ? row.output ?? null : null)})),
    sparse:true
  });
  const modelTable = table(['Model','Usage records','Tool calls','Input','Generated','Total tokens'],recent.models.map((row) =>
    [esc(row.name),quantity(row.requests),quantity(row.toolCalls ?? 0),quantity(row.input),quantity(row.output),quantity(row.tokens)]));
  const segments = table(['From','To','Model','Usage records','Generated'],recent.segments.map((row) =>
    [esc(shortStamp(row.start)),esc(shortStamp(row.end)),esc(row.name),quantity(row.requests ?? 0),quantity(row.output)]));
  const changes = recent.changes.length ? table(['Time','Previous model','Next model'],recent.changes.map((row) =>
    [esc(stamp(row.at)),esc(row.from),esc(row.to)])) : '<p class="caption">No change between two known models was observed.</p>';
  const recentSessions = table(['Started','Session','Account','Models','Switches','Generated'],rows.slice(0,8).map((row) =>
    [esc(stamp(row.start)),'<button class="text-button session-link" type="button" data-session-id="' + row.id + '">' +
      label(row.provider,name(row)) + '</button>',esc(scopeLabel(stats,row)),quantity(row.models.length),quantity(row.switches),quantity(row.output)]));
  stats.exportRows = [['Session','Provider','Account','Start','End','Switches','Model','Usage records','Tool calls','Input tokens','Generated tokens','Total tokens'],
    ...rows.flatMap((row) => row.models.map((model) => [row.id,providerName(row.provider),scopeLabel(stats,row),row.start,row.end,row.switches,
      model.name,model.requests,model.toolCalls ?? 0,model.input,model.output,model.tokens]))];
  return section('Session activity', (stats.sessionsData.count > rows.length ? count(rows.length) + ' newest of ' : '') +
    count(stats.sessionsData.count) + (stats.sessionsData.partial ? ' sessions indexed so far' : ' recorded sessions in the selected dates'),
    recentSessions + '<div class="toolbar session-picker">' + selector + '</div>',toggle) +
    section('Work by model',name(recent) + ' · ' + source + child,
      metrics([['Model switches',quantity(recent.switches),'Observed transitions'],['Generated tokens',quantity(recent.output),'Includes reasoning where reported'],
        ['Tool calls',quantity(recent.toolCalls ?? 0),'Recorded calls']],'three') +
      info('Generated tokens by model', modelChart + modelTable)) +
    section('Model timeline','Recorded segments within the selected date range.',
      '<div class="paired">' + info('Model switches', changes +
        (recent.switches > recent.changes.length ? '<p class="caption">Showing the last 60 changes.</p>' : '')) +
      info('Work segments',segments + (recent.segmentCount > recent.segments.length ? '<p class="caption">Showing the last 100 segments.</p>' : '')) + '</div>');
}

export function cacheView(stats) {
  const rows = stats.sessionsData?.sessions || [];
  const loading = status(stats);
  if (loading) return loading;
  if (!rows.length) return emptyHistory();
  const rollups = new Map();
  for (const row of rows) {
    const item = rollups.get(row.provider) || { input:0, reads:0, writes:0, writeRecords:0, compactions:0 };
    item.input += row.input ?? 0;
    item.reads += row.cacheRead ?? 0;
    item.writes += row.cacheWrite ?? 0;
    item.writeRecords += Number(row.cacheWrite != null);
    item.compactions += row.compactions ?? 0;
    rollups.set(row.provider,item);
  }
  const shares = [...rollups].map(([provider,row]) => [provider,row.input ? row.reads / row.input * 100 : null]);
  const bars = stats.addPlot('Observed prompt cache reuse by provider',{
    labels:shares.map(([provider]) => providerName(provider)),high:100,format:(value) => value.toFixed(0) + '%',
    detailFormat:(value) => value.toFixed(1) + '%',
    series:[{label:'Input token reuse',color:colors[0],values:shares.map(([,value]) => value)}]
  });
  stats.exportRows = [['Provider','Input tokens','Cache reads','Recorded cache writes','Input reuse percent','Observed compactions'],
    ...[...rollups].map(([provider,row],i) => [providerName(provider),row.input,row.reads,row.writeRecords ? row.writes : null,shares[i][1],row.compactions])];
  return section('Prompt cache','Cache reads divided by all recorded input tokens. ' +
    (stats.sessionsData.partial ? 'Based on sessions indexed so far.' :
      stats.sessionsData.count > rows.length ? 'Based on the ' + rows.length + ' newest sessions.' : 'Based on recorded local sessions.'),
    info('Cache reuse', bars + table(['Provider','Input tokens','Cache reads','Reported cache writes','Compactions'],[...rollups].map(([provider,row]) =>
      [label(provider,providerName(provider)),quantity(row.input),quantity(row.reads),row.writeRecords ? quantity(row.writes) : '—',quantity(row.compactions)])))) +
    section('Context and memory','Observed compact markers and persistent memory have different sources.',
      info('Compaction markers',table(['Session','Last activity','Compactions'],rows.filter((row) => row.compactions).slice(0,14).map((row) =>
        [esc(name(row)),esc(stamp(row.end)),quantity(row.compactions)])) +
      (rows.some((row) => row.compactions) ? '' : '<p class="caption">No compact markers were recorded in this sample.</p>')) +
      '<p class="caption">Before/after context size and persistent memory telemetry are unavailable from this import.</p>');
}
