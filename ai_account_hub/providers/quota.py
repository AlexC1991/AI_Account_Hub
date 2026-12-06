"""Allowance history: saved limit readings summarised per account, allowance and day."""
from __future__ import annotations

from collections import defaultdict
import datetime as dt

from ai_account_hub import core
from ai_account_hub.core.benchmark_analytics import MAX_LIMIT_GAP_MINUTES, _short_window_is_trustworthy


def range_start(days: int) -> dt.datetime:
    first_day = dt.date.today() - dt.timedelta(days=days - 1)
    return dt.datetime.combine(first_day, dt.time.min).astimezone(dt.timezone.utc)


def quota_stamp(value):
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except ValueError:
        return None


def quota_window_name(window, name):
    compact = str(name or "").strip().lower().replace(" ", "").replace("-", "")
    if window == "weekly" and compact in {"", "week", "weekly", "7d", "10080m", "10080min"}:
        return "Weekly"
    if window == "short" and compact in {"", "5h", "5hour", "5hours", "300m", "300min"}:
        return "5h"
    return str(name).strip()


def quota_history(rows: list[dict], days: int, readings: list[dict] | None = None, extra=()) -> list[dict]:
    """Per-day summaries of every allowance. `readings` defaults to the saved limit history;
    `extra` adds (profileId, window, name, at, used, reset) samples such as per-model meters."""
    cutoff = range_start(days)
    if readings is None:
        readings = core.history_limit_entries(rows, cutoff.isoformat()) if core.HISTORY_DB_FILE.is_file() else []
    meters = defaultdict(dict)

    def add(pid, window, name, at, used, reset, redeemed=False):
        at = quota_stamp(at)
        if at is None or at < cutoff or not isinstance(used, (float, int)) or not 0 <= used <= 100:
            return
        samples = meters[(pid, window, quota_window_name(window,name))]
        samples[at] = (used, quota_stamp(reset), redeemed or samples.get(at, (None, None, False))[2])

    for row in readings:
        if row.get("state") in {"error", "login", "checking"}:
            continue
        redeemed = row.get("refreshReason") == "reset-credit"
        add(row["profileId"], "weekly", row.get("weeklyLabel") or "Weekly",
            row["refreshedAtUtc"], row.get("weeklyUsedPercent"), row.get("weeklyResetUtc"), redeemed)
        if _short_window_is_trustworthy(row, row.get("provider", "")):
            add(row["profileId"], "short", row.get("shortLabel") or "5h",
                row["refreshedAtUtc"], row.get("shortUsedPercent"), row.get("shortResetUtc"), redeemed)
    for pid, window, name, at, used, reset in extra:
        add(pid, window, name, at, used, reset)
    return [summarize_quota(pid, window, name, samples) for (pid, window, name), samples in meters.items()]


def summarize_quota(pid, window, name, samples):
    days = {}
    recent = []
    previous = None
    peak = 0
    for at, (used, reset, redeemed) in sorted(samples.items()):
        day = at.astimezone().date().isoformat()
        total = days.setdefault(day, {"day": day, "samples": 0, "pairs": 0, "drawdown": 0,
                                      "atLimit": False, "hitLimit": 0, "resets": 0, "peak": 0, "last": used})
        total["samples"] += 1
        total["peak"] = max(total["peak"], used)
        total["last"] = used
        total["atLimit"] |= used == 100
        event = ""
        increase = None
        if previous:
            old_at, old_day, old_used, old_reset = previous
            same_cycle = old_reset and reset == old_reset and at < reset
            new_cycle = old_reset and reset and old_reset <= at < reset
            early_drop = redeemed and used < old_used
            if new_cycle or (early_drop and reset and reset != old_reset):
                peak = used
            if early_drop or (new_cycle and used < old_used):
                total["resets"] += 1
                event = "Allowance dropped after a reset request" if redeemed else "New quota cycle"
            elif same_cycle and not redeemed and used >= old_used and (
                day == old_day or at - old_at <= dt.timedelta(minutes=MAX_LIMIT_GAP_MINUTES)
            ):
                increase = max(0, used - peak)
                total["pairs"] += 1
                total["drawdown"] += increase
                if used == 100 and increase > 0:
                    total["hitLimit"] += 1
                    event = "Reached limit between readings"
        if used == 100 and not event and (not previous or previous[1] != day or previous[2] < 100):
            event = "Seen at limit"
        recent.append({"at": at.isoformat(), "used": used, "change": increase, "event": event})
        peak = max(peak,used)
        previous = (at, day, used, reset)
    return {"profileId": pid, "window": window, "name": name, "days": list(days.values()), "recent": recent[-16:]}
