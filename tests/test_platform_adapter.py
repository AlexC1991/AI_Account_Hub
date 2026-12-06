"""Platform adapter: paths, launches, resources and Linux-specific policy."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _qt_common import _window
from ai_account_hub import platform_adapter
from ai_account_hub.platform_adapter import (
    RuntimePaths,
    adapter_for,
    migrate_legacy_data,
    runtime_paths,
    terminal_argv,
)


# ---------------------------------------------------------------- paths


def test_windows_keeps_its_single_legacy_root(tmp_path: Path) -> None:
    paths = runtime_paths({}, "win32", tmp_path)
    root = tmp_path / ".codex-account-launcher"
    assert (paths.data, paths.state, paths.cache) == (root, root, root)
    assert paths.logs == root / "logs"


def test_linux_uses_xdg_defaults_and_explicit_xdg_variables(tmp_path: Path) -> None:
    paths = runtime_paths({}, "linux", tmp_path)
    assert paths.data == tmp_path / ".local" / "share" / "ai-account-hub"
    assert paths.state == tmp_path / ".local" / "state" / "ai-account-hub"
    assert paths.cache == tmp_path / ".cache" / "ai-account-hub"
    assert paths.logs == tmp_path / ".local" / "state" / "ai-account-hub" / "logs"

    env = {
        "XDG_DATA_HOME": str(tmp_path / "d"),
        "XDG_STATE_HOME": str(tmp_path / "s"),
        "XDG_CACHE_HOME": "relative/is/invalid",
    }
    paths = runtime_paths(env, "linux", tmp_path)
    assert paths.data == tmp_path / "d" / "ai-account-hub"
    assert paths.state == tmp_path / "s" / "ai-account-hub"
    assert paths.cache == tmp_path / ".cache" / "ai-account-hub"


def test_macos_uses_library_locations(tmp_path: Path) -> None:
    paths = runtime_paths({}, "darwin", tmp_path)
    assert paths.data == tmp_path / "Library" / "Application Support" / "AI Account Hub"
    assert paths.state == tmp_path / "Library" / "Logs" / "AI Account Hub"
    assert paths.cache == tmp_path / "Library" / "Caches" / "AI Account Hub"


def test_launcher_root_override_wins_everywhere(tmp_path: Path) -> None:
    for system in ("win32", "linux", "darwin"):
        paths = runtime_paths({"AI_HUB_LAUNCHER_ROOT": str(tmp_path / "portable")}, system, tmp_path)
        assert paths.overridden
        assert paths.data == paths.state == paths.cache == tmp_path / "portable"


def test_backend_constants_follow_the_adapter(tmp_path: Path) -> None:
    from ai_account_hub.core import hub_core, provider_discovery

    paths = hub_core.RUNTIME_PATHS
    assert paths.overridden  # the suite always runs under a temporary root
    assert hub_core.LAUNCHER_ROOT == paths.data
    assert hub_core.PROFILES_FILE == paths.data / "profiles.json"
    assert hub_core.ICON_CACHE_ROOT == paths.cache / "icon-cache"
    assert hub_core.LOG_ROOT == paths.logs
    portable = {"AI_HUB_LAUNCHER_ROOT": str(tmp_path)}
    assert provider_discovery.default_report_path(portable) == tmp_path / "provider-discovery.json"
    if sys.platform.startswith("linux"):
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        assert hub_core.CLAUDE_ROAMING_HOME == config / "Claude"
        assert hub_core.CURSOR_ROAMING_HOME == config / "Cursor"


def test_provider_state_paths_per_platform(tmp_path: Path) -> None:
    linux = adapter_for("linux").provider_state_paths("claude", {"XDG_CONFIG_HOME": str(tmp_path / "cfg")})
    assert linux["desktop"] == tmp_path / "cfg" / "Claude"
    cursor = adapter_for("linux").provider_state_paths("cursor", {"XDG_CONFIG_HOME": str(tmp_path / "cfg")})
    assert cursor["desktop"] == tmp_path / "cfg" / "Cursor"
    windows = adapter_for("windows").provider_state_paths("claude", {"APPDATA": str(tmp_path / "Roaming")})
    assert windows["desktop"] == tmp_path / "Roaming" / "Claude"
    assert adapter_for("linux").provider_state_paths("codex") == {}


# ---------------------------------------------------------------- migration


def _linux_paths(home: Path) -> RuntimePaths:
    return runtime_paths({}, "linux", home)


def test_legacy_root_is_copied_once_and_kept_as_backup(tmp_path: Path) -> None:
    legacy = tmp_path / ".codex-account-launcher"
    (legacy / "browser-profiles" / "one").mkdir(parents=True)
    (legacy / "profiles.json").write_text("[]", encoding="utf-8")
    (legacy / "browser-profiles" / "one" / "Cookies").write_text("x", encoding="utf-8")
    (legacy / "icon-cache").mkdir()
    (legacy / "icon-cache" / "codex.png").write_text("png", encoding="utf-8")
    paths = _linux_paths(tmp_path)

    result = migrate_legacy_data(paths)

    assert result["state"] == "migrated"
    assert (paths.data / "profiles.json").read_text(encoding="utf-8") == "[]"
    assert (paths.data / "browser-profiles" / "one" / "Cookies").is_file()
    assert not (paths.data / "icon-cache").exists()
    assert (legacy / "profiles.json").is_file()  # backup untouched
    marker = json.loads((paths.data / platform_adapter.MIGRATION_MARKER).read_text(encoding="utf-8"))
    assert marker["legacyKeptAsBackup"] is True
    assert "Copied" in (paths.logs / "migration.log").read_text(encoding="utf-8")
    assert migrate_legacy_data(paths)["state"] == "already-migrated"


def test_migration_never_overwrites_existing_data(tmp_path: Path) -> None:
    legacy = tmp_path / ".codex-account-launcher"
    legacy.mkdir()
    (legacy / "profiles.json").write_text('["old"]', encoding="utf-8")
    paths = _linux_paths(tmp_path)
    paths.data.mkdir(parents=True)
    (paths.data / "profiles.json").write_text('["new"]', encoding="utf-8")

    assert migrate_legacy_data(paths)["state"] == "skipped-existing"
    assert (paths.data / "profiles.json").read_text(encoding="utf-8") == '["new"]'


def test_migration_is_a_no_op_with_override_or_without_legacy(tmp_path: Path) -> None:
    assert migrate_legacy_data(_linux_paths(tmp_path))["state"] == "no-legacy-data"
    override = runtime_paths({"AI_HUB_LAUNCHER_ROOT": str(tmp_path / "x")}, "linux", tmp_path)
    assert migrate_legacy_data(override)["state"] == "not-applicable"
    windows = runtime_paths({}, "win32", tmp_path)
    assert migrate_legacy_data(windows)["state"] == "not-applicable"


# ---------------------------------------------------------------- terminals


@pytest.mark.skipif(sys.platform == "win32", reason="Linux terminal launch uses POSIX paths and sh")
def test_terminal_argv_passes_profile_data_only_as_arguments(tmp_path: Path) -> None:
    hostile = tmp_path / "work $(touch pwned) `id` ; rm -rf ~"
    hostile.mkdir()
    marker = tmp_path / "pwned"
    command = terminal_argv(
        [sys.executable, "-c", "import os,sys; print(os.environ['CODEX_HOME']); print(sys.argv[1])", "a'b\"c $HOME"],
        {"CODEX_HOME": "/tmp/ho me/$(id)"},
        hostile,
        'Codex CLI - "name" $(id)',
        ("xterm", "/usr/bin/xterm"),
    )
    assert command[:4] == ["/usr/bin/xterm", "-T", 'Codex CLI - "name" $(id)', "-e"]
    # Run the inner command (everything after -e) without the terminal and
    # feed Enter to the keep-open prompt: the values come back verbatim.
    inner = command[4:]
    process = subprocess.run(inner, input="\n", capture_output=True, text=True, timeout=30, cwd=tmp_path)
    assert "/tmp/ho me/$(id)" in process.stdout
    assert "a'b\"c $HOME" in process.stdout
    assert "[exit 0]" in process.stdout
    assert not marker.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Linux terminal launch uses POSIX paths and sh")
@pytest.mark.parametrize(
    "name, expected_prefix",
    [
        ("gnome-terminal", ["/x/gnome-terminal", "--title", "T", "--working-directory", "/w", "--"]),
        ("konsole", ["/x/konsole", "--workdir", "/w", "-p", "tabtitle=T", "-e"]),
        ("cosmic-term", ["/x/cosmic-term", "--working-directory", "/w", "-e"]),
        ("kitty", ["/x/kitty", "--title", "T", "--directory", "/w"]),
        ("generic", ["/x/generic", "-e"]),
    ],
)
def test_terminal_templates(name: str, expected_prefix: list[str]) -> None:
    command = terminal_argv(["codex"], {}, Path("/w"), "T", (name, f"/x/{name}"))
    assert command[: len(expected_prefix)] == expected_prefix
    assert command[len(expected_prefix):][:2] == ["sh", "-c"]
    assert command[-2:] == ["env", "codex"]


def test_terminal_candidates_respect_override_and_desktop(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("xterm", "cosmic-term", "myterm"):
        tool = bin_dir / name
        tool.write_text("#!/bin/sh\n", encoding="utf-8")
        tool.chmod(0o755)
    env = {"PATH": str(bin_dir), "XDG_CURRENT_DESKTOP": "COSMIC"}
    names = [name for name, _exe in platform_adapter.terminal_candidates(env)]
    assert names == ["cosmic-term", "xterm"]
    env["AI_HUB_TERMINAL"] = "myterm"
    assert platform_adapter.terminal_candidates(env)[0] == ("generic", str(bin_dir / "myterm"))


# ---------------------------------------------------------------- resources


def test_app_resource_resolves_packaged_helper_and_docs() -> None:
    helper = platform_adapter.app_resource("scripts/codex-account-limits-helper.mjs")
    assert helper.is_file()
    from ai_account_hub.core import hub_core

    assert hub_core.HELPER_PATH == helper
    assert platform_adapter.app_resource("docs/CLAUDE_ACCOUNT_SETUP.md").is_file()
    assert platform_adapter.app_resource("README.md").is_file()


def test_app_resource_prefers_a_pyinstaller_bundle(tmp_path: Path, monkeypatch) -> None:
    bundle = tmp_path / "bündle with spaces"
    (bundle / "scripts").mkdir(parents=True)
    (bundle / "scripts" / "codex-account-limits-helper.mjs").write_text("//", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    assert platform_adapter.app_resource("scripts/codex-account-limits-helper.mjs") == (
        bundle / "scripts" / "codex-account-limits-helper.mjs"
    )
    assert platform_adapter.self_launch_argv() == [sys.executable]


def test_frozen_linux_restores_the_user_library_path(monkeypatch) -> None:
    monkeypatch.setattr(sys, "_MEIPASS", "/bundle", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/bundle:/bundle/lib")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/local/lib")
    monkeypatch.setenv("QT_PLUGIN_PATH", "/bundle/PySide6/Qt/plugins")
    adapter_for("linux").prepare_process_environment()
    assert os.environ["LD_LIBRARY_PATH"] == "/usr/local/lib"
    assert "LD_LIBRARY_PATH_ORIG" not in os.environ
    assert "QT_PLUGIN_PATH" not in os.environ


# ---------------------------------------------------------------- policy


def test_linux_refuses_unverified_desktop_switching_without_touching_state(tmp_path: Path, monkeypatch) -> None:
    from ai_account_hub import core as L
    from ai_account_hub.engine import HubEngine

    monkeypatch.setattr(platform_adapter, "_CURRENT", adapter_for("linux"))
    default_home = tmp_path / "config" / "Claude"
    default_home.mkdir(parents=True)
    (default_home / "config.json").write_text('{"keep": true}', encoding="utf-8")
    monkeypatch.setattr(L, "CLAUDE_ROAMING_HOME", default_home)
    engine = object.__new__(HubEngine)
    engine.claude_desktop_path = "/usr/bin/claude-desktop"
    engine.codex_cli_path = ""

    def forbidden(*_args, **_kwargs):
        raise AssertionError("process control must not run")

    engine._stop_claude_desktop = forbidden
    engine._start_claude_desktop = forbidden
    engine._stop_codex_desktop = forbidden
    profile = {"provider": "claude", "name": "Linux Claude", "claudeConfigDir": str(tmp_path / "p")}

    for call in (engine.claude_switch_desktop, engine.claude_desktop_login, engine.claude_capture_desktop):
        ok, message = call(profile)
        assert not ok and "not available on Linux" in message
    ok, message = engine.codex_switch_desktop({"provider": "codex", "name": "Codex"})
    assert not ok and "Codex Desktop account switching is not available on Linux" in message
    assert (default_home / "config.json").read_text(encoding="utf-8") == '{"keep": true}'
    assert not adapter_for("linux").desktop_cookie_seeding_supported()
    assert adapter_for("windows").desktop_switch_supported("claude")


def test_posix_cli_actions_launch_list_argv_terminals(tmp_path: Path, monkeypatch) -> None:
    from ai_account_hub.engine import HubEngine

    launched: list[dict] = []

    class FakeLinux(platform_adapter.LinuxAdapter):
        def launch_terminal(self, argv, env, cwd, title="AI Account Hub"):
            launched.append({"argv": argv, "env": dict(env), "cwd": cwd, "title": title})
            return {"ok": True}

    monkeypatch.setattr(platform_adapter, "_CURRENT", FakeLinux())
    engine = object.__new__(HubEngine)
    engine.claude_code_path = "/opt/claude code/claude"
    engine.cursor_agent_path = ""
    profile = {
        "provider": "claude",
        "name": "Work; $(id)",
        "claudeConfigDir": str(tmp_path / "claude home"),
        "workspace": str(tmp_path / "ws"),
    }
    ok, message = engine.action_cli(profile)
    assert ok, message
    ok, message = engine.action_login(profile)
    assert ok, message
    assert launched[0]["argv"] == ["/opt/claude code/claude"]
    assert launched[0]["env"] == {"CLAUDE_CONFIG_DIR": str(tmp_path / "claude home")}
    assert launched[1]["argv"] == ["/opt/claude code/claude", "auth", "login"]
    assert launched[0]["title"] == "Claude Code - Work; $(id)"


def test_posix_custom_browser_command_is_tokenised_not_shell_run() -> None:
    from ai_account_hub.core import browser

    profile = {"browserCommand": "'/opt/My Browser/browser' --profile-directory=Work {url}"}
    url = "https://claude.ai/new?x=1&y=$(id)"
    assert browser.browser_argv_for_url(profile, url) == [
        "/opt/My Browser/browser", "--profile-directory=Work", url,
    ]
    assert browser.browser_argv_for_url({"browserCommand": "chromium"}, url) == ["chromium", url]
    assert browser.browser_argv_for_url({"browserCommand": "'unterminated"}, url) == []


def test_linux_browser_candidates_use_chrome_family_commands(tmp_path: Path, monkeypatch) -> None:
    real = tmp_path / "chromium"
    real.write_text("#!/bin/sh\n", encoding="utf-8")
    real.chmod(0o755)
    monkeypatch.setattr(
        shutil, "which",
        lambda name, *a, **k: str(real) if name == "chromium" else None,
    )
    assert adapter_for("linux").browser_candidates() == [real]


def test_wayland_disables_signal_rail_and_cursor_popup_anchor(monkeypatch) -> None:
    adapter = adapter_for("linux")
    monkeypatch.delenv("AI_HUB_SIGNAL_RAIL", raising=False)
    monkeypatch.setattr(adapter, "qt_platform_name", lambda: "wayland")
    assert not adapter.signal_rail_supported()
    assert not adapter.popup_follows_cursor()
    assert not adapter.tray_anchor_supported()
    # Plain X11 session: Qt's cursor and work area are trustworthy.
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setattr(adapter, "qt_platform_name", lambda: "xcb")
    assert adapter.signal_rail_supported()
    assert adapter.popup_follows_cursor()
    assert not adapter.is_xwayland()
    assert not adapter.overlays_bypass_window_manager()
    monkeypatch.setenv("AI_HUB_SIGNAL_RAIL", "0")
    assert not adapter.signal_rail_supported()
    assert adapter_for("darwin").signal_rail_fallback_corner() == "top-right"
    assert adapter_for("linux").signal_rail_fallback_corner() == "bottom-right"


def test_signal_rail_falls_back_to_native_notification_when_unsupported(monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication

    from ai_account_hub.ui.account_notifications import AccountNotification
    from ai_account_hub.ui.signal_rail import SignalRailManager
    from ai_account_hub.ui.theme import ThemeManager

    app = QApplication.instance() or QApplication([])
    theme = ThemeManager(app)
    manager = SignalRailManager(theme.tokens, supported=lambda: False)
    notice = AccountNotification("Title", "Message", "info")
    assert manager.show_notification(notice, 1000) is False
    assert manager.active_toasts == ()


def test_linux_window_uses_native_decorations(monkeypatch) -> None:
    from PySide6.QtCore import Qt

    monkeypatch.setattr(platform_adapter, "_CURRENT", adapter_for("linux"))
    monkeypatch.delenv("AI_HUB_FRAMELESS", raising=False)
    app, window = _window()
    try:
        assert not window.windowFlags() & Qt.FramelessWindowHint
        assert window.windowTitle() == "AI Account Hub"
        assert window.titlebar._btn_close.isHidden()
        assert window.titlebar._btn_min.isHidden()
    finally:
        window.close()
        app.processEvents()


def test_discovery_finds_nvm_and_user_cli_dirs(tmp_path: Path) -> None:
    from ai_account_hub.core import provider_discovery

    for version in ("v18.20.0", "v24.21.0"):
        (tmp_path / ".nvm" / "versions" / "node" / version / "bin").mkdir(parents=True)
    dirs = provider_discovery.common_cli_dirs(tmp_path, {}, "linux")
    assert dirs.index(tmp_path / ".nvm" / "versions" / "node" / "v24.21.0" / "bin") < dirs.index(
        tmp_path / ".nvm" / "versions" / "node" / "v18.20.0" / "bin"
    )
    assert tmp_path / ".claude" / "local" in dirs
    report = provider_discovery.discover_provider_tools(
        env={"PATH": "", "HOME": str(tmp_path)}, system="linux", home=tmp_path, probe_versions=False,
    )
    assert report["platform"] == "linux"
    assert report["providers"]["codex"]["desktop"]["found"] is False


# ---------------------------------------------------------------- Qt platform (XWayland)


COSMIC_WAYLAND = {
    "XDG_SESSION_TYPE": "wayland",
    "WAYLAND_DISPLAY": "wayland-1",
    "DISPLAY": ":1",
    "XDG_CURRENT_DESKTOP": "COSMIC",
}


def test_cosmic_wayland_session_runs_the_hub_on_xwayland() -> None:
    from ai_account_hub.platform_adapter import choose_qt_platform

    choice = choose_qt_platform(COSMIC_WAYLAND, xcb_loadable=lambda: True)
    assert choice.platform == "xcb"


def test_qt_platform_choice_respects_overrides_and_availability() -> None:
    from ai_account_hub.platform_adapter import choose_qt_platform

    def choose(xcb: bool = True, **env) -> str | None:
        merged = {**COSMIC_WAYLAND, **env}
        merged = {key: value for key, value in merged.items() if value is not None}
        return choose_qt_platform(merged, xcb_loadable=lambda: xcb).platform

    # The user's own QT_QPA_PLATFORM always wins.
    assert choose(QT_QPA_PLATFORM="wayland") is None
    assert choose(QT_QPA_PLATFORM="xcb") is None
    # Explicit opt-out keeps native Wayland.
    assert choose(AI_HUB_QT_PLATFORM="wayland") is None
    # No XWayland, or an xcb plugin that cannot load (libxcb-cursor missing).
    assert choose(DISPLAY=None) is None
    assert choose(DISPLAY="") is None
    assert choose(xcb=False) is None
    assert choose(xcb=False, AI_HUB_QT_PLATFORM="xcb") is None
    # Not a Wayland session at all.
    assert choose(XDG_SESSION_TYPE="x11", WAYLAND_DISPLAY=None) is None
    # Other Wayland desktops only switch when asked.
    assert choose(XDG_CURRENT_DESKTOP="GNOME") is None
    assert choose(XDG_CURRENT_DESKTOP="GNOME", AI_HUB_QT_PLATFORM="xcb") == "xcb"
    assert choose(XDG_CURRENT_DESKTOP="pop:COSMIC") == "xcb"
    # WAYLAND_DISPLAY alone identifies a Wayland session.
    assert choose(XDG_SESSION_TYPE=None) == "xcb"


def test_before_qapplication_sets_and_later_scopes_the_platform(monkeypatch) -> None:
    from ai_account_hub import platform_adapter as pa

    for key, value in COSMIC_WAYLAND.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("AI_HUB_QT_PLATFORM", raising=False)
    monkeypatch.delenv("QT_SCALE_FACTOR_ROUNDING_POLICY", raising=False)
    monkeypatch.setattr(pa, "xcb_platform_loadable", lambda: True)
    adapter = adapter_for("linux")
    adapter.before_qapplication()
    assert os.environ["QT_QPA_PLATFORM"] == "xcb"
    assert os.environ["QT_SCALE_FACTOR_ROUNDING_POLICY"] == "PassThrough"

    class _App:
        def setDesktopFileName(self, _name) -> None:
            pass

    adapter.configure_application(_App())
    # Child processes (provider CLIs, browsers) do not inherit the Hub's choice.
    assert "QT_QPA_PLATFORM" not in os.environ
    assert "QT_SCALE_FACTOR_ROUNDING_POLICY" not in os.environ

    monkeypatch.setenv("QT_QPA_PLATFORM", "wayland")
    adapter = adapter_for("linux")
    adapter.before_qapplication()
    adapter.configure_application(_App())
    assert os.environ["QT_QPA_PLATFORM"] == "wayland"


def test_xwayland_policy_places_popups_and_rail_itself(monkeypatch) -> None:
    adapter = adapter_for("linux")
    monkeypatch.delenv("AI_HUB_SIGNAL_RAIL", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setattr(adapter, "qt_platform_name", lambda: "xcb")
    assert adapter.is_xwayland()
    assert adapter.signal_rail_supported()
    assert not adapter.popup_follows_cursor()
    assert adapter.tray_anchor_supported()
    assert adapter.overlays_bypass_window_manager()
    # Windows never uses the Linux tray anchor.
    windows = adapter_for("win32")
    assert not windows.tray_anchor_supported()
    assert not windows.overlays_bypass_window_manager()
    assert windows.popup_follows_cursor()


def test_xcb_loadable_checks_the_bundle_and_system_dirs(tmp_path: Path, monkeypatch) -> None:
    import ctypes

    from ai_account_hub import platform_adapter as pa

    def refuse(_name, *args, **kwargs):
        raise OSError("not found")

    monkeypatch.setattr(ctypes, "CDLL", refuse)
    monkeypatch.setattr(pa, "_SYSTEM_LIBRARY_DIRS", (str(tmp_path / "none"),))
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert not pa.xcb_platform_loadable()
    (tmp_path / "libxcb-cursor.so.0").write_bytes(b"")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert pa.xcb_platform_loadable()
