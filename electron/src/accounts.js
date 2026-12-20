import { $, esc, providerName, icon, label, external, amount, dateText, localDay, dateFromDay,
  left, meter, metrics, action } from './view.js';

const states = { ready:'Ready', not_ready:'Not ready', error:'Error', login:'Login', checking:'Checking', idle:'Idle' };
const stateOrder = ['not_ready','checking','error','login','ready','idle'];
const sorts = { Manual:'manual', Name:'name', Provider:'provider', State:'state',
  'Session left':'session','Weekly left':'weekly','Last refresh':'refresh' };
const descendingSorts = new Set(['session','weekly','refresh']);
const accountActionGroups = [
  ['Session', [['desktop','Open Desktop','primary'], ['cli','Open CLI'], ['bot','Open Grok Bot']]],
  ['Auth', [['login','Login'], ['device','Device'], ['logout','Logout'], ['desktop_login','Desktop Login'],
    ['status','Status'], ['doctor','Doctor'], ['refresh','Refresh','success']]],
  ['Diagnostics & reset', [['online','Online','success'], ['dry_run','Dry run','dim'], ['restore','Restore'],
    ['use_reset','Use reset'], ['set_timer','Set 5h'], ['clear_timer','Clear timer'], ['home','Open home'], ['seed','Seed config']]]
];
const commonActions = ['desktop','cli','login','status','doctor','refresh','home'];
const providerActions = {
  codex:[...commonActions,'device','dry_run','restore','use_reset','set_timer','clear_timer','seed'],
  claude:[...commonActions,'desktop_login'],
  cursor:[...commonActions,'logout'],
  grok:[...commonActions,'logout','bot'],
  antigravity:commonActions
};
const claudeDesktopActions = ['desktop','cli','desktop_login','refresh'];
const linkProviders = {
  codex: ['OpenAI Codex', 'CLI and Desktop', 'Sign in to an isolated Codex profile. Use Open Desktop on the account when you want to switch Desktop to that login.'],
  claude: ['Claude Code', 'Code and Desktop', 'Sign in through Claude Code. Use Desktop Login separately if you also want to manage Claude Desktop.'],
  grok: ['Grok Build', 'Build CLI and Desktop', 'Grok Bot opens separately through the linked account.'],
  antigravity: ['Antigravity', 'CLI', 'Login opens the Antigravity CLI (agy). Sign in there, then use Refresh to read the weekly allowance.']
};
const claudeCliTooltip = 'Claude Code CLI requires a paid Claude Code account. This profile manages Claude Desktop only.';
const asDate = (value) => value ? new Date(value) : null;
const today = () => new Date();
const addDays = (value, amount) => new Date(value.getFullYear(), value.getMonth(), value.getDate() + amount);
const monthStart = (value) => new Date(value.getFullYear(), value.getMonth(), 1);
const dayMillis = 86_400_000;
const calendarOrdinal = (value) => Date.UTC(value.getFullYear(),value.getMonth(),value.getDate()) / dayMillis;
const monthKey = (value) => localDay(value).slice(0,7);
const limitText = (value) => value == null ? '—' : Math.round(value) + '%';
const plural = (count,word) => count + ' ' + word + (count === 1 ? '' : 's');
const time = (minutes) => minutes === 0 ? '—' : minutes < 60 ? minutes + 'm' :
  Math.floor(minutes / 60) + 'h ' + String(minutes % 60).padStart(2,'0') + 'm';
const totals = (history) => ({
  tokens: history.reduce((sum, row) => sum + row.tokens, 0),
  minutes: history.reduce((sum, row) => sum + (row.minutes ?? 0), 0),
  accounts: new Set(history.map((row) => row.profileId)).size,
  records: history.length
});

function markersFor(profiles, start, count) {
  const markers = new Map();
  const first = calendarOrdinal(start);
  for (const profile of profiles) {
    if (profile.provider === 'grok') {
      const usage = profile.grokUsage;
      const time = asDate(usage?.reset);
      if (!time || Number.isNaN(time.getTime())) continue;
      const offset = calendarOrdinal(time) - first;
      if (offset < 0 || offset >= count) continue;
      const period = usage.period === 'monthly' ? 'monthly' : 'weekly';
      const key = localDay(time);
      if (!markers.has(key)) markers.set(key,[]);
      markers.get(key).push({profile,time,estimated:false,period,
        chip:'Grok ' + period + ' reset',source:'Grok Build CLI'});
      continue;
    }
    const stamp = asDate(profile.weeklyResetEstimateUtc || profile.weeklyLimitResetUtc);
    if (!stamp || Number.isNaN(stamp.getTime())) continue;
    const offset = calendarOrdinal(stamp) - first;
    // The bridge sends the account's real window length: 30 days on a free Codex plan.
    const step = Number.isInteger(profile.resetPeriodDays) && profile.resetPeriodDays > 0 ? profile.resetPeriodDays : 7;
    for (let index = (offset % step + step) % step; index < count; index += step) {
      const key = localDay(addDays(start,index));
      const reset = { profile, time:new Date(stamp.getTime() + (index-offset)*dayMillis),
        estimated:Boolean(profile.weeklyResetEstimateUtc) };
      if (!markers.has(key)) markers.set(key,[]);
      markers.get(key).push(reset);
    }
  }
  return markers;
}

/** Claude's usage endpoint: saved resets, extra usage, and anything new Claude reports. */
function claudeFacts(usage) {
  if (!usage) return [];
  const money = (value) => typeof value === 'number' ? (value / 100).toFixed(2) + (usage.currency ? ' ' + usage.currency : '') : '';
  const extra = usage.extraEnabled ? 'On' + (money(usage.extraUsed) ? ' · ' + money(usage.extraUsed) + ' used' : '') +
    (money(usage.extraLimit) ? ' of ' + money(usage.extraLimit) : '') : 'Off';
  const resets = Number.isInteger(usage.resetsAvailable) ? String(usage.resetsAvailable) :
    usage.newItems?.length ? 'Check: Claude reports ' + usage.newItems.join(', ') : 'None reported';
  return [['Saved resets',resets],['Extra usage',extra]];
}

