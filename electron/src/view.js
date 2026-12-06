export const $ = (id) => document.getElementById(id);
export const providers = {
  codex: { title: 'OpenAI Codex', color: '#7bb7ff' },
  claude: { title: 'Claude Code', color: '#f1997f' },
  antigravity: { title: 'Antigravity', color: '#89c3ad' },
  grok: { title: 'Grok Build', color: '#b8b3ea' },
  grokbot: { title: 'Grok Bot', color: '#bcabfe' }
};
export const providerName = (key) => providers[key]?.title ?? 'Account';
export const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
export const amount = (value) => new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 2 }).format(value);
export const time = (minutes) => minutes < 60 ? Math.round(minutes) + 'm' :
  Math.floor(minutes / 60) + 'h ' + Math.round(minutes % 60) + 'm';
export const localDay = (date) => {
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return shifted.toISOString().slice(0, 10);
};
export const dateFromDay = (day) => new Date(day + 'T00:00:00');
export function dateText(value, options = { dateStyle: 'medium', timeStyle: 'short' }) {
  const date = new Date(value || 'invalid');
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString(undefined, options);
}
export const dailyLabel = (day) => dateText(dateFromDay(day), { day: 'numeric', month: 'short' });
export const icon = (key) => '<img alt="" src="assets/' + (providers[key] ? key : 'hub') + '-icon.png">';
export const label = (key, text) => '<span class="inline-brand">' + icon(key) + esc(text) + '</span>';
export const action = (key, text, className = '') =>
  '<button data-action="' + esc(key) + '" class="' + esc(className) + '">' + esc(text) + '</button>';
export const external = (key, text) =>
  '<button class="link" data-external="' + esc(key) + '">' + esc(text) + '</button>';
export const valueOrNull = (raw) => raw === '' || raw == null || !Number.isFinite(Number(raw)) ? null : Number(raw);
export function left(raw) {
  const value = valueOrNull(raw);
  return value === null ? null : Math.min(100, Math.max(0, 100 - value));
}
export function meter(text, value) {
  const data = value == null ? '—' : Math.round(value) + '%';
  const bar = value === null ? '' : '<progress max="100" value="' + value + '" aria-label="' + esc(text) +
    '" class="' + (value < 10 ? 'empty' : value < 40 ? 'low' : '') + '"></progress>';
  return '<div class="limit-row"><div class="between"><small>' + esc(text) + '</small><small>' + data +
    '</small></div>' + bar + '</div>';
}
export function metrics(rows, className = '') {
  return '<div class="metrics ' + className + '">' + rows.map(([name, value, hint]) =>
    '<div class="card"><small>' + esc(name) + '</small><strong>' + esc(value) + '</strong>' +
    (hint ? '<small>' + esc(hint) + '</small>' : '') + '</div>').join('') + '</div>';
}
export function table(headings, rows) {
  const head = headings.map((heading) => '<th scope="col">' + esc(heading) + '</th>').join('');
  const body = rows.map((row) => '<tr>' + row.map((cell) => '<td>' + cell + '</td>').join('') + '</tr>').join('');
  return '<div class="table-scroll"><table><thead><tr>' + head + '</tr></thead><tbody>' + body + '</tbody></table></div>';
}
export function empty(title, description) {
  return '<section class="card empty-state"><h2>' + esc(title) + '</h2><p class="caption">' +
    esc(description) + '</p></section>';
}
export function csv(rows) {
  return rows.map((row) => row.map((value) => {
    let text = String(value ?? '');
    if (typeof value === 'string' && /^[=\-+@\t\r]/.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  }).join(',')).join('\r\n');
}

