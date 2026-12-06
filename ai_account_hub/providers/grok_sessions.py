"""Read Grok Build's persisted per-turn usage and subagent links.

Grok Build stores each session under ``<GROK_HOME>/sessions/<encoded-cwd>/<session-id>/``.
``usage.json`` holds the session totals and one entry per turn (tokens, model calls,
cost in ticks of 1e-10 USD). A parent session lists its children in
``subagents/<subagent-id>/meta.json``; the child sessions live in the normal tree.
Only numbers, model IDs and agent types are read: prompts and replies are not.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

MAX_FILE = 16 * 1024 * 1024
TICKS_PER_USD = 10_000_000_000


def default_home() -> Path:
    return Path(os.environ.get("GROK_HOME") or Path.home() / ".grok")


def number(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def read_json(path: Path):
    try:
        if path.stat().st_size > MAX_FILE:
            return None
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def stamp(value) -> str:
    if isinstance(value, (int, float)) and value > 0:
        seconds = value / 1000 if value > 10_000_000_000 else value
        return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat()
    try:
        moment = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    return moment.astimezone(dt.timezone.utc).isoformat()


def usage_files(home: Path, cutoff: dt.datetime):
    """Yield usage.json files changed since the cutoff."""
    root = home / "sessions"
    if not root.is_dir():
        return
    limit = cutoff.timestamp()
    for group in root.iterdir():
        if not group.is_dir():
            continue
        for session in group.iterdir():
            path = session / "usage.json"
            try:
                if path.stat().st_mtime >= limit:
                    yield path
            except OSError:
                continue


def agent_type(meta: dict) -> str:
    for key in ("subagent_type", "agent_type", "agentType", "persona", "role", "agent_name"):
        value = meta.get(key)
        if isinstance(value, dict):
            value = value.get("name") or value.get("id")
        if isinstance(value, str) and value.strip():
            return value.strip()[:60]
    return "general-purpose"


def subagent_links(home: Path) -> dict[str, dict]:
    """Map child session ID to its parent, subagent type, duration and tool calls from meta.json."""
    links = {}
    root = home / "sessions"
    if not root.is_dir():
        return links
    for meta_path in root.glob("*/*/subagents/*/meta.json"):
        meta = read_json(meta_path)
        if not isinstance(meta, dict):
            continue
        child = str(meta.get("child_session_id") or meta.get("childSessionId") or "")
        if child:
            links[child] = {"parent": str(meta.get("parent_session_id") or meta_path.parents[2].name),
                            "type": agent_type(meta), "durationMs": number(meta.get("duration_ms")),
                            "toolCalls": number(meta.get("tool_calls"))}
    return links


def turn_model(turn: dict, fallback: str) -> str:
    primary = turn.get("primaryModelId") or turn.get("primary_model_id")
    if isinstance(primary, str) and primary:
        return primary
    models = turn.get("modelUsage")
    if isinstance(models, dict) and models:
        return max(models, key=lambda key: number(object_of(models[key]).get("totalTokens")) or
                   number(object_of(models[key]).get("outputTokens")))
    return fallback


def object_of(value) -> dict:
    return value if isinstance(value, dict) else {}


def session_settings(path: Path) -> tuple[str, str]:
    """The session's current model and reasoning effort from summary.json."""
    summary = object_of(read_json(path.parent / "summary.json"))
    model = summary.get("current_model_id") or summary.get("currentModelId") or ""
    effort = summary.get("reasoning_effort") or summary.get("reasoningEffort") or ""
    return (model if isinstance(model, str) else "",
            effort.strip().lower()[:20] if isinstance(effort, str) else "")


def turn_counts(turn: dict) -> dict:
    raw_input = number(turn.get("inputTokens"))
    reads = number(turn.get("cachedReadTokens") or turn.get("cacheReadTokens"))
    writes = number(turn.get("cacheCreationTokens") or turn.get("cacheWriteTokens"))
    output = number(turn.get("outputTokens"))
    total = number(turn.get("totalTokens"))
    # usage.json counts cache reads inside inputTokens (input + output == total); headless JSON reports
    # inputTokens uncached. Accept both so cache is never counted twice.
    inclusive = bool(total) and abs(total - raw_input - output) <= 1 and raw_input >= reads + writes
    full_input = raw_input if inclusive else raw_input + reads + writes
    total = total or full_input + output
    counts = {"requests": number(turn.get("modelCalls")) or 1, "tokens": total, "output": output,
              "input": full_input, "cacheRead": reads, "cacheWrite": writes,
              "reasoning": number(turn.get("reasoningTokens"))}
    if "costUsdTicks" in turn:
        counts["cost"] = number(turn.get("costUsdTicks"))
    return counts


def usage_turns(path: Path, on_bytes=None):
    """Yield (session ID, turn key, timestamp, model, counts) for each recorded turn."""
    document = object_of(read_json(path))
    if on_bytes:
        on_bytes(path.stat().st_size)
    session = str(document.get("sessionId") or path.parent.name)
    fallback, effort = session_settings(path)
    turns = document.get("turns")
    if not isinstance(turns, list):
        return
    updated = document.get("updatedAt")
    for index, turn in enumerate(turns):
        if not isinstance(turn, dict):
            continue
        counts = turn_counts(turn)
        if not counts["tokens"]:
            continue
        at = stamp(turn.get("endedAt") or turn.get("startedAt") or updated)
        # Resumed and forked sessions repeat inherited turns. Without a turnId, the end time and
        # counts identify the same turn in both copies.
        key = str(turn.get("turnId") or (f"{turn.get('endedAt')}:{counts['tokens']}:{counts['requests']}"
                                         if turn.get("endedAt") else f"{session}:{turn.get('turnNumber', index)}"))
        if at:
            yield session, key, at, turn_model(turn, fallback), {**counts, "effort": effort}