function countdown(stamp) {
  if (!stamp) return '—';
  const date = asDate(stamp);
  if (Number.isNaN(date.getTime())) return '—';
  const minutes = Math.ceil((date.getTime()-Date.now())/60_000);
  if (minutes <= 0) return 'Due';
  if (minutes < 60) return minutes + 'm';
  const hours = Math.floor(minutes/60);
  return hours < 24 ? hours + 'h ' + minutes % 60 + 'm' : Math.floor(hours/24) + 'd ' + hours % 24 + 'h';
}

function readiness(rows) {
  const ready = rows.filter((item) => item.state === 'ready').length;
  const checking = rows.filter((item) => item.state === 'checking').length;
  const unavailable = rows.length-ready-checking;
  const description = [ready + ' ready',checking ? checking + ' checking' : '',
    unavailable ? unavailable + ' unavailable' : ''].filter(Boolean).join(' · ');
  return { ready, description, text:ready + '/' + rows.length + ' ready' };
}

function stateTag(profile) {
  return '<span class="state ' + esc(states[profile.state] ? profile.state : 'idle') + '">' +
    esc(profile.active && profile.state === 'ready' ? 'In use' : states[profile.state] || 'Idle') + '</span>';
}

export class Accounts {
  constructor(hub) {
    this.hub = hub;
    this.selected = 'all';
    this.month = monthStart(today());
    this.focusDay = today();
    this.mode = 'month';
    this.descending = true;
    $('search').oninput = () => this.render();
    $('sort').onchange = () => {
      this.descending = descendingSorts.has($('sort').value);
      this.saveView();
    };
    $('sort-direction').onclick = () => {
      this.descending = !this.descending;
      this.saveView();
    };
    $('account-view').onchange = () => this.saveView();
    $('prev-date').onclick = () => this.move(-1);
    $('next-date').onclick = () => this.move(1);
    $('today-date').onclick = () => { this.month = monthStart(today()); this.focusDay = today(); this.render(); };
    $('month-date').onclick = () => { this.mode = 'month'; this.render(); };
    $('week-date').onclick = () => { this.mode = 'week'; this.render(); };
    $('add-account').onclick = () => this.editor();
    $('edit-account').onclick = () => this.editor(this.profile());
    $('rename-account').onclick = () => this.editor(this.profile(), true);
    $('remove-account').onclick = () => this.unlink();
    const logRefresh = $('refresh-detail');
    logRefresh.onclick = () => {
      if (logRefresh.getAttribute('aria-disabled') !== 'true') this.run('refresh',true);
    };
    const selectAccount = (event) => {
      const element = event.target.closest('[data-account]');
      if (!element) return;
      this.selected = element.dataset.account;
      this.render();
    };
    $('profiles-list').onclick = $('profiles-summary').onclick = selectAccount;
    $('calendar-days').onclick = (event) => {
      const element = event.target.closest('[data-date]');
      if (element) this.dayDetail(element.dataset.date);
    };
    const accountAction = (event) => {
      const element = event.target.closest('[data-action]');
      if (element && element.dataset.action !== 'online' && element.getAttribute('aria-disabled') !== 'true') {
        this.run(element.dataset.action);
      }
    };
    const detail = $('account-detail');
    detail.onclick = (event) => {
      const link = event.target.closest('[data-account-link]');
      if (!link) return accountAction(event);
      $('account-online-menu').hidePopover();
      $('account-online').focus({preventScroll:true});
      this.openAccountLink(link.dataset.accountLink);
    };
    detail.onkeydown = (event) => this.onlineMenuKeys(event);
    detail.addEventListener('beforetoggle', (event) => {
      if (event.target.id === 'account-online-menu') {
        $('account-online')?.setAttribute('aria-expanded', event.newState === 'open');
      }
    }, true);
    $('dialog-body').onclick = (event) => {
      if (event.target.closest('[data-action]')) {
        $('detail-dialog').close();
        accountAction(event);
      }
    };
    const form = $('profile-form');
    form.onchange = (event) => {
      if (['connection','claudeProfileType','grokClient'].includes(event.target.name)) this.updateLinkFields();
      if (event.target.name === 'savedHome' && event.target.value) form.elements.codexHome.value = event.target.value;
      if (event.target.name === 'codexHome' && event.target.value !== form.elements.savedHome.value) {
        form.elements.savedHome.selectedIndex = 0;
      }
    };
    $('profile-providers').onclick = (event) => {
      const choice = event.target.closest('[data-provider-choice]');
      if (!choice) return;
      if (form.elements.provider.value === choice.dataset.providerChoice) return;
      form.elements.provider.value = choice.dataset.providerChoice;
      for (const button of $('profile-providers').children) button.setAttribute('aria-pressed', button === choice);
      this.updateLinkFields();
    };
    form.onsubmit = (event) => {
      event.preventDefault();
      this.save(true);
    };
    $('profile-later').onclick = () => this.save(false);
  }

  profile() { return this.hub.data.profiles.find((row) => row.id === this.selected); }

  visible() { return this.hub.data.profiles.filter((row) => !row.hidden || this.hub.preferences.showHiddenProfiles); }

  dashboardProfiles() { return this.sorted().filter((row) => !row.hidden); }

  history(profiles = this.dashboardProfiles()) {
    const ids = new Set(profiles.map((row) => row.id));
    return this.hub.data.history.filter((row) => ids.has(row.profileId));
  }

