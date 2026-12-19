import { $, esc } from './view.js';

const megabytes = (bytes) => (bytes / 1048576).toFixed(1) + ' MB';

/**
 * The update panel, drawn the same in Settings > Updates and the Software update window:
 * what is installed, what is available, a full download bar, and Restart now once it is ready.
 */
export class UpdateView {
  constructor(hub) {
    this.hub = hub;
    this.status = null;
    for (const id of ['update-panel', 'update-dialog-panel']) {
      $(id).addEventListener('click', (event) => {
        const button = event.target.closest('[data-update]');
        if (!button) return;
        if (button.dataset.update === 'later') $('update-dialog').close();
        else this.command(button.dataset.update);
      });
    }
    window.hub.onUpdateStatus((status) => this.render(status));
  }

  /** Help > Check for updates: show the window and check now. */
  async open(check = true) {
    if (!$('update-dialog').open) $('update-dialog').showModal();
    if (check && !['downloading', 'ready', 'checking'].includes(this.status?.state)) await this.command('check');
    else this.render(this.status);
  }

  async command(name) {
    const response = await window.hub.updates(name);
    if (response.ok) this.render(response.data);
    else this.hub.notice(response.error, true);
  }

  render(status) {
    if (!status) return;
    this.status = status;
    const html = this.html(status);
    for (const id of ['update-panel', 'update-dialog-panel']) {
      const panel = $(id);
      panel.dataset.state = status.state;
      // Only the bar and its numbers change while downloading, so the panel never flickers.
      const bar = panel.querySelector('.update-bar > i');
      if (status.state === 'downloading' && bar && panel.dataset.drawn === 'downloading' && Number.isFinite(status.percent)) {
        bar.parentElement.classList.remove('indeterminate');
        bar.style.width = status.percent + '%';
        panel.querySelector('[data-progress-left]').textContent = this.progressText(status);
        panel.querySelector('[data-progress-right]').textContent = Math.round(status.percent) + '%';
      } else {
        panel.innerHTML = html;
        const fresh = panel.querySelector('.update-bar > i');
        if (fresh && Number.isFinite(status.percent)) fresh.style.width = status.percent + '%';
      }
      panel.dataset.drawn = status.state;
    }
    $('settings-update-badge').hidden = !['available', 'ready'].includes(status.state);
  }

  progressText(status) {
    return Number.isFinite(status.transferred) && status.total ?
      megabytes(status.transferred) + ' of ' + megabytes(status.total) : 'Downloading…';
  }

  html(status) {
    const state = status.state || 'idle';
    const installed = status.version || '';
    const next = status.available || '';
    const titles = {
      idle:['↻', 'AI Account Hub ' + installed, 'Check for a newer version.'],
      checking:['↻', 'Checking for updates…', 'Looking for a newer release on CodeRook.'],
      current:['✓', 'You are up to date', 'AI Account Hub ' + installed + ' is the newest version.'],
      available:['↓', 'Version ' + next + ' is available', 'You have ' + installed + '.'],
      downloading:['↓', 'Downloading version ' + next, 'You can keep using the app while it downloads.'],
      ready:['✓', 'Version ' + next + ' is ready to install', 'Restart the app to finish. It opens again on the new version.'],
      error:['!', 'Update failed', status.message || 'Could not check for updates.'],
      unavailable:['–', 'Updates are off', status.message || '']
    };
    const [icon, title, detail] = titles[state] || titles.idle;
    const determinate = Number.isFinite(status.percent);
    const progress = state === 'downloading' ?
      '<div class="update-progress"><div class="update-bar' + (determinate ? '' : ' indeterminate') + '"><i></i></div>' +
      '<div class="update-progress-text"><span data-progress-left>' + esc(this.progressText(status)) + '</span>' +
      '<span data-progress-right>' + (determinate ? Math.round(status.percent) + '%' : '') + '</span></div></div>' : '';
    const notes = ['available', 'ready'].includes(state) && status.notes ?
      '<div class="update-notes">' + esc(status.notes) + '</div>' : '';
    const buttons = {
      idle:[['check', 'Check for updates', true]],
      current:[['check', 'Check again', false]],
      error:[['check', 'Try again', true]],
      available:[['later', 'Later', false], ['download', 'Download and install', true]],
      ready:[['later', 'Later', false], ['install', 'Restart now', true]]
    }[state] || [];
    const actions = buttons.length ? '<div class="update-actions">' + buttons.map(([name, label, primary]) =>
      '<button type="button" data-update="' + name + '"' + (primary ? ' class="primary"' : '') + '>' + esc(label) + '</button>').join('') + '</div>' : '';
    return '<div class="update-top"><span class="update-icon" aria-hidden="true">' + icon + '</span><div><strong>' + esc(title) +
      '</strong><small>' + esc(detail) + '</small></div></div>' + progress + notes + actions;
  }
}
