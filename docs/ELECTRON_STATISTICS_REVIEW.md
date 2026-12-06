# Electron Statistics review

Review date: 2026-12-05. It covers `electron/src/statistics.js`, `limits.js`, `sessions.js`, `quota.js` and `electron/bridge/*.py`, compared with the Qt edition's statistics (`ai_account_hub/ui/screens/statistics_*.py`, `core/benchmark_*.py`, `core/model_analytics.py`). The mockup is at `prototypes/electron-statistics-proposal.html`.

## 1. Grok Build was renamed, not built as a provider

The Electron app maps the legacy `cursor` key to "Grok Build" (`bridge/main.py:93-95`). It then gives Grok one data source: `bridge/grok_usage.py` starts the Grok TUI in a hidden pseudo-terminal, types `/usage` and reads one percentage and a reset date off the screen. That single number is the whole Grok statistics story:

- On the Statistics page, a Grok profile shows a meter and two external links (`statistics.js:356-385`).
- The "shared allowance by product" breakdown (Build 38%, Bot 19%, Other 6%) is **hard-coded sample data** that appears only in demo mode (`statistics.js:373-379`).
- Grok is excluded from the stats snapshot (`statistics.js:196-203`, `bridge/main.py:458`), from Sessions and from Cache & Context, so Models, Tasks and Compare never show it.
- It only works on Windows (`grok_usage.py:55`).

Grok Build 1.0.98 writes far more than that locally, and the Hub ignores all of it (from `~/.grok/docs/user-guide/17-sessions.md` and `16-subagents.md`):

| Source | Contents |
|---|---|
| `sessions/<cwd>/<id>/summary.json` | model ID, `reasoning_effort`, `agent_name`, message counts, timestamps, parent session |
| `sessions/<cwd>/<id>/signals.json` | token usage, tool and turn counters |
| `sessions/<cwd>/<id>/subagents/meta.json` | one entry per subagent; the child sessions live in the normal sessions tree |
| `sessions/<cwd>/<id>/updates.jsonl` | the full ACP stream of turns and tool calls (the equivalent of Codex/Claude JSONL) |
| `grok usage <session-id>` | JSON with session totals and every turn, including `costUsdTicks` (divide by 1e10 for USD) |
| `grok usage` | plan usage as plain output on the daemon route. This can replace the TUI scrape. |
| `grok -p … --output-format json` | `usage` with input, cache read and write, reasoning, and output tokens, plus `modelUsage` |

The format docs recommend `grok usage <id>` over reading the files directly. Parsing that output gives Grok Build the same per-model, per-effort, per-day rows that Codex and Claude Code already produce. It also gives a real **cost** figure, which neither of the other providers exposes.

**Grok Bot** has no local log. Because it draws on the same weekly allowance as Grok Build, the honest number to show is shared allowance used minus the part attributed to Grok Build, labelled "Grok Bot and other Grok use". The current page shows no number at all outside demo mode.

## 2. Subagent usage is parsed and then thrown away

- `bridge/session_history.py:85-87` reads Codex `session_meta.source.subagent.thread_spawn.parent_thread_id`.
- `session_history.py:138-141` recognises Claude Code's `subagents/` folder and `isSidechain` rows.
- Both store a `parent` on each fact. The only place it reaches the UI is a caption reading "· Subagent of 1a2b3c4d" (`sessions.js:40`).
- There is no rollup of main-agent versus subagent tokens, no subagent-type breakdown and no filter.
- The task pipeline (`benchmark_analytics.py:522`) never checks for sidechains either, so Claude subagent tokens are folded into whichever main task was running.

Grok Build (`subagents/meta.json`, persona/role/type, per-type model overrides) and Antigravity (`parent_conversation_id`, `nesting_depth`) both record the same relationship. All four providers could therefore share one Agents view.

## 3. Codex and Dots

Choosing Codex → "Dots" in the Product dropdown only shows the sentence "The Hub has no separate Dots total" (`statistics.js:388-390`). The Hub could still record the weekly allowance whenever a Dots/Work task runs, the same way the Limits page already attributes quota movement. That would show Dots as a slice of the Codex weekly bar (see the mockup) rather than leaving the view empty.

