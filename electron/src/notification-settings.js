import { $, esc, providers, dateText } from './view.js';

// Checkbox id -> preference key.
const toggles = {
  'pref-account-ready':'notificationAccountReady',
  'pref-limit-reached':'notificationLimitReached',
  'pref-reset-timers':'notificationResetTimers',
  'pref-reset-heads-up':'notificationResetHeadsUp',
  'pref-problems':'notificationProblems',
  'pref-update-notices':'notificationUpdates',
  'pref-quiet':'notificationQuietHours'
};

/** The Notifications and Updates sections of Customize. */
export class NotificationSettings {
  constructor(hub) {
    this.hub = hub;
    $('pref-providers').innerHTML = Object.entries(providers).map(([key, {title}]) =>
      '<label class="check"><input type="checkbox" data-provider="' + esc(key) + '"> ' + esc(title) + '</label>').join('');
    $('pref-notifications').onchange = (event) => hub.setPreferences({notifications:event.target.checked});
    $('pref-threshold').onchange = (event) => hub.setPreferences({notificationThreshold:Number(event.target.value)});
    for (const [id, key] of Object.entries(toggles)) {
      $(id).onchange = (event) => hub.setPreferences({[key]:event.target.checked});
    }
    $('pref-quiet-start').onchange = (event) => hub.setPreferences({notificationQuietStart:Number(event.target.value)});
    $('pref-quiet-end').onchange = (event) => hub.setPreferences({notificationQuietEnd:Number(event.target.value)});
    $('pref-providers').onchange = () => hub.setPreferences({notificationMutedProviders:
      [...$('pref-providers').querySelectorAll('[data-provider]')].filter((box) => !box.checked).map((box) => box.dataset.provider)});
    $('notification-test').onclick = async () => {
      const result = await window.hub.notify({test:true});
      hub.notice(result.shown === false ? 'The test notification could not be shown.' : 'Test notification sent.', result.shown === false);
    };
    $('notification-defaults').onclick = () => hub.setPreferences({notificationDefaults:true});
    $('notification-clear').onclick = async () => this.renderHistory((await window.hub.notificationHistory('clear')).data);
    $('notification-settings').addEventListener('toggle', () => {
      if ($('notification-settings').open) this.loadHistory();
    });
    window.hub.onNotificationHistory(() => {
      if ($('notification-settings').open && $('settings-dialog').open) this.loadHistory();
    });

    $('pref-auto-update').onchange = (event) => hub.setPreferences({autoUpdate:event.target.checked});
    $('update-check').onclick = () => this.updateCommand('check');
    $('update-download').onclick = () => this.updateCommand('download');
    $('update-install').onclick = () => this.updateCommand('install');
    window.hub.onUpdateStatus((status) => this.renderUpdate(status));
  }

  render() {
    const prefs = this.hub.preferences;
    const demo = this.hub.data.demo;
    $('pref-notifications').checked = prefs.notifications && !demo;
    $('pref-notifications').disabled = demo;
    $('pref-threshold').value = prefs.notificationThreshold;
    for (const [id, key] of Object.entries(toggles)) $(id).checked = Boolean(prefs[key]);
    $('pref-quiet-start').value = prefs.notificationQuietStart;
    $('pref-quiet-end').value = prefs.notificationQuietEnd;
    const muted = new Set(prefs.notificationMutedProviders || []);
    for (const box of $('pref-providers').querySelectorAll('[data-provider]')) box.checked = !muted.has(box.dataset.provider);
    const enabled = $('pref-notifications').checked;
    for (const element of $('notification-settings').querySelectorAll('[data-notification],[data-provider]')) {
      element.disabled = !enabled;
    }
    $('pref-reset-heads-up').disabled = !enabled || !prefs.notificationResetTimers;
    $('pref-quiet-start').disabled = $('pref-quiet-end').disabled = !enabled || !prefs.notificationQuietHours;
    $('pref-auto-update').checked = Boolean(prefs.autoUpdate);
    $('update-version').textContent = 'Installed version ' + (prefs.appVersion || '—') + '. Releases come from CodeRook.';
    this.renderUpdate(prefs.updateStatus);
  }

  async loadHistory() {
    const response = await window.hub.notificationHistory();
    if (response.ok) this.renderHistory(response.data);
  }

  renderHistory(items = []) {
    $('notification-history').innerHTML = items.length ? items.map((item) =>
      '<li data-kind="' + esc(item.kind) + '"><span><strong>' + esc(item.title) + '</strong><small>' +
      esc([item.account && item.account !== 'AI Account Hub' ? item.account : '', item.message].filter(Boolean).join(' · ')) +
      (item.delivered === false ? ' · held during quiet hours' : '') + '</small></span><small>' +
      esc(dateText(item.at, {dateStyle:'short', timeStyle:'short'})) + '</small></li>').join('') :
      '<li data-kind="info"><span><small>No notifications yet.</small></span></li>';
    $('notification-clear').disabled = !items.length;
  }

  async updateCommand(command) {
    const response = await window.hub.updates(command);
    if (response.ok) this.renderUpdate(response.data);
  }

  renderUpdate(status) {
    const state = status?.state || 'idle';
    $('update-status').textContent = status?.message || '';
    $('update-check').disabled = ['unavailable', 'checking', 'downloading'].includes(state);
    $('update-download').hidden = state !== 'available';
    $('update-install').hidden = state !== 'ready';
  }
}
