"""Metadata-only local model attribution for the Electron Sessions view."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time

from ai_account_hub import core
from ai_account_hub.core.benchmark_analytics import _source_specs
from ai_account_hub.core.model_analytics import _display_model, _number
from . import antigravity_sessions
from . import grok_sessions
from .grok_login import linked_login


SCHEMA = 3
# Cache versions per provider, so a Grok format change does not rescan Codex and Claude logs.
VERSIONS = {"codex": SCHEMA, "claude": SCHEMA, "grok": 5, "antigravity": 1}
COUNTERS = ("requests", "toolCalls", "tokens", "output", "input", "cacheRead", "cacheWrite", "compactions", "cost", "reasoning")
MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/+-]{0,119}")
CODEX_EVENTS = re.compile(rb'"(?:type|method)"\s*:\s*"(?:session_meta|turn_context|token_count|function_call|custom_tool_call|compacted|context_compacted|model_rerouted|model/rerouted)"')
CLAUDE_EVENTS = re.compile(rb'"(?:type|subtype)"\s*:\s*"(?:assistant|compact_boundary)"')


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


def model_id(value) -> str:
    name = str(value or "")
    return name.lower() if MODEL_ID.fullmatch(name) and name.lower() not in {"unknown", "synthetic"} else ""


def timestamp(value) -> str:
    try:
        moment = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return ""
    return moment.astimezone(dt.timezone.utc).isoformat()


def object_value(value) -> dict:
    return value if isinstance(value, dict) else {}


def source_rows(path: Path, selector, size: int, on_bytes=None):
    with path.open("rb") as handle:
        remaining = size
        next_report = 8 * 1024 * 1024
        while remaining:
            line = handle.readline(remaining)
            if not line:
                break
            remaining -= len(line)
            processed = size - remaining
            if on_bytes and processed >= next_report:
                on_bytes(processed)
                next_report = processed + 8 * 1024 * 1024
            if not selector.search(line):
                continue
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(row, dict):
                yield row


def fact(identity: str, session: str, parent: str, stamp: str, model: str, agent: str = "", **counts) -> dict:
    """One usage record. A non-empty parent marks subagent work; agent names its type."""
    return {"key": digest(identity), "session": digest(session), "parent": digest(parent) if parent else "",
            "agent": agent if parent else "", "at": stamp, "model": model, **counts}


def codex_facts(path: Path, size: int, on_bytes=None):
    session, parent, agent, model, turn, fingerprint = path.stem, "", "", "", "", ""
    by_turn = {}
    for row in source_rows(path, CODEX_EVENTS, size, on_bytes):
        payload = object_value(row.get("payload") or row.get("params"))
        kind = row.get("type") or row.get("method")
        event = payload.get("type")
        if kind == "session_meta":
            session = str(payload.get("id") or payload.get("session_id") or session)
            child = object_value(object_value(payload.get("source")).get("subagent"))
            spawn = object_value(child.get("thread_spawn"))
            parent = str(payload.get("parent_thread_id") or spawn.get("parent_thread_id") or "")
            role = spawn.get("agent_role") or child.get("agent_role") or payload.get("agent_role")
            agent = str(role).strip()[:60] if isinstance(role, str) and role.strip() else "Spawned agent"
            continue
        if kind == "turn_context":
            turn = str(payload.get("turn_id") or "")
            model = model_id(payload.get("model"))
            if turn:
                by_turn[turn] = model
            continue
        if kind in {"model/rerouted", "model_rerouted"} or event == "model_rerouted":
            route_turn = str(payload.get("turnId") or payload.get("turn_id") or turn)
            served = model_id(payload.get("toModel") or payload.get("to_model"))
            if served:
                by_turn[route_turn] = served
                if route_turn == turn:
                    model = served
            continue
        stamp = timestamp(row.get("timestamp") or payload.get("timestamp"))
        if not stamp:
            continue
        active = by_turn.get(str(payload.get("turn_id") or turn), model)
        if kind == "response_item" and event in {"function_call", "custom_tool_call"}:
            identity = payload.get("call_id") or payload.get("id")
            if identity:
                yield fact("codex:tool:"+session+":"+str(identity), session, parent, stamp, active, agent, toolCalls=1)
        elif kind == "compacted" or event == "context_compacted":
            # Marker and notification emitted for the same checkpoint can coexist.
            yield fact("codex:compact:"+session+":"+stamp[:19], session, parent, stamp, active, agent, compactions=1)
        elif event == "token_count":
            info = object_value(payload.get("info"))
            last = object_value(info.get("last_token_usage"))
            cumulative = object_value(info.get("total_token_usage"))
            total = _number(last.get("total_tokens"))
            if not total:
                continue
            if cumulative:
                key = json.dumps(cumulative, sort_keys=True, separators=(",", ":"))
                if key == fingerprint:
                    continue
                fingerprint = key
                identity = f"codex:usage:{session}:{payload.get('turn_id') or turn}:{key}"
            else:
                identity = f"codex:usage:{session}:{stamp}:{active}:{total}"
            input_tokens = _number(last.get("input_tokens"))
            counts = {"requests": 1, "tokens": total, "output": _number(last.get("output_tokens")),
                      "input": input_tokens, "cacheRead": min(input_tokens, _number(last.get("cached_input_tokens")))}
            if "cache_write_input_tokens" in last:
                counts["cacheWrite"] = _number(last["cache_write_input_tokens"])
            yield fact(identity, session, parent, stamp, active, agent, **counts)


def claude_facts(path: Path, size: int, on_bytes=None):
    child_file = path.parent.name.lower() == "subagents"
    child_type = "Subagent"
    if child_file:
        try:
            meta = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
            if isinstance(meta, dict) and isinstance(meta.get("agentType"), str) and meta["agentType"].strip():
                child_type = meta["agentType"].strip()[:60]
        except (OSError, ValueError):
            pass
    for row in source_rows(path, CLAUDE_EVENTS, size, on_bytes):
        parent = str(row.get("sessionId") or (path.parent.parent.name if child_file else path.stem))
        agent = str(row.get("agentId") or path.stem) if child_file or row.get("isSidechain") is True else ""
        session = parent + ":agent:" + agent if agent else parent
        stamp = timestamp(row.get("timestamp"))
        if not stamp:
            continue
        if row.get("subtype") == "compact_boundary":
            yield fact("claude:compact:"+session+":"+stamp, session, parent if agent else "", stamp, "", child_type,
                       compactions=1)
            continue
        if row.get("type") != "assistant":
            continue
        message = object_value(row.get("message"))
        usage = object_value(message.get("usage"))
        active = model_id(message.get("model"))
        if not usage or str(message.get("model") or "").lower() in {"<synthetic>", "synthetic"}:
            continue
        reads = _number(usage.get("cache_read_input_tokens"))
        writes = _number(usage.get("cache_creation_input_tokens"))
        input_tokens = _number(usage.get("input_tokens")) + reads + writes
        output = _number(usage.get("output_tokens"))
        if not input_tokens and not output:
            continue
        content = message.get("content")
        tools = sorted({digest(str(block.get("id") or index))
                        for index, block in enumerate(content if isinstance(content, list) else [])
                        if isinstance(block, dict) and block.get("type") == "tool_use"})
        identity = message.get("id") or row.get("requestId") or row.get("uuid") or f"{session}:{stamp}:{active}:{input_tokens}:{output}"
        yield fact("claude:usage:"+str(identity), session, parent if agent else "", stamp, active, child_type,
                   requests=1, tokens=input_tokens+output, output=output, input=input_tokens,
                   cacheRead=reads, cacheWrite=writes, toolCalls=len(tools), tools=tools)


def grok_facts(path: Path, size: int, on_bytes=None):
    for session, turn, stamp, model, counts in grok_sessions.usage_turns(path, on_bytes):
        yield fact("grok:usage:"+turn, session, "", stamp, model_id(model), **counts)


def grok_specs(profiles: list[dict], cutoff: dt.datetime) -> tuple[list, list[Path]]:
    """Grok Build usage files with their owner. The default home is shared history."""
    specs, homes = [], []
    owned = set()
    for profile in profiles:
        if core.provider_key(profile) != "cursor" or not profile.get("codexHome"):
            continue
        cli_home = linked_login(Path(profile["codexHome"]).expanduser())[0]
        owned.add(os.path.normcase(str(cli_home.resolve())))
        homes.append(cli_home)
        specs += [("grok", core.profile_id(profile), path, "exact") for path in grok_sessions.usage_files(cli_home, cutoff)]
    shared = grok_sessions.default_home()
    if homes and os.path.normcase(str(shared.resolve())) not in owned:
        homes.append(shared)
        specs += [("grok", "", path, "shared") for path in grok_sessions.usage_files(shared, cutoff)]
    return specs, homes


def antigravity_facts(path: Path, size: int, on_bytes=None):
    conversation = path.stem
    for index, stamp, item in antigravity_sessions.generations(path, on_bytes):
        # Gemini reports thinking apart from output; count it as generated, like Codex reasoning.
        generated = item["output"] + item["thinking"]
        yield fact(f"antigravity:gen:{conversation}:{index}", conversation, "", stamp, model_id(item["model"]),
                   requests=1, input=item["input"] + item["cacheRead"], cacheRead=item["cacheRead"],
                   output=generated, reasoning=item["thinking"],
                   tokens=item["input"] + item["cacheRead"] + generated)


def antigravity_specs(profiles: list[dict], cutoff: dt.datetime) -> list:
    """Antigravity keeps one history per Windows user, so a single linked account owns it."""
    linked = [core.profile_id(row) for row in profiles if core.provider_key(row) == "antigravity"]
    if not linked:
        return []
    owner, attribution = (linked[0], "exact") if len(linked) == 1 else ("", "shared")
    return [("antigravity", owner, path, attribution) for home in antigravity_sessions.homes()
            for path in antigravity_sessions.conversation_files(home, cutoff)]


def apply_antigravity_links(rows) -> None:
    links = {}
    for home in antigravity_sessions.homes():
        for conversation, meta in antigravity_sessions.summaries(home).items():
            if meta["parent"]:
                links[digest(conversation)] = (digest(meta["parent"]), meta["agent"] or "Subagent")
    for row in rows:
        if row.get("provider") == "antigravity" and row["session"] in links:
            row["parent"], row["agent"] = links[row["session"]]


def apply_grok_links(rows, homes: list[Path]) -> None:
    links = {}
    for home in homes:
        for child, meta in grok_sessions.subagent_links(home).items():
            links[digest(child)] = meta
    first = {}
    for row in rows:
        if row.get("provider") == "grok" and row["session"] in links:
            meta = links[row["session"]]
            row["parent"], row["agent"] = digest(meta["parent"]), meta["type"]
            if row["session"] not in first or row["at"] < first[row["session"]]["at"]:
                first[row["session"]] = row
    # usage.json has no tool or duration counts; the subagent's meta.json does. Set, never add,
    # so a second pass over the same facts leaves the totals unchanged.
    for session, row in first.items():
        meta = links[session]
        if meta["toolCalls"]:
            row["toolCalls"] = meta["toolCalls"]
        if meta["durationMs"]:
            row["spanMs"] = meta["durationMs"]


def read_facts(db: sqlite3.Connection, provider: str, path: Path, key: str, stamp, on_bytes) -> list[dict]:
    reader = {"codex": codex_facts, "claude": claude_facts, "grok": grok_facts, "antigravity": antigravity_facts}[provider]
    facts = list(reader(path, stamp.st_size, on_bytes))
    end = path.stat()
    if (end.st_size, end.st_mtime_ns) == (stamp.st_size, stamp.st_mtime_ns):
        db.execute("insert or replace into sources values (?,?,?,?,?)",
                   (key, stamp.st_size, stamp.st_mtime_ns, VERSIONS[provider], json.dumps(facts, separators=(",", ":"))))
    return facts


def tally(target: dict, source: dict) -> None:
    for key in COUNTERS:
        if key in source:
            target[key] = target.get(key, 0) + source[key]


def summarize(events, ownership: dict, first_day: str, last_day: str) -> list[dict]:
    sessions = defaultdict(list)
    for row in events:
        day = dt.datetime.fromisoformat(row["at"]).astimezone().date().isoformat()
        if first_day <= day <= last_day:
            sessions[(row["provider"], row["session"])].append(row)
    result = []
    for (provider, identity), rows in sessions.items():
        rows.sort(key=lambda row: row["at"])
        profiles = ownership[(provider, identity)]
        models, segments, changes, previous = {}, [], [], ""
        totals, daily = {}, defaultdict(int)
        for row in rows:
            model = row["model"]
            if row.get("requests"):
                if model and previous and previous != model:
                    changes.append({"at": row["at"], "from": grok_model_name(previous), "to": grok_model_name(model)})
                previous = model
            model_stats = models.setdefault(model, {"name": grok_model_name(model)})
            if not segments or segments[-1]["model"] != model:
                segments.append({"model": model, "name": model_stats["name"], "start": row["at"]})
            segments[-1]["end"] = row["at"]
            for target in (totals, model_stats, segments[-1]):
                tally(target, row)
            if row.get("tokens"):
                day = dt.datetime.fromisoformat(row["at"]).astimezone().date().isoformat()
                daily[day] += row["tokens"] - row.get("cacheRead", 0)
        if not totals.get("requests"):
            continue
        parent = next((row["parent"] for row in rows if row["parent"]), "")
        agent = next((row.get("agent") for row in rows if row.get("agent")), "Subagent" if parent else "")
        work_models = [model for model in models.values() if model.get("requests") or model.get("toolCalls")]
        span = max((row.get("spanMs", 0) for row in rows), default=0)
        result.append({"id": identity, "parent": parent, "agent": agent, "durationMs": span, "daily": dict(daily), "provider": provider, "profileIds": sorted(profiles - {""}),
                       "shared": "" in profiles or len(profiles) != 1, "start": rows[0]["at"], "end": rows[-1]["at"],
                       "switches": len(changes), "changes": changes[-60:], "segmentCount": len(segments),
                       "segments": segments[-100:], "models": work_models, **totals})
    return sorted(result, key=lambda row: (row["end"], row["id"]), reverse=True)


def median(values: list) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle-1] + ordered[middle]) / 2


def agent_rollup(sessions: list[dict]) -> dict:
    """Main-agent and subagent totals per provider, per subagent type and per day."""
    blank = lambda: {"sessions": 0, "work": 0, "tokens": 0, "output": 0, "toolCalls": 0, "cost": 0, "costSessions": 0}
    providers, types, daily = {}, {}, defaultdict(lambda: {"main": 0, "sub": 0})
    for row in sessions:
        side = "sub" if row["parent"] else "main"
        work = row.get("tokens", 0) - row.get("cacheRead", 0)
        bucket = providers.setdefault(row["provider"], {"main": blank(), "sub": blank()})[side]
        bucket["sessions"] += 1
        bucket["work"] += work
        bucket["tokens"] += row.get("tokens", 0)
        bucket["output"] += row.get("output", 0)
        bucket["toolCalls"] += row.get("toolCalls", 0)
        if "cost" in row:
            bucket["cost"] += row["cost"]
            bucket["costSessions"] += 1
        for day, value in row.get("daily", {}).items():
            daily[(day, row["provider"])][side] += value
        if side == "sub":
            item = types.setdefault((row["provider"], row["agent"]), {"provider": row["provider"], "type": row["agent"],
                                    "runs": 0, "work": 0, "toolCalls": 0, "cost": 0, "samples": [], "minutes": [],
                                    "models": defaultdict(int)})
            item["runs"] += 1
            item["work"] += work
            item["toolCalls"] += row.get("toolCalls", 0)
            item["cost"] += row.get("cost", 0)
            item["samples"].append(work)
            seconds = row["durationMs"] / 1000 if row.get("durationMs") else (
                dt.datetime.fromisoformat(row["end"]) - dt.datetime.fromisoformat(row["start"])).total_seconds()
            if seconds > 0:
                item["minutes"].append(seconds / 60)
            for model in row["models"]:
                item["models"][model["name"]] += model.get("tokens", 0)
    rows = []
    for item in types.values():
        models = sorted(item.pop("models").items(), key=lambda pair: pair[1], reverse=True)
        rows.append({**{key: value for key, value in item.items() if key not in ("samples", "minutes")},
                     "medianWork": median(item["samples"]), "medianMinutes": median(item["minutes"]),
                     "models": [name for name, _ in models[:3]]})
    return {"providers": providers, "types": sorted(rows, key=lambda row: row["work"], reverse=True),
            "daily": [{"day": day, "provider": provider, **values} for (day, provider), values in sorted(daily.items())]}


def grok_model_name(model: str) -> str:
    """grok-4.7 -> Grok 4.7, gemini-4-hydrogen -> Gemini 4 Hydrogen; others use the shared names."""
    if not model:
        return "Unassigned model"
    if not model.startswith(("grok", "gemini")):
        return _display_model(model)
    return " ".join(part.capitalize() if part.isalpha() else part for part in model.split("-"))


def grok_rollup(facts, ownership: dict, first_day: str, last_day: str, scope: str) -> dict:
    """Grok Build turns by model and reasoning setting, by day and by owning profile."""
    models, daily, by_profile = {}, defaultdict(lambda: {"work": 0, "cost": 0, "turns": 0}), defaultdict(dict)
    totals = {"turns": 0, "requests": 0, "work": 0, "tokens": 0, "cost": 0, "reasoning": 0, "subWork": 0}
    sessions = set()
    for row in facts:
        if row.get("provider") != "grok" or not row.get("tokens"):
            continue
        owners = ownership[("grok", row["session"])]
        shared = "" in owners or len(owners) != 1
        if scope not in ("all", "provider:grok") and (shared or scope not in owners):
            continue
        day = dt.datetime.fromisoformat(row["at"]).astimezone().date().isoformat()
        if not first_day <= day <= last_day:
            continue
        work = row["tokens"] - row.get("cacheRead", 0)
        sub = work if row["parent"] else 0
        key = (row["model"], row.get("effort", ""))
        item = models.setdefault(key, {"model": grok_model_name(row["model"]),
                                       "effort": row.get("effort", ""), "turns": 0, "requests": 0, "input": 0,
                                       "cacheRead": 0, "cacheWrite": 0, "reasoning": 0, "output": 0, "cost": 0,
                                       "work": 0, "subWork": 0})
        for target in (item, totals):
            target["turns"] += 1
            target["requests"] += row.get("requests", 0)
            target["work"] += work
            target["subWork"] += sub
            target["cost"] += row.get("cost", 0)
            target["reasoning"] += row.get("reasoning", 0)
        totals["tokens"] += row["tokens"]
        for field in ("input", "cacheRead", "cacheWrite", "output"):
            item[field] += row.get(field, 0)
        daily[day]["work"] += work
        daily[day]["cost"] += row.get("cost", 0)
        daily[day]["turns"] += 1
        owner = "" if shared else next(iter(owners))
        by_profile[owner][day] = by_profile[owner].get(day, 0) + work
        sessions.add(row["parent"] or row["session"])
    return {"totals": {**totals, "sessions": len(sessions)},
            "models": sorted(models.values(), key=lambda row: row["work"], reverse=True),
            "daily": [{"day": day, **values} for day, values in sorted(daily.items())],
            "byProfile": by_profile}


def session_snapshot(profiles: list[dict], days: int, demo: bool = False, scope: str = "all", switched: bool = False, report=None) -> dict:
    today = dt.date.today()
    first = today - dt.timedelta(days=days - 1)
    ownership = defaultdict(set)
    unique = {}

    def result() -> dict:
        sessions = summarize(unique.values(), ownership, first.isoformat(), today.isoformat())
        if scope.startswith("provider:"):
            sessions = [row for row in sessions if row["provider"] == scope.removeprefix("provider:")]
        elif scope != "all":
            sessions = [row for row in sessions if not row["shared"] and scope in row["profileIds"]]
        agents = agent_rollup(sessions)
        grok = grok_rollup(unique.values(), ownership, first.isoformat(), today.isoformat(), scope)
        if switched:
            sessions = [row for row in sessions if row["switches"]]
        return {"generatedAt": core.iso_utc_now(), "count": len(sessions), "sessions": sessions[:300], "agents": agents,
                "grok": grok}

    def collect(provider: str, ids: set, facts: list[dict]) -> None:
        for row in facts:
            ownership[(provider, row["session"])].update(ids)
            row["provider"] = provider
            previous = unique.get(row["key"])
            # Streaming Claude messages can repeat with growing counters.
            if previous is None:
                unique[row["key"]] = row
            elif provider == "claude":
                winner = row if row.get("tokens", 0) > previous.get("tokens", 0) else previous
                if "tools" in winner:
                    tools = sorted(set(row.get("tools", [])) | set(previous.get("tools", [])))
                    winner = {**winner, "at": min(row["at"], previous["at"]), "tools": tools, "toolCalls": len(tools)}
                unique[row["key"]] = winner

    if demo:
        demo_models = {"codex": ("gpt-5.5", "gpt-5.6-sol", "gpt-5.5"),
                       "claude": ("claude-fable-5-2", "claude-opus-4-8", "claude-fable-5-2"),
                       "grok": ("grok-4.7", "grok-4.7", "grok-code-fast"),
                       "antigravity": ("gemini-4-hydrogen", "gemini-4-hydrogen", "gemini-3.8-flash-n")}
        demo_agents = {"codex": ("Spawned agent",), "claude": ("Explore", "general-purpose"),
                       "grok": ("explore", "reviewer"), "antigravity": ("research", "self")}
        for index, profile in enumerate(profiles):
            provider = {"cursor": "grok"}.get(core.provider_key(profile), core.provider_key(profile))
            if provider not in demo_models:
                continue
            models = demo_models[provider]
            pid = core.profile_id(profile)
            for back in range(min(days, 14)):
                day = today - dt.timedelta(days=back)
                session = f"{index}:{back}"
                children = [(f"{session}:child:{child}", kind) for child, kind in enumerate(demo_agents[provider])
                            if (back + child + index) % 3]
                for name, parent, kind, scale in [(session, "", "", 1), *[(child, session, kind, .35) for child, kind in children]]:
                    for offset, model in enumerate(models[:1] * 2 if parent else models):
                        stamp = dt.datetime.combine(day, dt.time(9 + offset, 5 * (back % 6))).astimezone(dt.timezone.utc).isoformat()
                        size = int((14000 + 900 * ((back * 7 + index * 3 + offset) % 11)) * scale)
                        counts = {"requests": 1, "toolCalls": offset + 2, "input": size, "cacheRead": size * 6 // 10,
                                  "cacheWrite": size // 10, "output": size // 12 + 400 * offset,
                                  "tokens": size + size // 12 + 400 * offset, "compactions": int(offset == 1 and not parent)}
                        if provider == "grok":
                            counts.update(cost=counts["tokens"] * 9_000, reasoning=counts["output"] // 3,
                                          effort="high" if (back + offset) % 3 else "medium")
                        row = fact(name+model+stamp, name, parent, stamp, model, kind, **counts)
                        row["provider"] = provider
                        unique[row["key"]] = row
                        ownership[(provider, row["session"])].add(pid)
    else:
        cutoff = dt.datetime.combine(first, dt.time.min).astimezone(dt.timezone.utc)
        cache = Path(core.LAUNCHER_ROOT) / "electron-session-index.sqlite3"
        cache.parent.mkdir(parents=True, exist_ok=True)
        if report:
            report({"phase": "discover"})
        files = defaultdict(set)
        specs, grok_homes = grok_specs(profiles, cutoff)
        for provider, profile_id, path, attribution in [*_source_specs(profiles, cutoff), *specs,
                                                        *antigravity_specs(profiles, cutoff)]:
            files[(provider, path)].add(profile_id if attribution == "exact" else "")
        done, total = 0, len(files)
        last_report, preview_sent, opened = 0.0, False, time.monotonic()

        def progress(phase: str, *, force=False, current_bytes=None, file_bytes=None, snapshot=None):
            nonlocal last_report
            now = time.monotonic()
            if report and (force or now - last_report >= 0.75):
                last_report = now
                message = {"phase": phase, "checked": done, "total": total}
                if current_bytes is not None:
                    message.update(bytes=current_bytes, fileBytes=file_bytes)
                if snapshot:
                    message["snapshot"] = snapshot
                report(message)

        progress("cached", force=True)
        with closing(sqlite3.connect(cache)) as db:
            db.execute("create table if not exists sources (key text primary key, size integer, mtime integer, version integer, facts text)")
            db.commit()
            pending = []
            for (provider, path), ids in files.items():
                try:
                    key = digest(provider+"|"+os.path.normcase(str(path.resolve())))
                    stamp = path.stat()
                except OSError:
                    done += 1
                    continue
                cached = db.execute("select facts from sources where key=? and size=? and mtime=? and version=?",
                                    (key, stamp.st_size, stamp.st_mtime_ns, VERSIONS[provider])).fetchone()
                if cached is None:
                    pending.append((provider, path, ids, key, stamp))
                    continue
                collect(provider, ids, json.loads(cached[0]))
                done += 1
                progress("cached")
            apply_grok_links(unique.values(), grok_homes)
            apply_antigravity_links(unique.values())
            if pending and report and unique:
                preview = result()
                if preview["count"]:
                    progress("scan", force=True, snapshot=preview)
                    preview_sent = True
            # Small logs give the first result quickly, even if a multi-GB log is present.
            pending.sort(key=lambda item: item[-1].st_size)
            last_preview = opened
            for index, (provider, path, ids, key, stamp) in enumerate(pending):
                progress("scan", current_bytes=0, file_bytes=stamp.st_size)
                try:
                    facts = read_facts(db, provider, path, key, stamp, lambda count:
                                       progress("scan", current_bytes=count, file_bytes=stamp.st_size))
                except OSError:
                    done += 1
                    continue
                collect(provider, ids, facts)
                done += 1
                if (index + 1) % 48 == 0:
                    db.commit()
                if report and not preview_sent and unique and time.monotonic() - last_preview >= 2:
                    last_preview = time.monotonic()
                    preview = result()
                    if preview["count"]:
                        progress("scan", force=True, snapshot=preview)
                        preview_sent = True
            db.commit()
        apply_grok_links(unique.values(), grok_homes)
        apply_antigravity_links(unique.values())
        progress("summarize", force=True)
    return result()
