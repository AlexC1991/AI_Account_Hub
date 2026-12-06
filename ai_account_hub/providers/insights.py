"""Behaviour and plan insights shared by the Qt Statistics screen.

The same definitions as the Electron Behaviour and Plans pages: whether a model does the work it
reports, how that changes as context fills, week by week and across a session, and what each
subscription plan let an account do. Every number comes from recorded turns and saved readings.
"""
from __future__ import annotations

from collections import defaultdict
import datetime as dt
import statistics
from typing import Callable

MIN_SAMPLE = 5
NO_TOOL_DETAIL = {"antigravity"}


def _finished(task: dict) -> bool:
    return task.get("status") == "completed"


def _detailed(task: dict) -> bool:
    return task.get("provider") not in NO_TOOL_DETAIL


def _after_failure(task: dict) -> bool:
    return _finished(task) and _detailed(task) and bool(task.get("endedOnError") or task.get("endedOnFailedTest"))


def _untested(task: dict) -> bool:
    return _finished(task) and (task.get("edits") or 0) > 0 and not task.get("tests")


def is_problem(task: dict) -> bool:
    return _after_failure(task) or bool(task.get("redone")) or task.get("status") == "aborted"


def _rate(part: list, whole: list) -> float | None:
    return len(part) * 100 / len(whole) if len(whole) >= MIN_SAMPLE else None


def _sum(rows: list[dict], key: str) -> float:
    return sum(float(row.get(key) or 0) for row in rows)


def _work_tokens(task: dict) -> float:
    return float(task.get("workTokens") or max(0, (task.get("totalTokens") or 0) - (task.get("cachedInputTokens") or 0)))


def _tool_errors(rows):
    base = [task for task in rows if _detailed(task)]
    calls = _sum(base, "toolCalls")
    return _sum(base, "toolErrors") * 100 / calls if calls >= MIN_SAMPLE * 2 else None


def _tests_passing(rows):
    known = [task for task in rows if (task.get("tests") or 0) > 0
             and ((task.get("testsPassed") or 0) > 0 or task.get("endedOnFailedTest"))]
    runs = _sum(known, "tests")
    return _sum(known, "testsPassed") * 100 / runs if runs >= MIN_SAMPLE else None


def _tokens_per_edit(rows):
    edits = _sum(rows, "edits")
    return sum(_work_tokens(task) for task in rows) / edits if edits >= MIN_SAMPLE else None


def _minutes(rows):
    values = sorted(float(task.get("durationMs") or 0) for task in rows if _finished(task) and (task.get("durationMs") or 0) > 0)
    return statistics.median(values) / 60_000 if len(values) >= MIN_SAMPLE else None


def _finished_detailed(rows):
    return [task for task in rows if _finished(task) and _detailed(task)]


# key: (name, kind, hint, measure). kind is "percent", "tokens" or "minutes".
METRICS: dict[str, tuple[str, str, str, Callable[[list[dict]], float | None]]] = {
    "problem": ("Problem turns", "percent",
                "Turns that finished after a failure, were redone next turn, or were interrupted",
                lambda rows: _rate([task for task in rows if is_problem(task)], rows)),
    "afterFailure": ("Finished after a failure", "percent", "Finished turns whose last tool call or test run failed",
                     lambda rows: _rate([t for t in _finished_detailed(rows) if _after_failure(t)], _finished_detailed(rows))),
    "untested": ("Changed code, ran no tests", "percent", "Finished turns that edited files without running a test command",
                 lambda rows: (lambda base: _rate([t for t in base if _untested(t)], base))(
                     [t for t in rows if _finished(t) and (t.get("edits") or 0) > 0])),
    "redone": ("Redone next turn", "percent", "Turns whose edited files were edited again in the very next turn of the session",
               lambda rows: (lambda base: _rate([t for t in base if t.get("redone")], base))(
                   [t for t in rows if (t.get("edits") or 0) > 0])),
    "interrupted": ("Interrupted by you", "percent", "Turns you stopped before they finished",
                    lambda rows: _rate([t for t in rows if t.get("status") == "aborted"], rows)),
    "talkOnly": ("Answered without tools", "percent", "Finished turns with no tool call at all",
                 lambda rows: _rate([t for t in _finished_detailed(rows) if not t.get("toolCalls")], _finished_detailed(rows))),
    "toolErrors": ("Tool call failure rate", "percent", "Failed tool calls as a share of all tool calls", _tool_errors),
    "testsPassing": ("Test runs passing", "percent", "Test commands that exited successfully, where the result was recorded",
                     _tests_passing),
    "tokensPerEdit": ("Work tokens per edit", "tokens", "Non-cache tokens spent for each file edit", _tokens_per_edit),
    "minutes": ("Minutes per finished turn", "minutes", "Median time from your message to the finished answer", _minutes),
}
TILE_METRICS = ("problem", "afterFailure", "untested", "redone", "interrupted")
TABLE_METRICS = ("afterFailure", "untested", "redone", "interrupted", "talkOnly", "toolErrors", "testsPassing")
CHART_METRICS = ("problem", "afterFailure", "untested", "redone", "interrupted", "toolErrors", "testsPassing",
                 "tokensPerEdit", "minutes")
