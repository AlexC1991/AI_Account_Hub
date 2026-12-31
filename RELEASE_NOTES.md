# AI Account Hub 1.4.7

Release date: 31 December 2026

Installed (Electron) app. The Python app's source gets the longer Claude check
and the "limit reached" fix; its version stays at 1.4.0.

- Fixed repeated Claude Code notifications while the weekly limit was used up.
  They were refresh problem cards: checking Claude's usage takes about 30
  seconds with a lot of recent sessions, and the app gave up after 45. It now
  waits up to 150 seconds.
- A refresh problem gets a notification only after three failed checks in a
  row, and only once until a check works again.
- A failed check no longer hides a "limit reached" or "ready again"
  notification that follows it.
- One slow account no longer loses the readings of the others in a refresh.
- The optional "resets soon" notice skips a 5-hour reset while the weekly limit
  is used up.

# AI Account Hub 1.4.6

Release date: 23 December 2026

Installed (Electron) app. The Python app's source gets the same "ready again"
rule; its version stays at 1.4.0.

- Each reset now gives one notification, once a reading shows usage is really
  back. Before, a "limit reset" card came from a timer before anything had been
  checked, and "Account ready again" could follow twice, once still at 0%.
- At a reset the app reads the account quietly, and checks again about 2 and 6
  minutes later if the provider still reports the old usage.
- No "ready again" while another limit is used up, such as a 5-hour reset with
  no weekly usage left.
- Settings: "The moment a limit is due to reset" is gone along with its card.
  The optional notice 10 minutes before a reset stays.

# AI Account Hub 1.4.5

Release date: 20 December 2026

Installed (Electron) app only. The Python app stays at 1.4.0.

- Codex reset checks now work as in the Python app. Codex can briefly report a
  limit as reset when it isn't, so a reset only counts once a second reading a
  minute later agrees. The installed app lost the first reading between checks,
  so accounts stayed on "Verifying Codex reset" indefinitely. It now keeps it,
  and a reset is confirmed (or the limit kept) about a minute later.
- Open Desktop, sign-in and the other account buttons work while a refresh or
  reset check is running, as in the Python app. Only Refresh waits for the
  refresh in progress.

# AI Account Hub 1.4.4

Release date: 20 December 2026

Installed (Electron) app only. The Python app stays at 1.4.0.

- Account notifications no longer appear inside the app; they're Windows
  notifications only. The app's sidebar shows a Notifications section only
  when an update is available or ready, and it goes away after Later or
  once the update is installed.

# AI Account Hub 1.4.3

Release date: 20 December 2026

Installed (Electron) app only. The Python app stays at 1.4.0.

- Simpler Windows notifications: what happened in bold, the account name, and
  the 5-hour and weekly (or monthly) bars with % left and when each resets,
  plus an × to close. No description, no small text and no buttons. Clicking
  the card still opens that account in the Hub.

# AI Account Hub 1.4.2

Release date: 20 December 2026

Installed (Electron) app only. The Python app stays at 1.4.0.

- After updating, the "Update ready to install" card no longer stays in the
  sidebar. Update cards for the version you're running, or an older one, are
  removed when the app starts.
- Restart now on an update card whose download is no longer waiting opens the
  Software update window, instead of doing nothing.
- Later (and OK) on a sidebar card removes that card.
- Settings opens with the focus on the section that's showing.

# AI Account Hub 1.4.1

Release date: 20 December 2026

An update to the installed (Electron) app only. The Python app stays at 1.4.0.

## Updates That Work

- CodeRook's download sometimes fails for a moment. The app used to give up
  silently until its next check, six hours later. It now retries the download
  after 10 seconds, 30 seconds and 90 seconds, then every 30 minutes.
- A new Software update window: what's installed, what's new, the release
  notes, a full download bar with megabytes and percentage, and Restart now
  once it's ready. Restart installs the update silently and opens the app
  again on the new version.
- Help > Check for updates… opens that window and checks straight away.
  Clicking Download on an update notification opens it too.
- Every step is written to logs/updates.log in the app's settings folder.

