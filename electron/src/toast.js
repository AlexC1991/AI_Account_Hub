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

function render() {
  const account = notification.accountName || 'AI Account Hub';
  const provider = notification.providerLabel;
  text('toast-title', notification.title);
  text('toast-account', provider && provider !== account ? account + ' | ' + provider : account);
  text('toast-message', notification.message);
  text('toast-value', notification.valueText || 'Notice');
  text('toast-meta', notification.meta);
  avatar();
  const percent = notification.percentLeft;
  $('toast-progress').hidden = typeof percent !== 'number';
  if (typeof percent === 'number') {
    $('toast-progress').firstElementChild.style.width = Math.max(0, Math.min(100, percent)) + '%';
    $('toast-progress').firstElementChild.hidden = percent <= 0;
  }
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
