"""Narrow local bridge from the Electron main process to the existing providers."""
from __future__ import annotations

import datetime as dt
import hashlib
import copy
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import uuid

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from ai_account_hub import core, demo_data
from ai_account_hub.core.benchmark_analytics import (
    build_benchmark_analytics, build_benchmark_view,
)
from ai_account_hub.core.benchmark_view import aggregate_base_model_groups
from ai_account_hub.core.claude_status import parse_claude_reset_label, parse_claude_usage_text
from ai_account_hub.core.community_api import (
    CloudflareCommunityApi, TestCommunityApi, build_submission_payload,
    configured_community_api, validate_submission,
)
from ai_account_hub.data import load_settings as load_qt_settings
from ai_account_hub.engine import HubEngine
from ai_account_hub.ui.tokens import DEFAULT_THEME, THEMES, light_variant
from ai_account_hub.providers import grok
from ai_account_hub.providers.statistics import with_provider_work
from ai_account_hub.providers.quota import quota_history as shared_quota_history, quota_stamp, range_start
from ai_account_hub.providers.session_history import session_snapshot

DEMO = "--demo" in sys.argv
PROFILE_PROVIDERS = {"codex", "claude", "cursor", "antigravity"}
ENGINE = None
FIELDS = (
    "workspace", "codexHome", "claudeProfileType", "hidden", "accountEmail", "accountName",
    "lastLimitsError", "lastUsageError", "shortLimitLabel", "weeklyLimitLabel",
    "shortLimitResetUtc", "weeklyLimitResetUtc", "weeklyResetEstimateUtc", "weeklyResetEstimateSource",
    "shortLimitUsedPercent", "weeklyLimitUsedPercent", "resetCreditsAvailable",
    "lastLimitsRefreshUtc", "cooldownUntilUtc", "weeklyWindowMins",
)
TASK_FIELDS = (
    "provider", "profileId", "profileIds", "accountAttribution", "day",
    "filterKey", "modelId", "modelName", "modelLabel", "reasoningEffort",
    "reasoningEffortName", "status", "totalTokens", "durationMs", "ttftMs",
    "edits", "filesChanged", "tests", "commands", "workTokens", "outputTokens",
    "reasoningTokens", "cachedInputTokens", "startedAtUtc", "completedAtUtc",
    "sessionId", "taskId", "toolCalls", "toolErrors", "testsPassed", "compactions", "rollbacks", "costUsd",
    "contextStart", "contextPeak", "contextFill", "contextWindow", "windowEstimated", "sessionTurn", "sessionTurns",
    "afterCompaction", "redone", "endedOnError", "endedOnFailedTest",
)






def pick(row: dict, fields: tuple) -> dict:
    return {key: row[key] for key in fields if key in row}


def profiles() -> list[dict]:
    if DEMO:
        return demo_data.demo_profiles()
    if not core.PROFILES_FILE.exists():
        return []
    with core.PROFILES_FILE.open(encoding="utf-8-sig") as handle:
        data = json.load(handle)
    return [core.normalize_profile(row, index) for index, row in
            enumerate(data if isinstance(data, list) else [data])]


def backend() -> HubEngine:
    global ENGINE
    if ENGINE is None:
        ENGINE = HubEngine()
        fallback = os.environ.get("AI_HUB_ELECTRON_RUNTIME", "")
        if not ENGINE.node_path and getattr(sys, "frozen", False) and Path(fallback).is_file():
            ENGINE.node_path = fallback
            captured = core.run_capture

            def capture(executable, args, cwd, env=None, timeout=60):
                if executable == fallback and args and Path(args[0]) == core.HELPER_PATH:
                    env = {**(env or {}), "ELECTRON_RUN_AS_NODE": "1"}
                return captured(executable, args, cwd, env=env, timeout=timeout)

            core.run_capture = capture
    return ENGINE


def provider(row: dict) -> str:
    key = core.provider_key(row)
    return "grok" if key == "cursor" else key


def profile_display_name(row: dict) -> str:
    return grok.display_name(row)


def account_online_links(row: dict) -> list[dict]:
    links = core.online_links_for_profile(row)
    original = core.provider_key(row)
    size = len(core.ONLINE_LINKS.get(original, []))
    defaults, custom = links[:size], links[size:]
    if original == "cursor":
        defaults = [{"key": key, "label": label, "url": url} for key, label, url in grok.LINKS]
    if original == "codex":
        defaults.append({"key": "codex-settings", "label": "Codex Usage", "url": "https://chatgpt.com/codex/settings/usage"})
    keys = {link["key"] for link in defaults}
    for link in custom:
        key = link["key"]
        while key in keys:
            key = "custom-" + key
        keys.add(key)
        defaults.append({**link, "key": key})
    return defaults


