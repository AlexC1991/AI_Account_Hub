"""Read Antigravity's per-generation token usage and subagent links.

Antigravity (the ``agy`` CLI, and the desktop app's newer conversations) keeps one SQLite
database per conversation in ``~/.gemini/<app>/conversations/<id>.db`` and an index in
``conversation_summaries.db`` with ``parent_conversation_id`` and ``agent_name`` for subagents.

Each ``gen_metadata`` row is a protobuf record for one model call. Field numbers were matched
against ``agy -p --output-format json`` totals (agy 1.5.24):

    1.19          model ID
    1.4.2         input tokens (uncached)
    1.4.3         output tokens (thinking excluded)
    1.4.5         cache read tokens
    1.4.9         thinking tokens
    1.20          string map; ``last_step_index`` names the step this call ended on

``steps.metadata`` field 1.1 is the step's creation time in Unix seconds. Only these numbers,
the model ID and the agent name are read; prompts and replies are not.
"""
from __future__ import annotations

from contextlib import closing
import datetime as dt
import os
import re
from pathlib import Path
import sqlite3

APPS = ("antigravity-cli", "antigravity")


def homes() -> list[Path]:
    root = Path(os.environ.get("AI_HUB_GEMINI_HOME") or Path.home() / ".gemini")
    return [root / name for name in APPS if (root / name / "conversations").is_dir()]


def varint(data: bytes, index: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        byte = data[index]
        index += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return result, index


def fields(data: bytes) -> list[tuple[int, object]]:
    """Top-level protobuf fields as (number, int or bytes). Raises ValueError on malformed input."""
    result, index = [], 0
    try:
        while index < len(data):
            key, index = varint(data, index)
            number, kind = key >> 3, key & 7
            if kind == 0:
                value, index = varint(data, index)
            elif kind == 2:
                size, index = varint(data, index)
                value = data[index:index + size]
                if len(value) != size:
                    raise ValueError("truncated field")
                index += size
            elif kind == 1:
                value, index = data[index:index + 8], index + 8
            elif kind == 5:
                value, index = data[index:index + 4], index + 4
            else:
                raise ValueError("unsupported wire type")
            result.append((number, value))
    except IndexError as error:
        raise ValueError("truncated varint") from error
    return result


def first(items, number, kind=int):
    return next((value for key, value in items if key == number and isinstance(value, kind)), None)


def generation(blob: bytes) -> dict | None:
    """Model, token counts and step index from one gen_metadata row."""
    try:
        body = first(fields(blob), 1, bytes)
        if body is None:
            return None
        top = fields(body)
        usage = fields(first(top, 4, bytes) or b"")
        settings = {}
        for key, value in top:
            if key == 20 and isinstance(value, bytes):
                entry = fields(value)
                name, text = first(entry, 1, bytes), first(entry, 2, bytes)
                if name is not None and text is not None:
                    settings[name.decode("utf-8", "replace")] = text.decode("utf-8", "replace")
    except ValueError:
        return None
    model = first(top, 19, bytes)
    count = lambda number: first(usage, number) or 0
    try:
        step = int(settings.get("last_step_index", ""))
    except ValueError:
        step = None
    return {"model": model.decode("utf-8", "replace") if model else "", "input": count(2), "output": count(3),
            "cacheRead": count(5), "thinking": count(9), "step": step}


def step_times(db: sqlite3.Connection) -> dict[int, float]:
    times = {}
    for index, blob in db.execute("select idx, metadata from steps where metadata is not null"):
        try:
            created = first(fields(first(fields(blob), 1, bytes) or b""), 1)
        except ValueError:
            continue
        if created:
            times[index] = created
    return times


def summaries(home: Path) -> dict[str, dict]:
    """conversation ID -> parent ID, agent name and last change, from conversation_summaries.db."""
    path = home / "conversation_summaries.db"
    if not path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
            rows = db.execute("select conversation_id, parent_conversation_id, agent_name, last_modified_time "
                              "from conversation_summaries").fetchall()
    except sqlite3.Error:
        return {}
    return {row[0]: {"parent": row[1] or "", "agent": row[2] or "", "at": str(row[3] or "")} for row in rows}


def conversation_files(home: Path, cutoff: dt.datetime):
    limit = cutoff.timestamp()
    for path in (home / "conversations").glob("*.db"):
        try:
            changed = max(path.stat().st_mtime, Path(str(path) + "-wal").stat().st_mtime
                          if Path(str(path) + "-wal").exists() else 0)
        except OSError:
            continue
        if changed >= limit:
            yield path


def generations(path: Path, on_bytes=None):
    """Yield (row index, ISO time, generation dict) for each model call in one conversation."""
    fallback = summaries(path.parent.parent).get(path.stem, {}).get("at", "")
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
            times = step_times(db)
            rows = db.execute("select idx, data from gen_metadata order by idx").fetchall()
    except sqlite3.Error:
        return
    if on_bytes:
        on_bytes(path.stat().st_size)
    for index, blob in rows:
        item = generation(blob) if isinstance(blob, bytes) else None
        if not item or not (item["input"] or item["output"] or item["cacheRead"]):
            continue
        seconds = times.get(item["step"]) if item["step"] is not None else None
        if seconds is None and times:
            seconds = max(times.values())
        if seconds:
            stamp = dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat()
        else:
            try:
                # SQLite stores seven fractional digits; Python accepts at most six.
                text = re.sub(r"(\.\d{6})\d+", lambda match: match.group(1), fallback.replace(" ", "T"))
                stamp = dt.datetime.fromisoformat(text).astimezone(dt.timezone.utc).isoformat()
            except ValueError:
                continue
        yield index, stamp, item
