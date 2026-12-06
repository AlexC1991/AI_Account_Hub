import { amount, dateText, empty, esc, label, providerName, table, valueOrNull } from './view.js';
import { colors, options, section } from './charts.js';

const metrics = {
  tokensPerTask: ['Work tokens per task', amount, true, (day) => day.tokensPerTask],
  tasksPerSession: ['Tasks per 100 session-limit points', (value) => value.toFixed(1), false,
    (day) => day.shortBurn > 0 ? day.tasks * 100 / day.shortBurn : null],
  weeklyBurnPerTask: ['Weekly allowance used per task', (value) => value.toFixed(2) + ' pts', true,
    (day) => day.tasks > 0 && day.weeklyBurn > 0 ? day.weeklyBurn / day.tasks : null]
};
const count = new Intl.NumberFormat().format;

export function communityView(stats) {
  const cohort = stats.community;
  if (stats.communityLoading && !cohort) return empty('Loading public results','Fetching published cohorts…');
  if (stats.communityError && !cohort) return empty('Community results are unavailable',stats.communityError);
  if (!cohort) return empty('Community results','Select Refresh analytics to retrieve published cohorts.');
  const metric = stats.communityMetric;
  const [title,format,ascending,dailyValue] = metrics[metric];
  const minimum = Number(cohort.minimumContributors) || 10;
  const published = (cohort.groups || []).filter((row) => Number(row.contributors) >= minimum);
  const providers = [...new Set(published.map((row) => row.provider))];
  if (stats.communityProvider !== 'all' && !providers.includes(stats.communityProvider)) stats.communityProvider = 'all';
  const rows = published.filter((row) => stats.communityProvider === 'all' || row.provider === stats.communityProvider)
    .filter((row) => valueOrNull(row[metric]) > 0)
    .sort((a,b) => (ascending ? 1 : -1) * (a[metric]-b[metric]));
  const controls = '<div class="toolbar"><label>Provider <select data-control="communityProvider">' +
    options([['all','All providers'],...providers.map((key) => [key,providerName(key)])],stats.communityProvider) +
    '</select></label><label>Metric <select data-control="communityMetric">' +
    options(Object.entries(metrics).map(([key,[label]]) => [key,label]),metric) + '</select></label></div>';
  if (!rows.length) return controls + empty('No published cohorts for this metric',
    'This view lists groups with at least ' + minimum + ' contributing installations.');
  const dates = [...new Set(rows.flatMap((row) => Object.keys(row.days || {})))].sort();
  const first = dates[0], last = dates.at(-1);
  const daily = first ? Array.from({length:Math.round((Date.parse(last)-Date.parse(first))/86400000)+1},(_,i) =>
    new Date(Date.parse(first)+i*86400000).toISOString().slice(0,10)) : [];
  const visible = rows.filter((row) => Object.keys(row.days || {}).length).slice(0,5);
  const chart = (caption,get,formatter) => {
    const series = visible.map((row,index) => ({label:row.modelLabel,color:colors[index],
      values:daily.map((day) => row.days?.[day] ? valueOrNull(get(row.days[day])) : null)}));
    const legend = '<div class="legend">' + series.map((item,index) => '<span class="legend-item" data-color="' +
      index + '">' + esc(item.label) + '</span>').join('') + '</div>';
    return series.some((item) => item.values.some((value) => value != null)) ?
      legend + stats.addPlot(caption,{ labels:daily, series, mode:'line', format:formatter },true) :
      '<p class="caption">No daily points are published for this metric.</p>';
  };
  stats.exportRows = [['Provider','Model / setting',title,'Contributing installations','Observed tasks'],
    ...rows.map((row) => [providerName(row.provider),row.modelLabel,row[metric],row.contributors,row.observations])];
  const samples = rows.map((row) => [label(row.provider,row.modelLabel),esc(format(row[metric])),
    count(row.contributors),row.observations == null ? '—' : count(row.observations)]);
  const subtitle = stats.hub.data.demo || cohort.dataSource === 'offline-test' || cohort.mode === 'test' ? 'Sample results' :
    (cohort.periodDays ? 'Published window · ' + cohort.periodDays + ' days' : 'Published results') +
    (cohort.generatedAtUtc ? ' · Updated ' + dateText(cohort.generatedAtUtc) : '');
  return section('Published cohorts',subtitle,table(['Model / setting',title,'Installations','Observed tasks'],samples),controls) +
    '<div class="paired section"><article class="card"><h2>' + esc(title) + ' over time</h2>' +
    chart(title,dailyValue,format) + '</article><article class="card"><h2>Observed tasks by day</h2>' +
    chart('Observed tasks by day',(day) => day.observations,amount) + '</article></div>' +
    (visible.length ? '<p class="caption">Up to five cohorts shown in the charts. Unpublished dates appear as gaps.</p>' : '');
}