def public_profile(row: dict, active: dict, active_claude: str = "") -> dict:
    if provider(row) == "grok" and not DEMO:
        row = dict(row)
        grok.update_login(row)
    result = pick(row, FIELDS)
    result.update(
        id=core.profile_id(row),
        analyticsId=hashlib.sha256(core.profile_id(row).encode("utf-8", "replace")).hexdigest(),
        provider=provider(row),
        name=profile_display_name(row),
        state=row.get("state", "idle") if DEMO else core.effective_state(row),
        plan=core.account_plan_label(row),
        capability="Grok Build and Grok Bot" if provider(row) == "grok" else core.provider_capability(row).get("label", ""),
        identity=core.masked_account_identity_label(row),
        countdown=core.ready_countdown(row),
        # Codex holds an apparent reset in "checking" until a second reading a minute later
        # confirms it. The window schedules that follow-up read from this time.
        rolloverDueUtc=str(row.get("codexRolloverPollDueUtc") or "")
        if provider(row) == "codex" and str(row.get("codexLimitVerificationState") or "") == "pending" else "",
        onlineLinks=[pick(link, ("key", "label")) for link in account_online_links(row)],
        chip=core.calendar_reset_chip_label(profile_display_name(row) + " " + core.reset_period_label(row) + " reset"),
        resetPeriodDays=core.reset_period_days(row),
        resetPeriod=core.reset_period_label(row),
        active=bool(active and (
            core.same_path(active["codexHome"], row.get("codexHome", "")) if active.get("codexHome")
            else str(active.get("name") or active.get("profileName") or "") == str(row.get("name") or "")
        )) if provider(row) == "codex" else False,
        trayActive=bool(active_claude and str(row.get("name") or "").strip() == active_claude)
        if provider(row) == "claude" else False,
    )
    for key in ("lastLimitsError", "lastUsageError"):
        result[key] = short_error(result.get(key, ""))
    if "grokLogin" in row:
        result["grokLogin"] = row["grokLogin"]
    if provider(row) == "grok" and isinstance(row.get("grokUsage"),dict):
        result["grokUsage"] = pick(row["grokUsage"],("period","plan","used","reset","at"))
        if result["grokUsage"].get("plan"):
            result["plan"] = result["grokUsage"]["plan"]
        reset = quota_stamp(result["grokUsage"].get("reset"))
        if result["state"] == "ready" and result["grokUsage"].get("used") == 100 and reset:
            if reset > dt.datetime.now(dt.timezone.utc):
                result["state"] = "not_ready"
    if provider(row) == "claude":
        api = (row.get("usageSummary") or {}).get("claudeUsageApi") if isinstance(row.get("usageSummary"), dict) else None
        if isinstance(api, dict) and api:
            extra = api.get("extraUsage") if isinstance(api.get("extraUsage"), dict) else {}
            result["claudeUsage"] = {"extraEnabled": bool(extra.get("enabled")), "extraUsed": extra.get("usedCredits"),
                                     "extraLimit": extra.get("monthlyLimit"), "currency": str(extra.get("currency") or ""),
                                     "newItems": [str(item)[:60] for item in api.get("newItems") or []][:8],
                                     "resetsAvailable": api.get("resetsAvailable")}
        meters, model_only = claude_meters(row)
        result["modelMeters"] = meters
        if not DEMO:
            result["observedQuotaWindows"] = claude_observed_windows(row, model_only)
        if model_only:
            result["weeklyModelOnly"] = True
            for key in ("weeklyLimitUsedPercent", "weeklyLimitResetUtc", "weeklyResetEstimateUtc"):
                result[key] = None
            state_row = {**row, "weeklyLimitUsedPercent": ""}
            if "weekly" in str(row.get("limitReachedType") or "").lower():
                state_row["limitReachedType"] = ""
            if not DEMO:
                result["state"] = core.effective_state(state_row)
    return result


def claude_meters(row: dict) -> tuple[list[dict], bool]:
    summary = row.get("usageSummary")
    if not isinstance(summary, dict):
        return [], False
    by_model = summary.get("claudeWeeklyModelUsage") or {}
    if not isinstance(by_model, dict):
        return [], False
    raw = str(summary.get("claudeUsageStatus") or "")
    base = quota_stamp(row.get("lastLimitsRefreshUtc"))
    reported = {}
    aggregate = False
    for line in raw.splitlines():
        match = re.match(r"\s*current week(?:\s*\(([^)]*)\))?\s*:\s*(.*)", line, re.IGNORECASE)
        if not match:
            continue
        name = str(match[1] or "").strip()
        normalized = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
        if normalized in {"", "all", "all model", "all models"}:
            aggregate = True
            continue
        reset = re.search(r"\bresets\s+(.+)$", match[2], re.IGNORECASE)
        reported[name.casefold()] = parse_claude_reset_label(reset[1], base) if reset and base else ""
    meters = [{"name": str(name)[:64], "used": used, "reset": reported.get(str(name).casefold(), ""),
               "at": str(row.get("lastLimitsRefreshUtc") or "")}
              for name, used in by_model.items() if isinstance(used, (int, float)) and 0 <= used <= 100]
    return meters, bool(meters and reported and not aggregate)