  initializeView() {
    if (this.viewLoaded) return;
    this.viewLoaded = true;
    const {accountsView: legacy = {}} = this.hub.data;
    const prefs = this.hub.preferences;
    $('sort').value = prefs.accountSort || sorts[legacy.sortMode] || 'manual';
    $('account-view').value = prefs.accountTemplate || legacy.cardTemplate || 'Balanced';
    this.mode = prefs.calendar === 'week' ? 'week' : 'month';
    this.descending = prefs.accountDescending ?? legacy.sortDescending ?? descendingSorts.has($('sort').value);
  }

  saveView() {
    this.render();
    this.hub.setPreferences({accountSort:$('sort').value, accountTemplate:$('account-view').value,
      accountDescending:this.descending});
  }

  move(direction) {
    if (this.mode === 'month') {
      this.month = new Date(this.month.getFullYear(), this.month.getMonth() + direction, 1);
      this.focusDay = this.month;
    } else {
      this.focusDay = addDays(this.focusDay, 7 * direction);
      this.month = monthStart(this.focusDay);
    }
    this.render();
  }

  sorted() {
    const filter = $('search').value.trim().toLocaleLowerCase();
    const field = $('sort').value;
    const rows = this.visible().filter((row) => row.name.toLocaleLowerCase().includes(filter));
    if (field === 'manual') return rows;
    const order = this.descending ? -1 : 1;
    if (!['weekly','session'].includes(field)) {
      const key = {
        name:(a,b) => a.name.localeCompare(b.name),
        provider:(a,b) => a.provider.localeCompare(b.provider),
        state:(a,b) => stateOrder.indexOf(a.state) - stateOrder.indexOf(b.state),
        refresh:(a,b) => (Date.parse(a.lastLimitsRefreshUtc) || 0) - (Date.parse(b.lastLimitsRefreshUtc) || 0)
      }[field];
      return rows.sort((a,b) => order*key(a,b));
    }
    const limit = field === 'weekly' ? 'weeklyLimitUsedPercent' : 'shortLimitUsedPercent';
    return rows.sort((a,b) => {
      const first = left(a[limit]), second = left(b[limit]);
      if (first === null || second === null) return first === second ? a.name.localeCompare(b.name) : first === null ? 1 : -1;
      return order * ((first - second) || a.name.localeCompare(b.name));
    });
  }

  renderList() {
    const rows = this.sorted();
    const visible = rows.filter((row) => !row.hidden);
    const availability = readiness(visible);
    const view = $('account-view').value;
    const compact = view === 'Compact';
    const list = $('profiles-list');
    const summary = $('profiles-summary');
    const focused = document.activeElement?.dataset.account;
    const scroll = list.scrollTop;
    $('profile-count').textContent = 'Total ' + this.hub.data.profiles.length;
    $('sort-direction').textContent = this.descending ? '↓' : '↑';
    $('sort-direction').disabled = $('sort').value === 'manual';
    $('sort-direction').setAttribute('aria-label', this.descending ? 'Sort descending' : 'Sort ascending');
    const cards = rows.map((row) => {
      const week = left(row.weeklyLimitUsedPercent), session = left(row.shortLimitUsedPercent);
      const provider = providerName(row.provider);
      const plan = row.plan || '—';
      const subtitle = view === 'Usage First' ? 'Week ' + limitText(week) + ' · Session ' + limitText(session) :
        provider + ' · ' + (view === 'Plan Chips' ? '[' + plan + ']' : plan);
      const info = '<span class="identity">' + icon(row.provider) + '<span class="profile-copy"><strong class="profile-name" title="' +
        esc(row.name) + '">' + esc(row.name) + '</strong><small title="' + esc(subtitle) + '">' +
        esc(subtitle + (row.hidden ? ' · Hidden' : '')) + '</small></span>' + stateTag(row) + '</span>';
      const quotaMissing = row.state === 'ready' && week == null && session == null && row.lastUsageError;
      const grokQuota = row.grokUsage;
      const usage = grokQuota ? meter(grokQuota.period === 'monthly' ? 'Monthly usage left' : 'Weekly usage left',left(grokQuota.used)) :
        quotaMissing ? '<small class="profile-note">' + esc(row.lastUsageError) + '</small>' :
        view === 'Plan Chips' && row.state !== 'ready' ? '' : meter('Weekly usage left',week) +
        (compact || view === 'Identity' ? '' : meter('5h session left',session));
      const stateText = {login:'Login required',error:'Refresh error',not_ready:'Not ready',checking:'Verifying Codex reset'}[row.state];
      const cooldown = stateText ? '<span class="account-cooldown ' + row.state + '">' +
        esc(stateText + (row.countdown ? ' · ready in ' + row.countdown : '')) + '</span>' : '';
      const identity = view === 'Identity' && row.identity ? '<small class="profile-note">' + esc(row.identity) + '</small>' : '';
      return '<button class="profile ' + (compact ? 'compact' : '') + '" data-account="' + esc(row.id) +
        '" aria-pressed="' + (this.selected === row.id) + '">' + info + identity + usage + cooldown + '</button>';
    });
    summary.innerHTML = '<button class="profile" data-account="all" aria-pressed="' + (this.selected === 'all') +
      '"><span class="between"><strong>All visible accounts</strong><span class="state ready">' + availability.text +
      '</span></span><small class="profile-note">' + esc(availability.description) + '</small>' +
      '<progress max="100" value="' + (visible.length ? 100*availability.ready/visible.length : 0) +
      '" aria-label="Ready accounts"></progress></button>';
    list.innerHTML = cards.join('') || '<p class="caption">No matching profiles.</p>';
    list.scrollTop = scroll;
    if (focused != null) {
      const button = list.querySelector('[data-account="' + CSS.escape(focused) + '"]') || summary.querySelector('button');
      button.focus({preventScroll:true});
    }
  }

