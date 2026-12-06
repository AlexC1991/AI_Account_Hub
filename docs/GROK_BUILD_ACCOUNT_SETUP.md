# Grok Build Account Setup

AI Account Hub manages Grok Build accounts (the Grok CLI and the Grok Build
desktop app) and reads the weekly or monthly allowance that Grok Build shares
with Grok Bot. Grok Build replaces the old Cursor integration: existing Cursor
profiles are shown as Grok Build accounts and keep their history.

## Add A Grok Build Account

1. Open **Accounts** and select **Add**.
2. Choose **Grok Build** as the provider.
3. Enter a unique display name and keep the auto-derived profile path.
4. Select the new account card and press **Login**. The Grok CLI opens with
   this profile's own `GROK_HOME`, so each account keeps its own sign-in.
5. Return to the Hub and press **Refresh**.

## Usage & Limits

**Refresh** opens the Grok CLI privately, reads its `/usage` view and closes it
again. No prompt is sent to a model. The reading shows:

- the allowance used and when it resets (weekly or monthly), and
- the plan name the CLI reports, such as SuperGrok.

Grok Bot uses the same allowance but keeps no local history. Statistics
compares days with and without Grok Build work, so you can see how much of the
allowance Grok Bot probably used.

Grok Build sessions under the profile (and `~/.grok` when only one Grok
account is linked) appear in Statistics with the other providers: tokens,
models, tool calls, edits, tests and cost.

## Troubleshooting

- **Card stays "Login"**: press **Login** and finish the sign-in in the CLI.
- **"Grok Build was not found"**: install the Grok CLI (`~/.grok/bin/grok.exe`)
  or Grok Build desktop.
- **No allowance after Refresh**: sign in to the linked CLI. Reading the
  allowance needs the CLI login; the desktop login alone is not enough.

## Local Security

Per-account Grok state lives under the machine-local AI Account Hub data
directory, outside this repository. It contains authentication material. Never
copy, commit, upload, or share it.
