# AI Account Hub Electron

The Electron edition lives alongside the original Qt application. Both editions use the established local profile format and history store. The new desktop window uses the same provider engine for Codex and Claude Code. Use one Hub window at a time for provider changes, since the official apps have a single active desktop login.

## Run on Windows

Open **AI Account Hub Setup.exe** in the **dist** folder to install the Electron edition. The setup wizard has a directory selector, Start menu and desktop shortcuts, and Windows uninstall registration. The installer bundles Electron and the Python provider bridge. Install the official provider apps or CLIs you want to use.

For a development checkout from this folder:

    npm ci
    npm start

Run the private sample workspace with **npm run demo**. Sample mode disables provider changes, publishing, and account editing.

To build the Windows x64 installer locally, install the repository's Python requirements and build requirements, then run **npm run build:win**. The artifact is currently unsigned. Run **python scripts/test_bridge.py** to check the bridge with isolated profiles and sample history.

Run **python scripts/verify_accounts.py** after the build to extract the actual installer payload and test the packaged Accounts screen and Codex refresh. This test uses Playwright and Windows' .NET Framework compiler to run a local fixture app-server, with a temporary Hub profile and history store.

## Accounts

The dashboard offers linked accounts, searching and sorting, month and week calendars, daily history, refresh, documented provider links, and per-profile desktop and CLI actions. **Switch desktop** on a Codex profile invokes the original close, credential handoff, and relaunch workflow. **Dry run** checks the prerequisites without closing Codex. Best next account is available from the native tray menu, and desktop limit alerts are available in Preferences.

The legacy profile key for Cursor remains readable and appears as **Grok Build** in Electron. On Windows, Refresh reads the officially signed-in Grok Build CLI's `/usage` view for the linked profile and shows its reported allowance and calendar reset. Grok Bot account switching and redeemable resets are available in the official Bot application. Codex grants can be redeemed inside the Hub.

## Statistics

The Accounts dropdown lists only linked, visible profiles and supports All linked accounts. Overview shows account limits and coverage. Models keeps a separate daily model chart per provider and compares observed reasoning settings for one model. Agents splits work tokens between the main agent and subagents for Codex, Claude Code, Grok Build and Antigravity, with a breakdown by subagent type. Antigravity tokens, thinking and cache reads come from the agy CLI's conversation databases, and subagents from its conversation index. Grok Build turns, models and cost come from each session's local usage.json. Grok usage shows the shared allowance, Grok Build work and cost by model and reasoning setting, and allowance used on days without Grok Build work, which is likely Grok Bot or other Grok use. Productivity shows recorded work. Compare uses medians, quartiles, and a baseline. Community uses its own public filters. You can preview each aggregate, submit once, opt in to daily sharing, or withdraw submissions from this Electron installation.

Grok Build's reported quota is separate from token history, a per-product Grok Bot breakdown, and redeemable reset credits. The provider views link to usage surfaces for data the Hub cannot import. Demo mode shows both a shared Grok allowance and separate legacy meters.