BANDS: tuple[tuple[str, Callable[[dict], bool]], ...] = (
    ("Under 25%", lambda t: not t.get("afterCompaction") and t["contextFill"] < .25),
    ("25–50%", lambda t: not t.get("afterCompaction") and .25 <= t["contextFill"] < .5),
    ("50–75%", lambda t: not t.get("afterCompaction") and .5 <= t["contextFill"] < .75),
    ("Over 75%", lambda t: not t.get("afterCompaction") and t["contextFill"] >= .75),
    ("After a compaction", lambda t: bool(t.get("afterCompaction"))),
)


def format_metric(kind: str, value: float | None) -> str:
    if value is None:
        return "—"
    if kind == "percent":
        return f"{round(value)}%"
    if kind == "minutes":
        return f"{value:.1f}m" if value < 60 else f"{int(value // 60)}h {round(value % 60)}m"
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= size:
            return f"{value / size:.2f}".rstrip("0").rstrip(".") + suffix
    return f"{value:.0f}"


def top_models(tasks: list[dict], limit: int = 6) -> list[dict]:
    """The models with the most turns: {key, provider, name, rows}."""
    groups: dict[str, dict] = {}
    for task in tasks:
        model = str(task.get("modelId") or "")
        if not model or model.startswith("<"):
            continue
        key = f"{task.get('provider')}|{model}"
        group = groups.setdefault(key, {"key": key, "provider": task.get("provider"),
                                        "name": task.get("modelName") or model, "rows": []})
        group["rows"].append(task)
    return sorted(groups.values(), key=lambda group: -len(group["rows"]))[:limit]


def band_rows(rows: list[dict], index: int) -> list[dict]:
    test = BANDS[index][1]
    return [task for task in rows if task.get("contextFill") is not None and test(task)]


def week_start(day: str) -> str:
    date = dt.date.fromisoformat(day)
    return (date - dt.timedelta(days=date.weekday())).isoformat()


def session_rows(tasks: list[dict]) -> list[dict]:
    """Sessions with six or more turns, split into first and second half."""
    sessions: dict[str, list[dict]] = defaultdict(list)
    for task in tasks:
        if task.get("sessionId"):
            sessions[f"{task.get('provider')}|{task['sessionId']}"].append(task)
    result = []
    for turns in sessions.values():
        if len(turns) < 6:
            continue
        turns.sort(key=lambda task: task.get("sessionTurn") or 0)
        half = len(turns) // 2
        first, second = turns[:half], turns[half:]

        def share(rows):
            return sum(1 for task in rows if is_problem(task)) * 100 / len(rows)

        def errors(rows):
            calls = _sum(rows, "toolCalls")
            return _sum(rows, "toolErrors") * 100 / calls if calls else None

        peak = max(int(task.get("contextPeak") or 0) for task in turns)
        window = max(int(task.get("contextWindow") or 0) for task in turns)
        result.append({
            "provider": turns[0].get("provider"), "start": str(turns[0].get("startedAtUtc") or turns[0].get("day") or ""),
            "models": sorted({str(task.get("modelName")) for task in turns if task.get("modelName")}),
            "turns": len(turns), "peak": peak, "fill": peak / window if window else None,
            "compactions": int(_sum(turns, "compactions")),
            "before": share(first), "after": share(second), "errorsBefore": errors(first), "errorsAfter": errors(second),
        })
    return sorted(result, key=lambda row: row["start"], reverse=True)


