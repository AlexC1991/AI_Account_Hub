import { $, esc, icon, providerName } from './view.js';
import { resolveAppearance } from './appearance.cjs';
import { capacity, percent, rankedProfiles, status } from './tray-model.cjs';

let snapshot;
let selected;
let manuallySelected = false;
let contentKey;

function pill(account) {
  const [text,kind] = status(account);
  return '<span class="tray-pill" data-state="' + esc(kind) + '" title="' + esc(text) + '">' + esc(text) + '</span>';
}

function providerPlan(account) {
  return providerName(account.provider) + (account.plan ? ' | ' + account.plan : '');
}

function identity(account,detail) {
  return icon(account.provider) + '<span class="tray-copy"><strong title="' + esc(account.name) + '">' +
    esc(account.name) + '</strong>' + (detail ? '<small title="' + esc(detail) + '">' + esc(detail) + '</small>' : '') + '</span>';
}

function metric(label,value) {
  const tone = value === null ? 'unknown' : value < 20 ? 'bad' : value < 50 ? 'warn' : 'good';
  return '<div class="tray-metric" data-tone="' + tone + '"><div class="between"><span>' + label +
    '</span><strong>' + percent(value) + '</strong></div><progress aria-label="' + label +
    '" max="100" value="' + (value ?? 0) + '"' + (value === null ? ' aria-hidden="true"' : '') + '></progress></div>';
}

function hero(account,widget,locked) {
  const {weekly,session} = capacity(account);
  const ready = account.state === 'ready';
  return '<article class="tray-best"><div class="tray-identity">' +
    identity(account,widget.trayShowProviderPlan ? providerPlan(account) : '') + pill(account) + '</div>' +
    (widget.trayShowWeekly ? metric('Weekly left',weekly) : '') +
    (widget.trayShowSession ? metric('5h session left',session) : '') +
    '<button id="tray-switch" data-command="desktop" data-id="' + esc(account.id) + '"' +
    (!ready || locked ? ' disabled' : '') + '>' + (ready ? 'Switch &amp; open' : 'Unavailable') + '</button></article>';
}

function emptyHero(state,widget) {
  const title = !state.loaded ? 'Reading accounts…' : state.profiles.length ? 'No visible accounts' : 'No accounts yet';
  const detail = state.profiles.length ? 'Change widget settings to include one' : 'Add an account from the dashboard';
  return '<article class="tray-best"><div class="tray-identity tray-empty"><span class="tray-copy"><strong>' +
    title + '</strong>' + (widget.trayShowProviderPlan ? '<small>' + detail + '</small>' : '') + '</span>' +
    pill({state:'idle'}) + '</div>' +
    (widget.trayShowWeekly ? metric('Weekly left',null) : '') +
    (widget.trayShowSession ? metric('5h session left',null) : '') +
    '<button id="tray-switch" disabled>No account selected</button></article>';
}

function nextRow(account,widget) {
  const {weekly,session} = capacity(account);
  const detail = widget.trayShowProviderPlan ? (weekly === null && session === null ? providerPlan(account) :
    'Week ' + percent(weekly) + ' | Session ' + percent(session)) : '';
  return '<button class="tray-option" data-select="' + esc(account.id) + '">' +
    identity(account,detail) + pill(account) + '</button>';
}

function render(state) {
  if (!state) return;
  const previousOpening = snapshot?.opening;
  snapshot = state;
  const {appearance,preferences = {},widget} = state;
  const root = document.documentElement;
  const {theme,tones,accent} = resolveAppearance(preferences,appearance);
  root.dataset.theme = theme;
  root.style.setProperty('--hub-mark',accent);
  const roles = {base:'bg',rail:'panel',card:'panel2',ink:'text',muted:'text2',quiet:'text3',button:'panelHover',
    border:'border','tray-edge':'borderStrong',accent:'accent','accent-text':'accentText',good:'success',warn:'warn',bad:'danger'};
  for (const [key,role] of Object.entries(roles)) {
    if (tones?.[role]) root.style.setProperty('--' + key,tones[role]);
    else root.style.removeProperty('--' + key);
  }

  const ranked = rankedProfiles(state.profiles,widget);
  if (previousOpening !== state.opening) {
    manuallySelected = false;
    selected = ranked[0]?.id;
  }
  if ((!manuallySelected && state.reselect) || !ranked.some((row) => row.id === selected)) selected = ranked[0]?.id;
  const current = ranked.find((row) => row.id === selected);
  const alternatives = ranked.filter((row) => row.id !== selected).slice(0,widget.trayNextAccounts);
  const available = ranked.filter((row) => row.state === 'ready').length;
  const summary = state.refreshing ? 'Refreshing account limits…' : !state.loaded ? 'Reading accounts…' :
    state.profiles.length && !ranked.length ? 'No accounts selected' :
      available + ' ready | ' + ranked.length + (ranked.length === 1 ? ' account' : ' accounts');
  if ($('tray-status').textContent !== summary) $('tray-status').textContent = summary;
  $('tray-refresh').hidden = !widget.trayShowRefresh;
  $('tray-refresh').disabled = state.demo || state.busy || state.refreshing || !state.profiles.length;
  $('tray-footer').hidden = !widget.trayShowDashboard;
  const content = (current ? hero(current,widget,state.demo || state.busy) : emptyHero(state,widget)) +
    (alternatives.length ? '<section aria-label="Next options"><h2 class="tray-options-heading">Next options</h2>' +
      '<div class="tray-options">' + alternatives.map((row) => nextRow(row,widget)).join('') + '</div></section>' : '');
  if (content !== contentKey) {
    const focused = document.activeElement?.dataset.select;
    $('tray-content').innerHTML = content;
    contentKey = content;
    if (focused) {
      const restored = [...document.querySelectorAll('[data-select]')].find((row) => row.dataset.select === focused);
      (restored || $('tray-switch'))?.focus({preventScroll:true});
    }
  }
}

document.addEventListener('click',(event) => {
  const option = event.target.closest('[data-select]');
  if (option) {
    manuallySelected = true;
    selected = option.dataset.select;
    render(snapshot);
    return;
  }
  const button = event.target.closest('[data-command]');
  if (button) window.hubTray.command(button.dataset.command,button.dataset.id);
});
document.addEventListener('keydown',(event) => {
  if (event.key === 'Escape') window.hubTray.command('dismiss');
});
new ResizeObserver(() => window.hubTray.command('size',Math.ceil(document.body.getBoundingClientRect().height)))
  .observe(document.body);
window.hubTray.onUpdate(render);
window.hubTray.command('state').then((state) => { if (!snapshot) render(state); });
