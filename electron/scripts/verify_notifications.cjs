// Rules for Signal Rail account notifications. Mirrors tests/test_account_notifications.py.
// Run: node electron/scripts/verify_notifications.cjs
const assert = require('node:assert/strict');
const {
  NotificationMonitor, normalizeSettings, plannedResets, headsUpNotification, inQuietHours, untilText, countdownText
} = require('../src/notify-model.cjs');

const profile = ({id = 'codex:test', state = 'ready', weekly = 50, session = 50, ...rest} = {}) => ({
  id, name:'Codex Test', provider:'codex', state,
  weeklyLimitUsedPercent:String(weekly), shortLimitUsedPercent:String(session), ...rest
});
const tests = [];
const test = (name, body) => tests.push([name, body]);

test('low warning crosses once and re-arms after recovery', () => {
  const monitor = new NotificationMonitor({notificationThreshold:15});
  assert.deepEqual(monitor.evaluate([profile({session:80})], ['codex:test']), []);
  const first = monitor.evaluate([profile({session:86})], ['codex:test']);
  assert.equal(first.length, 1);
  assert.equal(first[0].title, '5-hour limit running low');
  assert.equal(first[0].message, '14% remains in the active session.');
  assert.equal(first[0].profileId, 'codex:test');
  assert.equal(first[0].provider, 'codex');
  assert.equal(first[0].accountName, 'Codex Test');
  assert.equal(first[0].valueText, '14%');
  assert.equal(first[0].percentLeft, 14);
  assert.equal(first[0].kind, 'warning');
  assert.deepEqual(monitor.evaluate([profile({session:90})], ['codex:test']), []);
  assert.deepEqual(monitor.evaluate([profile({session:70})], ['codex:test']), []);
  assert.equal(monitor.evaluate([profile({session:87})], ['codex:test']).length, 1);
});

test('switching into an already low account warns', () => {
  const monitor = new NotificationMonitor({notificationThreshold:15});
  const low = profile({session:92});
  assert.deepEqual(monitor.evaluate([low], []), []);
  assert.equal(monitor.evaluate([low], ['codex:test']).length, 1);
});

test('an account low at startup does not warn', () => {
  const monitor = new NotificationMonitor({notificationThreshold:15});
  assert.deepEqual(monitor.evaluate([profile({session:92})], ['codex:test']), []);
  assert.deepEqual(monitor.evaluate([profile({session:93})], ['codex:test']), []);
});

test('both windows low combine into one warning', () => {
  const monitor = new NotificationMonitor({notificationThreshold:15});
  monitor.evaluate([profile({session:50, weekly:50})], ['codex:test']);
  const events = monitor.evaluate([profile({session:90, weekly:88})], ['codex:test']);
  assert.equal(events.length, 1);
  assert.equal(events[0].title, 'Account nearly exhausted');
  assert.equal(events[0].valueText, '10%');
});

test('reset is detected from a large rise for any account', () => {
  const monitor = new NotificationMonitor({notificationThreshold:15});
  monitor.evaluate([profile({session:95})], []);
  const events = monitor.evaluate([profile({session:0})], []);
  assert.equal(events.length, 1);
  assert.equal(events[0].title, 'Account ready again');
  assert.equal(events[0].message, '5-hour usage is back to 100% left.');
  assert.equal(events[0].kind, 'success');
});

test('limit reached matches the Python card and opens the same account', () => {
  const monitor = new NotificationMonitor({notificationThreshold:15});
  const other = profile({id:'codex:other', session:18, weekly:30});
  other.name = 'Codex Two';
  monitor.evaluate([profile({session:96}), other], ['codex:test']);
  const events = monitor.evaluate([profile({state:'not_ready', session:100, countdown:'2:14:00'}), other], ['codex:test']);
  assert.equal(events.length, 1);
  assert.equal(events[0].title, 'Active account limit reached');
  assert.equal(events[0].message, 'This account is no longer ready. Choose another account.');
  assert.equal(events[0].meta, 'Ready in 2:14:00');
  assert.deepEqual(events[0].action, {type:'account', id:'codex:test'});
  // No low warning follows a limit-reached event once the account is ready again.
  assert.equal(monitor.evaluate([profile({state:'ready', session:90}), other], ['codex:test'])
    .filter((item) => item.kind === 'warning').length, 0);
});

test('becoming ready always notifies, as in Python, with no bar when no percentage rose', () => {
  const monitor = new NotificationMonitor({});
  monitor.evaluate([profile({state:'not_ready'})], []);
  const [ready] = monitor.evaluate([profile({state:'ready'})], []);
  assert.equal(ready.title, 'Account ready again');
  assert.equal(ready.message, 'This account is ready to use again.');
  assert.equal(ready.valueText, '50%', 'the value is the usage left, never a word');
  assert.equal(ready.percentLeft, null);
  assert.equal(ready.providerLabel, 'Codex');
});

test('a reset gives one card, only once a reading shows usage is back', () => {
  const monitor = new NotificationMonitor({});
  const at = '2026-12-21T00:25:40Z';
  monitor.evaluate([profile({state:'not_ready', session:100, shortLimitResetUtc:at})], ['codex:test']);
  const plan = {id:'codex:test', window:'session', at:Date.parse(at)};
  // The reset time passes, but the provider still answers with the old reading.
  const stale = profile({state:'ready', session:100, shortLimitResetUtc:at});
  assert.deepEqual(monitor.evaluate([stale], ['codex:test']), []);
  assert.deepEqual(monitor.evaluate([stale], ['codex:test']), []);
  assert.equal(monitor.awaitingReset(plan), true);
  const back = profile({state:'ready', session:15, shortLimitResetUtc:'2026-12-21T05:26:00Z'});
  const events = monitor.evaluate([back], ['codex:test']);
  assert.equal(events.length, 1);
  assert.equal(events[0].message, '5-hour usage is back to 85% left.');
  assert.equal(monitor.awaitingReset(plan), false);
  assert.deepEqual(monitor.evaluate([back], ['codex:test']), []);
});

