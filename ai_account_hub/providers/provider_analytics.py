"""Grok Build and Antigravity rows for the Statistics analytics snapshot.

core/benchmark_analytics.py reads Codex and Claude Code logs. This module adds the two CLI
providers in the same shape, so core/benchmark_view.py charts all four providers together:

* ``modelUsageRows``: one row per account and model setting with daily token buckets.
* ``tasks``: one row per completed unit of work. A Grok Build turn is a task. Antigravity
  records model calls, not turns, so each conversation's work on one day is a task.

Only numbers, model IDs, tool names and hashes of edited paths are kept. Commands are matched
against the shared test pattern and dropped; prompts, replies and paths are never stored.
"""
from __future__ import annotations

from collections import defaultdict
import datetime as dt
import hashlib
import json
from pathlib import Path

from ai_account_hub import core
from ai_account_hub.core.benchmark_analytics import _TEST_PATTERN, _limit_segments
from ai_account_hub.core.model_analytics import _display_effort, _filter_key, _normalize_effort

from . import antigravity_sessions
from . import grok_sessions
from .session_history import antigravity_specs, grok_model_name, grok_specs

EDIT_TOOLS = {"edit_file", "write_file", "create_file", "search_replace", "str_replace", "apply_patch",
              "multi_edit", "edit", "write", "replace_in_file", "insert_text"}
COMMAND_TOOLS = {"run_terminal_command", "run_command", "bash", "shell", "powershell", "terminal"}
PATH_KEYS = ("path", "file_path", "target_file", "filePath", "file")
TOKEN_FIELDS = ("totalTokens", "inputTokens", "cachedInputTokens", "cacheCreationTokens", "reasoningTokens",
                "outputTokens", "observedTokens")


def hashed(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def local_day(stamp: str) -> str:
    try:
        return dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().date().isoformat()
    except ValueError:
        return ""


def seconds(stamp: str) -> float | None:
    try:
        moment = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)).timestamp()


def setting(provider: str, model: str, effort: str) -> dict:
    effort = _normalize_effort(effort)
    name = grok_model_name(model) or "Model"
    effort_name = _display_effort(effort)
    return {"provider": provider, "modelId": model, "modelName": name, "reasoningEffort": effort,
            "reasoningEffortName": effort_name, "modelLabel": f"{name} · {effort_name}" if effort_name else name,
            "filterKey": _filter_key(provider, model, effort)}


class Collector:
    """Accumulates usage rows and tasks for one snapshot."""

    def __init__(self, first_day: str):
        self.first_day = first_day
        self.rows: dict[tuple, dict] = {}
        self.tasks: list[dict] = []

    def usage(self, owner: str, attribution: str, model: dict, day: str, counts: dict) -> None:
        if day < self.first_day or not counts.get("totalTokens"):
            return
        row = self.rows.setdefault((owner, model["filterKey"]), {
            **model, "profileId": owner, "attributionState": attribution, "days": {}})
        bucket = row["days"].setdefault(day, dict.fromkeys(TOKEN_FIELDS, 0))
        for field in TOKEN_FIELDS:
            bucket[field] += counts.get(field, 0)

    def task(self, owner: str, attribution: str, model: dict, day: str, **values) -> None:
        if day < self.first_day:
            return
        alias = hashed(owner) if owner else ""
        files = sorted(values.pop("fileHashes", set()))
        self.tasks.append({
            **model, "profileId": alias, "profileIds": [alias] if alias else [], "accountAttribution": attribution,
            "day": day, "status": "completed", "durationMs": 0, "toolCalls": 0, "toolErrors": 0, "edits": 0,
            "tests": 0, "commands": 0, "fileHashes": files, "filesChanged": len(files), "linesAdded": 0,
            "linesDeleted": 0, "rollbacks": 0, "compactions": 0, "provenance": "observed",
            "contextStart": 0, "contextPeak": 0, "contextWindow": 0, "endedOnError": False, "endedOnFailedTest": False,
            "activityShape": "Change" if values.get("edits") else "Validation" if values.get("tests") else "Investigation",
            **values})

    def snapshot(self, segments=None) -> dict:
        return {"modelUsageRows": list(self.rows.values()), "tasks": self.tasks, "limitSegments": segments or []}


