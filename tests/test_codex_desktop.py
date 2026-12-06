"""Codex Desktop account-switch process tests."""

import datetime as dt
import json
import os
from types import SimpleNamespace

import pytest

from ai_account_hub import core as L
from ai_account_hub.engine import HubEngine
from ai_account_hub import platform_adapter


@pytest.fixture(autouse=True)
def _desktop_switching_supported(monkeypatch):
    """Exercise the verified (Windows) Desktop switch orchestration everywhere.

    Process control is stubbed in these tests, so they validate the state
    copy / identity logic on any OS. The real Linux adapter reports Desktop
    switching as unsupported; test_platform_adapter covers that refusal.
    """
    monkeypatch.setattr(platform_adapter, "desktop_switch_supported", lambda provider: True)


def _write_auth(path, account: str, refreshed: str, token: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "auth_mode": "chatgpt",
                "last_refresh": refreshed,
                "tokens": {
                    "account_id": account,
                    "access_token": f"access-{token}",
                    "refresh_token": f"refresh-{token}",
                },
            }
        ),
        encoding="utf-8",
    )


def test_codex_desktop_stop_targets_the_appx_package_not_one_host_name(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run_capture(executable, args, cwd, env=None, timeout=60):
        captured.update(executable=executable, args=args, cwd=cwd, timeout=timeout)
        return SimpleNamespace(returncode=0, stdout="stopped", stderr="")

    monkeypatch.setattr(L, "run_capture", fake_run_capture)
    engine = object.__new__(HubEngine)

    assert engine._stop_codex_desktop() == "stopped"
    script = str(captured["args"][-1])
    assert "Get-AppxPackage -Name OpenAI.Codex" in script
    assert "Test-CodexDesktopPath $path" in script
    assert "StartsWith($appRoot" in script
    assert '$p.ProcessName -eq "Codex"' not in script
    assert "Remaining: $($stillRunning.Count)" in script
    assert captured["timeout"] == 25


def test_codex_desktop_launch_uses_installed_package_activation_not_cli(monkeypatch) -> None:
    calls: list[dict] = []
    activation = {
        "target": r"shell:AppsFolder\OpenAI.Codex_test!App",
        "installLocation": r"C:\Program Files\WindowsApps\OpenAI.Codex_test",
        "executable": "app/ChatGPT.exe",
        "packageFullName": "OpenAI.Codex_test",
    }

    def fake_run_capture(executable, args, cwd, env=None, timeout=60):
        calls.append({"executable": executable, "args": args, "timeout": timeout})
        script = str(args[-1])
        if "ConvertTo-Json -Compress" in script:
            return SimpleNamespace(returncode=0, stdout=json.dumps(activation), stderr="")
        return SimpleNamespace(returncode=0, stdout="Opened installed Codex Desktop package.", stderr="")

    monkeypatch.setattr(L, "run_capture", fake_run_capture)
    engine = object.__new__(HubEngine)

    resolved = engine._codex_desktop_activation_info()
    message = engine._start_codex_desktop(resolved)

    assert resolved == activation
    assert "Opened installed Codex Desktop" in message
    launch_script = str(calls[1]["args"][-1])
    assert "Start-Process -FilePath \"explorer.exe\" -ArgumentList $target" in launch_script
    assert activation["target"] in launch_script
    assert "Get-CodexDesktopProcess" in launch_script
    assert "codex app" not in launch_script.lower()


def test_codex_switch_uses_package_activation_even_without_cli(monkeypatch) -> None:
    engine = object.__new__(HubEngine)
    engine.codex_cli_path = ""
    profile = {"provider": "codex", "name": "Selected Account"}
    calls: list[str] = []

    monkeypatch.setattr(L, "has_profile_auth", lambda _profile: True)
    monkeypatch.setattr(
        engine,
        "_codex_desktop_activation_info",
        lambda: {"target": r"shell:AppsFolder\OpenAI.Codex_test!App"},
    )
    monkeypatch.setattr(engine, "_stop_codex_desktop", lambda: calls.append("stop") or "stopped")
    monkeypatch.setattr(engine, "_sync_active_back", lambda: calls.append("save") or "saved")
    monkeypatch.setattr(engine, "_clear_default_auth", lambda: calls.append("clear") or "cleared")
    monkeypatch.setattr(
        engine,
        "_sync_profile_to_default",
        lambda _profile: calls.append("sync") or "synced",
    )
    monkeypatch.setattr(
        engine,
        "_start_codex_desktop",
        lambda _activation: calls.append("launch") or "opened",
    )

    ok, message = engine.codex_switch_desktop(profile)

    assert ok
    assert calls == ["stop", "save", "clear", "sync", "launch"]
    assert "Switched Codex Desktop to Selected Account." in message


def test_active_profile_operations_use_the_single_desktop_auth_home(monkeypatch, tmp_path) -> None:
    engine = object.__new__(HubEngine)
    profile_home = tmp_path / "profile"
    desktop_home = tmp_path / "desktop"
    marker = tmp_path / "active.json"
    profile = {"provider": "codex", "name": "One", "codexHome": str(profile_home)}
    marker.write_text(json.dumps({"name": "One", "codexHome": str(profile_home)}), encoding="utf-8")
    _write_auth(desktop_home / "auth.json", "account-one", "2026-08-13T12:00:00Z", "desktop")

    monkeypatch.setattr(L, "DESKTOP_ACTIVE_PROFILE_PATH", marker)
    monkeypatch.setattr(L, "DEFAULT_CODEX_HOME", desktop_home)
    monkeypatch.setattr(L, "default_auth_path", lambda: desktop_home / "auth.json")
    monkeypatch.setattr(L, "profile_auth_path", lambda _profile: profile_home / "auth.json")

    assert engine._codex_runtime_home(profile) == desktop_home


def test_active_profile_is_ready_when_auth_is_only_in_desktop_home(monkeypatch, tmp_path) -> None:
    profile_home = tmp_path / "profile"
    desktop_home = tmp_path / "desktop"
    marker = tmp_path / "active.json"
    profile = {"provider": "codex", "name": "One", "codexHome": str(profile_home)}
    marker.write_text(json.dumps({"name": "One", "codexHome": str(profile_home)}), encoding="utf-8")
    _write_auth(desktop_home / "auth.json", "account-one", "2026-08-13T12:00:00Z", "desktop")

    monkeypatch.setattr(L.mod, "DESKTOP_ACTIVE_PROFILE_PATH", marker)
    monkeypatch.setattr(L.mod, "DEFAULT_CODEX_HOME", desktop_home)

    assert L.has_profile_auth(profile)


def test_inactive_profile_operations_stay_in_the_profile_home(monkeypatch, tmp_path) -> None:
    engine = object.__new__(HubEngine)
    active_home = tmp_path / "active"
    profile_home = tmp_path / "inactive"
    marker = tmp_path / "active.json"
    marker.write_text(json.dumps({"name": "Other", "codexHome": str(active_home)}), encoding="utf-8")
    profile = {"provider": "codex", "name": "Inactive", "codexHome": str(profile_home)}

    monkeypatch.setattr(L, "DESKTOP_ACTIVE_PROFILE_PATH", marker)

    assert engine._codex_runtime_home(profile) == profile_home


def test_returning_desktop_auth_replaces_an_older_profile_copy(monkeypatch, tmp_path) -> None:
    engine = object.__new__(HubEngine)
    profile_home = tmp_path / "profile"
    desktop_home = tmp_path / "desktop"
    marker = tmp_path / "active.json"
    marker.write_text(json.dumps({"name": "One", "codexHome": str(profile_home)}), encoding="utf-8")
    _write_auth(profile_home / "auth.json", "account-one", "2026-08-12T12:00:00Z", "old")
    _write_auth(desktop_home / "auth.json", "account-one", "2026-08-13T12:00:00Z", "new")

    monkeypatch.setattr(L, "DESKTOP_ACTIVE_PROFILE_PATH", marker)
    monkeypatch.setattr(L, "default_auth_path", lambda: desktop_home / "auth.json")

    message = engine._sync_active_back()

    assert "Returned the current Desktop login" in message
    assert not (desktop_home / "auth.json").exists()
    saved = json.loads((profile_home / "auth.json").read_text(encoding="utf-8"))
    assert saved["tokens"]["refresh_token"] == "refresh-new"


def test_returning_desktop_auth_never_overwrites_a_newer_relogin(monkeypatch, tmp_path) -> None:
    engine = object.__new__(HubEngine)
    profile_home = tmp_path / "profile"
    desktop_home = tmp_path / "desktop"
    marker = tmp_path / "active.json"
    marker.write_text(json.dumps({"name": "One", "codexHome": str(profile_home)}), encoding="utf-8")
    _write_auth(desktop_home / "auth.json", "account-one", "2026-08-12T12:00:00Z", "revoked")
    _write_auth(profile_home / "auth.json", "account-one", "2026-08-13T12:00:00Z", "relogin")

    monkeypatch.setattr(L, "DESKTOP_ACTIVE_PROFILE_PATH", marker)
    monkeypatch.setattr(L, "default_auth_path", lambda: desktop_home / "auth.json")

    message = engine._sync_active_back()

    assert "Kept One's newer login" in message
    assert (desktop_home / "auth.json").exists()
    saved = json.loads((profile_home / "auth.json").read_text(encoding="utf-8"))
    assert saved["tokens"]["refresh_token"] == "refresh-relogin"


def test_returning_desktop_auth_never_crosses_account_identities(monkeypatch, tmp_path) -> None:
    engine = object.__new__(HubEngine)
    profile_home = tmp_path / "profile"
    desktop_home = tmp_path / "desktop"
    marker = tmp_path / "active.json"
    marker.write_text(json.dumps({"name": "One", "codexHome": str(profile_home)}), encoding="utf-8")
    _write_auth(profile_home / "auth.json", "account-one", "2026-08-12T12:00:00Z", "one")
    _write_auth(desktop_home / "auth.json", "account-two", "2026-08-13T12:00:00Z", "two")

    monkeypatch.setattr(L, "DESKTOP_ACTIVE_PROFILE_PATH", marker)
    monkeypatch.setattr(L, "default_auth_path", lambda: desktop_home / "auth.json")

    message = engine._sync_active_back()

    assert "different account" in message
    saved = json.loads((profile_home / "auth.json").read_text(encoding="utf-8"))
    assert saved["tokens"]["account_id"] == "account-one"


def test_transfer_moves_auth_instead_of_leaving_two_live_copies(tmp_path) -> None:
    source = tmp_path / "profile" / "auth.json"
    target = tmp_path / "desktop" / "auth.json"
    _write_auth(source, "account-one", "2026-08-13T12:00:00Z", "one")

    HubEngine._transfer_auth(source, target)

    assert target.exists()
    assert not source.exists()


def test_locale_last_refresh_uses_newer_file_mtime_as_freshness(tmp_path) -> None:
    older = tmp_path / "older.json"
    newer = tmp_path / "newer.json"
    _write_auth(older, "account-one", "2026-08-12T12:00:00Z", "old")
    _write_auth(newer, "account-one", "13/08/26 23:00:00", "new")
    old_time = dt.datetime(2026, 8, 12, 22, tzinfo=dt.timezone.utc).timestamp()
    new_time = dt.datetime(2026, 8, 13, 13, tzinfo=dt.timezone.utc).timestamp()
    os.utime(older, (old_time, old_time))
    os.utime(newer, (new_time, new_time))

    assert HubEngine._auth_freshness(HubEngine._auth_snapshot(newer)) > HubEngine._auth_freshness(HubEngine._auth_snapshot(older))


def test_current_token_revoked_wording_is_classified_as_login_error() -> None:
    assert L.is_revoked_token_message('"code": "token_revoked"')
    assert L.is_revoked_token_message("Encountered invalidated oauth token for user")
    assert L.is_revoked_token_message("Your authentication token has been invalidated")
