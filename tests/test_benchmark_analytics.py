from __future__ import annotations

import json

import pytest

from ai_account_hub import demo_data
from ai_account_hub.core import benchmark_analytics as analytics
from ai_account_hub.core import history_db, hub_core


def _write_jsonl(path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")


def test_statistics_demo_is_complete_and_private() -> None:
    profiles = demo_data.demo_profiles()
    snapshot = demo_data.demo_benchmark_analytics(profiles)
    view = analytics.build_benchmark_view(snapshot, days=90)

    assert snapshot["privacy"] == {
        "storedContent": False,
        "storedPaths": False,
        "demo": True,
    }
    assert len(view["groups"]) >= 5
    assert len({row["modelId"] for row in snapshot["modelUsageRows"]}) >= 4
    assert len(snapshot["tasks"]) >= 10
    assert len(snapshot["limitSegments"]) >= 10
    assert all(task["activityShape"] for task in snapshot["tasks"])
    assert any(row["cachedInputTokens"] > 0 for row in snapshot["modelUsageRows"])
    assert any(row["reasoningTokens"] > 0 for row in snapshot["modelUsageRows"])
    serialized = json.dumps(snapshot)
    assert "C:\\Users\\" not in serialized
    assert "@proton" not in serialized.lower()
    assert analytics.privacy_violations(snapshot) == []


@pytest.fixture()
def isolated(monkeypatch, tmp_path):
    launcher = tmp_path / "launcher"
    shared = tmp_path / "shared-codex"
    monkeypatch.setattr(hub_core, "LAUNCHER_ROOT", launcher)
    monkeypatch.setattr(hub_core, "HISTORY_DB_FILE", launcher / "history.sqlite3")
    monkeypatch.setattr(hub_core, "DEFAULT_CODEX_HOME", shared)
    return tmp_path, shared


def _model_snapshot() -> dict:
    day = "2026-07-11"
    return {
        "rows": [
            {
                "profileId": "codex:one", "provider": "codex", "modelId": "gpt-5.5",
                "modelName": "GPT-5.5", "modelLabel": "GPT-5.5 - XHigh",
                "reasoningEffort": "xhigh", "reasoningEffortName": "XHigh",
                "filterKey": "codex|gpt-5.5|xhigh", "attributionState": "inferred",
                "days": {day: {"inputTokens": 600, "cachedInputTokens": 300,
                    "cacheCreationTokens": 0, "reasoningTokens": 40, "outputTokens": 60,
                    "unclassifiedTokens": 0, "totalTokens": 1000}},
            },
            {
                "profileId": "claude:one", "provider": "claude", "modelId": "claude-opus-4-8",
                "modelName": "Claude Opus 4.8", "modelLabel": "Claude Opus 4.8",
                "reasoningEffort": "", "reasoningEffortName": "",
                "filterKey": "claude|claude-opus-4-8|", "attributionState": "observed",
                "days": {day: {"inputTokens": 10, "cachedInputTokens": 30,
                    "cacheCreationTokens": 20, "reasoningTokens": 0, "outputTokens": 5,
                    "unclassifiedTokens": 0, "totalTokens": 65}},
            },
        ],
        "coverage": [], "modelCatalog": [], "codexShared": {},
    }


def test_passive_importer_collects_codex_and_claude_work_without_content(isolated, monkeypatch) -> None:
    tmp_path, shared = isolated
    codex_rows = [
        {"type": "session_meta", "payload": {"id": "codex-session", "cwd": "C:/private/project"}},
        {"type": "turn_context", "timestamp": "2026-07-11T10:00:00Z",
         "payload": {"turn_id": "turn-1", "model": "gpt-5.5", "effort": "xhigh"}},
        {"type": "event_msg", "timestamp": "2026-07-11T10:00:01Z",
         "payload": {"type": "task_started", "turn_id": "turn-1", "started_at": "2026-07-11T10:00:01Z"}},
        {"type": "response_item", "payload": {"type": "function_call", "name": "shell_command",
         "call_id": "call-1", "arguments": {"command": "pytest private_test.py"}}},
        {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "call-1",
         "output": "Exit code: 0\nprivate tool output"}},
        {"type": "event_msg", "timestamp": "2026-07-11T10:01:00Z",
         "payload": {"type": "patch_apply_end", "turn_id": "turn-1", "success": True,
         "changes": {"C:/secret/file.py": {"unified_diff": "@@\n-old secret\n+new secret\n+line"}}}},
        {"type": "event_msg", "timestamp": "2026-07-11T10:02:00Z",
         "payload": {"type": "token_count", "turn_id": "turn-1", "info": {"model_context_window": 258400, "last_token_usage": {
             "input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 30,
             "reasoning_output_tokens": 10, "total_tokens": 130}}}},
        {"type": "event_msg", "timestamp": "2026-07-11T10:03:00Z",
         "payload": {"type": "task_complete", "turn_id": "turn-1",
             "completed_at": "2026-07-11T10:03:00Z", "duration_ms": 179000}},
    ]
    _write_jsonl(shared / "sessions" / "2026" / "codex.jsonl", codex_rows)

    claude_home = tmp_path / "claude"
    claude_rows = [
        {"type": "user", "uuid": "user-1", "sessionId": "claude-session",
         "timestamp": "2026-07-11T11:00:00Z", "cwd": "C:/private/claude",
         "message": {"role": "user", "content": "private prompt"}},
        {"type": "assistant", "sessionId": "claude-session", "timestamp": "2026-07-11T11:01:00Z",
         "message": {"id": "message-1", "model": "claude-opus-4-8",
             "usage": {"input_tokens": 10, "cache_creation_input_tokens": 20,
                 "cache_read_input_tokens": 30, "output_tokens": 5},
             "content": [{"type": "text", "text": "private response"},
                 {"type": "tool_use", "id": "edit-1", "name": "Edit",
                  "input": {"file_path": "C:/secret/claude.py", "old_string": "old", "new_string": "new\nline"}}]}},
    ]
    _write_jsonl(claude_home / "projects" / "project" / "claude.jsonl", claude_rows + claude_rows[1:])
    profiles = [
        {"id": "codex:one", "name": "Private Codex Account", "provider": "codex", "codexHome": str(tmp_path / "codex-one")},
        {"id": "claude:one", "name": "Private Claude Account", "provider": "claude",
         "claudeConfigDir": str(claude_home), "claudeProfileType": "code"},
    ]
    monkeypatch.setattr(analytics, "history_limit_entries", lambda *_args, **_kwargs: [])
    snapshot = analytics.build_benchmark_analytics(profiles, model_snapshot=_model_snapshot())
    assert {task["provider"] for task in snapshot["tasks"]} == {"codex", "claude"}
    codex = next(task for task in snapshot["tasks"] if task["provider"] == "codex")
    claude = next(task for task in snapshot["tasks"] if task["provider"] == "claude")
    assert (codex["commands"], codex["tests"], codex["testsPassed"], codex["edits"]) == (1, 1, 1, 1)
    assert (codex["linesAdded"], codex["linesDeleted"]) == (2, 1)
    assert claude["edits"] == 1
    # Context at the first call (input including cache) and how the turn's tools ended.
    assert (codex["contextStart"], codex["contextPeak"], codex["contextWindow"]) == (100, 100, 258400)
    assert (codex["endedOnError"], codex["endedOnFailedTest"]) == (False, False)
    assert (claude["contextStart"], claude["endedOnError"]) == (60, False)
    assert claude["filesChanged"] == 1
    assert claude["totalTokens"] == 65
    serialized = json.dumps(snapshot)
    for private in ("private prompt", "private response", "private tool output", "secret/claude.py", "old secret"):
        assert private not in serialized
    assert analytics.privacy_violations(snapshot) == []


