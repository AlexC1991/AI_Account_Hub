import { $ } from './view.js';
import { Accounts } from './accounts.js';
import { Statistics } from './statistics.js';
import { TraySettings } from './tray-settings.js';
import { NotificationSettings } from './notification-settings.js';
import { NotificationFeed } from './notification-feed.js';
import { UpdateView } from './update-view.js';
import { resolveAppearance } from './appearance.cjs';

const paletteRoles = {
  base:'bg', rail:'panel', card:'panel2', plot:'panel', border:'border', ink:'text',
  muted:'text2', quiet:'text2', button:'panelHover', accent:'accent', good:'success', warn:'warn', bad:'danger'
};

class Hub {
  data = { profiles:[], history:[], limits:[], demo:false };
  dataReady = false;
  preferences = { theme:'hub', palette:'hub', calendar:'month', autoRefresh:false, minimizeToTray:true, notifications:true, communitySharing:false };

  constructor() {
    this.accounts = new Accounts(this);
    this.statistics = new Statistics(this);
    this.traySettings = new TraySettings(this);
    this.updates = new UpdateView(this);
    this.notificationSettings = new NotificationSettings(this);
    this.notificationFeed = new NotificationFeed(this);
    $('nav-accounts').onclick = () => this.navigate('accounts');
    $('nav-statistics').onclick = () => this.navigate('statistics');
    $('reload').onclick = () => this.reload();
    $('refresh-all').onclick = () => this.accounts.run('refresh',true);
    $('auto-refresh').onclick = () => this.setPreferences({autoRefresh:!this.preferences.autoRefresh});
    $('customize').onclick = () => this.openSettings();
    $('settings-dialog').querySelector('.settings-nav').onclick = (event) => {
      const button = event.target.closest('[data-settings-page]');
      if (button) this.showSettingsPage(button.dataset.settingsPage);
    };
    $('customize-tray').onclick = () => this.menu('tray-settings');
    $('pref-palette').onchange = (event) => this.setPreferences({palette:event.target.value});
    $('pref-theme').onchange = (event) => this.setPreferences({theme:event.target.value});
    $('pref-cards').onchange = (event) => {
      $('account-view').value = event.target.value;
      this.accounts.saveView();
    };
    $('pref-calendar').onchange = (event) => {
      this.accounts.mode = event.target.value;
      this.accounts.render();
      this.setPreferences({calendar:event.target.value});
    };
    $('pref-startup').onchange = () => this.setPreferences({startWithWindows:$('pref-startup').checked});
    $('pref-close-tray').onchange = () => this.setPreferences({closeToTray:$('pref-close-tray').checked});
    $('pref-tray').onchange = () => this.setPreferences({minimizeToTray:$('pref-tray').checked});
    $('pref-refresh').onchange = () => this.setPreferences({autoRefresh:$('pref-refresh').checked});
    $('pref-hidden').onchange = async () => {
      await this.setPreferences({showHiddenProfiles:$('pref-hidden').checked});
      this.accounts.render();
    };
    document.addEventListener('click', async (event) => {
      const close = event.target.closest('[data-close]');
      if (close) $(close.dataset.close).close();
      const browse = event.target.closest('[data-browse]');
      if (browse) {
        const response = await window.hub.folder();
        if (response.path && $('profile-dialog').open) {
          const field = $('profile-form').elements[browse.dataset.browse];
          field.value = response.path;
          field.dispatchEvent(new Event('change',{bubbles:true}));
        }
      }
      const link = event.target.closest('[data-external]');
      if (link) {
        const response = await window.hub.external(link.dataset.external);
        if (!response.ok) this.notice(response.error,true);
      }
      const sharing = event.target.closest('[data-sharing]');
      if (sharing) await this.communitySharing(sharing.dataset.sharing,sharing);
    });
    window.hub.onMenu((command) => this.menu(command));
    window.hub.onActivity((message) => this.accounts.appendLog([message]));
    window.hub.onSessionProgress((message) => this.statistics.acceptSessionProgress(message));
    window.addEventListener('unhandledrejection',(event) => this.notice(event.reason?.message || 'An operation failed.',true));
  }

