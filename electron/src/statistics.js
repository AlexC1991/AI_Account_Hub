import { $, esc, providerName, providers, icon, label, external, amount, time, meter, left, dateText,
  localDay, dailyLabel, metrics, table, empty, csv } from './view.js';
import { frame, plots, section, colors, options } from './charts.js';
import { sessionView, cacheView } from './sessions.js';
import { limitView } from './limits.js';
import { communityView } from './community.js';
import { agentView } from './agents.js';
import { behaviourView } from './behaviour.js';
import { chartPair, focusChart, summaryTiles, modelSummary, recentWork, densityPanel, headToHead,
  variantGroups, baseKey, reasoningRank, paintSwatches } from './qtstats.js';

const pages = {
  overview: ['Overview','Usage, active accounts and model activity'],
  behaviour: ['Behaviour','Whether models do the work they report, as context fills, over time and across sessions'],
  agents: ['Agents','Work done by the main agent and by subagents'],
  limits: ['Limits','Remaining allowance and observed quota use'],
  models: ['Models','Daily model usage and reasoning settings'],
  sessions: ['Sessions','Model switches and work by model in each session'],
  productivity: ['Tasks','Observed work and recorded activity'],
  context: ['Cache & Context','Recorded input reuse and compaction events'],
  compare: ['Compare','Compare models or reasoning settings against a baseline'],
  community: ['Community','Anonymous results from published groups']
};
const activities = {
  completions: ['Turns with a finish signal', (task) => Number(task.status === 'completed')],
  minutes: ['Recorded active minutes', (task) => (task.durationMs || 0)/60_000],
  tests: ['Test commands', (task) => task.tests || 0],
  commands: ['Commands', (task) => task.commands || 0],
  edits: ['Edits', (task) => task.edits || 0],
  files: ['File touches per task', (task) => task.filesChanged || 0]
};
const effortOrder = ['none','minimal','low','medium','high','xhigh','max','ultra'];
const num = (value) => Number(value) || 0;
const sum = (rows, get) => rows.reduce((total,row) => total + get(row), 0);
const toMinutes = (value) => (value || 0)/60_000;
const shortMinutes = (value) => value.toFixed(value >= 100 ? 0 : 1) + 'm';
const why = {};
const unknownCodexModel = 'codex-account-total';
const modelKey = (row) => row.provider + '|' + row.modelId;
const exactTokens = new Intl.NumberFormat().format;

function quantile(sorted, fraction) {
  if (!sorted.length) return 0;
  const position = (sorted.length-1) * fraction;
  const lower = Math.floor(position);
  return sorted[lower] + (sorted[Math.ceil(position)] - sorted[lower]) * (position-lower);
}
function grouped(rows, key) {
  const result = new Map();
  for (const row of rows) {
    const bucket = key(row);
    if (!result.has(bucket)) result.set(bucket, []);
    result.get(bucket).push(row);
  }
  return result;
}
function rangeDays(length) {
  const end = new Date();
  return Array.from({ length }, (_,index) =>
    localDay(new Date(end.getFullYear(),end.getMonth(),end.getDate() + index + 1 - length)));
}
const legend = (series) => '<div class="legend">' + series.map((row) =>
  '<span class="legend-item" data-color="' + colors.indexOf(row.color) + '">' + esc(row.label) + '</span>').join('') + '</div>';

export class Statistics {
  constructor(hub) {
    this.hub = hub;
    this.page = 'overview';
    this.scope = 'all';
    this.days = 30;
    this.effortModel = '';
    this.modelFilter = 'all';
    this.includeInferred = true;
    this.product = 'codex';
    this.agentProvider = 'all';
    this.aggregation = 'combined';
    this.qtModel = 'all';
    this.qtReasoning = 'all';
    this.qtSort = 'usage';
    this.bottomView = 'comparison';
    this.compareMode = 'models';
    this.activeMetric = 'completions';
    this.communityMetric = 'tokensPerTask';
    this.communityProvider = 'all';
    this.snapshot = null;
    this.snapshotDays = 0;
    this.loading = false;
    this.rescan = false;
    this.community = null;
    this.sessionSwitches = false;
    this.sessionViews = new Map();
    this.sessionErrors = new Map();
    this.sessionSerial = 0;
    this.detailsDirty = true;
    this.cleanup = [];
    this.communityGeneration = 0;
    this.exportRows = [];
    for (const button of document.querySelectorAll('[data-page]')) {
      button.onclick = () => {
        this.page = button.dataset.page;
        this.render();
        this.loadActive();
      };
    }
    $('scope').onchange = () => {
      this.scope = $('scope').value;
      this.product = 'codex';
      this.modelFilter = 'all';
      this.roster = null;
      this.render();
      this.loadSessions();
    };
    $('aggregation').onchange = () => {
      this.aggregation = $('aggregation').value;
      this.render();
    };
    $('range').onchange = () => {
      this.days = Number($('range').value);
      this.community = null;
      this.render();
      this.loadActive();
    };
    $('refresh-stats').onclick = () => this.page === 'community' ? this.loadCommunity(true) :
      this.usesSessions() ? this.loadSessions(true) : this.hub.reload();
    $('export-csv').onclick = () => this.export('csv');
    $('export-png').onclick = () => this.export('png');
    $('stats-body').onchange = (event) => {
      const key = event.target.dataset.control;
      if (key === 'includeInferred' || key === 'sessionSwitches') this[key] = event.target.checked;
      else if (key === 'variants') {
        this.roster = [...event.target.selectedOptions].slice(0,4).map((item) => item.value);
      } else if (key) this[key] = event.target.value;
      if (key === 'compareMode' || key === 'compareModel') this.roster = null;
      this.render();
      if (key === 'sessionSwitches') this.loadSessions();
    };
    $('stats-body').onsubmit = (event) => {
      const form = event.target.closest('[data-plan-form]');
      if (!form) return;
      event.preventDefault();
      const data = new FormData(form);
      this.changePlan({id:form.dataset.planForm,day:data.get('day'),plan:data.get('plan')});
    };
    $('stats-body').onclick = (event) => {
      const removePlan = event.target.closest('[data-plan-remove]');
      if (removePlan) {
        this.changePlan({id:removePlan.dataset.planAccount,day:removePlan.dataset.planRemove,remove:true});
        return;
      }
      const focusButton = event.target.closest('[data-focus]');
      if (focusButton) {
        focusChart(this, focusButton.dataset.focus);
        return;
      }
      const destination = event.target.closest('[data-overview-page]')?.dataset.overviewPage;
      if (destination) {
        document.querySelector('[data-page="' + destination + '"]')?.click();
        return;
      }
      const refresh = event.target.closest('[data-refresh-quota]');
      if (refresh) {
        const account = this.accounts().find((row) => row.id === refresh.dataset.refreshQuota);
        if (!account || this.hub.accounts.refreshing) return;
        refresh.disabled = true;
        this.hub.accounts.run('refresh',false,false,account).finally(() => this.render());
        return;
      }
      const journal = event.target.closest('[data-task-id],[data-open-session]');
      if (journal) {
        if (journal.dataset.taskId) this.taskId = journal.dataset.taskId;
        else {
          this.sessionId = journal.dataset.openSession;
          this.page = 'sessions';
          this.render();
          this.loadSessions();
          return;
        }
        this.render();
        $('stats-body').querySelector('[data-task-id="' + CSS.escape(this.taskId) + '"]')?.focus({preventScroll:true});
        return;
      }
      const target = event.target.closest('[data-session-id],[data-limit-id]');
      if (!target) return;
      const field = target.hasAttribute('data-session-id') ? 'sessionId' : 'limitId';
      this[field] = target.dataset[field];
      this.render();
      const focus = field === 'sessionId' ? '[data-control="sessionId"]' :
        '[data-limit-id="' + CSS.escape(this.limitId) + '"]';
      $('stats-body').querySelector(focus)?.focus({preventScroll:true});
    };
  }