## Settings

- Customize is now Settings (also File > Settings…, Ctrl+,).
- Settings is a fixed-size window with sections on the left: General,
  Appearance, Notifications, Updates and Community. Changing a setting or
  switching sections no longer moves or resizes it, and an open list is no
  longer reset while you change something else.

# AI Account Hub 1.4.0

Release date: 19 December 2026

This release gives the installed (Electron) app its own notification cards and a
Notifications list in the sidebar, stops background checks opening terminal
windows, and makes Refresh recheck everything about an account, not only usage.
Both apps get the account fixes; the Python app's notifications are unchanged.

## New Notification Cards In The Installed App

- One card design for Windows notifications and the sidebar: the account name,
  provider and plan, a status label (Ready, Limit hit, Running low, Signed out,
  Problem, Soon, Reset, Linked, Update), and the usage left as a percentage.
- Two usage bars, 5-hour and Weekly (Monthly on plans that reset monthly), each
  with a live "Resets in" countdown. The bar the alert is about is highlighted.
- Limit and running-low cards name the best other account to switch to.
- Buttons on every card: Open in Desktop, Switch to the best account, Snooze 1h
  (silences that account's running-low alerts for an hour), Sign in, Retry,
  Download and Restart now for updates.
- A Notifications section above the Activity log shows the latest three cards,
  with the same buttons.

## No More Terminal Windows

- The Antigravity CLI (agy) started its own updater in a visible console window
  every 15 to 20 minutes while the Hub read Gemini usage. The Hub now turns that
  update check off for its own background reads, in both apps. agy still updates
  itself when you use it.

## Refresh Rechecks Everything

- Codex: a reset that was still being checked no longer leaves the account stuck
  on Checking in the installed app. The Hub rechecks it every 15 seconds until
  the reset is confirmed, even with Auto Refresh off.
- Codex: the account's email and plan are read from Codex itself, and free plans
  are labelled Monthly with a 30-day reset.
- Calendar: reset markers repeat at the account's real period (monthly, weekly
  or a custom number of days) and move when the reset date moves.
- Claude Code: reset times are read from Claude's usage service when the CLI
  gives none, and the account details show extra usage and any saved resets.
- Grok Build: an account whose membership has lapsed now shows as Free instead
  of keeping the old Premium plan.

# AI Account Hub 1.3.0

Release date: 13 December 2026

This release brings the installed (Electron) app's notifications up to the
Python app's Signal Rail, adds new kinds of notification, and lets the installed
app update itself.

## Signal Rail Notifications In The Installed App

- Notifications are Hub-styled Signal Rail cards instead of plain Windows
  toasts: provider icon, account and provider, the percentage left, a reset or
  ready countdown and a progress bar, in your theme and palette.
- Cards stack beside the tray (up to three), pause while the pointer is over
  them, never take keyboard focus, and open that account when clicked.
- The rules now match the Python app: resets are spotted from a jump in usage
  left, a low warning does not repeat until the account recovers, both windows
  low makes one "Account nearly exhausted" card, and limit reached shows when
  the account is ready again.
- The Claude Desktop account in use now gets low-usage and limit warnings.
- Warnings are checked whenever accounts are read, not only after Refresh, so
  switching into an account that is already low warns at once.
- Notifications are on by default, as in the Python app. Settings gained
  Send test and Reset defaults.

## New Notifications

- A card at the moment a 5-hour or weekly limit is due to reset, followed by a
  refresh of that account to confirm it, with an optional warning 10 minutes
  before.
- Limit reached names the best next account and opens it when clicked.
- Sign-in needed, account refresh problems, background refresh failures and
  Community sharing that was not sent.
- Claude Desktop sign-in captured.
- Quiet hours, a choice of providers to hear about, and a list of recent
  notifications in Customize.

## Automatic Updates

- The installed app checks for new releases on CodeRook a minute after start
  and every six hours, downloads them in the background and offers
  Restart and install. Customize has an Updates section with Check for updates
  and a switch for automatic downloads.
- Version 1.2.0 cannot update itself: install 1.3.0 once by hand, and later
  versions arrive on their own.