  renderCalendar() {
    const profiles = this.dashboardProfiles();
    const history = this.history(profiles);
    const pool = totals(history);
    const sum = totals(history.filter((row) => row.day.startsWith(monthKey(today()))));
    const startThisMonth = monthStart(today());
    const monthDays = new Date(startThisMonth.getFullYear(),startThisMonth.getMonth()+1,0).getDate();
    const monthResets = [...markersFor(profiles,startThisMonth,monthDays).values()]
      .reduce((count,items) => count + items.length,0);
    $('account-metrics').innerHTML = metrics([
      ['Month tokens', amount(sum.tokens), plural(sum.accounts,'account') + ' · ' + plural(sum.records,'record')],
      ['Month active', time(sum.minutes), 'Provider minutes where exposed'],
      ['Pool tokens', amount(pool.tokens), plural(pool.accounts,'account') + ' · ' + plural(pool.records,'record')],
      ['Reset markers', monthResets, 'This month']
    ], 'calendar-summary');
    const week = this.mode === 'week';
    const anchor = week ? this.focusDay : this.month;
    const start = addDays(anchor, -anchor.getDay());
    const count = week ? 7 : 42;
    const markers = markersFor(profiles,start,count);
    const daily = new Map();
    for (const row of history) daily.set(row.day,(daily.get(row.day) || 0) + row.tokens);
    $('calendar-title').textContent = week ?
      dateText(start,{month:'short',day:'numeric'}) + ' – ' + dateText(addDays(start,6),{month:'short',day:'numeric',year:'numeric'}) :
      dateText(this.month,{month:'long',year:'numeric'});
    $('month-date').setAttribute('aria-pressed',!week);
    $('week-date').setAttribute('aria-pressed',week);
    $('calendar-days').classList.toggle('week-strip',week);
    const currentDay = localDay(today());
    const monthPrefix = monthKey(this.month);
    const output = [];
    for (let index = 0; index < count; index++) {
      const date = addDays(start, index);
      const key = localDay(date);
      const tokens = daily.get(key) || 0;
      const chips = markers.get(key) || [];
      const hint = tokens && !week ? '<small class="token-badge">' + amount(tokens) + ' tok</small>' : '';
      const weeklyTokens = week ? '<strong class="week-tokens">' + amount(tokens) +
        ' tok</strong><small class="week-caption">Tokens</small>' : '';
      const more = chips.length > 2 ? '<small class="more-resets">+' + (chips.length-2) + ' more</small>' : '';
      output.push('<button class="day ' + (key.startsWith(monthPrefix) ? '' : 'other') + '" data-date="' + key +
        '" aria-current="' + (key === currentDay ? 'date' : 'false') + '" aria-label="' +
        esc(dateText(date, { dateStyle:'full' }) + (tokens ? ', ' + amount(tokens) + ' tokens' : '') +
          (chips.length ? ', ' + plural(chips.length,'reset') : '')) +
        '"><span class="day-no">' + date.getDate() + hint + '</span>' +
        weeklyTokens + chips.slice(0,2).map((row) => '<small class="reset-chip" title="' +
          esc(row.profile.name + ' ' + (row.period || 'weekly') + ' reset') + '">● ' +
          esc(row.chip || row.profile.chip || row.profile.name + ' reset') +
          '</small>').join('') + more + '</button>');
    }
    $('calendar-days').innerHTML = output.join('');
  }

  dayDetail(day) {
    const profiles = this.dashboardProfiles();
    const names = new Map(profiles.map((row) => [row.id,row]));
    const entries = this.history(profiles).filter((row) => row.day === day);
    const summary = totals(entries);
    const grouped = new Map();
    for (const item of entries) grouped.set(item.profileId,(grouped.get(item.profileId) || 0) + item.tokens);
    const used = [...grouped].sort((a,b) => b[1]-a[1]);
    const peak = used[0]?.[1] || 1;
    const usage = !used.length ? '<p class="caption">No usage recorded for this day.</p>' :
      '<h3 class="group-label">Usage by account</h3>' + used.map(([id,tokens]) =>
        '<div class="day-usage"><div class="between">' + label(names.get(id).provider,names.get(id).name) +
        '<strong>' + amount(tokens) + '</strong></div><progress class="accent-progress" max="' + peak +
        '" value="' + tokens + '" aria-label="Tokens recorded"></progress></div>').join('');
    const markers = markersFor(profiles,dateFromDay(day),1).get(day) || [];
    const resets = markers.sort((a,b) => a.time-b.time).map((row) =>
      '<div class="card reset-detail between"><div class="identity">' + icon(row.profile.provider) + '<div><strong>' +
      esc(row.profile.name + ' · ' + (row.period || 'weekly') + ' limit reset') + '</strong><small>' +
      esc(dateText(row.time,{weekday:'long',month:'short',day:'numeric',hour:'numeric',minute:'2-digit',timeZoneName:'short'})) +
      '</small></div></div><div><strong>' + (row.time <= new Date() ? 'Already reset' : 'In ' + countdown(row.time)) +
      '</strong><small>' + (row.estimated ? 'Estimated' : row.source || 'Reported by provider') + '</small></div></div>').join('');
    this.showDialog(dateText(dateFromDay(day),{dateStyle:'full'}),
      '<p class="caption">' + amount(summary.tokens) + ' tokens · ' + plural(summary.accounts,'account') + '</p>' +
      (resets ? '<h3 class="group-label">Limit resets</h3>' + resets : '') + usage);
  }

