"""Operating-system decisions for AI Account Hub.

Every place where Windows, macOS and Linux genuinely differ asks this module
instead of scattering ``sys.platform`` checks through UI and engine code:

* runtime data/state/cache roots (``AI_HUB_LAUNCHER_ROOT`` stays the
  portable/test override on every platform),
* opening files and URLs (``QDesktopServices`` first),
* launching provider CLIs in a terminal and provider desktop apps, always with
  list arguments and never through shell interpolation,
* provider state paths (``%APPDATA%`` versus XDG / Application Support),
* packaged resource resolution for source, PyInstaller and Nuitka layouts,
* window chrome, Signal Rail and tray-popup placement policy,
* the secure key storage used by opt-in Community uploads.

The module deliberately imports no Qt at import time: ``main.py`` and
``provider_discovery.py`` use it before a ``QApplication`` exists.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

_logger = logging.getLogger(__name__)

LINUX_APP_DIR = "ai-account-hub"
MACOS_APP_DIR = "AI Account Hub"
LEGACY_ROOT_NAME = ".codex-account-launcher"
DESKTOP_FILE_NAME = "ai-account-hub"
MIGRATION_MARKER = "migrated-from-legacy-root.json"
# Files that identify a populated Hub data root. A root holding any of them is
# never overwritten by the legacy-root migration.
_DATA_ROOT_MARKERS = (
    "profiles.json",
    "ai-hub-calendar-settings.json",
    "ai-hub-history.sqlite3",
)


def platform_key(value: str | None = None) -> str:
    """Normalize Python and human platform names into three adapter keys."""

    raw = (value or sys.platform or "").lower()
    if raw.startswith(("win", "cygwin", "msys")):
        return "windows"
    if raw.startswith(("darwin", "mac")):
        return "macos"
    return "linux"


# --------------------------------------------------------------------------
# Runtime paths
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class RuntimePaths:
    """Where the Hub keeps its own machine-local files."""

    data: Path      # profiles, settings, history, browser profiles, identities
    state: Path     # logs and the generated discovery report
    cache: Path     # disposable icon cache
    legacy: Path    # the pre-port Windows-style root (~/.codex-account-launcher)
    overridden: bool = False

    @property
    def logs(self) -> Path:
        return self.state / "logs"


def _home(env: Mapping[str, str], home: Path | None) -> Path:
    if home is not None:
        return Path(home).expanduser()
    return Path.home()


def _xdg_dir(env: Mapping[str, str], variable: str, fallback: Path) -> Path:
    # The XDG Base Directory spec says relative values are invalid and must be
    # ignored, which also protects against a stray "." in the environment.
    raw = str(env.get(variable, "") or "").strip()
    if raw and os.path.isabs(os.path.expanduser(raw)):
        return Path(os.path.expanduser(raw))
    return fallback


def runtime_paths(
    env: Mapping[str, str] | None = None,
    system: str | None = None,
    home: Path | None = None,
) -> RuntimePaths:
    """Resolve the Hub runtime roots for one platform.

    ``AI_HUB_LAUNCHER_ROOT`` keeps everything under one directory on every
    platform (tests, portable use). Windows keeps its historical single root.
    Linux follows XDG; macOS follows the Application Support/Logs/Caches
    convention.
    """

    environment = os.environ if env is None else env
    user_home = _home(environment, home)
    legacy = user_home / LEGACY_ROOT_NAME
    override = str(environment.get("AI_HUB_LAUNCHER_ROOT", "") or "").strip()
    if override:
        root = Path(override).expanduser()
        return RuntimePaths(root, root, root, legacy, overridden=True)
    current = platform_key(system)
    if current == "windows":
        return RuntimePaths(legacy, legacy, legacy, legacy)
    if current == "macos":
        library = user_home / "Library"
        return RuntimePaths(
            library / "Application Support" / MACOS_APP_DIR,
            library / "Logs" / MACOS_APP_DIR,
            library / "Caches" / MACOS_APP_DIR,
            legacy,
        )
    return RuntimePaths(
        _xdg_dir(environment, "XDG_DATA_HOME", user_home / ".local" / "share") / LINUX_APP_DIR,
        _xdg_dir(environment, "XDG_STATE_HOME", user_home / ".local" / "state") / LINUX_APP_DIR,
        _xdg_dir(environment, "XDG_CACHE_HOME", user_home / ".cache") / LINUX_APP_DIR,
        legacy,
    )


def _append_diagnostic(paths: RuntimePaths, message: str) -> None:
    try:
        paths.logs.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        with (paths.logs / "migration.log").open("a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {message}\n")
    except OSError:
        _logger.debug("Could not write migration diagnostic", exc_info=True)


def migrate_legacy_data(paths: RuntimePaths | None = None) -> dict:
    """Explicit one-time copy of ``~/.codex-account-launcher`` into the new root.

    Only runs when the platform root differs from the legacy root and the new
    data root has no Hub data yet. The legacy directory is never modified or
    deleted: it stays behind as the backup. A marker file plus a line in
    ``logs/migration.log`` record exactly what happened.
    """

    paths = paths or runtime_paths()
    if paths.overridden or paths.data == paths.legacy:
        return {"state": "not-applicable"}
    marker = paths.data / MIGRATION_MARKER
    if marker.exists():
        return {"state": "already-migrated"}
    if not paths.legacy.is_dir():
        return {"state": "no-legacy-data"}
    if paths.data.exists() and any((paths.data / name).exists() for name in _DATA_ROOT_MARKERS):
        message = (
            f"Legacy data at {paths.legacy} was left untouched because {paths.data} "
            "already contains AI Account Hub data."
        )
        _append_diagnostic(paths, message)
        return {"state": "skipped-existing", "message": message}
    if paths.data.exists() and any(paths.data.iterdir()):
        message = f"Legacy migration skipped: {paths.data} is not empty."
        _append_diagnostic(paths, message)
        return {"state": "skipped-nonempty", "message": message}

    staging = paths.data.parent / f".{paths.data.name}.migrating-{os.getpid()}"
    try:
        paths.data.parent.mkdir(parents=True, exist_ok=True)
        if staging.exists():
            shutil.rmtree(staging)
        shutil.copytree(
            paths.legacy,
            staging,
            symlinks=True,
            # Logs and the icon cache belong to the state/cache roots and are
            # regenerated; the discovery report is machine-generated too.
            ignore=shutil.ignore_patterns("logs", "icon-cache", "provider-discovery.json"),
        )
        copied = sum(len(files) for _root, _dirs, files in os.walk(staging))
        if paths.data.exists():
            paths.data.rmdir()  # empty, checked above
        os.replace(staging, paths.data)
        record = {
            "from": str(paths.legacy),
            "to": str(paths.data),
            "copiedFiles": copied,
            "legacyKeptAsBackup": True,
            "migratedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        marker.write_text(json.dumps(record, indent=2), encoding="utf-8")
        _append_diagnostic(
            paths,
            f"Copied {copied} file(s) from {paths.legacy} to {paths.data}. "
            "The legacy directory was kept unchanged as a backup.",
        )
        return {"state": "migrated", **record}
    except OSError as error:
        try:
            shutil.rmtree(staging, ignore_errors=True)
        except OSError:
            pass
        message = f"Legacy migration from {paths.legacy} failed and was rolled back: {error}"
        _append_diagnostic(paths, message)
        _logger.warning(message)
        return {"state": "failed", "message": message}


# --------------------------------------------------------------------------
# Frozen/packaged resources
# --------------------------------------------------------------------------


def source_root() -> Path:
    """Repository root of a source checkout (holds scripts/, docs/, main.py)."""

    return Path(__file__).resolve().parent.parent


def resource_roots() -> list[Path]:
    """Candidate roots for bundled resources, most specific first."""

    roots: list[Path] = []
    bundle = getattr(sys, "_MEIPASS", None)  # PyInstaller one-folder/one-file
    if bundle:
        roots.append(Path(bundle))
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        # Nuitka standalone and plain frozen layouts keep data beside the binary.
        roots.append(Path(sys.executable).resolve().parent)
    roots.append(source_root())
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def app_resource(relative: str) -> Path:
    """Resolve a bundled resource such as ``scripts/…mjs`` or ``docs/…md``.

    Returns the first existing candidate, or the primary candidate when none
    exists so callers can report the exact expected path.
    """

    parts = Path(relative)
    candidates = [root / parts for root in resource_roots()]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False) or getattr(sys, "_MEIPASS", None))


def self_launch_argv() -> list[str]:
    """Command that starts another Hub instance (used by the demo window)."""

    if is_frozen():
        return [sys.executable]
    return [sys.executable, "-m", "ai_account_hub"]


# --------------------------------------------------------------------------
# Terminal launch (POSIX)
# --------------------------------------------------------------------------

# A fixed wrapper script. Profile data (paths, titles, account names) is only
# ever passed as positional arguments, so nothing user-controlled is parsed by
# the shell. It prints a banner, runs the command, and keeps the window open
# like the Windows ``-NoExit`` console so login output stays readable.
_TERMINAL_WRAPPER = (
    'printf "%s\\n\\n" "$1"; shift; '
    'cd -- "$1" 2>/dev/null; shift; '
    '"$@"; status=$?; '
    'printf "\\n[exit %s] Press Enter to close this window." "$status"; '
    "read -r _unused"
)

# name -> function(executable, title, cwd, argv) -> argv
_TERMINALS = {
    "cosmic-term": lambda exe, title, cwd, argv: [exe, "--working-directory", cwd, "-e", *argv],
    "kgx": lambda exe, title, cwd, argv: [exe, "--title", title, "--working-directory", cwd, "--", *argv],
    "ptyxis": lambda exe, title, cwd, argv: [exe, "--new-window", "--working-directory", cwd, "--", *argv],
    "gnome-terminal": lambda exe, title, cwd, argv: [exe, "--title", title, "--working-directory", cwd, "--", *argv],
    "konsole": lambda exe, title, cwd, argv: [exe, "--workdir", cwd, "-p", f"tabtitle={title}", "-e", *argv],
    "xfce4-terminal": lambda exe, title, cwd, argv: [exe, "--title", title, "--working-directory", cwd, "-x", *argv],
    "alacritty": lambda exe, title, cwd, argv: [exe, "--title", title, "--working-directory", cwd, "-e", *argv],
    "kitty": lambda exe, title, cwd, argv: [exe, "--title", title, "--directory", cwd, *argv],
    "foot": lambda exe, title, cwd, argv: [exe, "--title", title, "--working-directory", cwd, *argv],
    "wezterm": lambda exe, title, cwd, argv: [exe, "start", "--cwd", cwd, "--", *argv],
    "x-terminal-emulator": lambda exe, title, cwd, argv: [exe, "-e", *argv],
    "xterm": lambda exe, title, cwd, argv: [exe, "-T", title, "-e", *argv],
}
_GENERIC_TERMINAL = lambda exe, title, cwd, argv: [exe, "-e", *argv]  # noqa: E731
_TERMINAL_ORDER = (
    "gnome-terminal", "kgx", "ptyxis", "konsole", "xfce4-terminal", "cosmic-term",
    "alacritty", "kitty", "foot", "wezterm", "x-terminal-emulator", "xterm",
)
_DESKTOP_TERMINALS = {
    "cosmic": ("cosmic-term",),
    "gnome": ("kgx", "ptyxis", "gnome-terminal"),
    "kde": ("konsole",),
    "xfce": ("xfce4-terminal",),
}


def terminal_candidates(env: Mapping[str, str] | None = None) -> list[tuple[str, str]]:
    """Return ``(template name, executable)`` pairs in preference order."""

    environment = os.environ if env is None else env
    search = environment.get("PATH")
    ordered: list[tuple[str, str]] = []

    def add(name: str, command: str) -> None:
        resolved = shutil.which(command, path=search) if os.sep not in command else (
            command if os.access(command, os.X_OK) else None
        )
        if resolved and all(resolved != existing for _n, existing in ordered):
            ordered.append((name, resolved))

    for variable in ("AI_HUB_TERMINAL", "TERMINAL"):
        raw = str(environment.get(variable, "") or "").strip()
        if raw:
            command = shlex.split(raw)[0] if raw else ""
            name = Path(command).name
            add(name if name in _TERMINALS else "generic", command)
    desktop = str(environment.get("XDG_CURRENT_DESKTOP", "") or "").lower()
    for key, names in _DESKTOP_TERMINALS.items():
        if key in desktop:
            for name in names:
                add(name, name)
    for name in _TERMINAL_ORDER:
        add(name, name)
    return ordered


def terminal_argv(
    argv: list[str],
    env_overrides: Mapping[str, str] | None,
    cwd: Path,
    title: str,
    terminal: tuple[str, str],
) -> list[str]:
    """Build the complete list-argv for one terminal emulator.

    Environment overrides are applied with ``env NAME=value`` inside the
    terminal because some emulators (gnome-terminal, cosmic-term) hand the
    command to an already-running server that does not inherit our process
    environment.
    """

    name, executable = terminal
    inner = ["env", *(f"{key}={value}" for key, value in (env_overrides or {}).items()), *argv]
    wrapped = ["sh", "-c", _TERMINAL_WRAPPER, "ai-account-hub", title, str(cwd), *inner]
    builder = _TERMINALS.get(name, _GENERIC_TERMINAL)
    return builder(executable, title, str(cwd), wrapped)


# --------------------------------------------------------------------------
# Browsers
# --------------------------------------------------------------------------

_LINUX_BROWSER_COMMANDS = (
    "google-chrome-stable",
    "google-chrome",
    "microsoft-edge-stable",
    "microsoft-edge",
    "brave-browser",
    "chromium",
    "chromium-browser",
)
_MACOS_BROWSERS = (
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
)


# --------------------------------------------------------------------------
# Qt platform plugin choice (Linux)
# --------------------------------------------------------------------------

_XCB_CURSOR_LIBRARY = "libxcb-cursor.so.0"
_SYSTEM_LIBRARY_DIRS = (
    "/usr/lib/x86_64-linux-gnu",
    "/usr/lib/aarch64-linux-gnu",
    "/usr/lib64",
    "/usr/lib",
    "/lib/x86_64-linux-gnu",
    "/lib64",
    "/lib",
)


@dataclass(frozen=True)
class QtPlatformChoice:
    platform: str | None  # value for QT_QPA_PLATFORM, or None to leave Qt's default
    reason: str


def is_wayland_session(env: Mapping[str, str] | None = None) -> bool:
    environment = os.environ if env is None else env
    session = str(environment.get("XDG_SESSION_TYPE", "") or "").strip().lower()
    return session == "wayland" or bool(str(environment.get("WAYLAND_DISPLAY", "") or "").strip())


def xcb_platform_loadable() -> bool:
    """Whether Qt's xcb plugin can load: Qt 6.5+ needs libxcb-cursor.

    Checks the dynamic loader first (covers LD_LIBRARY_PATH and a bundled
    copy), then the usual system and bundle directories.
    """

    try:
        import ctypes

        ctypes.CDLL(_XCB_CURSOR_LIBRARY)
        return True
    except OSError:
        pass
    directories = [*_SYSTEM_LIBRARY_DIRS]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        directories.insert(0, str(bundle))
    return any(os.path.exists(os.path.join(directory, _XCB_CURSOR_LIBRARY)) for directory in directories)


def choose_qt_platform(env: Mapping[str, str], xcb_loadable=xcb_platform_loadable) -> QtPlatformChoice:
    """Decide whether the Hub should run through XWayland.

    ``QT_QPA_PLATFORM`` from the user is never overridden. ``AI_HUB_QT_PLATFORM``
    may be ``wayland`` (native, compositor-placed popups) or ``xcb``/``x11``
    (force XWayland on any Wayland desktop). By default only COSMIC, which
    ignores client positions but honours override-redirect windows, switches.
    """

    if str(env.get("QT_QPA_PLATFORM", "") or "").strip():
        return QtPlatformChoice(None, "QT_QPA_PLATFORM set by the user")
    preference = str(env.get("AI_HUB_QT_PLATFORM", "") or "").strip().lower()
    if preference in {"wayland", "native", "default", "0", "off"}:
        return QtPlatformChoice(None, "AI_HUB_QT_PLATFORM keeps the default platform")
    if not is_wayland_session(env):
        return QtPlatformChoice(None, "not a Wayland session")
    if not str(env.get("DISPLAY", "") or "").strip():
        return QtPlatformChoice(None, "XWayland is not available (DISPLAY unset)")
    forced = preference in {"xcb", "x11", "xwayland", "1", "on"}
    desktop = str(env.get("XDG_CURRENT_DESKTOP", "") or "").lower()
    if not forced and "cosmic" not in desktop:
        return QtPlatformChoice(None, "desktop places Wayland popups itself")
    if not xcb_loadable():
        return QtPlatformChoice(
            None, f"Qt xcb plugin cannot load ({_XCB_CURSOR_LIBRARY} missing; install libxcb-cursor0)"
        )
    return QtPlatformChoice("xcb", "XWayland: positionable tray popups" + (" (forced)" if forced else " on COSMIC"))


# --------------------------------------------------------------------------
# Adapters
# --------------------------------------------------------------------------


class PlatformAdapter:
    """Shared behaviour; subclasses override what their OS does differently."""

    system = "linux"

    # ---- identity ----
    @property
    def is_windows(self) -> bool:
        return self.system == "windows"

    @property
    def is_macos(self) -> bool:
        return self.system == "macos"

    @property
    def is_linux(self) -> bool:
        return self.system == "linux"

    # ---- paths ----
    def runtime_paths(self, env: Mapping[str, str] | None = None) -> RuntimePaths:
        return runtime_paths(env, self.system)

    def config_home(self, env: Mapping[str, str] | None = None) -> Path:
        environment = os.environ if env is None else env
        return _xdg_dir(environment, "XDG_CONFIG_HOME", Path.home() / ".config")

    def provider_state_paths(self, provider: str, env: Mapping[str, str] | None = None) -> dict[str, Path]:
        """Provider-owned desktop state directories (never Hub-owned)."""

        base = self.config_home(env)
        names = {"claude": "Claude", "cursor": "Cursor", "antigravity": "Antigravity"}
        name = names.get(provider)
        return {"desktop": base / name} if name else {}

    def app_resource(self, relative: str) -> Path:
        return app_resource(relative)

    # ---- process environment ----
    def prepare_process_environment(self) -> None:
        """Undo bundler library-path changes so child processes run cleanly."""

    def subprocess_env(self, env: Mapping[str, str] | None = None) -> dict[str, str]:
        return dict(os.environ if env is None else env)

    # ---- files and URLs ----
    def open_path(self, path: Path | str) -> bool:
        target = Path(path)
        if not target.exists():
            return False
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            if QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
                return True
        except Exception:
            _logger.debug("QDesktopServices.openUrl failed for %s", target, exc_info=True)
        return self._open_path_fallback(target)

    def _open_path_fallback(self, target: Path) -> bool:
        opener = shutil.which("xdg-open")
        if not opener:
            return False
        return self.spawn_detached([opener, str(target)])["ok"]

    def open_url(self, url: str) -> bool:
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            if QDesktopServices.openUrl(QUrl(str(url))):
                return True
        except Exception:
            _logger.debug("QDesktopServices.openUrl failed for %s", url, exc_info=True)
        import webbrowser

        try:
            return bool(webbrowser.open(str(url), new=2))
        except Exception:
            return False

    # ---- process launch ----
    def spawn_detached(
        self,
        argv: list[str],
        *,
        cwd: Path | str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict:
        try:
            process = subprocess.Popen(
                [str(part) for part in argv],
                cwd=str(cwd) if cwd else None,
                env=self.subprocess_env(env),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as error:
            return {"ok": False, "error": str(error), "argv": list(argv)}
        return {"ok": True, "pid": process.pid, "argv": list(argv)}

    def launch_terminal(
        self,
        argv: list[str],
        env: Mapping[str, str] | None,
        cwd: Path,
        title: str = "AI Account Hub",
    ) -> dict:
        candidates = terminal_candidates()
        if not candidates:
            return {
                "ok": False,
                "error": (
                    "No terminal emulator was found. Install one (for example "
                    "gnome-terminal, konsole or xterm) or set AI_HUB_TERMINAL."
                ),
            }
        errors: list[str] = []
        for terminal in candidates:
            command = terminal_argv(argv, env, cwd, title, terminal)
            result = self.spawn_detached(command, cwd=cwd)
            if result["ok"]:
                result["terminal"] = terminal[1]
                return result
            errors.append(f"{terminal[1]}: {result.get('error')}")
        return {"ok": False, "error": "; ".join(errors)}

    def launch_desktop(
        self,
        provider: str,
        target: Path | str,
        workspace: Path | str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict:
        path = Path(str(target))
        if not path.is_file() or not os.access(path, os.X_OK):
            return {"ok": False, "error": f"{path} is not an executable desktop target."}
        argv = [str(path)]
        if workspace and provider in {"cursor"}:
            argv.append(str(workspace))
        return self.spawn_detached(argv, cwd=workspace or path.parent, env=env)

    def stop_desktop(self, provider: str) -> dict:
        return {
            "ok": False,
            "error": (
                f"Stopping {provider} desktop is not implemented on {self.system}; "
                "the Hub never stops processes by a broad name."
            ),
        }

    def desktop_switch_supported(self, provider: str) -> bool:
        """Whether Desktop account switching (stop/copy state/relaunch) is verified."""

        return False

    def desktop_switch_unavailable_message(self, provider: str) -> str:
        label = {"codex": "Codex Desktop", "claude": "Claude Desktop"}.get(provider, provider)
        return (
            f"{label} account switching is not available on {self.display_name} yet. "
            "Use the CLI and Online actions for this account."
        )

    @property
    def display_name(self) -> str:
        return {"windows": "Windows", "macos": "macOS", "linux": "Linux"}[self.system]

    def desktop_cookie_seeding_supported(self) -> bool:
        # The Windows seeding path relies on Windows file sharing and DPAPI-bound
        # Chromium keys. Keychain/libsecret seeding needs its own security review.
        return False

    def browser_candidates(self) -> list[Path]:
        return []

    # ---- windowing ----
    def qt_platform_name(self) -> str:
        try:
            from PySide6.QtGui import QGuiApplication

            return str(QGuiApplication.platformName() or "").lower()
        except Exception:
            return ""

    def is_wayland(self) -> bool:
        return self.qt_platform_name().startswith("wayland")

    def use_native_window_frame(self) -> bool:
        return False

    def signal_rail_supported(self) -> bool:
        override = os.environ.get("AI_HUB_SIGNAL_RAIL", "").strip().lower()
        if override in {"0", "off", "false", "native"}:
            return False
        if override in {"1", "on", "true"}:
            return True
        return True

    def signal_rail_fallback_corner(self) -> str:
        return "bottom-right"

    def popup_fallback_corner(self) -> str:
        return self.signal_rail_fallback_corner()

    def popup_follows_cursor(self) -> bool:
        """Whether an invalid tray geometry may fall back to the cursor position."""

        return True

    def is_xwayland(self) -> bool:
        return False

    def tray_anchor_supported(self) -> bool:
        """Whether tray popups are placed from the tray host's click report."""

        return False

    def overlays_bypass_window_manager(self) -> bool:
        """Whether popups/overlays must be override-redirect to be positioned."""

        return False

    def before_qapplication(self) -> None:
        """Hook for settings that must precede ``QApplication``."""

    def configure_application(self, app) -> None:
        """Hook for per-platform application metadata."""

    def prepare_main_window(self, window) -> None:
        """Hook run once before the main window is first shown."""

    # ---- secure storage ----
    def secure_key_store(self):
        from ai_account_hub.core.community_identity import UnavailableKeyStore

        return UnavailableKeyStore(
            f"No secure key storage adapter is implemented for {self.display_name}."
        )


