"""Turn behaviour: each turn's place in its session, context fill, compaction and redone work."""
from __future__ import annotations

from collections import defaultdict
import datetime as dt
import hashlib

from .quota import quota_stamp

# Context windows when the log does not report one: a model seen above the smaller window has the larger one.
DEFAULT_WINDOWS = {"antigravity": (1_000_000, 1_000_000)}
SMALL_WINDOW, LARGE_WINDOW = 200_000, 1_000_000
REDO_HOURS = 12


def behaviour_fields(tasks: list[dict]) -> None:
    """Add each turn's place in its session, context fill and whether the next turn redid its files.

    A turn is "redone" when the next turn in the same session, within REDO_HOURS, edits a file it
    edited. File identities are hashes; paths never leave the analytics scan.
    """
    reported: dict[tuple, int] = defaultdict(int)
    observed: dict[tuple, int] = defaultdict(int)
    for task in tasks:
        key = (task.get("provider"), task.get("modelId"))
        reported[key] = max(reported[key], int(task.get("contextWindow") or 0))
        observed[key] = max(observed[key], int(task.get("contextPeak") or 0))
    sessions: dict[str, list[dict]] = defaultdict(list)
    for task in tasks:
        key = (task.get("provider"), task.get("modelId"))
        window = reported[key]
        task["windowEstimated"] = not window
        if not window:
            small, large = DEFAULT_WINDOWS.get(task.get("provider"), (SMALL_WINDOW, LARGE_WINDOW))
            window = large if observed[key] > small else small
        task["contextWindow"] = window
        start = int(task.get("contextStart") or 0)
        task["contextFill"] = round(min(1.0, start / window), 3) if start else None
        if task.get("sessionId"):
            sessions[(task.get("provider"), task["sessionId"])].append(task)
    for turns in sessions.values():
        turns.sort(key=lambda item: str(item.get("startedAtUtc") or item.get("completedAtUtc") or ""))
        compacted = False
        for index, task in enumerate(turns):
            task["sessionTurn"], task["sessionTurns"] = index + 1, len(turns)
            task["afterCompaction"] = compacted
            compacted = compacted or bool(task.get("compactions"))
            task["redone"] = False
            files = set(task.get("fileHashes") or [])
            if not files or index + 1 >= len(turns):
                continue
            following = turns[index + 1]
            end = quota_stamp(task.get("completedAtUtc") or task.get("startedAtUtc"))
            begin = quota_stamp(following.get("startedAtUtc"))
            close = not end or not begin or (begin - end) <= dt.timedelta(hours=REDO_HOURS)
            task["redone"] = close and bool(files & set(following.get("fileHashes") or []))


def demo_behaviour(tasks: list[dict]) -> None:
    """Give demo turns sessions, growing context and problems that rise with it, so the Behaviour page has a shape."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for task in tasks:
        groups[(task.get("profileId"), task.get("day"), task.get("provider"))].append(task)
    for (_profile, day, provider), turns in groups.items():
        turns.sort(key=lambda item: item.get("taskId", ""))
        base = dt.datetime.fromisoformat(day + "T09:00:00+00:00")
        session = hashlib.sha256(f"{_profile}|{day}|{provider}".encode()).hexdigest()
        window = 400_000 if provider == "codex" else 1_000_000 if provider == "antigravity" else 200_000
        for index, task in enumerate(turns):
            seed = int(task.get("taskId", "0")[:6] or "0", 16)
            fill = min(.95, .04 + index * .11 + (seed % 7) / 100)
            task.update(sessionId=session, startedAtUtc=(base + dt.timedelta(minutes=25 * index)).isoformat(),
                        completedAtUtc=(base + dt.timedelta(minutes=25 * index + 20)).isoformat(),
                        contextStart=int(window * fill), contextPeak=int(window * min(1, fill + .05)),
                        contextWindow=window if provider == "codex" else 0,
                        compactions=int(fill > .8 and seed % 3 == 0),
                        endedOnError=seed % 100 < 6 + fill * 22 + (8 if provider == "grok" else 0),
                        endedOnFailedTest=bool(task.get("tests")) and seed % 100 < 4 + fill * 15,
                        status="aborted" if seed % 100 > 97 - fill * 6 else task.get("status", "completed"),
                        fileHashes=[f"f{(seed + index // 2) % 5}"] if task.get("edits") else [],
                        toolCalls=0 if seed % 100 < 4 and not task.get("edits") else task.get("toolCalls", 0))