  renderDetail() {
    const profile = this.profile();
    const demo = this.hub.data.demo;
    const detail = $('account-detail');
    for (const key of ['edit-account','rename-account','remove-account']) $(key).disabled = !profile || demo;
    $('add-account').disabled = demo;
    $('refresh-detail').setAttribute('aria-disabled', demo || Boolean(this.refreshing) || !this.hub.data.profiles.length);
    const profiles = profile ? [profile] : this.dashboardProfiles();
    const history = this.history(profiles);
    const all = totals(history);
    const month = totals(history.filter((row) => row.day.startsWith(monthKey(today()))));
    const credits = profile ? profile.resetCreditsAvailable || '—' :
      profiles.reduce((sum,row) => sum + (Number(row.resetCreditsAvailable) || 0),0);
    const tiles = metrics([['Month tokens',amount(month.tokens)],['Month active',time(month.minutes)],
      ['Usage records',month.records],['Resets available',credits]], 'detail-metrics');
    const property = (caption,value) => '<dt>' + caption + '</dt><dd title="' + esc(value || '—') + '">' +
      esc(value || '—') + '</dd>';
    const facts = (values) => '<dl class="card account-facts">' + values.map(([key,value]) =>
      property(key,value)).join('') + '</dl>';
    if (!profile) {
      const availability = readiness(profiles);
      const limit = (field) => {
        const values = profiles.map((row) => left(row[field])).filter((value) => value !== null);
        return values.length ? Math.round(values.reduce((sum,value) => sum+value,0)) +
          '% / ' + values.length * 100 + '%' : '—';
      };
      detail.innerHTML = '<div class="between account-heading"><div class="identity">' +
        '<span class="all-avatar">ALL</span><div><h2>All visible accounts</h2><small>Pooled dashboard stats</small></div></div>' +
        '<span class="state ' + (availability.ready === profiles.length && profiles.length ? 'ready' : 'checking') + '">' +
        availability.text + '</span></div>' + tiles + facts([
          ['Account',plural(profiles.length,'profile')],['Plan',availability.description],['Capability',amount(all.tokens) + ' pooled'],
          ['Desktop','—'],['Weekly left',limit('weeklyLimitUsedPercent')],['Weekly reset',(all.minutes ? time(all.minutes) : '0m') + ' active'],
          ['Session left',limit('shortLimitUsedPercent')],['Session reset',plural(all.records,'history record')],
          ['Path','Visible profile history']
        ]) + (profiles.length ? '' : '<p class="caption">Add a provider profile to link your first account.</p>');
      return;
    }

    const key = profile.provider;
    const desktopOnly = key === 'claude' && profile.claudeProfileType === 'desktop';
    const grok = profile.grokLogin;
    const desktop = grok ? grok.desktop ? 'Login saved' : 'No login saved' :
      profile.active ? 'In use' : desktopOnly ? 'Desktop profile' : '—';
    // Same rows for every provider, as in the Qt app. Grok's allowance arrives in the weekly
    // fields (monthly on some plans); it has no session window, so those rows read "—".
    const period = {monthly:'Monthly',weekly:'Weekly'}[profile.resetPeriod] ||
      (profile.grokUsage?.period === 'monthly' ? 'Monthly' : profile.resetPeriod ? 'Window' : 'Weekly');
    const metadata = facts([
      ['Account',profile.accountEmail || profile.accountName],['Plan',profile.plan],['Capability',profile.capability],
      ['Desktop',desktop],
      [period + ' left',limitText(left(profile.weeklyLimitUsedPercent))],
      [period + ' reset',countdown(profile.weeklyResetEstimateUtc || profile.weeklyLimitResetUtc)],
      ['Session left',limitText(left(profile.shortLimitUsedPercent))],['Session reset',countdown(profile.shortLimitResetUtc)],
      ...claudeFacts(profile.claudeUsage),
      ['Path',profile.codexHome]
    ]);
    const active = document.activeElement;
    const focusedAction = active?.closest('.account-action-panel')?.dataset.profileId === profile.id ?
      active.dataset.action || (active.closest('#account-online-menu') ? 'online' : null) : null;
    detail.innerHTML = '<div class="between account-heading"><div class="identity">' + icon(key) +
      '<div class="profile-copy"><h2 class="profile-name">' + esc(profile.name) + '</h2><small>' +
      esc(providerName(key) + ' · ' + (profile.plan || '—')) + '</small></div></div>' + stateTag(profile) +
      '</div>' + tiles + metadata + this.renderActions(profile,desktopOnly) +
      (grok?.differentAccounts ? '<p class="caption account-warning">CLI and Desktop have different accounts signed in.</p>' : '') +
      (profile.lastLimitsError || profile.lastUsageError ? '<p class="caption account-warning">' +
        esc(profile.lastLimitsError || profile.lastUsageError) + '</p>' : '');
    if (focusedAction) {
      detail.querySelector('[data-action="' + CSS.escape(focusedAction) + '"]')?.focus({preventScroll:true});
    }
  }

  renderActions(profile, desktopOnly) {
    const links = profile.onlineLinks ?? [];
    const supported = new Set(desktopOnly ? claudeDesktopActions : providerActions[profile.provider] || ['refresh','home']);
    if (links.length) supported.add('online');
    const rawCredits = String(profile.resetCreditsAvailable ?? '').trim();
    const resetAvailable = /^\d+$/.test(rawCredits) && Number(rawCredits) > 0;
    const button = ([name,text,style = 'ghost']) => {
      if (name === 'online') {
        return '<button id="account-online" data-action="online" class="success" type="button" ' +
          'popovertarget="account-online-menu" aria-haspopup="menu" aria-controls="account-online-menu" ' +
          'aria-expanded="false">Online</button>';
      }
      let disabled = false, tooltip = '';
      if (name === 'use_reset') {
        style = resetAvailable ? 'success' : 'dim';
        disabled = !resetAvailable;
        tooltip = resetAvailable ? 'A reset credit is available — use it to reset the 5h limit.' :
          'No reset credit available on this account yet.';
      } else if (name === 'cli' && desktopOnly) {
        disabled = true;
        tooltip = claudeCliTooltip;
      }
      return '<button type="button" data-action="' + name + '" class="' + style + '"' +
        (disabled ? ' disabled' : this[this.lane(name)] || this.hub.data.demo ? ' aria-disabled="true"' : '') +
        (tooltip ? ' title="' + esc(tooltip) + '" aria-description="' + esc(tooltip) + '"' : '') + '>' + text + '</button>';
    };
    const groups = accountActionGroups.map(([title,specs]) => {
      const actions = specs.filter(([name]) => supported.has(name));
      if (!actions.length) return '';
      const columns = actions.length === 4 ? 2 : Math.min(actions.length,3);
      return '<section class="account-group"><h3 class="group-label">' + esc(title) +
        '</h3><div class="account-actions" data-columns="' + columns + '">' + actions.map(button).join('') +
        '</div></section>';
    }).join('');
    const menu = links.length ? '<div id="account-online-menu" popover="auto" role="menu" aria-labelledby="account-online">' +
      links.map(({key,label},index) => '<button type="button" data-account-link="' + esc(key) +
        '" role="menuitem" tabindex="-1"' + (index === 0 ? ' autofocus' : '') + '>' + esc(label) + '</button>').join('') +
      '</div>' : '';
    return '<div class="account-action-panel" data-profile-id="' + esc(profile.id) + '"' +
      (this.acting ? ' data-busy' : '') + '>' + groups + menu + '</div>';
  }