def test_view_groups_only_models_and_exports_no_accounts(isolated, monkeypatch) -> None:
    _tmp_path, _shared = isolated
    monkeypatch.setattr(analytics, "history_limit_entries", lambda *_args, **_kwargs: [])
    snapshot = {
        "generatedAtUtc": "2026-07-11T12:00:00+00:00", "tasks": [],
        "modelUsageRows": _model_snapshot()["rows"], "limitSegments": [], "sourceStats": {},
    }
    view = analytics.build_benchmark_view(snapshot, days=30)
    assert [group["modelLabel"] for group in view["groups"]] == ["GPT-5.5 - XHigh", "Claude Opus 4.8"]
    csv_text = analytics.productivity_density_csv(view)
    assert "Private Codex Account" not in csv_text
    assert "profile" not in csv_text.lower()
    assert "GPT-5.5" in csv_text and "Claude Opus 4.8" in csv_text


def test_base_model_groups_preserve_reasoning_variants() -> None:
    groups = [
        {
            "provider": "codex", "modelId": "gpt-5.5", "modelName": "GPT-5.5",
            "modelLabel": "GPT-5.5 - XHigh", "reasoningEffort": "xhigh",
            "reasoningEffortName": "XHigh", "filterKey": "codex|gpt-5.5|xhigh",
            "totalTokens": 300, "completedTasks": 3, "edits": 6,
            "fileHashValues": ["a", "b"], "filesChanged": 2,
            "days": {"2026-07-11": {"tokens": 300, "tasks": 3}},
            "workScope": "shared Codex history",
        },
        {
            "provider": "codex", "modelId": "gpt-5.5", "modelName": "GPT-5.5",
            "modelLabel": "GPT-5.5 - High", "reasoningEffort": "high",
            "reasoningEffortName": "High", "filterKey": "codex|gpt-5.5|high",
            "totalTokens": 100, "completedTasks": 2, "edits": 4,
            "fileHashValues": ["b", "c"], "filesChanged": 2,
            "days": {"2026-07-11": {"tokens": 100, "tasks": 2}},
            "workScope": "shared Codex history",
        },
        {
            "provider": "claude", "modelId": "claude-opus-4-8",
            "modelName": "Claude Opus 4.8", "modelLabel": "Claude Opus 4.8",
            "reasoningEffort": "", "reasoningEffortName": "",
            "filterKey": "claude|claude-opus-4-8|", "totalTokens": 200,
            "completedTasks": 1, "workScope": "visible account history",
        },
    ]

    result = analytics.aggregate_base_model_groups(groups)
    assert [item["modelName"] for item in result] == ["GPT-5.5", "Claude Opus 4.8"]
    gpt = result[0]
    assert gpt["totalTokens"] == 400
    assert gpt["completedTasks"] == 5
    assert gpt["days"]["2026-07-11"]["tokens"] == 400
    assert gpt["filesChanged"] == 3
    assert [item["name"] for item in gpt["reasoningVariants"]] == ["XHigh", "High"]
    assert gpt["normalized"]["tasksPerMillionTokens"] == 12500