## 4. What was lost from the Qt Statistics

The Qt pages that worked well were not carried over:

| Qt edition | Electron |
|---|---|
| 6 KPI tiles: tokens, models used, context reuse, completed tasks, 5h movement, weekly movement | 4 tiles, without models used or allowance movement |
| **Token category mix** stacked bar (input / cached / cache write / reasoning / output / unclassified) | missing |
| **Model summary** table with 13 columns, including **5h burn** and **weekly burn** per model | missing |
| Burn charts that share allowance points across tasks by token weight | only on Limits, per allowance, not per model |
| Every chart: metric switcher, Focus dialog, Reset, legend toggling, wheel zoom and pan | one fixed metric per chart |
| Tokens per task, tasks per 1M tokens, token and duration quartiles | duration quartiles only |
| Normalize by 1M tokens / 10 weekly points / active hour | missing |
| Compare: per-metric baseline differences across 14 columns | median duration only |
| Combined totals or average per account | missing |
| 180- and 365-day ranges | removed (`bridge/main.py:460` rejects them) |

Electron did add useful pages: Limits history, Sessions with model switches, and Cache & Context. They were added alongside the old pages and did not replace them. The new pages also ignore Grok and Antigravity.

## 5. Antigravity

The Statistics page still says "The Hub currently detects the account and app" (`statistics.js:33`). The installed versions are app 44.9.1 and `agy` CLI 1.5.24. The CLI keeps:

- `~/.gemini/antigravity-cli/conversation_summaries.db`, which has a `conversation_summaries` table with `step_count`, `status`, `agent_name`, `parent_conversation_id`, `nesting_depth`, `last_modified_time` and `workspace_uris`. This is enough for conversation counts, activity per day, step counts and a subagent tree today.
- `conversations/<id>.db`, which has `steps` and `gen_metadata` protobuf blobs. These most likely hold per-generation model and token data and need a decoder.
- `agy -p --output-format json` and `--effort`, for headless usage. `/swarm` adds multi-agent runs.

## 6. Proposed structure

See `prototypes/electron-statistics-proposal.html`.

1. **One provider adapter contract.** Each provider (Codex, Claude Code, Grok Build, Antigravity) returns the same fact rows: `provider, account, session, parentSession, agentType, model, effort, day, input, cacheRead, cacheWrite, reasoning, output, cost?, toolCalls, status`. Each page then renders every provider with no `if grok` branches. Grok Bot is a derived row from the shared allowance.
2. **A global Agents filter** (main agent / subagents / both) in the top toolbar, applied to every page.
3. **A new Agents page**: a main-agent versus subagent stack per day, subagent share by provider, and a subagent-type table with runs, tokens, median tokens per run, duration, model and the weekly points it spent.
4. **A Grok usage page** with the same layout as Codex and Claude Code: a shared-allowance meter, the pool split per day by product, Build tokens split into main agent and subagents, and a model × effort table with cost.
5. **Overview provider cards with the same structure for every provider**, including the Codex weekly bar split into Codex and Dots, and the Grok shared pool split into Build, Bot and Other.
6. **Restore the Qt features** on Models and Compare: Token category mix, the Model summary table with 5h and weekly burn, the metric switcher, Focus and Reset, and normalization.
7. **A Data sources page** that shows, per provider, which signals are live, which can be imported, and which are unavailable, so empty charts explain themselves.

## Suggested order

1. Add a Grok Build session importer in the bridge that calls `grok usage <id>` per session and reads `summary.json` and `subagents/`. Replace the TUI scrape with `grok usage` where the daemon route supports it.
2. Carry `parent` and `agentType` through `stats()` and the task rows, then add the Agents filter and page.
3. Port Token category mix, Model summary and the burn columns from the Qt edition.
4. Add an Antigravity summaries reader for conversation counts and the subagent tree, then decode `gen_metadata`.