class WindowsAdapter(PlatformAdapter):
    system = "windows"

    def config_home(self, env: Mapping[str, str] | None = None) -> Path:
        environment = os.environ if env is None else env
        return Path(environment.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))

    def _open_path_fallback(self, target: Path) -> bool:
        try:
            os.startfile(str(target))  # type: ignore[attr-defined]
            return True
        except OSError:
            return False

    def launch_terminal(self, argv, env, cwd, title="AI Account Hub") -> dict:
        # The engine keeps its established PowerShell console flow on Windows.
        return {"ok": False, "error": "Use the Windows PowerShell console launcher."}

    def desktop_switch_supported(self, provider: str) -> bool:
        return provider in {"codex", "claude"}

    def desktop_cookie_seeding_supported(self) -> bool:
        return True

    def before_qapplication(self) -> None:
        """Give tray notifications and taskbar grouping a stable application ID."""

        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
                "AlexC1991.AIAccountHub"
            )
        except Exception:
            pass

    def secure_key_store(self):
        from ai_account_hub.core.community_identity import DpapiKeyStore

        return DpapiKeyStore()


class PosixAdapter(PlatformAdapter):
    """Behaviour shared by macOS and Linux."""

    def prepare_process_environment(self) -> None:
        # PyInstaller's bootloader prepends its bundle to LD_LIBRARY_PATH and
        # keeps the user's value in *_ORIG. The dynamic loader has already read
        # the variable for this process, so restoring it here only affects the
        # providers, terminals, browsers and xdg-open that the Hub starts.
        if not is_frozen():
            return
        for variable in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            original = os.environ.pop(f"{variable}_ORIG", None)
            if original is not None:
                os.environ[variable] = original
            else:
                os.environ.pop(variable, None)
        bundle = str(getattr(sys, "_MEIPASS", "") or "")
        if bundle:
            for variable in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
                value = os.environ.get(variable, "")
                if value and bundle in value:
                    os.environ.pop(variable, None)

    def use_native_window_frame(self) -> bool:
        # Native decorations keep window-manager snapping, keyboard moves,
        # accessibility names and Wayland interactive moves working. The Hub
        # header and menus stay in the client area.
        override = os.environ.get("AI_HUB_FRAMELESS", "").strip().lower()
        return override not in {"1", "true", "on"}