def test_head_to_head_uses_first_selection_as_descriptive_baseline() -> None:
    groups = [
        {
            "provider": "codex", "modelId": "gpt-5.5", "modelName": "GPT-5.5",
            "modelLabel": "GPT-5.5 - XHigh", "reasoningEffort": "xhigh",
            "reasoningEffortName": "XHigh", "filterKey": "codex|gpt-5.5|xhigh",
            "totalTokens": 300, "completedTasks": 3, "edits": 6,
            "filesChanged": 2, "tests": 2, "commands": 5, "activeMs": 60000,
            "shortBurn": 4, "weeklyBurn": 2,
            "days": {"2026-07-11": {"tokens": 300, "tasks": 3}},
            "normalized": {"tokensPerCompletedTask": 100, "tasksPerMillionTokens": 10000},
        },
        {
            "provider": "codex", "modelId": "gpt-5.5", "modelName": "GPT-5.5",
            "modelLabel": "GPT-5.5 - High", "reasoningEffort": "high",
            "reasoningEffortName": "High", "filterKey": "codex|gpt-5.5|high",
            "totalTokens": 100, "completedTasks": 2, "edits": 4,
            "filesChanged": 1, "tests": 1, "commands": 3, "activeMs": 30000,
            "shortBurn": 1, "weeklyBurn": 1,
            "days": {"2026-07-11": {"tokens": 100, "tasks": 2}},
            "normalized": {"tokensPerCompletedTask": 50, "tasksPerMillionTokens": 20000},
        },
        {
            "provider": "claude", "modelId": "claude-opus-4-8",
            "modelName": "Claude Opus 4.8", "modelLabel": "Claude Opus 4.8",
            "reasoningEffort": "", "reasoningEffortName": "",
            "filterKey": "claude|claude-opus-4-8|", "totalTokens": 200,
            "completedTasks": 4, "edits": 8, "filesChanged": 3,
            "tests": 4, "commands": 9, "activeMs": 90000,
            "shortBurn": 3, "weeklyBurn": 4,
            "days": {"2026-07-11": {"tokens": 200, "tasks": 4}},
            "normalized": {"tokensPerCompletedTask": 50, "tasksPerMillionTokens": 20000},
        },
    ]
    result = analytics.build_head_to_head(groups, [
        {"baseModelKey": "codex|gpt-5.5", "reasoning": "all"},
        {"baseModelKey": "claude|claude-opus-4-8", "reasoning": "all"},
        {"baseModelKey": "codex|gpt-5.5", "reasoning": "xhigh"},
    ])
    assert [group["modelLabel"] for group in result["groups"]] == [
        "GPT-5.5", "Claude Opus 4.8", "GPT-5.5 - XHigh",
    ]
    assert result["rows"][0]["baseline"]
    assert result["rows"][0]["metrics"]["totalTokens"]["delta"] == 0
    assert result["rows"][1]["metrics"]["totalTokens"]["delta"] == -200
    assert result["rows"][1]["metrics"]["completedTasks"]["percent"] == -20
    assert result["rows"][2]["metrics"]["totalTokens"]["percent"] == -25


