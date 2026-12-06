# Porting AI Account Hub to macOS and Linux

AI Account Hub currently ships as a Windows-first standalone PySide6
application. Its runtime path is:

```text
main.py -> ai_account_hub.app.main() -> QApplication -> MainWindow
```

The supported UI contains the Statistics workspace and Accounts
dashboard. Provider commands, account refreshes, desktop switching, local
model-metadata scanning, the system-tray widget, and Signal Rail notifications
are owned by the modules under `ai_account_hub/`.

This document is the implementation contract for a real macOS or Linux port.
The repository now contains a Linux port (platform adapter, XDG paths, Linux
launchers, Secret Service signing storage) and a Linux PyInstaller/AppImage
build script, but no signed `.app` or distro package. Do not describe either
platform as supported until the acceptance matrix at the end passes on that
operating system; see [Linux port status](#linux-port-status) for what has
been verified so far.

## Linux port status

Implemented in `ai_account_hub/platform_adapter.py` (Windows behaviour is kept
in `WindowsAdapter` and is unchanged):

- **Paths**: XDG data (`~/.local/share/ai-account-hub`), state/logs and the
  discovery report (`~/.local/state/ai-account-hub`) and cache
  (`~/.cache/ai-account-hub`); relative `XDG_*` values are ignored per the
  spec. `AI_HUB_LAUNCHER_ROOT` still keeps everything under one root. A
  pre-existing `~/.codex-account-launcher` is copied once into an empty data
  root through a staging directory; the legacy directory is never modified and
  the copy is recorded in `migrated-from-legacy-root.json` and
  `logs/migration.log`. The path helpers read the XDG variables directly
  instead of `QStandardPaths` because the backend resolves paths at import
  time, before a `QApplication` exists.
- **Provider state**: Claude/Cursor/Antigravity desktop state resolves to
  `${XDG_CONFIG_HOME:-~/.config}/{Claude,Cursor,Antigravity}`.
- **Opening files/URLs**: `QDesktopServices` first, `xdg-open` fallback.
- **Terminals**: CLI/login/logout actions run the provider command as list
  arguments inside a terminal emulator (`AI_HUB_TERMINAL`, `$TERMINAL`, the
  desktop's own terminal, then gnome-terminal, kgx, ptyxis, konsole,
  xfce4-terminal, cosmic-term, alacritty, kitty, foot, wezterm,
  x-terminal-emulator, xterm). A fixed `sh -c` wrapper receives the title,
  working directory and command only as positional parameters and applies
  `CODEX_HOME`/`CLAUDE_CONFIG_DIR` with `env NAME=value`, so nothing from a
  profile is parsed by a shell. Custom browser commands are tokenised with
  `shlex` and started without a shell.
- **Frozen child processes**: PyInstaller's `LD_LIBRARY_PATH` is restored from
  `LD_LIBRARY_PATH_ORIG` at startup so providers, terminals, browsers and
  `xdg-open` never load the bundled libraries.
- **Desktop targets**: Cursor and Antigravity desktops launch detached from a
  verified executable. Codex Desktop and Claude Desktop account switching,
  Desktop Login capture, and Desktop-cookie seeding of isolated browser
  profiles are refused on Linux with a clear message: their state paths and
  process identity are not verified there, and the Hub never stops processes by
  a broad name.
- **Discovery**: Linux candidates add `~/.claude/local`, `~/.cursor/bin`,
  nvm/bun/volta/npm user bins, Linuxbrew, `/usr/share/cursor`,
  `/usr/share/antigravity` and `claude-desktop`. No Codex Desktop is guessed.
  Isolated browser profiles use Chrome, Chromium, Edge or Brave from `PATH`
  (Snap-confined builds are skipped because they cannot write the Hub's hidden
  profile directory); otherwise Online opens the system browser.
- **Window chrome**: native decorations on macOS/Linux (`AI_HUB_FRAMELESS=1`
  restores the custom frame); the Hub title row keeps its logo and menus.
  `setDesktopFileName("ai-account-hub")` matches the Wayland app ID to the
  desktop entry.
- **Tray, Best Next and Signal Rail**: tray capability is re-checked every 5 s
  when no tray host exists at startup. With no tray geometry (always the case
  for StatusNotifierItem trays) Best Next and Signal Rail use the work-area
  corner (top-right on macOS, bottom-right otherwise). On Wayland the cursor is
  never used as an anchor, Best Next opens as a frameless top-level that hides
  when it loses focus (a `Qt.Popup` cannot map there without a transient
  parent), and Signal Rail is disabled in favour of the desktop notification
  service (`AI_HUB_SIGNAL_RAIL=1/0` overrides).
- **Resources**: `platform_adapter.app_resource()` resolves the Codex helper,
  README and docs from PyInstaller (`sys._MEIPASS`), Nuitka (beside the binary)
  or the source checkout; Help actions hide when their file is missing.
- **Logging**: Python and Qt warnings go to
  `~/.local/state/ai-account-hub/logs/ai-account-hub.log` (Qt's known AT-SPI
  bridge chatter is kept out of the file).
- **Community signing**: see [Community signing identity](#community-signing-identity).

## Non-negotiables

- Keep the Hub a pass-through dashboard and launcher. Official provider tools
  continue to own authentication, prompts, models, context, and execution.
- Never merge credentials or copy auth state between unrelated accounts.
- Use supported per-profile home/config paths such as `CODEX_HOME` and
  `CLAUDE_CONFIG_DIR`.
- Show `not exposed` when a provider does not publish quota, plan, or history.
- Keep profiles, history, browser sessions, logs, and generated discovery data
  outside the application bundle and outside Git.
- A missing provider, tray host, notification service, or optional desktop app
  must reduce capability without preventing the Hub from opening.

## Current application layout

```text
main.py                         thin exception-logging entry point
ai_account_hub/app.py           QApplication bootstrap
ai_account_hub/platform_adapter.py
                                OS decisions: paths, launches, resources,
                                window/tray policy, secure key storage
ai_account_hub/data.py          UI-facing profile and usage API
ai_account_hub/engine.py        provider discovery, refresh, launch and actions
ai_account_hub/engine_claude_desktop.py
                                Claude Desktop capture/switch flow
ai_account_hub/core/            state, history, browser and discovery logic
ai_account_hub/core/model_analytics.py
                                privacy-safe Codex/Claude session aggregation
ai_account_hub/core/benchmark_analytics.py
                                passive task cache, limit burn, density formulas
ai_account_hub/ui/main_window.py
                                standalone window and lifecycle
ai_account_hub/ui/screens/statistics_screen.py
                                personal model analytics screen and charts
ai_account_hub/ui/tray_widget.py
                                QSystemTrayIcon and Best Next popup
ai_account_hub/ui/signal_rail.py
                                custom account notifications
scripts/codex-account-limits-helper.mjs
                                Codex app-server rate-limit reader
```

There are two different launch products to account for:

1. **Source/development launch**: Python and dependencies are installed on the
   machine, then `python3 -m ai_account_hub` starts the GUI.
2. **Packaged standalone launch**: a native `.app`, Linux binary directory, or
   later AppImage contains Python, Qt, the Hub package, and required resources.

The Windows batch file is only a source-checkout bootstrap. A packaged macOS or
Linux application must not open a terminal or depend on that batch file.

## Already portable

- The main UI, themes, custom-painted Statistics charts, account cards, calendar, SQLite
  history, workers, and Signal Rail renderer use PySide6/Python APIs.
- Statistics launches `ai_account_hub.core.analytics_worker_process` with the
  active Python interpreter. Windows applies `BELOW_NORMAL_PRIORITY_CLASS`;
  macOS/Linux use `os.nice(5)`. Packages must include that module and preserve
  `python -m ai_account_hub.core.analytics_worker_process` support, or set
  `AI_HUB_ANALYTICS_IN_PROCESS=1` as a slower compatibility fallback.
- `provider_discovery.py` already has Windows, macOS, and Linux candidate sets.
- `Path.home()` and `AI_HUB_LAUNCHER_ROOT` make the runtime root configurable.
- Windows subprocess flags use `getattr(..., 0)` and become no-ops on POSIX.
- `QSystemTrayIcon.isSystemTrayAvailable()` already prevents minimize-to-tray
  from hiding the window when no tray is present.
- Provider absence is represented as a missing capability, not a startup error.

Portable Qt code still needs target-OS testing. In particular, tray geometry,
frameless windows, always-on-top tool windows, and global popup placement vary
between Cocoa, X11, and Wayland.

## Platform work inventory

| Area | Current location | Windows behavior | Port requirement |
|---|---|---|---|
| Open files/folders | `ui/main_window.py`, `engine.py`, `engine_claude_desktop.py` | `os.startfile` | Route through `QDesktopServices.openUrl(QUrl.fromLocalFile(...))`. |
| Desktop launch/stop | `engine.py`, `engine_claude_desktop.py` | PowerShell, AppX, Explorer and Windows process inspection | Add provider-specific Cocoa/Linux implementations behind one adapter. |
| Provider fallback locators | `core/locators.py`, `core/hub_core.py` | AppX, Registry/WindowsApps and `.exe` paths | Keep shared discovery first; replace compatibility fallbacks per OS. |
| Store Codex CLI staging | `core/provider_discovery.py` | Copies only the installed Store package's CLI into machine-local Hub runtime because `WindowsApps` denies direct execution | Do not carry this workaround to POSIX when `codex` is executable in place. Use the normal PATH/bundle target and preserve executable permissions. |
| Terminal launch | `engine.py` | PowerShell with a visible console | macOS Terminal/iTerm or a configured terminal; Linux terminal argv without shell interpolation. |
| Window integration | `core/palette.py`, `app.py`, `main.py` | DWM title-bar calls, AppUserModelID and Win32 crash dialog | Make these explicit no-ops on POSIX and provide native bundle metadata. |
| Browser profiles | `core/browser.py` | Chrome-family Windows paths and Win32 shared reads | Add native executable paths; keep isolated `--user-data-dir` profiles. |
| Claude Desktop state | `engine_claude_desktop.py`, `core/claude_status.py` | `%APPDATA%/Claude` and Windows processes | Map Application Support/XDG paths and provider process identity. |
| Codex helper resource | `core/hub_core.py` `HELPER_PATH` | Reads `scripts/...mjs` beside the source checkout | Resolve it from packaged application resources and include it in every build. |
| Public docs/resources | `ui/main_window.py` Help actions | Reads `README.md` and `docs/` beside the checkout | Bundle those files or hide unavailable Help actions in packaged builds. |

## Add a platform adapter

Create one module, for example `ai_account_hub/platform_adapter.py`, and move
operating-system decisions behind a small typed API:

```python
class PlatformAdapter:
    def open_path(self, path: Path) -> bool: ...
    def open_url(self, url: str) -> bool: ...
    def launch_terminal(self, argv: list[str], env: dict[str, str], cwd: Path) -> dict: ...
    def launch_desktop(self, provider: str, target: Path, workspace: Path) -> dict: ...
    def stop_desktop(self, provider: str) -> dict: ...
    def provider_state_paths(self, provider: str) -> dict[str, Path]: ...
    def app_resource(self, relative: str) -> Path: ...
    def signal_rail_fallback_corner(self) -> str: ...
```

Rules:

- Always pass subprocess arguments as a list. Never concatenate paths or
  profile data into shell commands.
- Return structured diagnostics instead of swallowing errors.
- Never stop a process by a broad name when an executable/bundle identity can
  be verified.
- Use `QDesktopServices` for normal URLs/files before shelling out to `open` or
  `xdg-open`.
- Keep Windows behavior in the Windows adapter instead of scattering new
  `sys.platform` checks through UI code.

## Runtime data paths

Prefer `QStandardPaths` in the adapter, while preserving
`AI_HUB_LAUNCHER_ROOT` as the test/portable override.

| Data | Windows today | macOS target | Linux target |
|---|---|---|---|
| Profiles/settings/history | `~/.codex-account-launcher` | `~/Library/Application Support/AI Account Hub` | `${XDG_DATA_HOME:-~/.local/share}/ai-account-hub` |
| Logs/state report | same runtime root | `~/Library/Logs/AI Account Hub` or app state root | `${XDG_STATE_HOME:-~/.local/state}/ai-account-hub` |
| Cache/icons | same runtime root | `~/Library/Caches/AI Account Hub` | `${XDG_CACHE_HOME:-~/.cache}/ai-account-hub` |
| Claude Desktop | `%APPDATA%/Claude` | `~/Library/Application Support/Claude` | `${XDG_CONFIG_HOME:-~/.config}/Claude` |
| Cursor state | `%APPDATA%/Cursor` | `~/Library/Application Support/Cursor` | `${XDG_CONFIG_HOME:-~/.config}/Cursor` |

`benchmark_analytics.py` currently keeps its numeric source/task cache in the
same SQLite file as usage history. A port may move that cache, but must keep the
privacy contract: no prompt/response text, source, diff, command, tool output,
path, account name, or email may be persisted or exported.

Do not silently move existing user data. If the port changes a default path,
implement an explicit one-time migration with a backup and a diagnostic log.

## Source launcher

The source launcher should fail clearly if dependency installation fails. Do
not use `pip install ... || true`, because that hides the actual startup error.
`Start-AI-Account-Hub.sh` implements the script below (it also uses `uv` for
uv-created environments that have no pip).

```sh
#!/usr/bin/env sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PYTHON=${PYTHON:-python3}
VENV=${AI_HUB_VENV:-"$ROOT/.venv"}

if [ ! -x "$VENV/bin/python" ]; then
  "$PYTHON" -m venv "$VENV"
fi

"$VENV/bin/python" -m pip install -r "$ROOT/requirements.txt"
"$VENV/bin/python" "$ROOT/ai_account_hub/core/provider_discovery.py" \
  --write-report --quiet || true

cd "$ROOT"
exec "$VENV/bin/python" -m ai_account_hub
```

Provider discovery is allowed to fail because the GUI can rescan and show
missing capabilities. Python/PySide installation is not allowed to fail
silently.

## Packaged standalone application

Qt for Python provides `pyside6-deploy`, which creates a native `.app` on macOS
and a Linux binary. Start with its `standalone` directory mode because this Hub
has external resources and a Node helper; move to one-file packaging only after
resource resolution is proven.

Build independently on each target operating system:

```sh
python3 -m venv .venv-build
. .venv-build/bin/activate
python -m pip install -r requirements.txt
python -m pip install nuitka
pyside6-deploy main.py --init
# Set mode=standalone, title, icon and output paths in pysidedeploy.spec.
pyside6-deploy -c pysidedeploy.spec
```

Every standalone build must contain:

- `ai_account_hub/assets/*.png`
- `scripts/codex-account-limits-helper.mjs`
- Qt platform/image/icon plugins selected by the deployment tool
- `README.md` and public `docs/*.md` if Help-menu links remain visible
- an `.icns` app icon on macOS and installed PNG/icon-theme assets on Linux

The build must not contain:

- `profiles.json`, auth files, cookies, browser profiles, history databases, or
  the developer's discovery report
- `.claude/`, `.codex-accounts/`, Local Storage, IndexedDB, logs, tests, or demo
  captures containing personal data

The Windows PyInstaller build mirrors the helper at its source-relative path,
which keeps the current `HELPER_PATH` valid in that one-folder bundle. Native
macOS and Linux packages should still route it through
`PlatformAdapter.app_resource()` and verify that spaces and non-ASCII
characters in the installed app path work. Node.js remains an external Codex
quota-probe dependency unless a later release deliberately bundles a supported
Node runtime.

Useful official deployment references:

- [Qt for Python deployment](https://doc.qt.io/qtforpython-6/deployment/index.html)
- [pyside6-deploy](https://doc.qt.io/qtforpython-6/deployment/deployment-pyside6-deploy.html)
- [Qt macOS deployment](https://doc.qt.io/qt-6/macos-deployment.html)
- [Qt Linux deployment](https://doc.qt.io/qt-6/linux-deployment.html)

## System tray and application lifecycle

`TrayController` uses `QSystemTrayIcon` and must remain capability-driven:

1. Call `QSystemTrayIcon.isSystemTrayAvailable()` before enabling hide-to-tray.
2. If unavailable, normal minimize must leave a recoverable taskbar/dock window.
3. Keep an explicit **Exit AI Account Hub** menu action that shuts down workers,
   Signal Rail windows, the popup, and the tray icon.
4. Keep close-button behavior distinct from minimize behavior. The current Hub
   exits on Close and hides only after Minimize when a tray exists.
5. Do not rely on double-click to restore on macOS; Qt documents that double
   click is unavailable when a context menu is attached. Single-click Trigger
   and the menu's Open action must both work.

Platform expectations:

- **macOS**: the tray icon is a menu-bar status item. Anchor Best Next below the
  status bar and stack Signal Rail downward from the top-right work area.
- **Linux/X11**: anchor to the tray geometry when the desktop exposes it.
- **Linux/Wayland**: global window placement and tray geometry can be restricted
  by the compositor. Detect invalid geometry and use the screen work-area
  fallback; do not keep moving the popup to the cursor.
- **No tray host**: keep the main window available and leave tray-only controls
  disabled. The Accounts dashboard and automatic refresh must still work.

Test late tray availability too. Qt can add a visible `QSystemTrayIcon` when a
tray appears after startup, but the Hub still needs to resync its popup and
availability state.

## Signal Rail notifications

Signal Rail is a Hub-owned Qt overlay, not an operating-system notification:

- `SignalRailToast` is a frameless `Qt.Tool` window with the current Hub theme.
- `SignalRailManager` shows at most three cards, pauses timeout on hover, and
  opens the relevant profile when clicked.
- The tray icon geometry chooses the monitor and corner. If geometry is invalid,
  use a platform-aware work-area corner (top-right on macOS; bottom-right on
  Windows and most Linux desktops).
- The native `QSystemTrayIcon.showMessage()` path is a fallback only. Qt warns
  that system messages can be suppressed by desktop settings, so critical state
  must also remain visible in the account card/activity history.

Port tests must cover:

- dark/light plus every Hub theme
- 100%, warning, 0%, ready, and long account/reset labels
- one, two, three, and overflow notifications
- hover pause, dismiss, account activation, and timeout cleanup
- top/bottom taskbars, macOS menu bar, multi-monitor and high-DPI scaling
- X11 and at least one Wayland compositor
- full-screen/Spaces behavior on macOS
- no extra taskbar or Dock entry for each toast

If a compositor cannot place the custom overlay reliably, disable Signal Rail
there and use the platform notification service plus in-app history. Do not show
the same event through both paths.

## Provider discovery and launch targets

- **Codex**: find `codex` on `PATH`, `~/.local/bin`, Homebrew prefixes, and the
  macOS `Codex.app` bundle when installed. Preserve `CODEX_HOME`. Linux desktop
  support must not be claimed unless a real desktop target is discovered. The
  Windows Store staging copy is an ACL workaround only; macOS/Linux ports should
  neither copy provider binaries nor assume a `provider-tools/codex` cache.
- **Claude Code**: find `claude` independently from Claude Desktop. Preserve
  `CLAUDE_CONFIG_DIR`; implement Desktop capture only after the target OS state
  paths and process lifecycle are verified.
- **Cursor**: keep Desktop, shell launcher, and `cursor-agent` as separate
  capabilities. Continue showing quota as not exposed when its CLI omits it.
- **Antigravity**: find a healthy `agy`, not a similarly named broken shim.
  Desktop login remains provider-owned.

macOS desktop bundles must be launched through `open -a`/bundle APIs rather than
executing the `.app` directory. Linux desktop targets should use a verified
executable or desktop entry. A provider installed while the Hub is running must
appear after restart; if the port adds an explicit **Rescan installations**
command, it must call the same shared scanner.

## Browser profiles and cookies

Keep one isolated browser user-data directory per Hub profile. Add native
browser candidates such as:

```text
macOS Chrome: /Applications/Google Chrome.app/Contents/MacOS/Google Chrome
macOS Edge:   /Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge
Linux:        google-chrome | chromium | chromium-browser | microsoft-edge
```

The Windows Claude cookie-seeding path uses Windows file/credential behavior.
Do not copy it mechanically to macOS or Linux. Keychain/libsecret integration
requires a separate security review. Until then, open the isolated browser and
ask for one manual login; never claim that provider CLI OAuth is a reusable web
cookie.

### Community signing identity

Public Community results remain readable on every platform. Opt-in uploads
use a per-OS secure-storage adapter in
`ai_account_hub/core/community_identity.py`: user-scoped DPAPI on Windows
(unchanged file format) and the Secret Service on Linux (`secretstorage`,
installed only on Linux through a requirements marker; the identity file keeps
only the public key and lookup attributes including the owning UID). macOS
still fails closed. A missing, locked or default-less keyring reports a clear
unavailable state before the consent dialog and never falls back. A port must
replace only the secure-storage adapter, not the signed protocol:

- macOS: store the PKCS#8 private key in Keychain with access limited to the Hub.
- Linux: store it in Secret Service/libsecret and report a clear unavailable
  state when no locked keyring exists.
- Preserve the SPKI public-key encoding, derived installation ID, canonical
  request strings, and 64-byte IEEE-P1363 ECDSA signatures.
- Never fall back to plaintext private-key storage, `profiles.json`, an
  environment variable, or a bundled shared upload secret.
- Port tests must cover create/load/delete, changed-user failure, replay
  rejection, and signed withdrawal before enabling the toggle.
  `tests/test_community_identity_storage.py` covers these for Linux with an
  in-memory Secret Service (replay rejection itself is enforced by the Worker's
  nonce table; the client test checks every signed request carries a fresh
  nonce). The real backend was also exercised against an isolated
  `gnome-keyring-daemon` on a private D-Bus session.

## Window chrome

The Hub currently uses `Qt.FramelessWindowHint` and its own title bar. Decide per
platform:

- macOS may use a native frame/traffic lights while retaining the Hub header.
- Linux may use native decorations so window-manager snapping and accessibility
  continue to work.
- Windows DWM helpers must remain guarded and no-op on POSIX.

Test keyboard movement, screen-reader names, maximize/restore, high DPI, and
multiple desktops before retaining the custom frame on a target OS.

## Linux build

`scripts/build-linux.sh` builds the Linux standalone artifact with PyInstaller
one-folder mode (`packaging/AI-Account-Hub-linux.spec`, the same resource layout
as the Windows spec). `pyside6-deploy`/Nuitka remains an option, but PyInstaller
needs no system packages and matches the Windows pipeline. The script:

1. creates `.venv-build` (uv when available) from `requirements.txt` and
   `requirements-build.txt` (`--install-deps` refreshes it);
2. runs PyInstaller into `build/linux/dist/AI-Account-Hub`;
3. runs the frozen `--smoke-test` with a temporary `HOME` and
   `AI_HUB_LAUNCHER_ROOT`, and checks the helper scripts, assets, README, docs
   and the Wayland/xcb Qt platform plugins are present;
4. fails if the bundle contains profiles, auth files, cookies, browser
   storage, history databases, logs, discovery reports, tests or other private
   paths;
5. writes `release/linux/AI-Account-Hub-<version>-linux-<arch>.tar.gz` (with
   `share/applications/ai-account-hub.desktop` and a 256 px icon) and, unless
   `--no-appimage` is given, `AI-Account-Hub-<version>-<arch>.AppImage` using
   the official `appimagetool` and type2 runtime downloaded once into
   `~/.cache/ai-account-hub-build` (`APPIMAGETOOL`/`APPIMAGE_RUNTIME` override;
   extract-and-run mode, so FUSE is not required to build);
6. smoke-tests the AppImage and writes a `.sha256.txt`.

The bundle carries the build host's glibc baseline (build on the oldest
distribution you intend to support). Node.js stays an external dependency for
Codex limit probes. `libxcb-cursor0` is only bundled when installed on the
build host; without it X11/XWayland sessions need that package on the target.

## Test commands

Source-checkout smoke test:

```sh
python3 -m compileall -q ai_account_hub

AI_HUB_LAUNCHER_ROOT="$(mktemp -d)" QT_QPA_PLATFORM=offscreen \
python3 -c 'from PySide6.QtWidgets import QApplication; from ai_account_hub.ui.main_window import MainWindow; app=QApplication([]); window=MainWindow(app); print("boots")'
```

Run platform tests with a temporary launcher root. Never point CI at a real
home directory containing provider sessions.

## Acceptance matrix

A target is complete only when all of these pass on native hardware or a real
desktop VM:

| Area | macOS | Linux X11 | Linux Wayland |
|---|---:|---:|---:|
| Source launch and frozen standalone launch | Required | Required | Required |
| Fresh first run with no providers | Required | Required | Required |
| Provider installed after startup + restart/rescan | Required | Required | Required |
| Correct data/config/cache paths | Required | Required | Required |
| Desktop, CLI, Online and Open Folder actions | Required | Required | Required |
| Tray available and tray unavailable behavior | Required | Required | Required |
| Best Next placement and account switching | Required | Required | Required |
| Signal Rail placement, stack and click behavior | Required | Required | Required/fallback |
| Auto refresh while main window is hidden | Required | Required | Required |
| Packaged resources and Codex helper resolution | Required | Required | Required |
| No console/terminal left open | Required | Required | Required |
| No private data inside build artifact | Required | Required | Required |

Finally, build and test each artifact on its target OS. A Windows build passing
offscreen Qt tests is useful, but it is not evidence that Cocoa, X11, Wayland,
bundle signing, or native provider launching works.

### Linux Wayland status (Pop!_OS 24.04, COSMIC, one machine)

Checked with a temporary `HOME` and `AI_HUB_LAUNCHER_ROOT`; no provider CLI
was installed on the test machine. Linux X11 has not been tested (an XWayland
`xcb` run needs `libxcb-cursor0`, which was not installed).

| Area | Status |
|---|---|
| Source launch and frozen standalone launch | Verified: `Start-AI-Account-Hub.sh`, the one-folder binary and the AppImage (FUSE mode) stayed up for 10-12 s with an empty log |
| Fresh first run with no providers | Verified (only `claude-desktop` was discoverable; no CLIs) |
| Provider installed after startup + restart/rescan | Not verified (discovery covered by unit tests only) |
| Correct data/config/cache paths | Data/state paths and legacy-root migration verified live; cache and provider config paths by unit test |
| Desktop, CLI, Online and Open Folder actions | Not verified live. Terminal argv is unit-tested and `cosmic-term -e` was checked by hand; Codex/Claude Desktop switching is intentionally unavailable |
| Tray available and tray unavailable behavior | Tray available verified in a scripted source run (StatusNotifierItem, no geometry); unavailable and late-tray paths not verified live |
| Best Next placement and account switching | Scripted source run: Best Next maps as a top-level window placed by the compositor; switching not verified |
| Signal Rail placement, stack and click behavior | Fallback: Signal Rail disabled on Wayland; a native notification was delivered in a scripted source run |
| Auto refresh while main window is hidden | Not verified |
| Packaged resources and Codex helper resolution | Verified, including an install path with spaces and non-ASCII characters |
| No console/terminal left open | Verified for launch |
| No private data inside build artifact | Verified by the build-script audit |