  async start() {
    const prefs = await window.hub.preferences();
    if (prefs.ok) this.preferences = prefs.data;
    await this.reload();
    this.renderPreferences();
    this.notice(this.data.demo ? 'Demo workspace with sample data.' : 'Ready.');
  }

  async request(command,data = {}) {
    const result = await window.hub.provider({command,...data});
    if (!result.ok) throw new Error(result.error || 'The local provider bridge did not answer.');
    return result.data;
  }

  async reload({ scan = true } = {}) {
    $('reload').disabled = true;
    this.statistics.render();
    try {
      this.data = await this.request('read');
      this.dataReady = true;
      $('edition').textContent = this.data.demo ? 'Demo workspace · Sample data' : 'Accounts, limits and usage history';
      $('refresh-all').disabled = this.data.demo || Boolean(this.accounts.refreshing);
      this.accounts.render();
      this.renderAppearance();
      this.statistics.accountsReloaded(scan);
    } catch (error) {
      this.notice(error.message,true);
      throw error;
    } finally {
      $('reload').disabled = false;
      if (!this.statistics.loading) this.statistics.render();
    }
  }

  navigate(page) {
    const statistics = page === 'statistics';
    $('accounts-page').hidden = statistics;
    $('statistics-page').hidden = !statistics;
    $('nav-accounts').setAttribute('aria-pressed',!statistics);
    $('nav-statistics').setAttribute('aria-pressed',statistics);
    if (statistics) {
      this.statistics.render();
      this.statistics.loadActive();
    }
  }

  async communitySharing(action,button) {
    button.disabled = true;
    try {
      if (action === 'preview') {
        const payload = await this.request('community-preview');
        $('settings-dialog').close();
        $('dialog-title').textContent = 'Preview Community submission';
        const dialog = $('dialog-body');
        const text = document.createElement('p');
        text.textContent = 'Review the aggregate this installation will send.';
        const json = document.createElement('pre');
        json.className = 'sharing-preview';
        json.textContent = JSON.stringify(payload,null,2);
        const send = document.createElement('button');
        send.className = 'primary';
        send.dataset.sharing = 'send';
        send.textContent = 'Send once';
        const daily = document.createElement('button');
        daily.dataset.sharing = 'daily';
        daily.textContent = 'Enable daily sharing';
        const actions = document.createElement('div');
        actions.className = 'toolbar';
        actions.append(send,daily);
        dialog.replaceChildren(text,json,actions);
        $('detail-dialog').showModal();
        return;
      }
      const uploading = action === 'send' || action === 'daily';
      const command = uploading ? 'community-submit' : action === 'disable' ? 'community-disable' : 'community-withdraw';
      const response = await this.request(command,{daily:action === 'daily'});
      if (response.canceled) return;
      if ($('detail-dialog').open) $('detail-dialog').close();
      const prefs = await window.hub.preferences();
      if (prefs.ok) this.preferences = prefs.data;
      this.renderPreferences();
      this.statistics.render();
      const message = action === 'disable' ? 'Daily Community sharing is off.' :
        action === 'daily' && this.preferences.communitySharing ? 'Daily Community sharing is on.' : uploading ? response.duplicate ?
        'This aggregate was already submitted.' : response.accepted === false ?
          'The server did not accept the submission.' : 'Community submission completed.' :
        'Community submissions from this installation were withdrawn.';
      this.notice(message,response.accepted === false);
    } catch (error) {
      if ($('detail-dialog').open) {
        const status = document.createElement('p');
        status.className = 'notice';
        status.textContent = error.message;
        $('dialog-body').append(status);
      }
      this.notice(error.message,true);
    } finally { button.disabled = false; }
  }

  notice(message,error = false) {
    const host = $('notice');
    host.textContent = String(message || '').split('\n')[0].slice(0,220);
    host.title = host.textContent;
    host.dataset.tone = error ? 'error' : 'normal';
  }