test('a 5-hour reset stays quiet while the weekly limit is used up', () => {
  const monitor = new NotificationMonitor({});
  monitor.evaluate([profile({state:'not_ready', session:90, weekly:100})], ['codex:test']);
  assert.deepEqual(monitor.evaluate([profile({state:'not_ready', session:0, weekly:100})], ['codex:test']), []);
  const events = monitor.evaluate([profile({state:'ready', session:0, weekly:0})], ['codex:test']);
  assert.equal(events.length, 1);
  assert.equal(events[0].title, 'Account ready again');
});

test('a held account that is still limited gives no card at all', () => {
  const monitor = new NotificationMonitor({});
  monitor.evaluate([profile({state:'not_ready', session:100})], ['codex:test']);
  assert.deepEqual(monitor.evaluate([profile({state:'ready', session:100})], ['codex:test']), []);
  assert.deepEqual(monitor.evaluate([profile({state:'not_ready', session:100})], ['codex:test']), []);
});

test('settings switches turn each event off', () => {
  const monitor = new NotificationMonitor({notifications:false});
  monitor.evaluate([profile({state:'not_ready'})], []);
  assert.deepEqual(monitor.evaluate([profile({state:'ready'})], []), []);
  const quiet = new NotificationMonitor({notificationAccountReady:false});
  quiet.evaluate([profile({state:'not_ready'})], []);
  assert.deepEqual(quiet.evaluate([profile({state:'ready'})], []), []);
});

test('sign-in and refresh problems', () => {
  const monitor = new NotificationMonitor({});
  monitor.evaluate([profile()], []);
  assert.equal(monitor.evaluate([profile({state:'login'})], [])[0].title, 'Sign-in needed');
  assert.equal(monitor.evaluate([profile({state:'error', lastLimitsError:'Token expired'})], [])[0].message, 'Token expired');
  const off = new NotificationMonitor({notificationProblems:false});
  off.evaluate([profile()], []);
  assert.deepEqual(off.evaluate([profile({state:'login'})], []), []);
});

test('hidden accounts stay quiet', () => {
  const monitor = new NotificationMonitor({});
  monitor.evaluate([profile({state:'not_ready', hidden:true})], []);
  assert.deepEqual(monitor.evaluate([profile({state:'ready', hidden:true})], []), []);
});

test('reset reminders are planned for low or waiting windows only', () => {
  const now = Date.parse('2026-12-13T10:00:00Z');
  const soon = '2026-12-13T12:00:00Z';
  const settings = normalizeSettings({});
  const plans = plannedResets([
    profile({id:'a', session:90, shortLimitResetUtc:soon}),
    profile({id:'b', session:10, shortLimitResetUtc:soon}),
    profile({id:'c', state:'not_ready', session:10, weekly:100, weeklyLimitResetUtc:'2026-12-15T00:00:00Z'}),
    profile({id:'d', session:95, shortLimitResetUtc:'2026-12-13T09:00:00Z'})
  ], settings, now);
  assert.deepEqual(plans.map((plan) => plan.id + ':' + plan.window), ['a:session', 'c:weekly']);
  assert.equal(headsUpNotification(plans[0], now).title, '5-hour limit resets soon');
});

test('settings normalise like the Python dialog', () => {
  const settings = normalizeSettings({notificationThreshold:'12', notificationsEnabled:'off', notifications:'no',
    notificationMutedProviders:['codex', 'nope'], notificationQuietStart:30});
  assert.equal(settings.notificationThreshold, 10);
  assert.equal(settings.notifications, false);
  assert.deepEqual(settings.notificationMutedProviders, ['codex']);
  assert.equal(settings.notificationQuietStart, 22);
  assert.equal(normalizeSettings(null).notifications, true);
});

test('quiet hours wrap past midnight', () => {
  const settings = normalizeSettings({notificationQuietHours:true, notificationQuietStart:22, notificationQuietEnd:7});
  assert.equal(inQuietHours(settings, new Date(2026, 0, 1, 23)), true);
  assert.equal(inQuietHours(settings, new Date(2026, 0, 1, 6)), true);
  assert.equal(inQuietHours(settings, new Date(2026, 0, 1, 12)), false);
});

test('time text', () => {
  // Python's format_countdown() spellings.
  assert.equal(untilText(Date.now() + 124 * 60_000 + 20_000), '2h 04m');
  assert.equal(untilText(Date.now() + (3 * 24 + 4) * 3600_000 + 60_000), '3d 04h');
  assert.equal(untilText(Date.now() + 30_000), '<1m');
  assert.equal(untilText(Date.now() - 1000), '');
  assert.equal(countdownText('0:05:00'), '0:05:00');
  assert.equal(countdownText('-'), '');
});

let failed = 0;
for (const [name, body] of tests) {
  try { body(); console.log('ok   ' + name); }
  catch (error) { failed += 1; console.log('FAIL ' + name + '\n     ' + error.message); }
}
if (failed) process.exit(1);
console.log(tests.length + ' notification checks passed.');