def test_limit_burn_rejects_resets_and_long_gaps(isolated, monkeypatch) -> None:
    _tmp_path, _shared = isolated
    profiles = [{"id": "claude:one", "provider": "claude"}]
    task = analytics._new_task("claude", "claude:one", "s", "t")
    analytics._set_model(task, "claude-opus-4-8")
    task.update({"startedAtUtc": "2026-07-11T10:00:00Z", "completedAtUtc": "2026-07-11T10:05:00Z", "totalTokens": 100})
    task = analytics._finalize_task(task)
    rows = [
        {"profileId": "claude:one", "provider": "claude", "refreshedAtUtc": "2026-07-11T10:00:00Z", "shortUsedPercent": 10, "weeklyUsedPercent": 20},
        {"profileId": "claude:one", "provider": "claude", "refreshedAtUtc": "2026-07-11T10:05:00Z", "shortUsedPercent": 15, "weeklyUsedPercent": 22},
        {"profileId": "claude:one", "provider": "claude", "refreshedAtUtc": "2026-07-11T10:10:00Z", "shortUsedPercent": 2, "weeklyUsedPercent": 3},
        {"profileId": "claude:one", "provider": "claude", "refreshedAtUtc": "2026-07-11T11:00:00Z", "shortUsedPercent": 20, "weeklyUsedPercent": 30},
    ]
    monkeypatch.setattr(analytics, "history_limit_entries", lambda *_args, **_kwargs: rows)
    segments = analytics._limit_segments(profiles, analytics._parse_time("2026-07-01T00:00:00Z"), [task])
    assert len(segments) == 1
    assert segments[0]["shortBurn"] == 5
    assert segments[0]["weeklyBurn"] == 2


def test_codex_limit_burn_rejects_legacy_weekly_data_in_short_slot(isolated, monkeypatch) -> None:
    _tmp_path, _shared = isolated
    profiles = [{"id": "codex:one", "provider": "codex"}]
    task = analytics._new_task("codex", "codex:one", "s", "t")
    analytics._set_model(task, "gpt-5.5", "xhigh")
    task.update({
        "startedAtUtc": "2026-07-11T10:00:00Z",
        "completedAtUtc": "2026-07-11T10:05:00Z",
        "totalTokens": 100,
    })
    task = analytics._finalize_task(task)
    rows = [
        {
            "profileId": "codex:one", "provider": "codex",
            "refreshedAtUtc": "2026-07-11T10:00:00Z",
            "shortUsedPercent": 10, "weeklyUsedPercent": 10,
            "shortResetUtc": "2026-07-18T10:00:00Z",
            "weeklyResetUtc": "2026-07-18T10:00:00Z",
        },
        {
            "profileId": "codex:one", "provider": "codex",
            "refreshedAtUtc": "2026-07-11T10:05:00Z",
            "shortUsedPercent": 15, "weeklyUsedPercent": 15,
            "shortResetUtc": "2026-07-18T10:00:00Z",
            "weeklyResetUtc": "2026-07-18T10:00:00Z",
        },
    ]
    monkeypatch.setattr(analytics, "history_limit_entries", lambda *_args, **_kwargs: rows)
    segments = analytics._limit_segments(
        profiles, analytics._parse_time("2026-07-01T00:00:00Z"), [task]
    )
    assert len(segments) == 1
    assert segments[0]["shortBurn"] == 0
    assert segments[0]["weeklyBurn"] == 5