  onlineMenuKeys(event) {
    const trigger = $('account-online');
    const menu = $('account-online-menu');
    if (!menu) return;
    const { key, target } = event;
    const items = [...menu.querySelectorAll('[role="menuitem"]')];
    if (target === trigger && ['ArrowDown','ArrowUp'].includes(key)) {
      event.preventDefault();
      if (!menu.matches(':popover-open')) menu.showPopover({source:trigger});
      items[key === 'ArrowUp' ? items.length - 1 : 0].focus();
      return;
    }
    const current = items.indexOf(target);
    if (current === -1) return;
    if (key === 'Tab') {
      menu.hidePopover();
      trigger.focus({preventScroll:true});
      return;
    }
    const next = {ArrowDown:(current + 1) % items.length, ArrowUp:(current + items.length - 1) % items.length,
      Home:0, End:items.length - 1}[key];
    if (next !== undefined) {
      event.preventDefault();
      items[next].focus();
    }
  }

  async openAccountLink(key) {
    const profile = this.profile();
    if (!profile || this.hub.data.demo) return;
    try {
      const result = await this.hub.request('open-account-link',{id:profile.id,key});
      this.appendLog([result.message]);
      this.hub.notice(result.message,!result.ok);
    } catch (error) {
      this.appendLog([error.message]);
      this.hub.notice(error.message,true);
    }
  }

  renderLog() {
    const host = $('activity-log');
    if (!host.childElementCount) host.innerHTML = '<small>No activity yet.</small>';
  }

  appendLog(lines) {
    const stamp = new Date().toLocaleTimeString(undefined,{hour12:false});
    const host = $('activity-log');
    const scroll = host.scrollTop;
    const height = host.scrollHeight;
    host.querySelector('small')?.remove();
    for (const line of lines) {
      const entry = document.createElement('p');
      const clock = document.createElement('time');
      clock.textContent = '[' + stamp + '] ';
      entry.append(clock, String(line).replace(/\r?\n/g,'\n           '));
      host.prepend(entry);
    }
    const growth = host.scrollHeight - height;
    while (host.childElementCount > 60) host.lastElementChild.remove();
    host.scrollTop = scroll > 4 ? scroll + growth : 0;
  }

  render() {
    this.initializeView();
    if (this.selected !== 'all' && !this.visible().some((row) => row.id === this.selected)) this.selected = 'all';
    this.renderList();
    this.renderCalendar();
    this.renderDetail();
    this.renderLog();
  }

  editor(profile = null, rename = false) {
    if (this.hub.data.demo || this.saving) return;
    const form = $('profile-form'), fields = form.elements;
    this.editing = profile;
    this.renaming = rename;
    form.reset();
    fields.name.value = profile?.name || '';
    fields.provider.value = profile?.provider === 'cursor' ? 'grok' : profile?.provider || 'codex';
    fields.workspace.value = profile?.workspace || '';
    fields.codexHome.value = profile?.codexHome || '';
    fields.claudeProfileType.value = profile?.claudeProfileType || 'code';
    fields.hidden.checked = Boolean(profile?.hidden);
    $('profile-title').textContent = rename ? 'Rename account' : profile ? 'Edit account' : 'Link an account';
    $('profile-providers').hidden = Boolean(profile);
    $('profile-providers').innerHTML = Object.entries(linkProviders).map(([id,[name,detail]]) =>
      '<button type="button" data-provider-choice="' + id + '" aria-pressed="' + (id === fields.provider.value) + '">' +
      label(id,name) + '<small>' + esc(detail) + '</small></button>').join('');
    $('profile-advanced').open = Boolean(profile);
    this.updateLinkFields();
    $('profile-dialog').showModal();
    if (profile) fields.name.focus();
    else $('profile-providers').querySelector('[aria-pressed="true"]').focus();
    if (rename) fields.name.select();
  }

  suggestedName(provider) {
    const title = linkProviders[provider][0];
    const names = new Set(this.hub.data.profiles.map((row) => row.name.toLowerCase()));
    let name = title;
    for (let suffix = 2; names.has(name.toLowerCase()); suffix += 1) name = title + ' ' + suffix;
    return name;
  }