def token_counts(input_full: int, cache_read: int, cache_write: int, output: int, reasoning: int) -> dict:
    """Qt's token categories: input is uncached; output already includes reasoning."""
    uncached = max(0, input_full - cache_read - cache_write)
    total = uncached + cache_read + cache_write + output
    return {"totalTokens": total, "inputTokens": uncached, "cachedInputTokens": cache_read,
            "cacheCreationTokens": cache_write, "outputTokens": output, "reasoningTokens": reasoning,
            "observedTokens": total}


def grok_tool_calls(session: Path) -> dict[str, dict]:
    """tool call ID -> whether it ran tests and the hashed file it edited, from chat_history.jsonl."""
    calls = {}
    path = session / "chat_history.jsonl"
    try:
        if path.stat().st_size > grok_sessions.MAX_FILE * 4:
            return calls
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return calls
    for line in lines:
        if '"tool_calls"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        for call in row.get("tool_calls") or []:
            if not isinstance(call, dict) or not call.get("id"):
                continue
            try:
                arguments = json.loads(call.get("arguments") or "{}")
            except (TypeError, ValueError):
                arguments = {}
            arguments = arguments if isinstance(arguments, dict) else {}
            command = str(arguments.get("command") or arguments.get("cmd") or "")
            target = next((str(arguments[key]) for key in PATH_KEYS if isinstance(arguments.get(key), str)), "")
            calls[str(call["id"])] = {"test": bool(command and _TEST_PATTERN.search(command)),
                                      "file": hashed(target.replace("\\", "/").lower()) if target else ""}
    return calls


def grok_turn_events(session: Path) -> dict[int, dict]:
    """turn number (1-based, as usage.json counts) -> timing and tool activity from events.jsonl."""
    turns: dict[int, dict] = {}
    path = session / "events.jsonl"
    try:
        if path.stat().st_size > grok_sessions.MAX_FILE * 4:
            return turns
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return turns
    calls = None
    current = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "turn_started":
            number = int(event.get("turn_number") or 0) + 1
            current = turns.setdefault(number, {"start": seconds(event.get("ts", "")), "end": None, "first": None,
                                                "primary": event.get("session_relationship", "primary") == "primary",
                                                "status": "incomplete", "toolCalls": 0, "toolErrors": 0, "edits": 0,
                                                "commands": 0, "tests": 0, "fileHashes": set(),
                                                "endedOnError": False, "endedOnFailedTest": False})
        elif current is None:
            continue
        elif kind == "first_token" and current["first"] is None:
            current["first"] = seconds(event.get("ts", ""))
        elif kind == "tool_completed":
            name = str(event.get("tool_name") or "").lower()
            failed = event.get("outcome") not in (None, "success")
            current["toolCalls"] += 1
            current["toolErrors"] += failed
            current["endedOnError"] = failed
            if name in EDIT_TOOLS:
                current["edits"] += 1
            if name in COMMAND_TOOLS:
                current["commands"] += 1
            if name in EDIT_TOOLS or name in COMMAND_TOOLS:
                if calls is None:
                    calls = grok_tool_calls(session)
                call = calls.get(str(event.get("tool_call_id") or ""), {})
                if call.get("test") and name in COMMAND_TOOLS:
                    current["tests"] += 1
                    current["endedOnFailedTest"] = failed
                if call.get("file") and name in EDIT_TOOLS:
                    current["fileHashes"].add(call["file"])
        elif kind == "turn_ended":
            current["end"] = seconds(event.get("ts", ""))
            outcome = str(event.get("outcome") or "")
            current["status"] = "completed" if outcome == "completed" else "aborted" if outcome else "incomplete"
            current = None
    return turns