  async setPreferences(change) {
    const result = await window.hub.preferences(change);
    if (!result.ok) {
      this.notice(result.error,true);
      return result;
    }
    this.preferences = result.data;
    this.renderPreferences();
    this.statistics.render();
    return result;
  }

  renderAppearance() {
    const { name, palettes = {} } = this.data.appearance || {};
    const pref = this.preferences;
    const {palette,theme,tones,accent} = resolveAppearance(pref,this.data.appearance);
    const root = document.documentElement;
    root.dataset.theme = theme;
    root.style.setProperty('--hub-mark',accent);
    for (const [property,role] of Object.entries(paletteRoles)) {
      if (tones?.[role]) root.style.setProperty('--' + property, tones[role]);
      else root.style.removeProperty('--' + property);
    }
    // Lists are rebuilt only when their choices change, so an open list is never reset under the pointer.
    const picker = $('pref-palette');
    const choices = [[name ? 'Follow Python app · ' + name : 'Follow Python app','hub'],
      ...Object.keys(palettes).map((title) => [title,title])];
    if (picker.dataset.choices !== JSON.stringify(choices)) {
      picker.replaceChildren(...choices.map(([text,value]) => new Option(text,value)));
      picker.dataset.choices = JSON.stringify(choices);
    }
    picker.value = palette;
    picker.disabled = theme === 'contrast';
    $('pref-theme').value = pref.theme;
    const cards = $('pref-cards');
    const views = JSON.stringify([...$('account-view').options].map((option) => [option.text,option.value]));
    if (cards.dataset.choices !== views) {
      cards.replaceChildren(...[...$('account-view').options].map((option) => new Option(option.text,option.value)));
      cards.dataset.choices = views;
    }
    cards.value = $('account-view').value;
    $('pref-calendar').value = pref.calendar;
  }

  openSettings(page) {
    if (page) this.showSettingsPage(page);
    if (!$('settings-dialog').open) $('settings-dialog').showModal();
    // Focus the section that is showing, so the focus ring never sits on a different one.
    $('settings-dialog').querySelector('[data-settings-page][aria-current="page"]')?.focus();
  }

  showSettingsPage(page) {
    const dialog = $('settings-dialog');
    for (const button of dialog.querySelectorAll('[data-settings-page]')) {
      if (button.dataset.settingsPage === page) button.setAttribute('aria-current','page');
      else button.removeAttribute('aria-current');
    }
    for (const section of dialog.querySelectorAll('.settings-page')) section.hidden = section.dataset.page !== page;
    dialog.querySelector('.settings-pages').scrollTop = 0;
    if (page === 'notifications') this.notificationSettings.loadHistory();
  }

  renderPreferences() {
    this.renderAppearance();
    $('pref-startup').checked = Boolean(this.preferences.startWithWindows);
    $('pref-startup').disabled = !this.preferences.startWithWindowsAvailable;
    $('pref-startup-row').title = this.preferences.startWithWindowsAvailable ? '' :
      this.data?.demo ? 'Not available in the sample workspace.' : 'Available in the installed app on Windows.';
    $('pref-close-tray').checked = this.preferences.closeToTray;
    $('pref-tray').checked = this.preferences.minimizeToTray;
    this.notificationSettings.render();
    $('pref-hidden').checked = Boolean(this.preferences.showHiddenProfiles);
    $('pref-sharing-status').textContent = 'Daily sharing is ' + (this.preferences.communitySharing ? 'on.' : 'off.');
    for (const button of $('settings-dialog').querySelectorAll('[data-sharing]')) {
      button.disabled = this.data.demo || (button.dataset.sharing === 'disable' && !this.preferences.communitySharing);
    }
    const automatic = this.preferences.autoRefresh && !this.data.demo;
    $('pref-refresh').checked = automatic;
    $('pref-refresh').disabled = this.data.demo;
    $('auto-refresh').setAttribute('aria-pressed',automatic);
    $('auto-refresh').textContent = 'Auto Refresh · ' + (automatic ? 'On' : 'Off');
    $('auto-refresh').disabled = this.data.demo;
    clearInterval(this.timer);
    if (automatic) this.timer = setInterval(() => {
      if (this.data.profiles.some((row) => !row.hidden)) this.accounts.run('refresh',true,false);
    }, 5 * 60_000);
    // A pending Codex reset must be confirmed even when Auto Refresh is off.
    if (!this.rolloverTimer) this.rolloverTimer = setInterval(() => this.accounts.verifyRollovers(), 15_000);
  }