  updateLinkFields() {
    const fields = $('profile-form').elements;
    const key = fields.provider.value;
    const editing = Boolean(this.editing);
    const desktopOnly = key === 'claude' && fields.claudeProfileType.value === 'desktop';
    const canLinkFolder = key !== 'antigravity' && !desktopOnly;
    $('profile-existing-option').hidden = !canLinkFolder;
    if (!canLinkFolder) fields.connection.value = 'new';
    const existing = !editing && fields.connection.value === 'existing';
    const version = this.linkLookup = (this.linkLookup || 0) + 1;
    $('profile-error').hidden = true;
    $('profile-connection').hidden = editing;
    $('claude-profile-type').hidden = key !== 'claude' || this.renaming;
    $('grok-sign-in').hidden = key !== 'grok' || editing || existing;
    $('profile-advanced').hidden = this.renaming;
    $('profile-existing').hidden = this.renaming || !(editing || existing);
    $('profile-detected').hidden = true;
    $('profile-discovery').hidden = !existing;
    $('profile-hint').hidden = editing;
    $('profile-hint').textContent = existing ? 'Link a saved folder without opening the provider or signing in again.' :
      desktopOnly ? 'Claude Desktop will restart so you can sign in.' : linkProviders[key][2];
    fields.name.required = editing;
    fields.name.placeholder = this.suggestedName(key);
    fields.codexHome.required = existing;
    if (!editing) fields.codexHome.value = '';
    fields.savedHome.replaceChildren();
    $('profile-submit').textContent = editing ? 'Save changes' : existing ? 'Link profile' : 'Link and sign in';
    $('profile-later').hidden = editing || existing;
    if (existing) this.findLinkOptions(key, fields.claudeProfileType.value, version);
  }

  async findLinkOptions(provider, claudeProfileType, version) {
    const discovery = $('profile-discovery');
    discovery.textContent = 'Looking for saved profiles…';
    try {
      const result = await this.hub.request('link-options',{provider,claudeProfileType});
      if (version !== this.linkLookup) return;
      if (!result.profiles.length) {
        discovery.textContent = 'No unlinked profiles found. Browse to choose a folder.';
        return;
      }
      const select = $('profile-form').elements.savedHome;
      select.append(new Option('Choose a saved profile',''));
      for (const row of result.profiles) {
        const option = new Option(row.name,row.path);
        option.title = row.path;
        select.append(option);
      }
      $('profile-detected').hidden = false;
      discovery.hidden = true;
    } catch {
      if (version === this.linkLookup) discovery.textContent = 'Could not look for saved profiles. Browse to choose a folder.';
    }
  }

  async save(startSignIn) {
    if (this.saving) return;
    const form = $('profile-form'), fields = form.elements;
    const editing = this.editing;
    const connection = editing ? undefined : fields.connection.value;
    const provider = fields.provider.value;
    const signIn = startSignIn && connection === 'new';
    const name = fields.name.value.trim() || this.suggestedName(provider);
    const desktopOnly = provider === 'claude' && fields.claudeProfileType.value === 'desktop';
    this.saving = true;
    const dialog = $('profile-dialog');
    const controls = [...form.querySelectorAll('button,input,select')];
    for (const control of controls) control.disabled = true;
    dialog.oncancel = (event) => event.preventDefault();
    $('profile-error').hidden = true;
    try {
      if (signIn && desktopOnly) {
        const result = await window.hub.confirm({title:'Start Claude Desktop sign-in',
          message:'Claude Desktop will restart so you can sign in with the account you want to link.',accept:'Restart and sign in'});
        if (!result.confirmed) return;
      }
      if (signIn && this.acting) throw new Error('Wait for the current account action to finish, then try again.');
      const result = await this.hub.request('save-profile', {
        id: editing?.id, name, provider, hidden: fields.hidden.checked,
        workspace: fields.workspace.value, codexHome: fields.codexHome.value, claudeProfileType: fields.claudeProfileType.value,
        connection
      });
      dialog.close();
      this.appendLog([(editing ? 'Updated ' : 'Linked ') + name + '.']);
      this.selected = result.id;
      await this.hub.reload({scan:false});
      this.hub.notice(result.message);
      if (signIn) {
        const row = this.hub.data.profiles.find((profile) => profile.id === result.id);
        const grokCli = provider === 'grok' && fields.grokClient.value === 'cli';
        const desktop = provider === 'grok' && !grokCli;
        const action = desktopOnly ? 'desktop_login' : desktop ? 'desktop' : 'login';
        if (await this.run(action,false,false,row)) {
          this.hub.notice(desktopOnly ? 'Finish signing in to Claude Desktop. The Hub will check for the new login.' :
            'Finish signing in, then use Refresh on the linked account.');
        }
      }
    } catch (error) {
      if (dialog.open) {
        $('profile-error').textContent = error.message;
        $('profile-error').hidden = false;
      } else this.hub.notice(error.message,true);
    } finally {
      for (const control of controls) control.disabled = false;
      dialog.oncancel = null;
      this.saving = false;
    }
  }

  async unlink() {
    const row = this.profile();
    if (!row || this.hub.data.demo) return;
    const confirmation = await window.hub.confirm({ title: 'Unlink account',
      message: 'Unlink ' + row.name + ' from the Hub? Its provider login and files will stay on this computer.', accept: 'Unlink' });
    if (!confirmation.confirmed) return;
    await this.hub.request('remove-profile', { id: row.id });
    this.appendLog(['Unlinked ' + row.name + '.']);
    this.selected = 'all';
    await this.hub.reload();
    this.hub.notice('Account unlinked.');
  }

  /**
   * Refreshes and other account actions run in separate lanes, as in the Python app: a refresh never
   * locks Open Desktop, sign-in and the rest, and an action never stops the refresh checks.
   */
  get working() { return Boolean(this.refreshing || this.acting); }
  lane(key) { return key === 'refresh' ? 'refreshing' : 'acting'; }

  /** Re-read Codex accounts whose reset is waiting for its one-minute confirmation (Python does this every tick). */
  async verifyRollovers() {
    if (this.refreshing || this.hub.data.demo) return false;
    const now = Date.now();
    const due = this.hub.data.profiles.filter((row) => row.provider === 'codex' && row.rolloverDueUtc &&
      !(Date.parse(row.rolloverDueUtc) > now));
    if (!due.length) return false;
    this.refreshing = true;
    $('refresh-all').disabled = true;
    this.appendLog(['Verifying Codex limit reset: ' + due.map((row) => row.name).join(', ')]);
    try {
      for (const row of due) {
        const response = await this.hub.request('action',{id:row.id,action:'refresh'});
        this.appendLog(response.results.map((item) => item.message));
      }
      await this.hub.reload({scan:false});
    } catch (error) {
      this.appendLog([error.message]);
    } finally {
      this.refreshing = false;
      await window.hub.trayActionComplete('refresh');
      $('refresh-all').disabled = this.hub.data.demo;
      this.renderDetail();
    }
    return true;
  }