  async changePlan(request) {
    try {
      const result = await this.hub.request('plan-change',request);
      this.hub.data.planChanges = result.planChanges;
    } catch (error) {
      this.hub.toast?.(error.message);
    }
    this.render();
  }

  linked() { return this.hub.data.profiles.filter((row) => !row.hidden); }
  selected() { return this.linked().find((row) => row.id === this.scope); }
  accounts() {
    const profile = this.selected();
    if (profile) return [profile];
    return this.scope.startsWith('provider:') ? this.linked().filter((row) => row.provider === this.scope.slice(9)) : this.linked();
  }

  rebuildScope() {
    const select = $('scope');
    const rows = this.linked();
    if (this.scope !== 'all' && !rows.some((row) => row.id === this.scope || 'provider:' + row.provider === this.scope)) this.scope = 'all';
    select.replaceChildren(new Option('All linked accounts','all'));
    for (const [key, profiles] of grouped(rows,(row) => row.provider)) {
      const group = document.createElement('optgroup');
      group.label = providerName(key);
      group.append(new Option('All ' + providerName(key) + ' accounts','provider:' + key));
      for (const row of profiles) group.append(new Option(providerName(key) + ' · ' + row.name,row.id));
      select.append(group);
    }
    select.value = this.scope;
  }

  async load() {
    if (!this.hub.dataReady) return;
    if (this.loading) {
      this.rescan = true;
      this.render();
      return;
    }
    if (!this.linked().some((row) => this.hasSessions(row))) {
      this.snapshot = null;
      this.snapshotDays = 0;
      this.error = '';
      this.render();
      return;
    }
    const days = this.days;
    this.loading = true;
    this.detailsDirty = false;
    this.detailsDays = days;
    this.error = '';
    this.render();
    try {
      const snapshot = await this.hub.request('stats', { days });
      this.snapshot = snapshot;
      this.snapshotDays = days;
    } catch (error) {
      this.error = error.message;
    } finally {
      this.loading = false;
      const rescan = this.rescan;
      this.rescan = false;
      if (rescan) this.load();
      else this.render();
    }
  }

  async loadCommunity(force = false) {
    if (this.communityLoading && !force) return;
    const generation = ++this.communityGeneration;
    this.communityLoading = true;
    this.communityError = '';
    this.render();
    try {
      const data = await this.hub.request('community', { days:this.days });
      if (generation === this.communityGeneration) this.community = data;
    } catch (error) {
      if (generation === this.communityGeneration) this.communityError = error.message;
    } finally {
      if (generation === this.communityGeneration) {
        this.communityLoading = false;
        this.render();
      }
    }
  }

  usesSessions() { return ['sessions','context','agents'].includes(this.page); }
  /** Accounts whose local coding sessions feed the model and task statistics. */
  hasSessions(row) { return row.provider !== 'claude' || row.claudeProfileType !== 'desktop'; }

  loadActive() {
    if ($('statistics-page').hidden || !this.hub.dataReady) return;
    if (this.page === 'community') {
      if (!this.community) this.loadCommunity();
    } else if (this.usesSessions()) this.loadSessions(this.sessionsDirty);
    else if ((['models','productivity','compare','behaviour'].includes(this.page) || this.page === 'overview' &&
        this.accounts().some((row) => this.hasSessions(row))) &&
        (this.detailsDirty || (!this.currentSnapshot() && this.detailsDays !== this.days) ||
          (!this.currentSnapshot() && !this.loading && !this.error))) this.load();
  }

  accountsReloaded(scan) {
    if (scan) {
      this.detailsDirty = true;
      this.sessionsDirty = true;
    }
    this.render();
    this.loadActive();
  }

  sessionQuery() {
    return { days:this.days, scope:this.scope, switched:this.page === 'sessions' && this.sessionSwitches };
  }

  sessionViewKey() { return JSON.stringify(this.sessionQuery()); }
  get sessionsData() { return this.sessionViews.get(this.sessionViewKey()); }
  get sessionError() { return this.sessionErrors.get(this.sessionViewKey()) || ''; }
  get sessionLoading() { return Boolean(this.sessionRequest); }