def test_codex_limit_burn_keeps_genuine_unlabelled_five_hour_history(isolated, monkeypatch) -> None:
    _tmp_path, _shared = isolated
    profiles = [{"id": "codex:one", "provider": "codex"}]
    task = analytics._new_task("codex", "codex:one", "s", "t")
    analytics._set_model(task, "gpt-5.5", "xhigh")
    task.update({
        "startedAtUtc": "2026-07-11T10:00:00Z",
        "completedAtUtc": "2026-07-11T10:05:00Z",
        "totalTokens": 100,
    })
    task = analytics._finalize_task(task)
    rows = [
        {
            "profileId": "codex:one", "provider": "codex",
            "refreshedAtUtc": "2026-07-11T10:00:00Z",
            "shortUsedPercent": 10, "weeklyUsedPercent": 20,
            "shortResetUtc": "2026-07-11T14:00:00Z",
            "weeklyResetUtc": "2026-07-18T10:00:00Z",
        },
        {
            "profileId": "codex:one", "provider": "codex",
            "refreshedAtUtc": "2026-07-11T10:05:00Z",
            "shortUsedPercent": 15, "weeklyUsedPercent": 22,
            "shortResetUtc": "2026-07-11T14:00:00Z",
            "weeklyResetUtc": "2026-07-18T10:00:00Z",
        },
    ]
    monkeypatch.setattr(analytics, "history_limit_entries", lambda *_args, **_kwargs: rows)
    segments = analytics._limit_segments(
        profiles, analytics._parse_time("2026-07-01T00:00:00Z"), [task]
    )
    assert len(segments) == 1
    assert segments[0]["shortBurn"] == 5
    assert segments[0]["weeklyBurn"] == 2


def test_limit_history_migrates_and_round_trips_window_labels(isolated) -> None:
    profile = {
        "id": "codex:labels", "name": "Codex Labels", "provider": "codex",
        "lastLimitsRefreshUtc": "2026-07-11T10:00:00Z",
        "shortLimitLabel": "5h", "shortLimitUsedPercent": "12",
        "shortLimitResetUtc": "2026-07-11T14:00:00Z",
        "weeklyLimitLabel": "Weekly", "weeklyLimitUsedPercent": "34",
        "weeklyLimitResetUtc": "2026-07-18T10:00:00Z",
    }
    history_db.record_profile_history(profile, "labels")
    entries = history_db.history_limit_entries([profile])
    assert len(entries) == 1
    assert entries[0]["shortLabel"] == "5h"
    assert entries[0]["weeklyLabel"] == "Weekly"


