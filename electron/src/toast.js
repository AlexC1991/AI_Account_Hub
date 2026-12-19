import { $, providers } from './view.js';
import { resolveAppearance } from './appearance.cjs';

const roles = {base:'bg', rail:'panel', card:'panel2', ink:'text', muted:'text2', quiet:'text3', button:'panelHover',
  border:'border', 'tray-edge':'borderStrong', accent:'accent', good:'success', warn:'warn', bad:'danger'};
const tones = {success:'--good', warning:'--warn', danger:'--bad', info:'--accent'};

let notification;
let remaining = 8000;
let startedAt = 0;
let timer;
let closing = false;

function applyTheme(theme) {
  const root = document.documentElement;
  const {theme:mode, tones:palette} = resolveAppearance(theme?.preferences || {}, theme?.appearance || {});
  root.dataset.theme = mode;
  for (const [key, role] of Object.entries(roles)) {
    if (palette?.[role]) root.style.setProperty('--' + key, palette[role]);
    else root.style.removeProperty('--' + key);
  }
  root.style.setProperty('--tone', 'var(' + (tones[notification?.kind] || '--accent') + ')');
  root.style.setProperty('--toast-shadow', mode === 'light' ? 'rgba(0,0,0,.23)' : 'rgba(0,0,0,.44)');
}

function avatar() {
  const element = $('toast-avatar');
  const known = Object.hasOwn(providers, notification.provider);
  element.style.setProperty('--provider', known ? providers[notification.provider].color : 'var(--accent)');
  const image = document.createElement('img');
  image.alt = '';
  image.src = 'assets/' + (known ? notification.provider : 'hub') + '-icon.png';
  element.replaceChildren(image);
}

function text(id, value) {
  $(id).textContent = value || '';
  $(id).title = value || '';
}

/** "2h 29m", "6d 01h": the time left until `target` (ms). */
function until(target) {
  const seconds = (Number(target) - Date.now()) / 1000;
  if (!Number.isFinite(seconds) || seconds <= 0) return '';
  const pad = (value) => String(value).padStart(2, '0');
  if (seconds >= 86400) return Math.floor(seconds / 86400) + 'd ' + pad(Math.floor(seconds % 86400 / 3600)) + 'h';
  if (seconds >= 3600) return Math.floor(seconds / 3600) + 'h ' + pad(Math.floor(seconds % 3600 / 60)) + 'm';
  return Math.max(1, Math.floor(seconds / 60)) + 'm';
}

/** One usage row, drawn like the account cards in the Hub: name and reset on the left, % left on the right, bar below. */
function meterRow(window, fallback) {
  const row = document.createElement('div');
  row.className = 'toast-meter';
  const head = document.createElement('div');
  const name = document.createElement('span');
  const value = document.createElement('b');
  const left = window && Number.isFinite(Number(window.left)) ? Math.max(0, Math.min(100, Number(window.left))) : null;
  const reset = window ? until(window.reset) : '';
  name.textContent = (window?.label || fallback) + (reset ? ' · resets in ' + reset : '');
  value.textContent = left === null ? '—' : Math.round(left) + '% left';
  head.append(name, value);
  const bar = document.createElement('progress');
  bar.max = 100;
  bar.value = left ?? 0;
  bar.className = left === null ? 'none' : left < 10 ? 'empty' : left < 40 ? 'low' : '';
  row.append(head, bar);
  return row;
}

function render() {
  // No description and no small print: what happened, whose account, and the usage bars.
  text('toast-title', notification.title);
  text('toast-account', notification.accountName || 'AI Account Hub');
  avatar();
  const windows = notification.windows || {};
  const meters = Boolean(notification.provider && (windows.session || windows.long));
  $('toast-meters').hidden = !meters;
  $('toast-meters').replaceChildren(...(meters ? [meterRow(windows.session, '5-hour'), meterRow(windows.long, 'Weekly')] : []));
  // Cards without bars (an update, say) show their one value instead.
  text('toast-value', meters ? '' : notification.valueText);
}

function pause() {
  if (!timer) return;
  clearTimeout(timer);
  timer = null;
  remaining = Math.max(250, remaining - (Date.now() - startedAt));
}

function resume() {
  if (closing || timer) return;
  startedAt = Date.now();
  timer = setTimeout(() => dismiss(), remaining);
}

function dismiss(command = 'closed') {
  if (closing) return;
  closing = true;
  clearTimeout(timer);
  const card = $('toast');
  card.classList.add('closing');
  setTimeout(() => window.hubToast.command(command), 120);
}

async function start() {
  const data = await window.hubToast.command('data');
  if (!data) return;
  notification = data.notification;
  remaining = Math.max(1000, Number(data.timeout) || 8000);
  applyTheme(data.theme);
  render();
  const card = $('toast');
  card.classList.toggle('from-above', !data.fromBelow);
  await window.hubToast.command('size:' + Math.ceil(card.getBoundingClientRect().height));
  requestAnimationFrame(() => requestAnimationFrame(() => card.classList.add('shown')));
  resume();
  card.addEventListener('mouseenter', pause);
  card.addEventListener('mouseleave', resume);
  card.addEventListener('click', (event) => {
    if (event.target.closest('#toast-close')) return;
    dismiss('activate');
  });
  $('toast-close').addEventListener('click', () => dismiss());
  window.hubToast.onTheme(applyTheme);
}

start();