  saveSessionView(key,data) {
    this.sessionViews.delete(key);
    this.sessionViews.set(key,data);
    if (this.sessionViews.size > 4) this.sessionViews.delete(this.sessionViews.keys().next().value);
  }

  acceptSessionProgress(message) {
    const request = this.sessionRequest;
    if (!request || request.id !== message.id) return;
    this.sessionProgress = message;
    if ($('statistics-page').hidden || !this.usesSessions() || this.sessionViewKey() !== request.key) return;
    if (message.snapshot && !this.sessionsData) {
      this.saveSessionView(request.key,{...message.snapshot,partial:true});
      this.render();
    } else this.updateSessionProgress();
  }

  sessionProgressText() {
    if (!this.sessionRequest) return '';
    if (this.sessionRequest.key !== this.sessionViewKey()) return 'Finishing the previous session scan…';
    const progress = this.sessionProgress;
    if (!progress || progress.phase === 'discover') return 'Finding local session logs…';
    if (progress.phase === 'summarize') return 'Calculating model and cache totals…';
    const files = exactTokens(progress.checked) + ' of ' + exactTokens(progress.total) + ' files checked';
    const bytes = progress.fileBytes >= 1048576 && progress.bytes ?
      ' · ' + Math.floor(progress.bytes / 1048576) + ' of ' + Math.ceil(progress.fileBytes / 1048576) + ' MB in the current file' : '';
    return files + bytes;
  }

  updateSessionProgress() {
    const message = this.sessionProgressText();
    $('stats-status').textContent = message;
    const progress = $('session-progress');
    if (progress) progress.textContent = message;
  }

  async loadSessions(force = false) {
    if (!this.usesSessions() || !this.hub.dataReady || $('statistics-page').hidden) return;
    const query = this.sessionQuery();
    const key = JSON.stringify(query);
    if (this.sessionRequest) {
      if (force && this.sessionRequest.key === key) this.sessionsDirty = true;
      return;
    }
    if (!force && !this.sessionsDirty && this.sessionsData && !this.sessionsData.partial) return;
    this.sessionsDirty = false;
    const id = ++this.sessionSerial;
    this.sessionRequest = {id,key};
    this.sessionProgress = null;
    this.sessionErrors.delete(key);
    this.render();
    try {
      const response = await this.hub.request('sessions',{...query,requestId:id});
      this.saveSessionView(key,response);
    } catch (error) {
      this.sessionErrors.set(key,error.message);
    } finally {
      this.sessionRequest = null;
      this.sessionProgress = null;
      if (this.usesSessions() && !$('statistics-page').hidden &&
          (this.sessionsDirty || key !== this.sessionViewKey())) this.loadSessions(this.sessionsDirty);
      this.render();
    }
  }

  profileControls(profile) {
    if (!profile) return '';
    if (profile.provider === 'codex') {
      return '<label class="toolbar">Product <select data-control="product">' +
        options([['codex','Codex'],['dots','Dots']],this.product) + '</select></label>';
    }
    return '';
  }

  productDetail(profile) {
    if (profile.provider === 'codex' && this.product === 'dots') return section('Dots usage','',
      '<div class="card"><p>The Hub has no separate Dots total. Tasks started in Codex or Work count toward the applicable allowance.</p>' +
      external('dots-usage','How OpenAI counts Dots usage') + '</div>',this.profileControls(profile));
    return '';
  }

  daysOf() { return rangeDays(this.days); }
  /** The Qt analytics view for the chosen account scope and aggregation, if the snapshot has one. */
  qtView() {
    const views = this.currentSnapshot()?.views;
    const scoped = views?.[this.scope] || views?.all;
    const view = scoped?.[this.aggregation] || scoped?.combined;
    return view && view.groups?.length ? {...view, mode:this.aggregation} : null;
  }
  currentSnapshot() { return this.snapshotDays >= this.days ? this.snapshot : null; }
  taskRows() {
    const ids = new Set(this.accounts().map((row) => row.analyticsId));
    const dates = new Set(this.daysOf());
    const sharedCodex = ['all','provider:codex'].includes(this.scope) && this.accounts().some((row) => row.provider === 'codex');
    return (this.currentSnapshot()?.tasks || []).filter((task) => dates.has(task.day) &&
      (ids.has(task.profileId) || task.profileIds?.some((value) => ids.has(value)) ||
        (sharedCodex && task.provider === 'codex' && task.accountAttribution === 'shared')));
  }

  modelRows() {
    const ids = new Set(this.accounts().map((row) => row.id));
    return (this.currentSnapshot()?.models || []).filter((row) =>
      (ids.has(row.profileId) || (['all','provider:codex'].includes(this.scope) && row.profileId === '__codex_shared__')));
  }