def claude_observed_windows(row: dict, model_only: bool) -> list[str]:
    summary = row.get("usageSummary") or {}
    if not isinstance(summary, dict) or summary.get("claudeUsageError"):
        return []
    parsed = parse_claude_usage_text(summary.get("claudeUsageStatus"))
    observed = []
    if parsed["sessionUsedPercent"] is not None:
        observed.append("short")
    if not model_only and parsed["weeklyUsedPercent"] is not None:
        observed.append("weekly")
    if parsed["weeklyModelUsedPercent"]:
        observed.append("model")
    return observed


def model_limit_history(rows: list[dict], save: bool = False) -> list[dict]:
    path = core.LAUNCHER_ROOT / "electron-limit-history.sqlite3"
    if not save and not path.is_file():
        return []
    ids = {core.profile_id(row) for row in rows if provider(row) == "claude"}
    if not ids:
        return []
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=91)).isoformat()
    with sqlite3.connect(path) as db:
        db.execute("""create table if not exists model_limits(
            profile_id text, meter text, read_at text, used real, resets text,
            primary key(profile_id, meter, read_at))""")
        if save:
            db.executemany("insert or replace into model_limits values (?,?,?,?,?)", [
                (core.profile_id(row), item["name"], item["at"], item["used"], item["reset"])
                for row in rows if provider(row) == "claude" for item in claude_meters(row)[0] if item["at"]
            ])
            return []
        values = db.execute("select profile_id, meter, read_at, used, resets from model_limits "
                            "where read_at >= ? order by read_at", (cutoff,)).fetchall()
    return [{"profileId": pid, "name": name, "at": at, "used": used, "reset": reset}
            for pid, name, at, used, reset in values if pid in ids]