# AI Account Hub 1.2.0

Release date: 6 December 2026

This release comes in two forms: the portable app you know (ZIP) and a new
installed desktop app (Setup). Both read the same profiles, history and plan
records, so you can switch between them.

## Grok Build Replaces Cursor

- Cursor accounts are now **Grok Build** accounts. Existing profiles keep their
  id, history and folders; nothing needs relinking.
- Refresh checks the Grok CLI and Grok Build desktop sign-ins and reads the
  weekly or monthly allowance from the Grok CLI's `/usage` view, without
  sending a prompt. The plan name (for example SuperGrok) comes with it.
- Login, Device login, Logout, CLI and Desktop open Grok Build with the
  profile's own `GROK_HOME`, so each account keeps its own sign-in.
- Grok Build links, icon and setup guide replace the Cursor ones.

## Every Provider In Statistics

- Grok Build and Antigravity sessions are read into Statistics in the same
  shape as Codex and Claude Code: tokens, models, turns, tool calls, edits,
  tests, cost and context, side by side with the other providers.
- The account scope lists every provider and account, not only Codex and
  Claude.

## Behaviour

A new page that answers whether a model actually does the work:

- **Did it do the work?** Problem turns, turns that finished after a failed
  tool call or test, code changed without tests, work redone in the next turn,
  and turns you interrupted, per model.
- **Long context**: the same measures by how full the context was when the turn
  started (under 25% up to over 75%, and after a compaction), so a model that
  degrades with long context shows a rising line.
- **Over time**: week by week or day by day, with newly seen models marked.
- **Sessions**: each session with six or more turns, first half against second
  half, to show sessions that wear down.

## Limits And Plans

- A rebuilt **Limits** page: every allowance with what is left, when it resets
  and how old the reading is; the selected allowance's history, use per day and
  a pace estimate ("runs out in 30h", "about 70% by reset").
- **Plans**: record the day each plan started (for example Max 5x, then Pro).
  Plans a provider reports are recorded on refresh. Each plan period is
  compared on fresh tokens, turns and edits per active day, days at the limit,
  and tokens per 1% of the weekly allowance, which shows how much further one
  plan stretched than another.
- For Grok, days with and without Grok Build work separate Grok Build from Grok
  Bot use of the shared allowance (installed app).

## Installed Desktop App

- New Windows installer with the Accounts, Statistics (Overview, Behaviour,
  Agents, Limits, Models, Sessions, Tasks, Cache & Context, Compare,
  Community) and tray widget.
- **Start with Windows** in Customize: the Hub starts in the system tray when
  you sign in to Windows. Windows keeps the setting, so it is also visible in
  Task Manager's Startup apps.

## Fixes

- Codex Desktop switching: when two auth files were written in the same clock
  tick, the newer `last_refresh` now decides which login is kept.
- Codex runs that edit through `apply_patch` inside `exec` count as edits, and
  Claude Code interruptions are recorded as interrupted turns.

## Install Or Upgrade

- **Portable app**: download and extract `AI-Account-Hub-1.2.0-windows-x64.zip`
  and run `AI-Account-Hub.exe`.
- **Installed app**: run `AI-Account-Hub-1.2.0-Setup.exe`.
  If an earlier test build of the app is running in the system tray, quit it
  first: only one copy of the app runs at a time.
- Existing profiles and history under `%USERPROFILE%\.codex-account-launcher`
  are reused automatically by both editions.

Neither executable is code-signed, so Windows may show a SmartScreen warning.
SHA-256 checksums are attached for both downloads.

# AI Account Hub 1.1.2

Release date: 13 August 2026

Recent Codex authentication behavior exposed a stale-token handling bug that
could make switching accounts appear to enforce a single active connection.
The Hub could leave two independently refreshed copies of one login and later
overwrite a fresh relogin with an older invalidated Desktop credential.

## Codex Desktop Authentication

- Codex Desktop switching now transfers one live credential instead of leaving
  independently refreshed copies in the profile and shared Desktop homes.