  recordedUsage(scope = this.accounts(), title = 'Saved usage by provider', summary = false) {
    const dates = this.daysOf();
    const wanted = new Set(dates);
    const accounts = new Map(scope.map((row) => [row.id,row]));
    const recorded = new Map();
    for (const row of this.hub.data.history) {
      if (!accounts.has(row.profileId) || !wanted.has(row.day)) continue;
      const key = row.profileId + '\u0000' + row.day;
      const prior = recorded.get(key);
      if (!prior || prior.tokens < row.tokens) recorded.set(key,row);
    }
    if (!recorded.size) return empty('No saved token totals in this period','Saved provider totals appear when usage history is available in Accounts.');
    const records = [...recorded.values()];
    const groups = grouped(records,(row) => accounts.get(row.profileId).provider);
    const daily = grouped(records,(row) => row.day);
    const cards = [];
    const exports = [];
    const counts = new Map();
    for (const [provider,rows] of groups) {
      const byDay = grouped(rows,(row) => row.day);
      const values = dates.map((day) => byDay.has(day) ? sum(byDay.get(day),(row) => row.tokens) : null);
      counts.set(provider,values);
      exports.push(...rows.map((row) => [providerName(provider),accounts.get(row.profileId).name,row.day,row.tokens]));
    }
    const high = Math.max(...[...counts.values()].flat());
    for (const [provider,values] of counts) {
      const chart = this.addPlot('Saved daily totals for ' + providerName(provider),{
        labels:dates, high, series:[{label:'Recorded tokens',color:providers[provider].color,values}],
        detailFormat:(value) => exactTokens(value) + ' tokens'
      });
      cards.push('<article class="card chart-card"><div class="between"><h3>' + label(provider,providerName(provider)) +
        '</h3><strong>' + amount(sum(values,num)) + ' tokens</strong></div>' + chart + '</article>');
    }
    this.exportRows = [['Provider','Account','Day','Saved account tokens'],...exports];
    const busiest = [...daily.entries()].sort((a,b) => sum(b[1],(row) => row.tokens) - sum(a[1],(row) => row.tokens))[0];
    const minutes = sum(records,(row) => row.minutes || 0);
    const usage = summary ? metrics([
      ['Recorded tokens',amount(sum(records,(row) => row.tokens)),'Includes cached tokens where reported'],
      ['Recorded active time',minutes ? time(minutes) : '—','Provider-reported minutes'],
      ['Days with token activity',[...daily.values()].filter((rows) => rows.some((row) => row.tokens > 0)).length,'In the selected date range'],
      ['Busiest recorded day',amount(sum(busiest[1],(row) => row.tokens)) + ' tokens',dailyLabel(busiest[0])]
    ]) : '';
    const byAccount = summary ? [...grouped(records,(row) => row.profileId)].map(([id,rows]) => ({
      account:accounts.get(id), tokens:sum(rows,(row) => row.tokens),
      days:rows.filter((row) => row.tokens > 0).length, minutes:sum(rows,(row) => row.minutes || 0)
    })).sort((a,b) => b.tokens - a.tokens) : [];
    const activity = byAccount.length ? section('Account activity','Compare accounts across the selected dates.',
      table(['Account','Recorded tokens','Active days','Recorded time'],byAccount.map(({account,tokens,days,minutes}) => [
        label(account.provider,account.name),amount(tokens),days,minutes ? time(minutes) : '—'
      ]))) : '';
    return usage + section(title,'Account history for the selected dates. Includes cached tokens where reported.',
      '<div class="chart-grid ' + (cards.length === 1 ? 'single' : '') + '">' + cards.join('') + '</div>') + activity;
  }

  overview() {
    const accounts = this.accounts();
    const profile = this.selected();
    const detail = profile && this.productDetail(profile);
    if (detail) return detail;
    if (!accounts.length) return empty('No linked accounts','Link a provider in Accounts to see personal statistics.');
    const qt = this.qtView();
    const top = qt ? summaryTiles(qt) + section('Usage over time','Coding activity and limit use by model',
      chartPair(this,'overview',qt.groups)) : '';
    return top + this.recordedUsage(accounts,undefined,!qt) + this.overviewActivity();
  }

  /** Qt's Models page: model, reasoning and sort controls, the chart pair, and Model summary or Recent work. */
  qtModels() {
    const qt = this.qtView();
    if (!qt) return '';
    const bases = [...qt.baseGroups];
    if (!bases.some((group) => baseKey(group) === this.qtModel)) this.qtModel = 'all';
    const efforts = new Map(qt.groups.filter((group) => this.qtModel === 'all' || baseKey(group) === this.qtModel)
      .map((group) => [group.reasoningEffort || '', group.reasoningEffortName || 'Default']));
    if (this.qtReasoning !== 'all' && !efforts.has(this.qtReasoning)) this.qtReasoning = 'all';
    const groups = variantGroups(qt,this.qtModel,this.qtReasoning,this.qtSort);
    let rows = this.qtReasoning === 'all' ? bases.filter((group) => this.qtModel === 'all' || baseKey(group) === this.qtModel) : groups;
    if (this.qtSort === 'name') rows = [...rows].sort((a,b) => (a.modelName || '').localeCompare(b.modelName || ''));
    else if (this.qtSort === 'reasoning') rows = [...rows].sort((a,b) =>
      Math.min(...(a.reasoningVariants || [{effort:a.reasoningEffort}]).map((row) => reasoningRank(row.effort))) -
      Math.min(...(b.reasoningVariants || [{effort:b.reasoningEffort}]).map((row) => reasoningRank(row.effort))));
    const chosenName = bases.find((group) => baseKey(group) === this.qtModel)?.modelName;
    const reasoningName = this.qtReasoning === 'all' ? 'All reasoning' : efforts.get(this.qtReasoning);
    const controls = '<div class="card toolbar qt-controls"><label>Model <select data-control="qtModel">' +
      options([['all','All base models'],...bases.map((group) => [baseKey(group),group.modelName || group.modelLabel])],this.qtModel) +
      '</select></label><label>Reasoning <select data-control="qtReasoning">' +
      options([['all','All reasoning'],...[...efforts].sort((a,b) => reasoningRank(a[0]) - reasoningRank(b[0]))],this.qtReasoning) +
      '</select></label><label>Sort <select data-control="qtSort">' +
      options([['usage','Usage high to low'],['name','Model name'],['reasoning','Reasoning']],this.qtSort) + '</select></label></div>';
    const journal = this.bottomView === 'journal';
    const bottom = '<label class="toolbar"><select data-control="bottomView" aria-label="Table">' +
      options([['comparison','Model summary'],['journal','Recent work']],this.bottomView) + '</select></label>';
    return controls + chartPair(this,'models',groups,' · Reasoning: ' + reasoningName) +
      section(journal ? 'Recent observed work' : 'Model summary',
        journal ? 'Numeric activity only; prompts, responses, command text and paths stay excluded' :
          (chosenName ? chosenName + ' · ' : '') + 'Totals by base model; reasoning settings stay visible',
        journal ? recentWork(qt.journal,groups) : modelSummary(rows), bottom);
  }