def read_public_profiles(rows: list[dict]) -> list[dict]:
    active = {}
    active_claude = ""
    if not DEMO and core.DESKTOP_ACTIVE_PROFILE_PATH.is_file():
        try:
            marker = json.loads(core.DESKTOP_ACTIVE_PROFILE_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(marker, dict):
                active = marker
        except (ValueError, OSError):
            pass
    if not DEMO:
        try:
            marker = json.loads((core.LAUNCHER_ROOT / "claude-desktop-active-profile.json").read_text(encoding="utf-8-sig"))
            if isinstance(marker, dict) and not marker.get("pendingCapture"):
                active_claude = str(marker.get("name") or "").strip()
        except (ValueError, OSError):
            pass
    return [public_profile(row, active, active_claude) for row in rows]


def read_data() -> dict:
    rows = profiles()
    visible = [row for row in rows if not row.get("hidden")]
    if DEMO:
        history = demo_data.demo_history_entries(visible)
    elif core.HISTORY_DB_FILE.is_file():
        history = core.history_usage_entries(visible)
    else:
        history = []
    legacy_view = load_qt_settings() if not DEMO else {
        "cardTemplate": "Plan Chips", "sortMode": "Session left", "sortDescending": True,
    }
    return {
        "demo": DEMO,
        "accountsView": pick(legacy_view, ("cardTemplate", "sortMode", "sortDescending")),
        "trayWidget": pick(legacy_view, (
            "trayWidgetWidth", "trayNextAccounts", "trayShowProviderPlan", "trayShowWeekly",
            "trayShowSession", "trayShowRefresh", "trayShowDashboard", "trayExcludedProviders", "trayExcludedAccounts",
        )),
        "appearance": {
            "name": legacy_view.get("theme", DEFAULT_THEME),
            "mode": legacy_view.get("appearanceMode", "dark"),
            "palettes": {name: {"dark": colors, "light": light_variant(name, colors)}
                         for name, colors in THEMES.items()},
        },
        "profiles": read_public_profiles(rows),
        "history": [pick(row, ("profileId", "day", "tokens", "minutes", "source")) for row in history],
        "limits": quota_history(visible, 90),
        "planChanges": plan_changes(visible),
    }


def plan_changes(rows: list[dict]) -> list[dict]:
    """The plan each account moved to and when: detected on refresh or entered by hand."""
    if DEMO:
        today = dt.date.today()
        claude = next((row for row in rows if provider(row) == "claude"), None)
        if not claude:
            return []
        pid = core.profile_id(claude)
        return [{"profileId": pid, "day": (today - dt.timedelta(days=days)).isoformat(), "plan": plan, "source": "manual"}
                for days, plan in ((150, "Max 5x"), (20, "Pro"))]
    return core.plan_change_entries(rows) if core.HISTORY_DB_FILE.is_file() else []


def sample_snapshot(rows: list[dict], days: int) -> dict:
    specs = {
        "codex": [
            ("gpt-5.5", "GPT-5.5", ("None", "Low", "Medium", "High", "XHigh")),
            ("gpt-5.6-sol", "GPT-5.6 Sol", ("Low", "Medium", "High", "XHigh")),
        ],
        "claude": [
            ("claude-opus-4.8", "Claude Opus 4.8", ("Low", "Medium", "High", "XHigh", "Max")),
            ("claude-sonnet-5", "Claude Sonnet 5", ("Low", "Medium", "High", "XHigh")),
        ],
    }
    end = dt.date.today()
    snapshot = {"generatedAtUtc": core.iso_utc_now(), "modelUsageRows": [], "tasks": [], "coverage": []}
    for key, models in specs.items():
        scope = [row for row in rows if core.provider_key(row) == key][:2]
        for index, profile in enumerate(scope):
            pid = core.profile_id(profile)
            alias = hashlib.sha256(pid.encode("utf-8")).hexdigest()
            snapshot["coverage"].append({"profileId": pid, "provider": key, "state": "observed", "files": days})
            for model_index, (model_id, model_name, efforts) in enumerate(models):
                for level, effort in enumerate(efforts):
                    group = {"profileId": pid, "provider": key, "modelId": model_id,
                             "modelName": model_name, "modelLabel": f"{model_name} · {effort}",
                             "reasoningEffort": effort.lower(), "reasoningEffortName": effort,
                             "filterKey": f"{key}|{model_id}|{effort.lower()}", "days": {}}
                    for offset in range(days):
                        if (offset + level * 3 + index) % 5 not in {0, 1, 2}:
                            continue
                        day = (end - dt.timedelta(days=days - offset - 1)).isoformat()
                        tokens = (440 + (offset * 113 + level * 211 + index * 95) % 950) * (620 if model_index else 1100)
                        inferred = int(tokens * .18) if key == "codex" and offset % 3 == 0 else 0
                        output = 920 + level * 280 + (offset * 31 % 470)
                        reasoning = level ** 2 * 390 + (offset * 27 % 260) if key == "codex" and level else 0
                        group["days"][day] = {"totalTokens": tokens, "inferredTokens": inferred,
                                              "observedTokens": tokens - inferred}
                        snapshot["tasks"].append({
                            **pick(group, TASK_FIELDS), "profileId": alias, "profileIds": [alias],
                            "day": day, "status": "completed", "durationMs": (80 + level ** 2 * 33 + offset * 13 % 210) * 1000,
                            "taskId": hashlib.sha256(f"{pid}|{model_id}|{effort}|{day}".encode()).hexdigest(),
                            "totalTokens": tokens, "outputTokens": output, "reasoningTokens": reasoning,
                            "tests": (offset + level) % 4, "commands": 3 + (offset * 3 + level) % 8,
                            "toolCalls": 5 + (offset+level) % 10, "toolErrors": (offset+level) % 3,
                            "edits": (offset * 5 + model_index) % 9, "filesChanged": (offset + level) % 6,
                        })
                    snapshot["modelUsageRows"].append(group)
    return snapshot






def quota_history(rows: list[dict], days: int) -> list[dict]:
    cutoff = range_start(days)
    readings = None
    if DEMO:
        readings = []
        for index, profile in enumerate(rows):
            for offset in range(days):
                if (offset + index) % 9 == 0:
                    continue
                day = cutoff + dt.timedelta(days=offset)
                for hour, addition in [(8, 0), (9, 12)]:
                    readings.append({
                        "profileId": core.profile_id(profile), "refreshedAtUtc": (day + dt.timedelta(hours=hour)).isoformat(),
                        "provider": core.provider_key(profile), "shortLabel": "5h", "weeklyLabel": "Weekly",
                        "weeklyUsedPercent": min(100, 8 + ((offset + index) % 7) * 13 + addition),
                        "shortUsedPercent": min(100, (index * 19 + offset * 37) % 100 + addition),
                        "shortResetUtc": (day + dt.timedelta(hours=13)).isoformat(),
                        "weeklyResetUtc": (cutoff + dt.timedelta(days=(offset // 7 + 1) * 7)).isoformat(),
                    })
    extra = [] if DEMO else [(row["profileId"], "model", row["name"], row["at"], row["used"], row["reset"])
                             for row in model_limit_history(rows)]
    for row in rows:
        if provider(row) != "claude" or "model" not in claude_observed_windows(row, False):
            continue
        extra.extend((core.profile_id(row), "model", metric["name"], metric["at"], metric["used"], metric["reset"])
                     for metric in claude_meters(row)[0])
    return shared_quota_history(rows, days, readings, extra)




RANGES = (7, 14, 30, 90, 180, 365)
# Fields the Statistics charts and tables read from a Qt analytics group. File hashes, activity
# shapes and raw totals stay in the bridge: they are large and the window never shows them.
VIEW_GROUP_FIELDS = (
    "filterKey", "baseModelKey", "provider", "modelId", "modelName", "modelLabel", "reasoningEffort",
    "reasoningEffortName", "reasoningVariants", "totalTokens", "workTokens", "inputTokens", "cachedInputTokens",
    "cacheCreationTokens", "reasoningTokens", "outputTokens", "unclassifiedTokens", "completedTasks",
    "abortedTasks", "incompleteTasks", "taskObservations", "durationObservations", "edits", "fileTouches",
    "filesChanged", "tests", "commands", "linesAdded", "linesDeleted", "activeMs", "shortBurn", "weeklyBurn",
    "shortBurnObservations", "weeklyBurnObservations", "taskTokenDistribution", "durationDistribution",
    "normalized", "tokenAttribution", "workAttribution", "workScope", "aggregationMode", "days",
)


def view_groups(groups) -> list[dict]:
    return [pick(group, VIEW_GROUP_FIELDS) for group in groups]


def statistics_views(snapshot: dict, rows: list[dict], days: int) -> dict:
    """The Qt Statistics view for every account scope the window offers, in both aggregation modes.

    A view takes about 0.1 s to build from the snapshot, while the snapshot takes a minute or
    more, so the window switches scope and aggregation without asking the bridge again.
    """
    scopes = ["all", *sorted({"provider:" + provider(row) for row in rows}), *(core.profile_id(row) for row in rows)]
    views = {}
    for scope in scopes:
        account = scope
        views[scope] = {}
        for mode in ("combined", "per_provider_account"):
            view = build_benchmark_view(snapshot, account_id=account, days=days, aggregation_mode=mode)
            groups = view.get("groups", [])
            views[scope][mode] = {
                "groups": view_groups(groups),
                "baseGroups": [{key: value for key, value in row.items() if key != "days"}
                               for row in view_groups(aggregate_base_model_groups(groups))],
                "journal": view.get("journal", [])[:60],
                "providerAccountCounts": view.get("providerAccountCounts", {}),
            }
    return views


def stats(request: dict) -> dict:
    days = int(request.get("days", 30))
    if days not in RANGES:
        raise ValueError("Choose a supported date range.")
    first_day = (dt.date.today() - dt.timedelta(days=days - 1)).isoformat()
    last_day = dt.date.today().isoformat()
    rows = [row for row in profiles() if not row.get("hidden")]
    snapshot = sample_snapshot(rows, days) if DEMO else build_benchmark_analytics(rows, history_days=days)
    # Grok Build and Antigravity are read in the same shape, so every chart shows all four providers.
    snapshot = with_provider_work(snapshot, rows, days, DEMO)
    model_fields = ("profileId", "provider", "modelId", "modelName")
    token_fields = ("observedTokens", "inferredTokens", "totalTokens", "cachedInputTokens", "cacheCreationTokens")
    models = []
    for row in snapshot.get("modelUsageRows", []):
        buckets = {day: pick(bucket, token_fields) for day, bucket in row.get("days", {}).items()
                   if first_day <= day <= last_day and bucket.get("totalTokens", 0) > 0}
        if buckets:
            models.append({**pick(row, model_fields), "days": buckets})
    return {
        "generatedAt": snapshot.get("generatedAtUtc", ""),
        "models": models,
        "tasks": [pick(task, TASK_FIELDS) for task in snapshot.get("tasks", [])
                  if first_day <= task.get("day", "") <= last_day],
        "coverage": [pick(row, ("profileId", "provider", "state", "files")) for row in snapshot.get("coverage", [])],
        "views": statistics_views(snapshot, rows, days),
        # Allowance readings for the whole range, so plan periods longer than the Limits page's 90 days compare.
        "limits": quota_history(rows, days),
    }


def find_profile(rows: list[dict], profile_id: str) -> dict:
    for row in rows:
        if core.profile_id(row) == profile_id:
            return row
    raise ValueError("The account is unavailable. Reload your profiles.")


def supports_profile_folder(key, request: dict) -> bool:
    return key != "antigravity" and not (key == "claude" and request.get("claudeProfileType") == "desktop")


def link_options(request: dict) -> dict:
    key = "cursor" if request.get("provider") == "grok" else request.get("provider")
    if key not in PROFILE_PROVIDERS:
        raise ValueError("Choose a supported provider.")
    if not supports_profile_folder(key, request):
        return {"profiles": []}
    candidates = []
    roots = [core.HUB_ACCOUNTS_ROOT / key]
    if key == "codex":
        roots.append(core.DEFAULT_ACCOUNTS_ROOT)
    if key == "claude":
        candidates.append((core.CLAUDE_CLI_HOME, "Current Claude Code profile"))
    for root in roots:
        if root.is_dir():
            candidates.extend((path, path.name) for path in sorted(root.iterdir()))
    linked = {Path(row["codexHome"]).resolve() for row in profiles() if row.get("codexHome")}
    linked.add(core.DEFAULT_CODEX_HOME.resolve())
    options = []
    for path, name in candidates:
        try:
            resolved = path.resolve()
            if resolved in linked or not path.is_dir():
                continue
            if key == "codex" and not (path / "auth.json").is_file():
                continue
            if path == core.CLAUDE_CLI_HOME and not (path / ".credentials.json").is_file():
                continue
            if key == "cursor" and not any((path / part).is_dir() for part in ("desktop", "cli")):
                continue
        except (OSError, RuntimeError):
            continue
        options.append({"path": str(resolved), "name": name})
        linked.add(resolved)
        if len(options) == 40:
            break
    return {"profiles": options}


def save_profile(request: dict) -> dict:
    rows = profiles()
    pid = str(request.get("id") or "")
    existing = find_profile(rows, pid) if pid else None
    name = str(request.get("name") or "").strip()
    key = "cursor" if request.get("provider") == "grok" else request.get("provider")
    if not 1 <= len(name) <= 90 or key not in PROFILE_PROVIDERS:
        raise ValueError("Enter an account name and supported provider.")
    if existing is not None and core.provider_key(existing) != key:
        raise ValueError("Add a new account to change providers.")
    row = dict(existing or {"id": uuid.uuid4().hex, "provider": key})
    row["name"] = name
    row["hidden"] = bool(request.get("hidden"))
    row["workspace"] = str(request.get("workspace") or "").strip()
    home = str(request.get("codexHome") or "").strip()
    if existing is None and request.get("connection") == "existing":
        if not supports_profile_folder(key, request):
            raise ValueError("Use the desktop sign-in flow for this provider.")
        if not home or not Path(home).expanduser().is_dir():
            raise ValueError("Choose an existing profile folder, or create an isolated profile.")
    if not home and existing is None:
        home = str(core.HUB_ACCOUNTS_ROOT / key / row["id"])
    if home:
        path = Path(home).expanduser()
        if not path.is_absolute():
            raise ValueError("Choose an absolute profile folder path.")
        if existing is None or not core.same_path(existing.get("codexHome", ""), path):
            resolved = path.resolve()
            if key == "codex" and resolved == core.DEFAULT_CODEX_HOME.resolve():
                raise ValueError("Choose a separate Codex profile folder. The default Codex folder is used by Desktop switching.")
            if any(Path(item["codexHome"]).resolve() == resolved for item in rows
                   if item is not existing and item.get("codexHome")):
                raise ValueError("A linked account already uses that profile folder.")
        row["codexHome"] = str(path)
        if key == "claude":
            row["claudeConfigDir"] = str(path)
    if key == "claude":
        row["claudeProfileType"] = "desktop" if request.get("claudeProfileType") == "desktop" else "code"
    if existing is None:
        if key in ("cursor", "antigravity"):
            row["lastLimitsError"] = ("Grok Build" if key == "cursor" else "Antigravity") + " login not detected. Use Refresh to check."
        rows.append(row)
    else:
        rows[rows.index(existing)] = row
    core.save_profiles(rows)
    return {"id": core.profile_id(row), "message": "Account saved."}


def grok_action(row: dict, action: str, report=None) -> tuple[bool, str]:
    if action == "refresh":
        before = row.get("lastLimitsRefreshUtc")
        result = grok.refresh(row, report)
        if not result[0] and row.get("lastLimitsRefreshUtc") == before:  # each failed check has its own time
            row["lastLimitsRefreshUtc"] = core.iso_utc_now()
        return result
    if action in {"status", "doctor"}:
        return grok.update_login(row)
    return grok.launch(row, action, backend())


def apply_action(row: dict, action: str, rows: list[dict], report=None) -> tuple[bool, str]:
    if action in {"set_timer", "clear_timer"}:
        if provider(row) != "codex":
            return False, "The local session timer is available for Codex accounts."
        active = action == "set_timer"
        row["cooldownUntilUtc"] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5)).isoformat() if active else ""
        return True, "Started a five-hour local timer." if active else "Cleared the local session timer."
    eng = backend() if provider(row) != "grok" else None
    if eng is None and action != "home":
        return grok_action(row, action, report)
    eng = eng or backend()
    if action == "desktop_login":
        return eng.claude_desktop_login(row, rows) if provider(row) == "claude" else (False, "Select a Claude account.")
    if action == "refresh":
        result = eng.refresh_profile(row)
        history_row = row
        observed = []
        if provider(row) == "claude" and not core.claude_desktop_only(row):
            _, model_only = claude_meters(row)
            observed = claude_observed_windows(row,model_only)
            history_row = dict(row)
            for window in ("short", "weekly"):
                if window not in observed:
                    history_row[window + "LimitUsedPercent"] = ""
                    history_row[window + "LimitResetUtc"] = ""
            if row.get("weeklyResetEstimateSource") != "claude-usage":
                history_row["weeklyLimitResetUtc"] = ""
        eng.record_history(history_row, "electron-refresh")
        if result.get("ok") and "model" in observed:
            try:
                model_limit_history([row], save=True)
            except (OSError, sqlite3.Error):
                if report:
                    report("Claude model-limit history could not be saved. The current reading is still available.")
        guard = result.get("rateLimitGuard")
        if report and isinstance(guard, dict) and guard.get("preservedPreviousSnapshot"):
            name = row.get("name") or "Codex account"
            report(f"Ignored an unconfirmed Codex limit rollover for {name}; kept the last verified limits.")
        return bool(result.get("ok")), str(result.get("error") or "Account refreshed.")
    if action == "desktop":
        if provider(row) == "codex":
            return eng.codex_switch_desktop(row)
        if provider(row) == "claude":
            return eng.claude_switch_desktop(row, rows)
        return eng.action_desktop(row)
    methods = {
        "login": lambda: eng.action_login(row),
        "device": lambda: eng.action_login(row, device=True),
        "logout": lambda: eng.action_logout(row),
        "cli": lambda: eng.action_cli(row),
        "home": lambda: eng.action_home(row),
        "seed": lambda: eng.action_seed(row),
        "status": lambda: eng.action_status(row),
        "doctor": lambda: eng.action_doctor(row),
        "dry_run": lambda: eng.codex_dry_run(row),
        "restore": eng.codex_restore_backup,
        "use_reset": lambda: eng.use_reset_credit(row),
    }
    return methods[action]()


def short_error(error) -> str:
    text = str(error or "").strip()
    if "ERR_MODULE_NOT_FOUND" in text:
        return "A Codex helper module is missing from this installation. Re-run the current Hub installer."
    return next((line.strip()[:300] for line in text.splitlines() if line.strip()), "")


def action_request(request: dict, report=None) -> dict:
    action = request.get("action")
    allowed = {"refresh", "desktop", "cli", "login", "device", "logout", "home",
               "status", "doctor", "dry_run", "restore", "use_reset", "bot", "seed", "set_timer", "clear_timer",
               "desktop_login"}
    if action not in allowed:
        raise ValueError("Unknown provider action.")
    rows = profiles()
    pid = str(request.get("id") or "")
    selected = [find_profile(rows, pid)] if pid else [
        row for row in rows if request.get("includeHidden") is True or not row.get("hidden")
    ]
    if not pid and action != "refresh":
        raise ValueError("Choose an account first.")
    results = []
    changed = {}
    for row in selected:
        name = profile_display_name(row)
        if report and action == "refresh":
            report(f"Refreshing {name}…")
        # A deep copy: the Codex reset check changes its record (codexRolloverCandidates) in place,
        # and a shallow copy would hide that change, so it was never saved and every re-check
        # started again from the first sighting.
        original = copy.deepcopy(row)
        try:
            ok, message = apply_action(row, action, rows, report)
        except Exception as error:
            if action != "refresh":
                raise
            ok, message = False, short_error(error)
            row["lastLimitsError"] = message
            row["lastLimitsRefreshUtc"] = core.iso_utc_now()
            core.defer_codex_rollover_poll(row)
        updates = {key: value for key, value in row.items() if original.get(key) != value}
        if updates:
            changed[core.profile_id(row)] = updates
        if action == "refresh":
            message = "Refreshed " + name if ok else "Could not refresh " + name + ": " + short_error(message)
        results.append({"ok": ok, "message": message, "id": core.profile_id(row)})
        if report:
            report(message)
    if changed:
        current = profiles()
        for row in current:
            row.update(changed.get(core.profile_id(row), {}))
        core.save_profiles(current)
    return {"results": results}


def run(request: dict, report=None):
    command = request.get("command")
    if command == "read":
        return read_data()
    if command == "tray-status":
        return read_public_profiles(profiles())
    if command == "stats":
        return stats(request)
    if command == "sessions":
        days = int(request.get("days", 30))
        if days not in RANGES:
            raise ValueError("Choose a supported date range.")
        return session_snapshot([row for row in profiles() if not row.get("hidden")], days, DEMO,
                                str(request.get("scope") or "all"), request.get("switched") is True, report)
    if command == "community":
        api = TestCommunityApi() if DEMO else configured_community_api()
        result = api.fetch_results(days=int(request.get("days", 30)), provider="all")
        minimum = int(result.get("minimumContributors") or 10)
        groups = []
        for group in result.get("groups", []):
            fields = ("provider", "modelLabel", "contributors", "observations", "tokensPerTask",
                      "tasksPerSession", "weeklyBurnPerTask")
            daily = {}
            for day, bucket in (group.get("days") or {}).items():
                if not isinstance(bucket, dict) or (not DEMO and int(bucket.get("contributors") or 0) < minimum):
                    continue
                daily[day] = pick(bucket, ("observations", "tasks", "tokensPerTask", "shortBurn", "weeklyBurn", "contributors"))
            groups.append({**pick(group, fields), "days": daily})
        return {**pick(result, ("minimumContributors", "contributors", "observedTasks", "mode", "state", "dataSource",
                                "generatedAtUtc", "periodDays")), "groups": groups}
    if DEMO:
        raise ValueError("Provider actions are disabled in the sample workspace.")
    if command == "link-options":
        return link_options(request)
    if command == "community-preview":
        snapshot = build_benchmark_analytics(profiles(), history_days=2)
        view = build_benchmark_view(snapshot, account_id="all", days=1, aggregation_mode="per_provider_account")
        return build_submission_payload(list(view.get("groups") or []), days=1)
    if command in {"community-submit", "community-withdraw"}:
        api = configured_community_api()
        if isinstance(api, CloudflareCommunityApi):
            # Keep the original Qt installation's opt-in identity independent.
            api = CloudflareCommunityApi(api.endpoint, identity_path=core.LAUNCHER_ROOT / "community-electron-identity.json")
        result = api.submit(validate_submission(request.get("payload", {}))) if command == "community-submit" else api.withdraw()
        return pick(result, ("accepted", "duplicate", "submissionId", "receivedAtUtc", "mode", "withdrawn", "deletedSubmissions"))
    if command == "plan-change":
        row = find_profile(profiles(), str(request.get("id") or ""))
        day = str(request.get("day") or "")
        if request.get("remove"):
            core.remove_plan_change(core.profile_id(row), day)
        else:
            core.save_plan_change(core.profile_id(row), day, str(request.get("plan") or ""))
        return {"planChanges": plan_changes([row for row in profiles() if not row.get("hidden")])}
    if command == "save-profile":
        return save_profile(request)
    if command == "remove-profile":
        rows = profiles()
        row = find_profile(rows, str(request.get("id") or ""))
        rows.remove(row)
        core.save_profiles(rows)
        return {"message": "Account unlinked."}
    if command == "action":
        return action_request(request, report)
    if command == "open-account-link":
        profile = find_profile(profiles(), str(request.get("id") or ""))
        link = next((item for item in account_online_links(profile) if item["key"] == request.get("key")), None)
        if link is None:
            raise ValueError("This online link is unavailable for the selected account.")
        ok, message = backend().open_online_link(profile, link)
        return {"ok": ok, "message": message}
    if command == "desktop-capture":
        rows = profiles()
        profile = find_profile(rows, str(request.get("id") or ""))
        if provider(profile) != "claude":
            raise ValueError("Select a Claude account.")
        since = dt.datetime.fromisoformat(str(request.get("since") or "").replace("Z", "+00:00"))
        if since.tzinfo is not None:
            since = since.astimezone().replace(tzinfo=None)
        engine = backend()
        state = engine.claude_desktop_login_capture_status(profile, since=since)
        if state.get("state") in {"ready", "ready_needs_stop"}:
            ok, message = engine.claude_capture_desktop(profile, stop_desktop=True, relaunch_after=True)
            if ok:
                core.save_profiles(rows)
            return {"ok": ok, "message": message, "done": True}
        return pick(state, ("ok", "done", "message", "state"))
    raise ValueError("Unknown Hub operation.")


def main():
    def write(message):
        print(json.dumps(message, ensure_ascii=True), flush=True)

    def report(message):
        write({"sessionProgress" if payload.get("command") == "sessions" else "activity": message})

    try:
        payload = json.loads(sys.stdin.buffer.readline())
        respond = {"ok": True, "data": run(payload, report if "--stream-activity" in sys.argv else None)}
    except Exception as error:
        respond = {"ok": False, "error": short_error(error)}
    write(respond)


if __name__ == "__main__":
    main()