  async run(key, all = false, includeHidden = all, row = this.profile()) {
    const lane = this.lane(key);
    if ((!row && !all) || this.hub.data.demo || this[lane]) return;
    if (['use_reset','restore','logout'].includes(key)) {
      const messages = { use_reset:'Redeem one live Codex reset credit for this account?', restore:'Restore the saved default Codex login?', logout:'Sign this account out of the provider?' };
      const result = await window.hub.confirm({ title:'Confirm account action', message:messages[key], accept:'Continue' });
      if (!result.confirmed || this[lane]) return;
    }
    this[lane] = true;
    if (lane === 'refreshing') $('refresh-all').disabled = true;
    this.renderDetail();
    const started = new Date().toISOString();
    const message = key === 'refresh' ? all ? 'Refreshing all accounts…' : 'Refreshing ' + row.name + '…' :
      key === 'desktop' && row?.provider === 'codex' ? 'Switching Codex Desktop…' : 'Running provider action…';
    if (all || key !== 'refresh') this.appendLog([message]);
    this.hub.notice(message);
    try {
      const response = await this.hub.request('action', { id: all ? undefined : row.id, action:key, includeHidden });
      const lines = response.results.map((item) => item.message);
      await this.hub.reload({ scan: key === 'refresh' || key === 'use_reset' });
      if (key === 'refresh') this.appendLog(['Refresh complete.']);
      const failed = response.results.some((item) => !item.ok);
      this.hub.notice(failed ? 'A provider reported a problem. See the activity log.' :
        all ? 'Account refresh finished.' : lines[0] || 'Done.', failed);
      if (!all && (failed || ['status','doctor','dry_run'].includes(key))) {
        this.showDialog(failed ? 'Provider action' : 'Provider details', '<p class="log">' + esc(lines.join('\n')) + '</p>');
      }
      if (!failed && key === 'desktop_login') {
        this.watchDesktopLogin(row.id,started);
      }
      return !failed;
    } catch (error) {
      this.appendLog([error.message]);
      this.hub.notice('The account action failed. See the activity log.',true);
    } finally {
      this[lane] = false;
      await window.hub.trayActionComplete(key === 'refresh' ? 'refresh' : 'action');
      $('refresh-all').disabled = this.hub.data.demo || Boolean(this.refreshing);
      this.renderDetail();
    }
  }

  watchDesktopLogin(id,since) {
    clearTimeout(this.captureTimer);
    const expires = Date.now() + 10*60_000;
    let lastMessage = '';
    const poll = async () => {
      if (Date.now() >= expires) {
        this.appendLog(['Timed out waiting for Claude Desktop login.']);
        return;
      }
      if (!this.acting) {
        try {
          const outcome = await this.hub.request('desktop-capture',{id,since});
          if (outcome.message && outcome.message !== lastMessage) {
            lastMessage = outcome.message;
            this.appendLog([lastMessage]);
          }
          if (outcome.done) {
            await this.hub.reload();
            const account = this.hub.data.profiles.find((row) => row.id === id);
            window.hub.notify({key:'desktop-login:' + id, title:'Claude Desktop signed in', kind:'success',
              message:outcome.message || 'The Desktop sign-in was captured for this account.',
              accountName:account?.name, provider:'claude', providerLabel:'Claude Code', profileId:id,
              valueText:linkedLeft(account), meta:'Ready to use', status:'Linked'});
            return;
          }
        } catch (error) {
          this.appendLog([error.message]);
          return;
        }
      }
      this.captureTimer = setTimeout(poll,3_000);
    };
    this.captureTimer = setTimeout(poll,3_000);
  }

  best() {
    const rows = this.visible().filter((row) => row.state === 'ready' && !row.hidden &&
      (left(row.shortLimitUsedPercent) !== null || left(row.weeklyLimitUsedPercent) !== null));
    rows.sort((a,b) => (left(b.shortLimitUsedPercent) ?? -1) - (left(a.shortLimitUsedPercent) ?? -1) ||
      (left(b.weeklyLimitUsedPercent) ?? -1) - (left(a.weeklyLimitUsedPercent) ?? -1));
    const first = rows[0];
    if (first) {
      this.selected = first.id;
      this.render();
      const launch = this.hub.data.demo ? '' : '<div class="toolbar section">' +
        action('desktop',first.provider === 'codex' ? 'Switch desktop' : 'Open desktop','primary') +
        action('cli','Open CLI') + '</div>';
      this.showDialog('Best next account','<div class="identity">' + icon(first.provider) +
        '<div><h3>' + esc(first.name) + '</h3><small>' + esc(providerName(first.provider)) +
        '</small></div></div>' + meter('Session left',left(first.shortLimitUsedPercent)) +
        meter('Weekly usage left',left(first.weeklyLimitUsedPercent)) + launch);
    }
    this.hub.notice(first ? 'Best next account: ' + first.name : 'No ready accounts with saved readings.');
  }

  showDialog(title, body) {
    $('dialog-title').textContent = title;
    $('dialog-body').innerHTML = body;
    $('detail-dialog').showModal();
  }
}

/** Usage left on the tighter window, as the card's big value ("—" before the first reading). */
function linkedLeft(account) {
  const known = [left(account?.weeklyLimitUsedPercent), left(account?.shortLimitUsedPercent)].filter((value) => Number.isFinite(value));
  return known.length ? Math.round(Math.min(...known)) + '%' : '—';
}
