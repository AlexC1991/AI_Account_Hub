from __future__ import annotations

import json

import pytest

from ai_account_hub.core import history_db, hub_core
from ai_account_hub.core.claude_status import build_claude_usage_buckets
from ai_account_hub.core.model_analytics import CODEX_ACCOUNT_TOTAL_MODEL, build_model_analytics
from ai_account_hub.ui.screens.statistics_screen import LineChart, _chart_rows, _format_tokens


@pytest.fixture(autouse=True)
def _isolated_codex_analytics(monkeypatch, tmp_path) -> None:
    """Never let analytics tests read a developer's real Codex history."""
    monkeypatch.setattr(hub_core, "DEFAULT_CODEX_HOME", tmp_path / "shared-codex")


def _write_jsonl(path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")


def test_large_token_totals_use_billions() -> None:
    assert _format_tokens(999_000_000) == "999M"
    assert _format_tokens(4_666_000_000) == "4.67B"


def test_line_point_label_contains_date_model_and_tokens_but_not_account() -> None:
    text = LineChart.point_text({
        "date": "2026-07-10",
        "model": "GPT-5.5",
        "account": "Codex Test",
        "tokens": 4_666_000_000,
    })
    assert "10 Jul 2026" in text
    assert "GPT-5.5" in text
    assert "Codex Test" not in text
    assert "Tokens: 4.67B" in text


def test_chart_rows_prioritize_distinct_model_effort_settings() -> None:
    rows = [
        {"profileId": "a", "filterKey": "codex|gpt-5.5|xhigh", "totalTokens": 1},
        {"profileId": "b", "filterKey": "codex|gpt-5.5|xhigh", "totalTokens": 1},
        {"profileId": "c", "filterKey": "codex|gpt-5.5|xhigh", "totalTokens": 1},
        {"profileId": "a", "filterKey": "codex|gpt-5.6-sol|ultra", "totalTokens": 1},
        {"profileId": "a", "filterKey": "claude|claude-opus-4-8|", "totalTokens": 1},
    ]
    selected = _chart_rows(rows, maximum=3)
    assert [row["filterKey"] for row in selected] == [
        "codex|gpt-5.5|xhigh",
        "codex|gpt-5.6-sol|ultra",
        "claude|claude-opus-4-8|",
    ]


def test_codex_model_analytics_uses_exclusive_token_segments_and_dedupes(tmp_path) -> None:
    home = tmp_path / "codex-home"
    timestamp = "2026-07-10T10:00:00Z"
    token_row = {
        "type": "event_msg",
        "timestamp": timestamp,
        "payload": {
            "type": "token_count",
            "info": {
                "model_context_window": 1000,
                "last_token_usage": {
                    "input_tokens": 100,
                    "cached_input_tokens": 40,
                    "output_tokens": 30,
                    "reasoning_output_tokens": 10,
                    "total_tokens": 130,
                },
            },
        },
    }
    _write_jsonl(
        home / "sessions" / "2026" / "session.jsonl",
        [
            {"type": "session_meta", "payload": {"id": "codex-session"}},
            {
                "type": "turn_context",
                "payload": {"model": "gpt-5.5", "effort": "xhigh"},
            },
            token_row,
            token_row,
            {
                "type": "event_msg",
                "timestamp": timestamp,
                "payload": {
                    "type": "task_complete",
                    "time_to_first_token_ms": 500,
                    "duration_ms": 2000,
                    "last_agent_message": "must not be retained",
                },
            },
        ],
    )
    snapshot = build_model_analytics([
        {"id": "codex:test", "name": "Codex Test", "provider": "codex", "codexHome": str(home)}
    ])
    row = snapshot["rows"][0]
    assert row["modelName"] == "GPT-5.5"
    assert row["modelLabel"] == "GPT-5.5 · XHigh"
    assert row["reasoningEffort"] == "xhigh"
    assert row["reasoningEffortName"] == "XHigh"
    assert row["inputTokens"] == 60
    assert row["cachedInputTokens"] == 40
    assert row["reasoningTokens"] == 10
    assert row["outputTokens"] == 20
    assert row["totalTokens"] == 130
    assert row["observedTokens"] == 130
    assert row["inferredTokens"] == 0
    assert row["attributionState"] == "observed"
    assert row["turns"] == 1
    assert row["sessions"] == 1
    assert row["medianTtftMs"] == 500
    assert row["medianDurationMs"] == 2000
    assert "must not be retained" not in json.dumps(snapshot)


def test_claude_model_analytics_preserves_cache_categories_and_dedupes(tmp_path) -> None:
    home = tmp_path / "claude-home"
    first = {
        "type": "assistant",
        "timestamp": "2026-07-10T10:00:00Z",
        "sessionId": "claude-session",
        "message": {
            "id": "message-1",
            "model": "claude-opus-4-8",
            "usage": {
                "input_tokens": 10,
                "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 30,
                "output_tokens": 5,
            },
            "content": [{"type": "text", "text": "private response"}],
        },
    }
    second = {
        **first,
        "timestamp": "2026-07-10T10:01:00Z",
        "message": {
            **first["message"],
            "id": "message-2",
            "content": [{"type": "text", "text": "another private response"}],
        },
    }
    _write_jsonl(home / "projects" / "project" / "session.jsonl", [first, first, second])
    snapshot = build_model_analytics([
        {
            "id": "claude:test",
            "name": "Claude Test",
            "provider": "claude",
            "claudeConfigDir": str(home),
            "claudeProfileType": "code",
        }
    ])
    row = snapshot["rows"][0]
    assert row["modelName"] == "Claude Opus 4.8"
    assert row["inputTokens"] == 20
    assert row["cacheCreationTokens"] == 40
    assert row["cachedInputTokens"] == 60
    assert row["outputTokens"] == 10
    assert row["totalTokens"] == 130
    assert row["turns"] == 2
    assert row["sessions"] == 1
    assert row["medianTtftMs"] is None
    serialized = json.dumps(snapshot)
    assert "private response" not in serialized
    assert "another private response" not in serialized


def test_unsupported_provider_is_coverage_not_zero_usage(tmp_path) -> None:
    snapshot = build_model_analytics([
        {"id": "cursor:test", "name": "Cursor Test", "provider": "cursor"}
    ])
    assert snapshot["rows"] == []
    assert snapshot["coverage"][0]["state"] == "not_exposed"


def test_codex_daily_history_fills_missing_model_telemetry(monkeypatch, tmp_path) -> None:
    profile = {
        "id": "codex:history-only",
        "name": "Codex History Only",
        "provider": "codex",
        "codexHome": str(tmp_path / "empty-home"),
    }
    monkeypatch.setattr(
        history_db,
        "history_usage_entries",
        lambda _profiles: [{
            "profileId": profile["id"],
            "day": "2026-07-10",
            "tokens": 1234,
        }],
    )
    snapshot = build_model_analytics([profile])
    row = snapshot["rows"][0]
    assert row["modelId"] == CODEX_ACCOUNT_TOTAL_MODEL
    assert row["unclassifiedTokens"] == 1234
    assert row["totalTokens"] == 1234
    assert snapshot["coverage"][0]["state"] == "account_totals"


def test_codex_shared_model_effort_mix_is_applied_per_account(
    monkeypatch,
    tmp_path,
) -> None:
    shared = hub_core.DEFAULT_CODEX_HOME
    rows = [
        {
            "type": "turn_context",
            "timestamp": "2026-07-10T08:00:00Z",
            "payload": {"model": "gpt-5.5", "effort": "high"},
        },
        {
            "type": "event_msg",
            "timestamp": "2026-07-10T08:01:00Z",
            "payload": {
                "type": "token_count",
                "info": {"last_token_usage": {"total_tokens": 100}},
            },
        },
        {
            "type": "turn_context",
            "timestamp": "2026-07-10T09:00:00Z",
            "payload": {"model": "gpt-5.6-sol", "effort": "xhigh"},
        },
        {
            "type": "event_msg",
            "timestamp": "2026-07-10T09:01:00Z",
            "payload": {
                "type": "token_count",
                "info": {"last_token_usage": {"total_tokens": 300}},
            },
        },
    ]
    _write_jsonl(shared / "sessions" / "2026" / "shared.jsonl", rows)
    profiles = [
        {
            "id": "codex:one",
            "name": "Codex One",
            "provider": "codex",
            "codexHome": str(tmp_path / "one"),
        },
        {
            "id": "codex:two",
            "name": "Codex Two",
            "provider": "codex",
            "codexHome": str(tmp_path / "two"),
        },
    ]
    monkeypatch.setattr(
        history_db,
        "history_usage_entries",
        lambda _profiles: [
            {"profileId": "codex:one", "day": "2026-07-10", "tokens": 1000},
            {"profileId": "codex:two", "day": "2026-07-10", "tokens": 500},
        ],
    )

    snapshot = build_model_analytics(profiles)
    usage = {
        (row["profileId"], row["modelId"], row["reasoningEffort"]): row
        for row in snapshot["rows"]
    }
    assert usage[("codex:one", "gpt-5.5", "high")]["totalTokens"] == 250
    assert usage[("codex:one", "gpt-5.6-sol", "xhigh")]["totalTokens"] == 750
    assert usage[("codex:two", "gpt-5.5", "high")]["totalTokens"] == 125
    assert usage[("codex:two", "gpt-5.6-sol", "xhigh")]["totalTokens"] == 375
    assert sum(
        row["totalTokens"] for row in snapshot["rows"]
        if row["profileId"] == "codex:one"
    ) == 1000
    assert all(row["attributionState"] == "inferred" for row in snapshot["rows"])
    assert snapshot["codexShared"]["currentLabel"] == "GPT-5.6 Sol · XHigh"

    catalog = {
        item["filterKey"]: item for item in snapshot["modelCatalog"]
        if item["provider"] == "codex"
    }
    assert catalog["codex|gpt-5.5|high"]["profileIds"] == ["codex:one", "codex:two"]
    assert catalog["codex|gpt-5.6-sol|xhigh"]["profileIds"] == ["codex:one", "codex:two"]


def test_codex_account_day_uses_latest_shared_setting_when_day_has_no_turns(
    monkeypatch,
    tmp_path,
) -> None:
    _write_jsonl(
        hub_core.DEFAULT_CODEX_HOME / "sessions" / "2026" / "shared.jsonl",
        [
            {
                "type": "turn_context",
                "timestamp": "2026-07-09T09:00:00Z",
                "payload": {"model": "gpt-5.5", "effort": "xhigh"},
            },
            {
                "type": "event_msg",
                "timestamp": "2026-07-09T09:01:00Z",
                "payload": {
                    "type": "token_count",
                    "info": {"last_token_usage": {"total_tokens": 100}},
                },
            },
        ],
    )
    profile = {
        "id": "codex:later",
        "name": "Codex Later",
        "provider": "codex",
        "codexHome": str(tmp_path / "later"),
    }
    monkeypatch.setattr(
        history_db,
        "history_usage_entries",
        lambda _profiles: [{
            "profileId": "codex:later",
            "day": "2026-07-10",
            "tokens": 1234,
        }],
    )

    row = build_model_analytics([profile])["rows"][0]
    assert row["modelId"] == "gpt-5.5"
    assert row["reasoningEffort"] == "xhigh"
    assert row["inferredTokens"] == 1234
    assert row["evidence"] == ["latest shared Codex turn setting"]


def test_claude_daily_usage_keeps_one_max_record_per_global_message_id(tmp_path) -> None:
    root = tmp_path / "projects"
    small = {
        "type": "assistant",
        "timestamp": "2026-07-10T10:00:00Z",
        "message": {"id": "same-message", "usage": {"input_tokens": 10, "output_tokens": 2}},
    }
    large = {
        "type": "assistant",
        "timestamp": "2026-07-10T10:00:01Z",
        "message": {"id": "same-message", "usage": {"input_tokens": 20, "output_tokens": 3}},
    }
    _write_jsonl(root / "one" / "session.jsonl", [small, small])
    _write_jsonl(root / "two" / "copy.jsonl", [large])
    buckets = build_claude_usage_buckets(root)
    assert len(buckets) == 1
    assert buckets[0]["tokens"] == 23
    assert buckets[0]["messageCount"] == 1
    assert buckets[0]["source"] == "claude-code-jsonl-v2"


def test_claude_v2_history_replaces_inflated_v1_snapshot(monkeypatch, tmp_path) -> None:
    launcher = tmp_path / "launcher"
    monkeypatch.setattr(hub_core, "LAUNCHER_ROOT", launcher)
    monkeypatch.setattr(hub_core, "HISTORY_DB_FILE", launcher / "history.sqlite")
    profile = {
        "id": "claude:history",
        "name": "Claude History",
        "provider": "claude",
        "usageDailyBuckets": [{
            "date": "2026-07-10", "tokens": 1000, "source": "claude-code-jsonl",
        }],
    }
    history_db.record_profile_history(profile, "legacy")
    profile["usageDailyBuckets"] = [{
        "date": "2026-07-10", "tokens": 250, "source": "claude-code-jsonl-v2",
    }]
    history_db.record_profile_history(profile, "corrected")
    entries = history_db.history_usage_entries([profile])
    assert len(entries) == 1
    assert entries[0]["tokens"] == 250
    assert entries[0]["source"] == "claude-code-jsonl-v2"