  overviewActivity() {
    if (!this.accounts().some((row) => this.hasSessions(row))) return '';
    const tasks = this.taskRows();
    if (!tasks.length) return section('Model and task activity','From recorded local coding sessions.',
      empty(this.loading ? 'Reading local sessions…' : 'No task readings in this range',
        this.loading ? 'Provider usage above is available while the local history loads.' :
          'Choose another account or date range to find recorded coding work.'));
    const activity = metrics([
      ['Turns with a finish signal',exactTokens(tasks.filter((row) => row.status === 'completed').length)],
      ['Interrupted turns',exactTokens(tasks.filter((row) => row.status === 'aborted').length)],
      ['Recorded tool calls',exactTokens(sum(tasks,(row) => row.toolCalls ?? 0))]
    ],'three');
    const cards = [];
    for (const [provider,recorded] of grouped(tasks,(row) => row.provider)) {
      const byModel = [...grouped(recorded.filter((row) => row.modelLabel && row.outputTokens > 0),
        (row) => row.modelLabel)].map(([name,rows]) => ({name,output:sum(rows,(row) => row.outputTokens)}))
        .sort((a,b) => b.output - a.output).slice(0,5);
      if (!byModel.length) continue;
      cards.push('<article class="card overview-models"><h3>' + label(provider,providerName(provider)) + '</h3>' +
        byModel.map(({name,output}) => '<div class="overview-model"><div class="between"><span>' + esc(name) +
          '</span><strong title="' + exactTokens(output) + ' tokens">' + amount(output) + '</strong></div>' +
          '<progress max="' + byModel[0].output + '" value="' + output + '" aria-label="' +
          esc(name + ' generated tokens') + '"></progress></div>').join('') + '</article>');
    }
    const modelSummary = cards.length ? section('Top models by generated tokens','Output recorded in the selected coding sessions.',
      '<div class="chart-grid ' + (cards.length === 1 ? 'single' : '') + '">' + cards.join('') + '</div>') : '';
    return section('Model and task activity','From recorded local coding sessions.',activity, '<div class="toolbar">' +
      '<button type="button" data-overview-page="models">Models</button><button type="button" data-overview-page="productivity">Tasks</button></div>') +
      modelSummary;
  }

  models() {
    const rows = this.modelRows();
    const dates = this.daysOf();
    const inRange = (row) => dates.some((day) => row.days?.[day]?.totalTokens > 0);
    const activeRows = rows.filter(inRange);
    const qt = this.qtModels();
    if (!activeRows.length) return qt + this.recordedUsage() + (qt ? '' : this.emptyPersonal('No model history in this period'));
    const baseOptions = [...grouped(activeRows,modelKey)]
      .map(([key, list]) => [key, providerName(list[0].provider) + ' · ' + list[0].modelName]);
    if (!baseOptions.some(([key]) => key === this.modelFilter)) this.modelFilter = 'all';
    const plotted = this.modelFilter === 'all' ? activeRows : activeRows.filter((row) => modelKey(row) === this.modelFilter);
    const plotsByProvider = [];
    this.exportRows = [['Provider','Model','Day','Observed tokens','Estimated attribution','Unassigned tokens']];
    for (const [key,list] of grouped(plotted,(row) => row.provider)) {
      const full = [...grouped(list,(row) => row.modelId)].map(([id,group]) => {
        const unknown = id === unknownCodexModel;
        const values = dates.map((day) => {
          const readings = group.map((row) => row.days?.[day]).filter(Boolean);
          if (!readings.length) return null;
          return sum(readings,(reading) => unknown ? num(reading.totalTokens) : num(reading.observedTokens));
        });
        const inferred = dates.map((day) => unknown ? 0 : sum(group,(row) => num(row.days?.[day]?.inferredTokens)));
        const title = unknown ? 'Unassigned model' : group[0].modelName;
        dates.forEach((day,at) => {
          if (values[at] !== null) this.exportRows.push([providerName(key),title,day,
            unknown ? '' : values[at],unknown ? '' : inferred[at],unknown ? values[at] : '']);
        });
        const cache = sum(group,(row) => sum(dates,(day) => num(row.days?.[day]?.cachedInputTokens) +
          num(row.days?.[day]?.cacheCreationTokens)));
        return { label:title, observed:values, inferred, unknown, cache,
          count:sum(values,num) + (this.includeInferred ? sum(inferred,num) : 0) };
      });
      full.sort((a,b) => b.count-a.count);
      const visible = full.slice(0,8);
      const series = visible.map((item,index) => {
        const seriesColors = key === 'claude' ? [colors[4],colors[3],colors[6],colors[5],colors[7],colors[2],colors[1],colors[0]] : colors;
        return { label:item.label, color:seriesColors[index],
          values:item.observed.map((value,at) => value === null ? null : value + (this.includeInferred ? item.inferred[at] : 0)),
          inferred:this.includeInferred ? item.inferred : [] };
      });
      plotsByProvider.push({ key, series, total:sum(full,(item) => item.count), extra:Math.max(0,full.length-visible.length),
        estimated:this.includeInferred ? sum(full,(item) => sum(item.inferred,num)) : 0,
        unassigned:sum(full.filter((item) => item.unknown),(item) => item.count),
        cache:sum(full,(item) => item.cache) });
    }
    const high = Math.max(1,...plotsByProvider.flatMap((item) => item.series.flatMap((column) => column.values.filter((value) => value != null))));
    const cards = plotsByProvider.map((item) => {
      const chart = this.addPlot('Daily tokens by model for ' + providerName(item.key),
        {labels:dates, series:item.series, detailFormat:exactTokens,
          high:Math.ceil(high / Math.max(1,10**Math.floor(Math.log10(high)))) * 10**Math.floor(Math.log10(high)) },true);
      const attribution = [item.cache ? amount(item.cache) + ' from cache reads and writes' : '',
        item.estimated ? amount(item.estimated) + ' estimated model attribution' : '',
        item.unassigned ? amount(item.unassigned) + ' without a model' : ''].filter(Boolean).join(' · ');
      return '<article class="card chart-card"><div class="between"><h3>' +
        label(item.key,providerName(item.key)) + '</h3><strong title="' + exactTokens(item.total) + '">' + amount(item.total) + ' tokens</strong></div>' +
        (attribution ? '<p class="caption">' + esc(attribution) + '</p>' : '') + legend(item.series) + chart +
        (item.extra ? '<p class="caption">Chart shows the top eight models. The total includes every model in this view.</p>' : '') + '</article>';
    });
    const controls = '<div class="toolbar"><label>Model <select data-control="modelFilter">' +
      options([['all','All models'],...baseOptions],this.modelFilter) + '</select></label><label><input type="checkbox" data-control="includeInferred"' +
      (this.includeInferred ? ' checked' : '') + '> Include estimated attribution</label></div>';
    const effortOptions = baseOptions.filter(([key]) => key !== 'codex|' + unknownCodexModel);
    const current = effortOptions.some(([key]) => key === this.effortModel) ? this.effortModel : effortOptions[0]?.[0] || '';
    const pair = current.indexOf('|');
    const key = current.slice(0,pair);
    const model = current.slice(pair+1);
    const samples = this.taskRows().filter((row) => row.provider === key && row.modelId === model);
    const variants = [...grouped(samples.filter((row) => row.status === 'completed'),(row) => row.reasoningEffort || 'unspecified')]
      .map(([name,tasks]) => {
        const durations = tasks.map((row) => row.durationMs).filter((value) => value > 0).sort((a,b) => a-b);
        const output = tasks.filter((row) => num(row.outputTokens) > 0 || (key === 'codex' && num(row.reasoningTokens) > 0));
        return { name, label:tasks[0].reasoningEffortName || 'Unspecified', n:tasks.length,
          duration:durations.length ? quantile(durations,.5)/60_000 : null,
          output:output.length ? sum(output,(row) => num(row.outputTokens))/output.length : null,
          reasoning:output.length && key === 'codex' ? sum(output,(row) => num(row.reasoningTokens))/output.length : null };
      }).sort((a,b) => (effortOrder.indexOf(a.name)+1 || 99) - (effortOrder.indexOf(b.name)+1 || 99));
    const effortControls = '<label class="toolbar">' + icon(key) + '<select data-control="effortModel" aria-label="Model for reasoning comparison">' +
      options(effortOptions,current) + '</select></label>';
    let effort = this.loading ? empty('Reading task history','Reasoning comparisons use completed local tasks.') :
      empty('No completed task readings','Reasoning comparisons appear when this model has completed tasks in the selected period.');
    if (variants.length) {
      const labels = variants.map((row) => row.label + ' (n=' + row.n + ')');
      const duration = this.addPlot('Median task duration by effort',{ labels,mode:'line',format:shortMinutes,
        series:[{label:'Duration',color:providers[key].color,values:variants.map((row) => row.duration)}] });
      const series = [{ label:key === 'codex' ? 'Answer & tools' : 'Reported output',
        color:providers[key].color, values:variants.map((row) => row.output) }];
      if (variants.some((row) => row.reasoning > 0)) series.push({ label:'Reported reasoning', color:colors[1], values:variants.map((row) => row.reasoning) });
      const output = variants.some((row) => row.output !== null) ?
        this.addPlot('Reported generated tokens by effort',{ labels, series, mode:'stack' }) :
        '<p class="caption">Output-token counts are unavailable for these tasks.</p>';
      effort = '<div class="paired"><article class="card"><h3>Average reported tokens per task</h3>' + legend(series) +
        output + '</article><article class="card"><h3>Median task duration</h3>' + duration + '</article></div>';
    }
    return qt + section('Daily tokens by model',
      'Local token totals include cache usage. Hatched portions estimate which model used the recorded tokens.',
      '<div class="chart-grid ' + (cards.length === 1 ? 'single' : '') + '">' + cards.join('') + '</div>',controls) +
      section('Reasoning effort','Compare the observed settings within one model',effort,effortOptions.length ? effortControls : '');
  }