class MacAdapter(PosixAdapter):
    """macOS paths and placement. Not yet verified on Cocoa hardware."""

    system = "macos"

    def config_home(self, env: Mapping[str, str] | None = None) -> Path:
        return Path.home() / "Library" / "Application Support"

    def _open_path_fallback(self, target: Path) -> bool:
        return self.spawn_detached(["open", str(target)])["ok"]

    def signal_rail_fallback_corner(self) -> str:
        return "top-right"

    def browser_candidates(self) -> list[Path]:
        return [path for path in _MACOS_BROWSERS if path.is_file()]


class LinuxAdapter(PosixAdapter):
    system = "linux"

    def browser_candidates(self) -> list[Path]:
        found: list[Path] = []
        for command in _LINUX_BROWSER_COMMANDS:
            resolved = shutil.which(command)
            if not resolved:
                continue
            path = Path(resolved)
            # Snap-confined Chromium cannot write the Hub's hidden per-account
            # --user-data-dir under the home directory.
            if str(path.resolve()).startswith("/snap/"):
                continue
            if path not in found:
                found.append(path)
        return found

    def signal_rail_supported(self) -> bool:
        override = os.environ.get("AI_HUB_SIGNAL_RAIL", "").strip().lower()
        if override:
            return super().signal_rail_supported()
        # Wayland compositors do not let clients place top-level windows, so a
        # stacked corner overlay cannot be positioned reliably. Use the
        # desktop notification service there instead (never both paths).
        # Under XWayland the rail is an override-redirect overlay, which the
        # compositor places exactly where the Hub asks.
        return not self.is_wayland()

    def popup_follows_cursor(self) -> bool:
        # QCursor.pos() is not meaningful outside the Hub's own surfaces on
        # Wayland, and under XWayland it only updates while the pointer is
        # over an X11 window. Use the tray anchor / work area instead.
        return not (self.is_wayland() or self.is_xwayland())

    def is_xwayland(self) -> bool:
        """Qt runs on its xcb plugin inside a Wayland session (XWayland)."""

        return self.qt_platform_name() == "xcb" and is_wayland_session()

    def tray_anchor_supported(self) -> bool:
        """Place tray popups from the tray host's click report (winbar) or the
        bottom-right fallback, because Qt knows neither the tray icon geometry
        nor the Wayland panel on XWayland."""

        return self.is_xwayland()

    def overlays_bypass_window_manager(self) -> bool:
        # A normal (managed) X11 window is placed by the compositor on COSMIC
        # regardless of the requested position; override-redirect is honoured.
        return self.is_xwayland()

    def before_qapplication(self) -> None:
        """Run on XWayland on COSMIC so tray popups can be positioned.

        COSMIC places every normal window itself, Wayland or X11, but honours
        the position of X11 override-redirect windows (``Qt.Popup``, tooltips,
        bypass-WM overlays). ``QT_QPA_PLATFORM`` set by the user always wins;
        ``AI_HUB_QT_PLATFORM=wayland`` keeps the native Wayland behaviour.
        """

        choice = choose_qt_platform(os.environ, xcb_loadable=xcb_platform_loadable)
        self.qt_platform_choice = choice
        self._hub_set_env: list[str] = []
        if choice.platform:
            os.environ["QT_QPA_PLATFORM"] = choice.platform
            self._hub_set_env.append("QT_QPA_PLATFORM")
            # XWayland on COSMIC presents a logical-size X screen; keep Qt from
            # rounding a fractional Xft.dpi scale up into oversized UI.
            if "QT_SCALE_FACTOR_ROUNDING_POLICY" not in os.environ:
                os.environ["QT_SCALE_FACTOR_ROUNDING_POLICY"] = "PassThrough"
                self._hub_set_env.append("QT_SCALE_FACTOR_ROUNDING_POLICY")
        _logger.info("Qt platform: %s (%s)", choice.platform or "default", choice.reason)

    def configure_application(self, app) -> None:
        # Qt has read the platform variables; do not leak the Hub's own choice
        # into provider CLIs, browsers or desktop apps started later.
        for variable in getattr(self, "_hub_set_env", ()):
            os.environ.pop(variable, None)
        # Wayland app_id / X11 startup notification match the installed
        # ai-account-hub.desktop entry, which supplies the icon and name.
        try:
            app.setDesktopFileName(DESKTOP_FILE_NAME)
        except Exception:
            pass

    def prepare_main_window(self, window) -> None:
        # Qt's xcb plugin names the X11 class after applicationName ("AI Account
        # Hub"); the compositor uses that as the app id, which then matches no
        # desktop entry (wrong taskbar icon, no grouping with the pinned
        # launcher). Use the desktop file id, as the Wayland app_id does.
        if self.qt_platform_name() != "xcb":
            return
        try:
            from ai_account_hub.ui import x11_focus

            x11_focus.set_wm_class(int(window.winId()), DESKTOP_FILE_NAME, DESKTOP_FILE_NAME)
        except Exception:
            _logger.debug("Could not set the X11 class", exc_info=True)

    def secure_key_store(self):
        from ai_account_hub.core.community_identity import SecretServiceKeyStore

        return SecretServiceKeyStore()


