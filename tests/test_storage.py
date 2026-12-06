from __future__ import annotations

import datetime as dt
import sqlite3

from ai_account_hub.core import benchmark_analytics, history_db, hub_core
from ai_account_hub.core import storage


def test_history_initialization_prunes_rows_outside_longest_view(monkeypatch, tmp_path) -> None:
    launcher = tmp_path / "launcher"
    database = launcher / "history.sqlite3"
    monkeypatch.setattr(hub_core, "LAUNCHER_ROOT", launcher)
    monkeypatch.setattr(hub_core, "HISTORY_DB_FILE", database)
    monkeypatch.setattr(history_db, "_last_retention_day", "")
    history_db.init_history_db()
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=500)).isoformat()
    connection = sqlite3.connect(database)
    try:
        connection.execute(
            "insert into limit_history (profile_id, profile_name, provider, refreshed_at_utc, "
            "refresh_reason, state) values (?, ?, ?, ?, ?, ?)",
            ("p", "Profile", "codex", old, "old", "ready"),
        )
        connection.commit()
    finally:
        connection.close()
    monkeypatch.setattr(history_db, "_last_retention_day", "")
    history_db.init_history_db()
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("select count(*) from limit_history").fetchone()[0] == 0
    finally:
        connection.close()


def test_storage_cleanup_preserves_profiles_logins_and_provider_history(monkeypatch, tmp_path) -> None:
    launcher = tmp_path / "launcher"
    database = launcher / "history.sqlite3"
    browser = launcher / "browser-profiles"
    provider = tmp_path / "provider-history"
    monkeypatch.setattr(hub_core, "LAUNCHER_ROOT", launcher)
    monkeypatch.setattr(hub_core, "HISTORY_DB_FILE", database)
    monkeypatch.setattr(hub_core, "BROWSER_PROFILES_ROOT", browser)
    monkeypatch.setattr(hub_core, "DEFAULT_CODEX_HOME", provider)
    monkeypatch.setattr(hub_core, "LOCALAPPDATA_ROOT", tmp_path / "local")
    monkeypatch.setattr(hub_core, "CLAUDE_CLI_HOME", tmp_path / "claude-code")
    monkeypatch.setattr(hub_core, "CLAUDE_ROAMING_HOME", tmp_path / "claude-desktop")
    monkeypatch.setattr(history_db, "_last_retention_day", "")

    (browser / "profile" / "Default" / "Cache").mkdir(parents=True)
    (browser / "profile" / "Default" / "Cache" / "cache.bin").write_bytes(b"x" * 4096)
    (browser / "profile" / "Default" / "Cookies").write_text("saved login", encoding="utf-8")
    launcher.mkdir(parents=True, exist_ok=True)
    (launcher / "profiles.json").write_text('{"profiles":[]}', encoding="utf-8")
    provider.mkdir(parents=True)
    (provider / "session.jsonl").write_text("provider history", encoding="utf-8")

    history_db.init_history_db()
    benchmark_analytics.init_benchmark_db()
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=500)).isoformat()
    recent = dt.datetime.now(dt.timezone.utc).isoformat()
    connection = sqlite3.connect(database)
    try:
        for stamp, reason in ((old, "old"), (recent, "recent")):
            connection.execute(
                "insert into limit_history (profile_id, profile_name, provider, refreshed_at_utc, "
                "refresh_reason, state) values (?, ?, ?, ?, ?, ?)",
                ("p", "Profile", "codex", stamp, reason, "ready"),
            )
        connection.execute(
            "insert into benchmark_source_cache values (?, ?, ?, ?, ?, ?, ?, ?)",
            ("old", "codex", "p", 1, 1, benchmark_analytics.PARSER_VERSION, "{}", old),
        )
        connection.execute(
            "insert into benchmark_source_cache values (?, ?, ?, ?, ?, ?, ?, ?)",
            ("recent", "codex", "p", 1, 1, benchmark_analytics.PARSER_VERSION, "{}", recent),
        )
        connection.commit()
    finally:
        connection.close()

    report = storage.storage_report()
    assert report["browserCacheBytes"] == 4096
    assert report["providerBytes"] >= len("provider history")
    result = storage.cleanup_managed_storage()
    assert result["freedBytes"] >= 4096
    assert not (browser / "profile" / "Default" / "Cache").exists()
    assert (browser / "profile" / "Default" / "Cookies").read_text(encoding="utf-8") == "saved login"
    assert (launcher / "profiles.json").is_file()
    assert (provider / "session.jsonl").is_file()
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("select refresh_reason from limit_history").fetchall() == [("recent",)]
        assert connection.execute("select source_id from benchmark_source_cache").fetchall() == [("recent",)]
    finally:
        connection.close()