  emptyPersonal(title) {
    const base = this.selected();
    return empty(title, base && why[base.provider] ? why[base.provider] :
      this.linked().length ? 'Choose another account or expand the date range.' : 'Link a provider in Accounts to see this section.');
  }

  productivity() {
    const tasks = this.taskRows();
    const qt = this.qtView();
    const qtBlock = qt ? densityPanel(this,qt.baseGroups) + chartPair(this,'productivity',qt.groups) : '';
    if (!tasks.length) return qtBlock + (qt ? '' : this.emptyPersonal('No recorded coding activity'));
    const dates = this.daysOf(), [name,get] = activities[this.activeMetric];
    const rows = [...grouped(tasks,(task) => task.provider)].map(([key,group]) => {
      const daily = grouped(group,(row) => row.day);
      return {key,values:dates.map((day) => daily.has(day) ? sum(daily.get(day),get) : null)};
    });
    const max = Math.max(1,...rows.flatMap((row) => row.values.filter((value) => value != null)));
    const plot = rows.map((row) => '<article class="card chart-card"><h3>' + label(row.key,providerName(row.key)) +
      '</h3>' + this.addPlot(name + ' for ' + providerName(row.key),{
        labels:dates, high:max, series:[{label:name,color:providers[row.key].color,values:row.values}]
      }) + '</article>').join('');
    this.exportRows = [['Provider','Date',name],...rows.flatMap((row) =>
      row.values.map((value,index) => [providerName(row.key),dates[index],value]))];
    const summary = metrics([['Turns with a finish signal',sum(tasks,activities.completions[1])],
      ['Recorded duration',time(sum(tasks,activities.minutes[1]))],['Recognized test commands',sum(tasks,activities.tests[1])]],'three');
    const controls = '<label class="toolbar">Activity <select data-control="activeMetric">' +
      options(Object.entries(activities).map(([key,[label]]) => [key,label]),this.activeMetric) + '</select></label>';
    const recent = [...tasks].sort((a,b) => (b.startedAtUtc || b.day).localeCompare(a.startedAtUtc || a.day)).slice(0,12);
    const profiles = new Map(this.linked().map((row) => [row.analyticsId,row.name]));
    const outcome = (task) => task.status === 'completed' ? (task.provider === 'claude' ? 'Response recorded' : 'Turn finished') :
      task.status === 'aborted' ? 'Interrupted' : 'Unfinished in logs';
    const journal = table(['Date','Account','Model / setting','Status','Duration','Tests'],recent.map((task) => [
      task.taskId ? '<button type="button" class="text-button" data-task-id="' + esc(task.taskId) + '">' +
        esc(dailyLabel(task.day)) + '</button>' : esc(dailyLabel(task.day)),label(task.provider,profiles.get(task.profileId) ||
        task.profileIds?.map((id) => profiles.get(id)).find(Boolean) || 'Shared or unassigned'),
      esc(task.modelLabel || 'Model unavailable'),outcome(task),task.durationMs > 0 ? shortMinutes(toMinutes(task.durationMs)) : '—',num(task.tests)
    ]));
    const inspected = recent.find((task) => task.taskId && task.taskId === this.taskId) || recent[0];
    const checked = inspected.tests > 0 ? (inspected.testsPassed == null ? 'Test command detected · exit result unavailable' :
      inspected.testsPassed + ' observed passes in ' + inspected.tests + ' recognized test commands') : 'No recognized test command';
    const signals = [
      ['Status',outcome(inspected)],['Verification',checked],
      ['Tool calls',inspected.toolCalls ?? 'Unavailable'],['Tool errors',inspected.toolErrors ?? 'Unavailable'],
      ['Edits',inspected.edits ?? 'Unavailable'],['Rollbacks',inspected.rollbacks ?? 'Unavailable']
    ];
    const detail = section('Observed task details', (inspected.modelLabel || 'Unknown model') + ' · ' + dailyLabel(inspected.day),
      table(['Signal','Recorded evidence'],signals.map(([caption,value]) => [esc(caption),esc(value)])) +
      (inspected.sessionId ? '<button type="button" data-open-session="' + esc(inspected.sessionId) + '">Open model session</button>' : ''));
    return qtBlock + summary + section('Coding activity by day',name + ' · gaps indicate no recorded activity', '<div class="chart-grid ' +
      (rows.length === 1 ? 'single' : '') + '">' + plot + '</div>',controls) +
      '<article class="card section"><h2>Recent activity</h2>' + journal + '</article>' + detail;
  }