# ---------- plans ----------

def plan_periods(changes: list[dict], account_id: str, today: str | None = None) -> list[dict]:
    """Plan periods for one account, oldest first: each change runs until the next one."""
    today = today or dt.date.today().isoformat()
    by_day: dict[str, dict] = {}
    for change in sorted((row for row in changes if row.get("profileId") == account_id), key=lambda row: row["day"]):
        prior = by_day.get(change["day"])
        if not prior or change.get("source") == "manual":
            by_day[change["day"]] = change
    periods: list[dict] = []
    for change in by_day.values():
        if periods and periods[-1]["plan"].lower() == change["plan"].lower():
            continue
        if periods:
            periods[-1]["to"] = (dt.date.fromisoformat(change["day"]) - dt.timedelta(days=1)).isoformat()
        periods.append({"plan": change["plan"], "from": change["day"], "to": today, "source": change.get("source", "")})
    return [period for period in periods if period["from"] <= period["to"]]


def measure_plan(period: dict, days: list[str], work: dict[str, dict], quota_days: dict[str, dict]) -> dict:
    """Work and allowance use over one plan period, limited to the days in range."""
    inside = [day for day in days if period["from"] <= day <= period["to"]]
    row = {**period, "days": len(inside), "active": 0, "tokens": 0.0, "turns": 0, "edits": 0,
           "readings": 0, "atLimit": 0, "endTotal": 0.0, "paired": 0, "drawdown": 0.0, "pairedTokens": 0.0}
    for day in inside:
        used = work.get(day)
        if used and (used["tokens"] > 0 or used["turns"] > 0):
            row["active"] += 1
            row["tokens"] += used["tokens"]
            row["turns"] += used["turns"]
            row["edits"] += used["edits"]
        reading = quota_days.get(day)
        if not reading:
            continue
        row["readings"] += 1
        row["atLimit"] += int(bool(reading.get("atLimit")))
        row["endTotal"] += reading.get("last") or 0
        if reading.get("pairs") and (reading.get("drawdown") or 0) > 0 and used and used["tokens"]:
            row["paired"] += 1
            row["drawdown"] += reading["drawdown"]
            row["pairedTokens"] += used["tokens"]
    per_day = (lambda value: value / row["active"]) if row["active"] else (lambda _value: None)
    row["tokensPerDay"] = per_day(row["tokens"])
    row["turnsPerDay"] = per_day(row["turns"])
    row["editsPerDay"] = per_day(row["edits"])
    row["averageEnd"] = row["endTotal"] / row["readings"] if row["readings"] else None
    # Tokens one percentage point of the weekly allowance covered, from days with two readings in one cycle.
    row["perPoint"] = row["pairedTokens"] / row["drawdown"] if row["paired"] >= 2 and row["drawdown"] >= 3 else None
    return row


def daily_work(tasks: list[dict], model_rows: list[dict], account_id: str, analytics_id: str) -> dict[str, dict]:
    """Fresh tokens (cache reads left out), turns and edits per day for one account."""
    days: dict[str, dict] = defaultdict(lambda: {"tokens": 0.0, "turns": 0, "edits": 0})
    for row in model_rows:
        if row.get("profileId") != account_id:
            continue
        for day, bucket in (row.get("days") or {}).items():
            days[day]["tokens"] += max(0, (bucket.get("totalTokens") or 0) - (bucket.get("cachedInputTokens") or 0))
    for task in tasks:
        if task.get("profileId") != analytics_id and analytics_id not in (task.get("profileIds") or []):
            continue
        day = days[str(task.get("day") or "")]
        day["turns"] += 1
        day["edits"] += int(task.get("edits") or 0)
    return dict(days)