def test_provider_account_totals_and_means_never_cross_divide() -> None:
    day = "2026-07-13"
    codex_key = "codex|gpt-5.5|xhigh"
    claude_key = "claude|claude-opus-4-8|"

    def usage(profile_id: str, provider: str, key: str, tokens: int) -> dict:
        model_id = "gpt-5.5" if provider == "codex" else "claude-opus-4-8"
        return {
            "profileId": profile_id,
            "provider": provider,
            "modelId": model_id,
            "modelName": "GPT-5.5" if provider == "codex" else "Claude Opus 4.8",
            "modelLabel": "GPT-5.5 - XHigh" if provider == "codex" else "Claude Opus 4.8",
            "reasoningEffort": "xhigh" if provider == "codex" else "",
            "reasoningEffortName": "XHigh" if provider == "codex" else "",
            "filterKey": key,
            "attributionState": "inferred" if provider == "codex" else "observed",
            "days": {day: {"inputTokens": tokens, "totalTokens": tokens}},
        }

    snapshot = {
        "generatedAtUtc": "2026-07-13T00:00:00+00:00",
        "sourceStats": {},
        "modelUsageRows": [
            usage("codex:one", "codex", codex_key, 100),
            usage("codex:two", "codex", codex_key, 300),
            usage("claude:one", "claude", claude_key, 900),
        ],
        "tasks": [
            {
                "provider": "codex", "profileIds": ["__codex_shared__"],
                "accountAttribution": "shared", "day": day, "filterKey": codex_key,
                "status": "completed", "totalTokens": 200, "durationMs": 60_000,
                "edits": 2, "filesChanged": 1, "fileHashes": ["codex-file"],
            },
            {
                "provider": "claude", "profileIds": [analytics._hash("claude:one")],
                "accountAttribution": "exact", "day": day, "filterKey": claude_key,
                "status": "completed", "totalTokens": 900, "cachedInputTokens": 100,
                "durationMs": 120_000, "edits": 9, "filesChanged": 2,
                "fileHashes": ["claude-file-1", "claude-file-2"],
            },
        ],
        "limitSegments": [
            {"profileId": "codex:one", "provider": "codex", "day": day,
             "allocations": [{"filterKey": codex_key, "shortBurn": 10, "weeklyBurn": 5}]},
            {"profileId": "codex:two", "provider": "codex", "day": day,
             "allocations": [{"filterKey": codex_key, "shortBurn": 30, "weeklyBurn": 15}]},
            {"profileId": "claude:one", "provider": "claude", "day": day,
             "allocations": [{"filterKey": claude_key, "shortBurn": 8, "weeklyBurn": 4}]},
        ],
    }

    combined = analytics.build_benchmark_view(snapshot, days=30)
    averaged = analytics.build_benchmark_view(
        snapshot, days=30, aggregation_mode="per_provider_account"
    )
    combined_by_provider = {group["provider"]: group for group in combined["groups"]}
    averaged_by_provider = {group["provider"]: group for group in averaged["groups"]}
    codex_total = combined_by_provider["codex"]
    codex_mean = averaged_by_provider["codex"]
    claude_total = combined_by_provider["claude"]
    claude_mean = averaged_by_provider["claude"]

    assert combined["providerAccountCounts"] == {"claude": 1, "codex": 2}
    assert codex_total["totalTokens"] == 400
    assert codex_mean["totalTokens"] == 200
    assert codex_mean["completedTasks"] == 0.5
    assert codex_mean["shortBurn"] == 20
    assert codex_mean["weeklyBurn"] == 10
    assert codex_mean["normalized"]["tokensPerCompletedTask"] == codex_total["normalized"]["tokensPerCompletedTask"]
    assert claude_mean["totalTokens"] == claude_total["totalTokens"] == 900
    assert claude_mean["completedTasks"] == claude_total["completedTasks"] == 1
    assert claude_mean["shortBurn"] == claude_total["shortBurn"] == 8
    for group in averaged["groups"]:
        assert sum(day_row["tokens"] for day_row in group["days"].values()) == group["totalTokens"]
        assert sum(day_row["completedTasks"] for day_row in group["days"].values()) == group["completedTasks"]

    codex_only = analytics.build_benchmark_view(snapshot, account_id="provider:codex", days=30)
    claude_only = analytics.build_benchmark_view(snapshot, account_id="provider:claude", days=30)
    assert {group["provider"] for group in codex_only["groups"]} == {"codex"}
    assert {group["provider"] for group in claude_only["groups"]} == {"claude"}

    individual_codex = analytics.build_benchmark_view(snapshot, account_id="codex:one", days=30)
    account_group = individual_codex["groups"][0]
    assert account_group["totalTokens"] == 100
    assert account_group["completedTasks"] == 0
    assert account_group["workTokens"] == 0
    assert account_group["workAttribution"] == "not exposed"
    assert account_group["workScope"] == "not attributable to selected Codex account"