  compare() {
    const samples = this.taskRows().filter((row) => row.durationMs > 0 && row.status === 'completed' && row.modelId);
    if (!samples.length) return this.emptyPersonal('No comparable completed tasks');
    const models = [...grouped(samples,modelKey)];
    const modelOptions = models.map(([key,rows]) => [key, providerName(rows[0].provider) + ' · ' + rows[0].modelName]);
    const compareModel = modelOptions.some(([value]) => value === this.compareModel) ? this.compareModel : modelOptions[0][0];
    const effort = this.compareMode === 'effort';
    const scope = effort ?
      models.find(([key]) => key === compareModel)[1] : samples;
    const candidates = [...grouped(scope,effort ? (row) => row.reasoningEffort || 'unspecified' : modelKey)]
      .map(([key, values]) => {
        const times = values.map((row) => toMinutes(row.durationMs)).sort((a,b) => a-b);
        const row = values[0];
        return { key,label:effort ? row.reasoningEffortName || 'Unspecified' : row.modelName,
          provider:row.provider, color:providers[row.provider].color,
          min:quantile(times,.25),median:quantile(times,.5),max:quantile(times,.75),n:times.length };
      }).sort((a,b) => b.n-a.n);
    const choices = this.roster?.filter((key) => candidates.some((row) => row.key === key)) || [];
    const selected = choices.length ? candidates.filter((row) => choices.includes(row.key)) :
      candidates.slice(0, this.compareMode === 'effort' ? 8 : 4);
    const baseline = selected.find((row) => row.key === this.baseline) || selected[0];
    const mode = '<label>Compare <select data-control="compareMode">' +
      options([['models','Models'],['effort','Reasoning settings']],this.compareMode) + '</select></label>';
    const model = this.compareMode === 'effort' ? '<label>Model <select data-control="compareModel">' +
      options(modelOptions,compareModel) + '</select></label>' : '';
    const base = '<label>Baseline <select data-control="baseline">' +
      options(selected.map((item) => [item.key,item.label]),baseline.key) + '</select></label>';
    const roster = '<details class="card section"><summary>Choose variants</summary><label class="sr-only" for="variants">Comparison roster</label>' +
      '<select multiple size="5" id="variants" data-control="variants">' + candidates.map((row) =>
        '<option value="' + esc(row.key) + '"' + (selected.some((item) => item.key === row.key) ? ' selected' : '') + '>' +
        esc(providerName(row.provider) + ' · ' + row.label) + '</option>').join('') + '</select>' +
      '<p class="caption">Hold Ctrl to choose up to four variants.</p></details>';
    const chart = this.addPlot('Median duration and middle 50 percent of tasks',{
      mode:'range', labels:selected.map((row) => row.label),rows:selected,format:shortMinutes
    },true);
    this.exportRows = [['Model / setting','Tasks','Median minutes','25th percentile','75th percentile','Difference minutes'],
      ...selected.map((item) => [item.label,item.n,item.median,item.min,item.max,item.median-baseline.median])];
    const detail = table(['Model / setting','Tasks','Median','Change'],selected.map((item) => {
      const diff = item.median-baseline.median;
      return [label(item.provider,item.label),item.n,shortMinutes(item.median),
        (item === baseline ? 'Baseline' : (diff > 0 ? '+' : '') + shortMinutes(diff))];
    }));
    const qt = this.qtView();
    let headToHeadBlock = '';
    if (qt) {
      const ordered = [baseline,...selected.filter((item) => item !== baseline)];
      const matched = ordered.map((item) => {
        if (!effort) {
          const base = qt.baseGroups.find((group) => baseKey(group) === item.key.toLowerCase());
          if (!base) return null;
          const days = {};
          for (const group of qt.groups.filter((row) => baseKey(row) === baseKey(base))) {
            for (const [day,bucket] of Object.entries(group.days || {})) {
              const target = days[day] ||= {};
              for (const [field,value] of Object.entries(bucket)) target[field] = (target[field] || 0) + (Number(value) || 0);
            }
          }
          return {...base, days, comparisonReasoning:'All reasoning', modelLabel:base.modelName};
        }
        const group = qt.groups.find((row) => baseKey(row) === compareModel.toLowerCase() &&
          (row.reasoningEffort || 'unspecified') === item.key);
        return group && {...group, comparisonReasoning:group.reasoningEffortName || 'Default',
          modelLabel:(group.modelName || 'Model') + ' - ' + (group.reasoningEffortName || 'Default')};
      }).filter(Boolean);
      headToHeadBlock = matched.length ? chartPair(this,'compare',matched,' · ' + matched.length + ' selected series') +
        section('Head-to-head detail','Each cell shows the observed value and its signed difference from the baseline',
          headToHead(matched)) : '';
    }
    return '<div class="toolbar section">' + mode + model + base + '</div>' + roster + headToHeadBlock +
      '<div class="paired section"><article class="card"><h2>Observed task duration</h2>' +
      '<p class="caption">Median and middle 50% · completed tasks with a recorded duration</p>' + chart +
      '</article><article class="card"><h2>Difference from baseline</h2>' + detail +
      '<p class="caption">Task mix and complexity can differ across models.</p></article></div>';
  }