  menu(command) {
    const {name,id} = typeof command === 'string' ? {name:command} : command;
    const actions = {
      add: () => { this.navigate('accounts'); this.accounts.editor(); },
      best: () => { this.navigate('accounts'); this.accounts.best(); },
      reload: () => this.reload(),
      refresh: () => this.accounts.run('refresh',true),
      'tray-refresh': () => this.accounts.run('refresh',true,false),
      'tray-desktop': () => this.openTrayAccount(id),
      'tray-settings': () => this.traySettings.open(),
      'tray-notifications': () => {
        $('tray-settings-dialog').close();
        $('notification-settings').open = true;
        if (!$('settings-dialog').open) $('settings-dialog').showModal();
        $('notification-settings').querySelector('summary').focus();
      },
      'notification-account': () => this.openNotificationAccount(id),
      'notification-refresh': () => this.refreshAfterReset(id),
      'notification-login': () => this.loginFromNotification(id),
      'tray-auto-on': () => this.setPreferences({autoRefresh:true}),
      'tray-auto-off': () => this.setPreferences({autoRefresh:false}),
      accounts: () => this.navigate('accounts'),
      statistics: () => this.navigate('statistics'),
      settings: () => this.openSettings(),
      'check-updates': () => this.updates.open(),
      'show-update': () => this.updates.open(false),
      dark: () => this.setPreferences({theme:'dark'}),
      light: () => this.setPreferences({theme:'light'}),
      contrast: () => this.setPreferences({theme:'contrast'})
    };
    actions[name]?.();
  }

  /** A notification was clicked: show that account on the Accounts page. */
  async openNotificationAccount(id) {
    if (!this.data.profiles.some((row) => row.id === id)) {
      try { await this.reload({scan:false}); } catch { return; }
    }
    const account = this.data.profiles.find((row) => row.id === id);
    if (!account) return;
    $('search').value = '';
    if (account.hidden && !this.preferences.showHiddenProfiles) return;
    this.navigate('accounts');
    this.accounts.selected = id;
    this.accounts.render();
  }

  /** "Sign in" on a card: show the account and start its sign-in. */
  async loginFromNotification(id) {
    await this.openNotificationAccount(id);
    const account = this.data.profiles.find((row) => row.id === id && !row.hidden);
    if (!account || this.data.demo || this.accounts.acting) return;
    this.accounts.run('login',false,false,account).catch(() => {});
  }

  /** A reset timer fired: read that account again so the dashboard catches up. */
  refreshAfterReset(id) {
    const account = this.data.profiles.find((row) => row.id === id && !row.hidden);
    if (!account || this.data.demo || this.accounts.refreshing) return;
    this.accounts.run('refresh',false,false,account).catch(() => {});
  }

  async openTrayAccount(id) {
    if (this.accounts.acting || this.data.demo) return;
    const findAccount = () => this.data.profiles.find((row) => row.id === id && !row.hidden);
    if (!findAccount()) {
      try { await this.reload({scan:false}); }
      catch { await window.hub.revealWindow(); return; }
    }
    const account = findAccount();
    if (!account) return;
    $('search').value = '';
    this.navigate('accounts');
    this.accounts.selected = id;
    this.accounts.render();
    if (!await this.accounts.run('desktop',false,false,account)) await window.hub.revealWindow();
  }
}

const hub = new Hub();
hub.start().catch((error) => hub.notice(error.message,true));