- Active-account Login, Refresh, Status, Doctor, reset-credit and CLI actions
  use the same shared credential as Codex Desktop.
- Legacy duplicate credentials are reconciled by account identity and freshness;
  a newer relogin is never overwritten by an older Desktop token.
- Hub-owned credential operations no longer overlap, and current
  `token_revoked` / invalidated-OAuth errors are reported as login failures.
- The **In use** marker follows the stable profile home instead of a possibly
  duplicated or renamed display name.

## Additional Fix

- Cached and offline Statistics views now anchor their date range to the
  snapshot that produced them, so valid historical rows do not disappear as
  the wall-clock date advances.

## Verification

- The complete Python and Qt suite passes with 136 tests and one intentional
  platform skip.
- The original multi-account failure was reproduced with legacy duplicate
  credentials, and the corrected switch flow was verified with a live account.

## Install Or Upgrade

Download and extract `AI-Account-Hub-1.1.2-windows-x64.zip`. Existing profiles,
history, and account labels under `%USERPROFILE%\.codex-account-launcher` are
reused automatically. The first **Open Desktop** switch safely reconciles any
duplicate credentials left by an older Hub version.

# AI Account Hub 1.1.1

Release date: 13 July 2026

This patch release corrects Statistics attribution, limit-window analysis, and
Community chart behavior introduced during the 1.1 feature release.

## Statistics Fixes

- Claude branch and copied-transcript messages are globally deduplicated by
  provider message ID before task and token totals are calculated.
- Codex shared Desktop history is counted once at provider scope instead of
  being duplicated across individual Codex accounts.
- All Codex, All Claude, and individual-account scopes remain separate, with
  explicit Combined totals and Average per provider account modes.
- Provider token totals and task-derived work tokens are labelled separately.
  Missing task, active-time, or limit evidence remains Not exposed instead of
  becoming a false zero.
- Daily chart values reconcile with their selected-range totals, including the
  per-provider-account average view.
- Unique files are deduplicated per account before provider-account averages;
  additive file touches remain a separate metric.

## Limits And Token Categories

- Limit history now records short and weekly window labels.
- Legacy Codex rows enter the 5-hour burn series only when their reset timing
  matches a real short window and does not duplicate weekly data.
- Claude's independently exposed 5-hour and weekly windows remain separate.
- Token category charts fold separately exposed reasoning tokens into Output
  for cross-provider presentation while raw analytics and exports retain the
  provider reasoning counter.
- Limit lines use solid segments between adjacent observations and dashed
  bridges across days without snapshots, preserving continuity without
  inventing zero usage.

## Community Fixes

- Community uploads preserve fractional per-provider-account daily averages
  instead of truncating them to integers.
- Public absolute values use per-contributor-day means so installations with
  more provider accounts do not inflate community comparisons.
- Seven, 30, and 90-day ratios are recalculated from the selected daily range.
- Lines is restored as the default Community chart.
- Synthetic staging lines now have distinct model-specific daily movement
  instead of repeating one constant ratio across every date. Real cohorts are
  never transformed and continue to use contributed daily values.
- Community dots now use live data coordinates rather than fixed model slots.
  The active ranking selects the metric pair, visible values define both axes,
  and marker size represents observation volume.

## Verification

- The complete Python and Qt suite passes with 122 tests and one intentional
  platform skip.
- The Cloudflare Worker passes TypeScript checking and Wrangler dry-run build.
- The Windows portable application builds and passes its frozen smoke test.
- Prompt text, response text, source code, diffs, file paths, account names,
  email addresses, provider credentials, and project names are not added to
  Statistics or Community payloads.

## Install Or Upgrade

1. Download and extract `AI-Account-Hub-1.1.1-windows-x64.zip`.
2. Run `AI-Account-Hub.exe`.
3. Existing profiles and history remain under
   `%USERPROFILE%\.codex-account-launcher` and are reused automatically.

AI Account Hub remains Windows-first. The executable is not code-signed, so
Windows may show a SmartScreen warning. The release includes a SHA-256 checksum
for verifying the downloaded ZIP.