  addPlot(label, spec, tall = false) {
    const id = 'plot-' + this.queue.length;
    this.queue.push([id,spec]);
    return frame(id,label,tall);
  }

  render() {
    if ($('statistics-page').hidden) return;
    for (const cleanup of this.cleanup) cleanup();
    this.cleanup = [];
    this.exportRows = [];
    this.queue = [];
    const [title,description] = pages[this.page];
    $('stats-title').textContent = title;
    $('stats-description').textContent = description;
    for (const button of document.querySelectorAll('[data-page]')) {
      button.setAttribute('aria-pressed',button.dataset.page === this.page);
    }
    this.rebuildScope();
    $('range').value = this.days;
    const community = this.page === 'community';
    const sessionPage = this.usesSessions();
    const loading = community ? this.communityLoading : sessionPage ? this.sessionLoading : this.loading;
    const snapshot = this.currentSnapshot();
    const updated = sessionPage ? this.sessionsData?.generatedAt : snapshot?.generatedAt;
    $('scope').disabled = community;
    $('refresh-stats').disabled = Boolean(loading || (!community && (!this.hub.dataReady || $('reload').disabled)));
    $('stats-status').textContent = loading ? (community ? 'Refreshing…' : sessionPage ? this.sessionProgressText() : 'Reading local model and task history…') :
      !community && (sessionPage ? this.sessionError : this.error) ? 'Analytics refresh failed' : !community && updated ?
        'Updated ' + dateText(updated,{timeStyle:'short'}) : '';
    let body;
    if (community) body = communityView(this);
    else if (!this.hub.dataReady) body = empty('Loading account history','Reading saved usage and limits…');
    else if (this.page === 'overview') body = this.overview();
    else if (this.page === 'limits') body = limitView(this);
    else if (this.page === 'sessions') body = sessionView(this);
    else if (this.page === 'context') body = cacheView(this);
    else if (this.page === 'agents') body = agentView(this);
    else if (this.loading && !snapshot) body = (this.page === 'models' ? this.recordedUsage() : '') +
      empty('Reading local history','Charts update as soon as the scan finishes.');
    else if (this.error && !snapshot) body = (this.page === 'models' ? this.recordedUsage() : '') +
      empty('Analytics are unavailable',this.error);
    else if (this.page === 'models') body = this.models();
    else if (this.page === 'behaviour') body = behaviourView(this);
    else if (this.page === 'compare') body = this.compare();
    else body = this.productivity();
    const sessionNote = sessionPage && this.sessionsData && this.sessionError ?
      '<p class="notice" role="status">Refresh failed. Showing available sessions. ' + esc(this.sessionError) + '</p>' : '';
    const statsBody = $('stats-body');
    const quotaScroll = statsBody.querySelector('.quota-scope .table-scroll')?.scrollTop;
    statsBody.innerHTML = sessionNote + body + (this.error && !community && !sessionPage && (this.page === 'overview' || snapshot) ?
      '<p class="notice" role="status">' + esc(this.error) + '</p>' : '');
    const allowanceList = statsBody.querySelector('.quota-scope .table-scroll');
    if (allowanceList && quotaScroll) allowanceList.scrollTop = quotaScroll;
    paintSwatches(statsBody);
    for (const [id,spec] of this.queue) this.cleanup.push(plots($(id),spec));
    $('export-csv').disabled = this.exportRows.length < 2;
    $('export-png').disabled = this.queue.length === 0;
  }

  async export(type) {
    let content = csv(this.exportRows);
    if (type === 'png') {
      const canvases = [...$('stats-body').querySelectorAll('canvas')];
      if (!canvases.length) return;
      const output = document.createElement('canvas');
      output.width = Math.max(...canvases.map((item) => item.width));
      output.height = sum(canvases,(item) => item.height) + 25*(canvases.length+1);
      const ctx = output.getContext('2d');
      ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--base');
      ctx.fillRect(0,0,output.width,output.height);
      ctx.font = '14px Segoe UI';
      let position = 0;
      for (const item of canvases) {
        ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--ink');
        ctx.fillText(item.getAttribute('aria-label').replace('. Use arrow keys to inspect values.',''),8,position+18);
        ctx.drawImage(item,0,position+25);
        position += item.height+25;
      }
      content = output.toDataURL('image/png').split(',')[1];
    }
    const result = await window.hub.export({type,name:'AI Account Hub ' + pages[this.page][0],content});
    if (!result.ok) this.hub.notice(result.error,true);
    else if (!result.canceled) this.hub.notice('Statistics exported.');
  }
}