def test_claude_branch_copies_are_globally_deduplicated(isolated, monkeypatch) -> None:
    tmp_path, _shared = isolated
    claude_home = tmp_path / "claude-dedup"
    user = {
        "type": "user", "uuid": "user-1", "sessionId": "session-1",
        "timestamp": "2026-07-13T10:00:00Z", "message": {"role": "user", "content": "private"},
    }
    assistant = {
        "type": "assistant", "sessionId": "session-1", "timestamp": "2026-07-13T10:01:00Z",
        "message": {"id": "message-shared", "model": "claude-opus-4-8",
            "usage": {"input_tokens": 10, "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 30, "output_tokens": 5},
            "content": [{"type": "tool_use", "id": "tool-1", "name": "Edit",
                "input": {"file_path": "C:/private/file.py", "old_string": "a", "new_string": "b"}}]},
    }
    _write_jsonl(claude_home / "projects" / "one" / "a.jsonl", [user, assistant])
    _write_jsonl(claude_home / "projects" / "two" / "b.jsonl", [user, assistant])
    profiles = [{
        "id": "claude:one", "provider": "claude", "claudeConfigDir": str(claude_home),
        "claudeProfileType": "code",
    }]
    monkeypatch.setattr(analytics, "history_limit_entries", lambda *_args, **_kwargs: [])
    snapshot = analytics.build_benchmark_analytics(profiles, model_snapshot=_model_snapshot())
    claude_tasks = [task for task in snapshot["tasks"] if task["provider"] == "claude"]
    assert len(claude_tasks) == 1
    assert claude_tasks[0]["totalTokens"] == 65
    assert claude_tasks[0]["edits"] == 1


def test_codex_exec_patches_count_as_edits_and_failures_end_the_turn(tmp_path) -> None:
    patch = "text(await tools.apply_patch(`*** Begin Patch\n*** Update File: src/app.py\n@@\n-old\n+new\n+more\n*** End Patch`))"
    rows = [
        {"type": "turn_context", "timestamp": "2026-07-11T10:00:00Z", "payload": {"turn_id": "t1", "model": "gpt-6.2-sol"}},
        {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "call_id": "c1", "input": patch}},
        {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "c1", "output": "Exit code: 0"}},
        {"type": "response_item", "payload": {"type": "function_call", "name": "shell_command", "call_id": "c2",
                                               "arguments": json.dumps({"command": "pytest"})}},
        {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "c2", "output": "Exit code: 1"}},
        {"type": "event_msg", "timestamp": "2026-07-11T10:02:00Z", "payload": {"type": "task_complete", "turn_id": "t1"}},
    ]
    path = tmp_path / "codex.jsonl"
    _write_jsonl(path, rows)
    [task] = analytics._parse_codex_file(path, "codex:one", "exact")["tasks"]
    assert (task["edits"], task["filesChanged"], task["linesAdded"], task["linesDeleted"]) == (1, 1, 2, 1)
    assert (task["endedOnError"], task["endedOnFailedTest"]) == (True, True)


def test_claude_interruption_marks_the_turn_aborted_without_starting_a_new_one(isolated, monkeypatch) -> None:
    tmp_path, _shared = isolated
    home = tmp_path / "claude"
    rows = [
        {"type": "user", "uuid": "u1", "sessionId": "s", "timestamp": "2026-07-11T11:00:00Z",
         "message": {"role": "user", "content": "do it"}},
        {"type": "assistant", "sessionId": "s", "timestamp": "2026-07-11T11:01:00Z",
         "message": {"id": "m1", "model": "claude-opus-4-8", "usage": {"input_tokens": 10, "output_tokens": 5},
                     "content": [{"type": "text", "text": "working"}]}},
        {"type": "user", "uuid": "u2", "sessionId": "s", "timestamp": "2026-07-11T11:02:00Z",
         "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}},
    ]
    _write_jsonl(home / "projects" / "p" / "s.jsonl", rows)
    profiles = [{"id": "claude:one", "name": "C", "provider": "claude", "claudeConfigDir": str(home), "claudeProfileType": "code"}]
    monkeypatch.setattr(analytics, "history_limit_entries", lambda *_args, **_kwargs: [])
    snapshot = analytics.build_benchmark_analytics(profiles, model_snapshot=_model_snapshot())
    [task] = [task for task in snapshot["tasks"] if task["provider"] == "claude"]
    assert task["status"] == "aborted"
