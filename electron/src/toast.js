import { $ } from './view.js';
import { resolveAppearance } from './appearance.cjs';
import { cardHtml, wireAvatars, tickCountdowns } from './notify-card.js';

const roles = {base:'bg', rail:'panel', card:'panel2', ink:'text', muted:'text2', quiet:'text3', button:'panelHover',
  border:'border', 'tray-edge':'borderStrong', accent:'accent', good:'success', warn:'warn', bad:'danger'};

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
  root.style.setProperty('--toast-shadow', mode === 'light' ? 'rgba(0,0,0,.23)' : 'rgba(0,0,0,.44)');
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
  $('toast').firstElementChild?.classList.add('closing');
  setTimeout(() => window.hubToast.command(command), 120);
}

async function start() {
  const data = await window.hubToast.command('data');
  if (!data) return;
  notification = data.notification;
  remaining = Math.max(1000, Number(data.timeout) || 8000);
  applyTheme(data.theme);
  const frame = $('toast');
  frame.innerHTML = cardHtml(notification, {mode:'toast'});
  wireAvatars(frame);
  const card = frame.firstElementChild;
  card.classList.toggle('from-above', !data.fromBelow);
  // The window is sized to the card, so a card with meters and a next-best line gets the room it needs.
  await window.hubToast.command('size:' + Math.ceil(card.getBoundingClientRect().height));
  requestAnimationFrame(() => requestAnimationFrame(() => card.classList.add('shown')));
  resume();
  setInterval(() => tickCountdowns(frame), 1000);
  card.addEventListener('mouseenter', pause);
  card.addEventListener('mouseleave', resume);
  card.addEventListener('click', (event) => {
    if (event.target.closest('[data-close]')) return dismiss();
    const button = event.target.closest('[data-button]');
    dismiss(button ? 'button:' + button.dataset.button : 'activate');
  });
  window.hubToast.onTheme(applyTheme);
}

start();