def add_grok(collector: Collector, profiles: list[dict], cutoff: dt.datetime) -> None:
    specs, homes = grok_specs(profiles, cutoff)
    children = set()
    for home in homes:
        children.update(grok_sessions.subagent_links(home))
    linked = [core.profile_id(row) for row in profiles if core.provider_key(row) == "cursor"]
    seen = set()
    for _provider, owner, path, attribution in specs:
        if not owner and len(linked) == 1:
            # ~/.grok history with one linked Grok Build account can only be that account's work.
            owner, attribution = linked[0], "exact"
        session_id = path.parent.name
        subagent = session_id in children
        events = None if subagent else grok_turn_events(path.parent)
        document = grok_sessions.object_of(grok_sessions.read_json(path))
        numbers = [turn.get("turnNumber") for turn in document.get("turns") or [] if isinstance(turn, dict)]
        for index, (_session, key, stamp, model, counts) in enumerate(grok_sessions.usage_turns(path)):
            if key in seen:
                continue
            seen.add(key)
            day = local_day(stamp)
            if not day:
                continue
            kind = setting("grok", model, counts.get("effort", ""))
            tokens = token_counts(counts["input"], counts["cacheRead"], counts["cacheWrite"], counts["output"],
                                  counts.get("reasoning", 0))
            collector.usage(owner, attribution, kind, day, tokens)
            if subagent:
                continue
            number = numbers[index] if index < len(numbers) and isinstance(numbers[index], int) else index + 1
            event = (events or {}).get(number)
            if event is not None and not event["primary"]:
                continue
            values = {"totalTokens": tokens["totalTokens"], "cachedInputTokens": tokens["cachedInputTokens"],
                      "outputTokens": tokens["outputTokens"], "reasoningTokens": tokens["reasoningTokens"],
                      "workTokens": tokens["totalTokens"] - tokens["cachedInputTokens"],
                      "sessionId": hashed(session_id), "taskId": hashed("grok|" + key), "completedAtUtc": stamp,
                      "costUsd": counts.get("cost", 0) / grok_sessions.TICKS_PER_USD,
                      # usage.json totals a turn's calls; the average call is the closest context reading.
                      "contextStart": counts["input"] // max(1, counts["requests"]),
                      "contextPeak": counts["input"] // max(1, counts["requests"])}
            if event:
                start, end = event["start"], event["end"]
                values.update({key: event[key] for key in ("toolCalls", "toolErrors", "edits", "commands", "tests", "fileHashes",
                                                           "endedOnError", "endedOnFailedTest")})
                values["status"] = event["status"] if event["end"] else "completed"
                if start and end and end >= start:
                    values["durationMs"] = int((end - start) * 1000)
                if start and event["first"] and event["first"] >= start:
                    values["ttftMs"] = int((event["first"] - start) * 1000)
                if start:
                    values["startedAtUtc"] = dt.datetime.fromtimestamp(start, dt.timezone.utc).isoformat()
            collector.task(owner, attribution, kind, day, **values)


def add_antigravity(collector: Collector, profiles: list[dict], cutoff: dt.datetime) -> None:
    children = set()
    for home in antigravity_sessions.homes():
        children.update(conversation for conversation, meta in antigravity_sessions.summaries(home).items() if meta["parent"])
    for _provider, owner, path, attribution in antigravity_specs(profiles, cutoff):
        conversation = path.stem
        daily: dict[tuple, dict] = defaultdict(lambda: {"tokens": token_counts(0, 0, 0, 0, 0), "times": []})
        for _index, stamp, item in antigravity_sessions.generations(path):
            day = local_day(stamp)
            if not day:
                continue
            kind = setting("antigravity", item["model"] or "gemini", "")
            output = item["output"] + item["thinking"]
            tokens = token_counts(item["input"] + item["cacheRead"], item["cacheRead"], 0, output, item["thinking"])
            collector.usage(owner, attribution, kind, day, tokens)
            work = daily[(day, kind["filterKey"])]
            work["kind"] = kind
            work["times"].append(seconds(stamp) or 0)
            context = item["input"] + item["cacheRead"]
            work["start"] = work.get("start") or context
            work["peak"] = max(work.get("peak", 0), context)
            for field, value in tokens.items():
                work["tokens"][field] += value
        if conversation in children:
            continue
        for (day, _key), work in daily.items():
            times = sorted(value for value in work["times"] if value)
            tokens = work["tokens"]
            collector.task(owner, attribution, work["kind"], day,
                           totalTokens=tokens["totalTokens"], cachedInputTokens=tokens["cachedInputTokens"],
                           outputTokens=tokens["outputTokens"], reasoningTokens=tokens["reasoningTokens"],
                           workTokens=tokens["totalTokens"] - tokens["cachedInputTokens"],
                           durationMs=int((times[-1] - times[0]) * 1000) if len(times) > 1 else 0,
                           toolCalls=len(work["times"]), sessionId=hashed(conversation),
                           contextStart=work.get("start", 0), contextPeak=work.get("peak", 0),
                           taskId=hashed(f"antigravity|{conversation}|{day}|{_key}"),
                           startedAtUtc=dt.datetime.fromtimestamp(times[0], dt.timezone.utc).isoformat() if times else "",
                           completedAtUtc=dt.datetime.fromtimestamp(times[-1], dt.timezone.utc).isoformat() if times else "")


def provider_snapshot(profiles: list[dict], days: int) -> dict:
    """modelUsageRows and tasks for the linked Grok Build and Antigravity accounts."""
    first = dt.date.today() - dt.timedelta(days=days - 1)
    cutoff = dt.datetime.combine(first, dt.time.min).astimezone(dt.timezone.utc)
    collector = Collector(first.isoformat())
    keys = {core.provider_key(row) for row in profiles}
    if "cursor" in keys:
        add_grok(collector, profiles, cutoff)
    if "antigravity" in keys:
        add_antigravity(collector, profiles, cutoff)
    # Limit burn is split across the tasks that ran between two allowance readings. The core keys
    # Grok Build accounts as "cursor", so the tasks are matched under that name and renamed back.
    owners = [row for row in profiles if core.provider_key(row) in {"cursor", "antigravity"}]
    renamed = [{**task, "provider": "cursor" if task["provider"] == "grok" else task["provider"]} for task in collector.tasks]
    segments = _limit_segments(owners, cutoff, renamed) if owners and core.HISTORY_DB_FILE.is_file() else []
    for segment in segments:
        segment["provider"] = "grok" if segment["provider"] == "cursor" else segment["provider"]
    return collector.snapshot(segments)


def demo_snapshot(profiles: list[dict], days: int) -> dict:
    """Sample Grok Build and Antigravity work for the demo workspace."""
    end = dt.date.today()
    collector = Collector((end - dt.timedelta(days=days - 1)).isoformat())
    specs = {"cursor": ("grok", [("grok-4.7-build", ("medium", "high")), ("grok-code-fast", ("",))]),
             "antigravity": ("antigravity", [("gemini-4-hydrogen", ("",)), ("gemini-3.8-flash-n", ("",))])}
    for profile_index, profile in enumerate(profiles):
        key = core.provider_key(profile)
        if key not in specs:
            continue
        provider, models = specs[key]
        owner = core.profile_id(profile)
        for model_index, (model, efforts) in enumerate(models):
            for level, effort in enumerate(efforts):
                kind = setting(provider, model, effort)
                for offset in range(days):
                    if (offset + level + model_index + profile_index) % 4 == 3:
                        continue
                    day = (end - dt.timedelta(days=days - offset - 1)).isoformat()
                    size = (300 + (offset * 97 + level * 131 + model_index * 59) % 700) * (900 if model_index else 1500)
                    tokens = token_counts(size, int(size * .62), 0, size // 18, size // 40)
                    collector.usage(owner, "exact", kind, day, tokens)
                    for task in range(1 + (offset + level) % 3):
                        collector.task(owner, "exact", kind, day,
                                       totalTokens=tokens["totalTokens"] // 2, cachedInputTokens=tokens["cachedInputTokens"] // 2,
                                       outputTokens=tokens["outputTokens"] // 2, reasoningTokens=tokens["reasoningTokens"] // 2,
                                       workTokens=(tokens["totalTokens"] - tokens["cachedInputTokens"]) // 2,
                                       durationMs=(70 + (offset * 17 + task * 29 + level * 41) % 400) * 1000,
                                       toolCalls=4 + (offset + task) % 9, edits=(offset + task) % 5 if provider == "grok" else 0,
                                       commands=2 + (offset + level) % 6 if provider == "grok" else 0,
                                       tests=(offset + task) % 3 if provider == "grok" else 0,
                                       costUsd=tokens["totalTokens"] / 2 * 1.1e-6 if provider == "grok" else 0,
                                       taskId=hashed(f"{owner}|{model}|{effort}|{day}|{task}"))
    return collector.snapshot()