_ADAPTERS = {"windows": WindowsAdapter, "macos": MacAdapter, "linux": LinuxAdapter}
_CURRENT: PlatformAdapter | None = None


def adapter_for(system: str | None = None) -> PlatformAdapter:
    return _ADAPTERS[platform_key(system)]()


def current() -> PlatformAdapter:
    global _CURRENT
    if _CURRENT is None:
        _CURRENT = adapter_for()
    return _CURRENT


def desktop_switch_supported(provider: str) -> bool:
    """Module-level indirection so tests can simulate a supported platform."""

    return current().desktop_switch_supported(provider)


# --------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------

_LOGGING_CONFIGURED = False
# Qt's AT-SPI accessibility bridge reports these for every short-lived widget
# on some desktops (seen on COSMIC). They stay on stderr but would otherwise
# bury real diagnostics in the log file.
_BENIGN_QT_MESSAGES = (
    "Could not find accessible on path:",
    "Subscription string not handled:",
    "AtSpiAdaptor::applicationInterface does not implement",
)


def configure_file_logging(paths: RuntimePaths | None = None) -> Path | None:
    """Send Python warnings and Qt warnings to the Hub log on macOS/Linux.

    Packaged Linux launches (AppImage/.desktop) have no visible stderr, so the
    log file is the only place compositor/tray/keyring diagnostics surface.
    Windows keeps its existing behaviour (crash log only).
    """

    global _LOGGING_CONFIGURED
    if _LOGGING_CONFIGURED or current().is_windows:
        return None
    paths = paths or runtime_paths()
    target = paths.logs / "ai-account-hub.log"
    try:
        from logging.handlers import RotatingFileHandler

        paths.logs.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(target, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    except OSError:
        return None
    handler.setLevel(logging.WARNING)
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > logging.WARNING or root.level == logging.NOTSET:
        root.setLevel(logging.WARNING)
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler

        qt_logger = logging.getLogger("qt")
        levels = {
            QtMsgType.QtWarningMsg: logging.WARNING,
            QtMsgType.QtCriticalMsg: logging.ERROR,
            QtMsgType.QtFatalMsg: logging.CRITICAL,
        }

        def _qt_handler(kind, _context, message) -> None:
            level = levels.get(kind)
            if level is not None and not str(message).startswith(_BENIGN_QT_MESSAGES):
                qt_logger.log(level, message)
            if sys.stderr is not None and kind != QtMsgType.QtDebugMsg:
                try:
                    sys.stderr.write(f"{message}\n")
                except Exception:
                    pass

        qInstallMessageHandler(_qt_handler)
    except Exception:
        _logger.debug("Qt message handler unavailable", exc_info=True)
    _LOGGING_CONFIGURED = True
    return target
