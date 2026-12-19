// The Electron notification card: concept 3's account header, status chip and next-best
// line, with concept 1's tone rail, big value, two usage meters, live countdown and buttons.
// The Windows card (toast.js) and the sidebar list (notification-feed.js) both draw it here.
import { esc, providers } from './view.js';

const tones = {success:'good', warning:'warn', danger:'bad', info:'info'};
const letters = {codex:'CX', claude:'CC', grok:'GB', grokbot:'GB', antigravity:'AG'};

/** Python's format_countdown() spelling, with seconds in the last minute so the card visibly counts down. */
export function until(target, now = Date.now()) {
  const seconds = (Number(target) - now) / 1000;
  if (!Number.isFinite(seconds)) return '';
  if (seconds <= 0) return 'now';
  const pad = (value) => String(value).padStart(2, '0');
  const days = Math.floor(seconds / 86400);
  if (days >= 1) return days + 'd ' + pad(Math.floor(seconds % 86400 / 3600)) + 'h';
  const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60);
  if (hours >= 1) return hours + 'h ' + pad(minutes) + 'm';
  return minutes >= 1 ? minutes + 'm' : Math.max(1, Math.floor(seconds)) + 's';
}

function avatar(item) {
  const known = Object.hasOwn(providers, item.provider);
  return known ?
    '<span class="ncard-avatar" data-letters="' + esc(letters[item.provider] || 'AI') + '" data-color="' + esc(providers[item.provider].color) +
      '"><img alt="" src="assets/' + item.provider + '-icon.png"></span>' :
    '<span class="ncard-avatar monogram">AI</span>';
}

function meter(window) {
  if (!window) return '';
  const left = Math.max(0, Math.min(100, Number(window.left) || 0));
  const reset = Number(window.reset);
  return '<div class="ncard-meter' + (window.hot ? ' hot' : '') + '"><span>' + esc(window.label) + '</span><b>' + Math.round(left) + '% left</b>' +
    '<div class="ncard-bar"><i data-width="' + left + '"></i></div>' +
    (Number.isFinite(reset) && reset > 0 ? '<small>Resets in <span data-until="' + reset + '">' + until(reset) + '</span></small>' : '<small>&nbsp;</small>') + '</div>';
}

/**
 * The card's HTML. `mode` is "toast" (has a close button) or "feed" (sidebar: adds the time it arrived).
 * `index` lets the caller find the clicked button again.
 */
export function cardHtml(item, {mode = 'toast', at = ''} = {}) {
  const account = Boolean(item.provider);
  const windows = item.windows || {};
  const meters = account && (windows.session || windows.long) ?
    '<div class="ncard-meters">' + (meter(windows.session) || '<div class="ncard-meter empty"><span>5-hour</span><b>—</b><div class="ncard-bar"></div><small>&nbsp;</small></div>') +
      (meter(windows.long) || '<div class="ncard-meter empty"><span>Weekly</span><b>—</b><div class="ncard-bar"></div><small>&nbsp;</small></div>') + '</div>' : '';
  const sub = account ? [item.providerLabel, item.plan ? item.plan + ' plan' : ''].filter(Boolean).join(' · ') : 'AI Account Hub';
  const next = item.next ? '<div class="ncard-next">Next best <b>' + esc(item.next.name) + '</b>' +
    (item.next.left !== null && item.next.left !== undefined ? ' · ' + Math.round(item.next.left) + '% left' : '') + '</div>' : '';
  const buttons = (item.buttons || []).slice(0, 2).map((button, index) =>
    '<button type="button" class="ncard-button' + (button.primary ? ' primary' : '') + '" data-button="' + index + '">' + esc(button.label) + '</button>').join('');
  const time = mode === 'feed' && at ? '<time datetime="' + esc(at) + '">' + esc(new Date(at).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'})) + '</time>' : '';
  return '<article class="ncard ncard-' + mode + ' tone-' + (tones[item.kind] || 'info') + '" role="status">' +
    '<span class="ncard-rail" aria-hidden="true"></span><div class="ncard-main">' +
    '<header class="ncard-head">' + avatar(item) + '<div class="ncard-who"><strong>' + esc(account ? item.accountName : item.title) + '</strong><small>' + esc(sub) + '</small></div>' +
      '<span class="ncard-status">' + esc(item.status || (account ? 'Notice' : 'Hub')) + '</span>' + time +
      (mode === 'toast' ? '<button type="button" class="ncard-close" data-close title="Dismiss notification" aria-label="Dismiss notification">×</button>' : '') + '</header>' +
    '<div class="ncard-event"><div class="ncard-text">' + (account ? '<b>' + esc(item.title) + '</b>' : '') + '<span>' + esc(item.message) + '</span></div>' +
      (item.valueText ? '<span class="ncard-value">' + esc(item.valueText) + '</span>' : '') + '</div>' +
    meters + next +
    // The meters already count down to each reset, so a "Resets in" footer would only repeat them.
    '<footer class="ncard-foot"><span class="ncard-meta">' + esc(meters && /^Resets in/.test(item.meta || '') ? '' : item.meta || '') + '</span>' + buttons + '</footer>' +
    '</div></article>';
}

/**
 * Finish drawing cards inside `root`: meter widths and avatar colours (set here because the
 * pages' security policy blocks inline styles), and swap an icon that fails to load for its monogram.
 */
export function wireAvatars(root) {
  for (const bar of root.querySelectorAll('[data-width]')) bar.style.width = bar.dataset.width + '%';
  for (const holder of root.querySelectorAll('[data-color]')) holder.style.setProperty('--provider', holder.dataset.color);
  for (const image of root.querySelectorAll('.ncard-avatar img')) {
    image.addEventListener('error', () => {
      const holder = image.parentElement;
      holder.classList.add('monogram');
      holder.textContent = holder.dataset.letters || 'AI';
    }, {once:true});
  }
}

/** Keep every "Resets in" on the page counting down. */
export function tickCountdowns(root) {
  for (const element of root.querySelectorAll('[data-until]')) element.textContent = until(element.dataset.until);
}
