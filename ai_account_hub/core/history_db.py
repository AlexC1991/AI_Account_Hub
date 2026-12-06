"""Local usage-history database (SQLite): recording per-refresh usage buckets
and reading them back for the calendar/stat cards.

A leaf domain extracted from hub_core."""

from __future__ import annotations

import json
import sqlite3
import datetime as dt

from ai_account_hub.core import hub_core
from ai_account_hub.core.hub_core import *  # noqa: F401,F403

_RETENTION_DAYS = 400
_last_retention_day = ""


def _ensure_column(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    declaration: str,
) -> None:
    """Add one backwards-compatible column to an existing local database."""
    columns = {
        str(row[1]) for row in connection.execute(f"pragma table_info({table})")
    }
    if column not in columns:
        connection.execute(f"alter table {table} add column {column} {declaration}")


def _prune_history_retention(connection: sqlite3.Connection) -> None:
    """Bound numeric history growth while preserving the 365-day UI range."""
    global _last_retention_day
    today = dt.datetime.now(dt.timezone.utc).date()
    if _last_retention_day == today.isoformat():
        return
    cutoff_day = (today - dt.timedelta(days=_RETENTION_DAYS)).isoformat()
    connection.execute("delete from usage_history where bucket_day < ?", (cutoff_day,))
    connection.execute(
        "delete from limit_history where refreshed_at_utc < ?",
        (f"{cutoff_day}T00:00:00+00:00",),
    )
    _last_retention_day = today.isoformat()

def init_history_db() -> None:
    hub_core.LAUNCHER_ROOT.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(hub_core.HISTORY_DB_FILE)
    try:
        connection.executescript(
            """
            create table if not exists usage_history (
                profile_id text not null,
                profile_name text not null,
                provider text not null,
                bucket_day text not null,
                tokens integer not null default 0,
                active_minutes integer,
                message_count integer,
                source text not null,
                bucket_hash text not null,
                bucket_json text not null,
                first_seen_utc text not null,
                last_seen_utc text not null,
                primary key (profile_id, bucket_day, source, bucket_hash)
            );
            create index if not exists idx_usage_history_day on usage_history(bucket_day);
            create index if not exists idx_usage_history_profile on usage_history(profile_id);

            create table if not exists limit_history (
                id integer primary key autoincrement,
                profile_id text not null,
                profile_name text not null,
                provider text not null,
                refreshed_at_utc text not null,
                refresh_reason text not null,
                state text not null,
                short_used_percent real,
                short_left_percent real,
                short_reset_utc text,
                short_label text,
                weekly_used_percent real,
                weekly_left_percent real,
                weekly_reset_utc text,
                weekly_label text,
                weekly_estimate_utc text,
                reset_credits_available text,
                limit_reached_type text,
                last_error text
            );
            create unique index if not exists idx_limit_history_profile_refresh
                on limit_history(profile_id, refreshed_at_utc, refresh_reason);
            create index if not exists idx_limit_history_profile on limit_history(profile_id);

            create table if not exists plan_changes (
                profile_id text not null,
                effective_day text not null,
                plan text not null,
                source text not null,
                recorded_utc text not null,
                primary key (profile_id, effective_day, source)
            );
            """
        )
        _ensure_column(connection, "limit_history", "short_label", "text")
        _ensure_column(connection, "limit_history", "weekly_label", "text")
        _prune_history_retention(connection)
        connection.commit()
    finally:
        connection.close()


def history_bucket_hash(bucket: dict) -> str:
    text = json.dumps(bucket, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def history_bucket_source(profile: dict, bucket: dict) -> str:
    source = str(bucket.get("source") or "").strip()
    return source or provider_key(profile)


def history_message_count(bucket: dict) -> int | None:
    for key in ("messageCount", "messages", "requestCount", "requests"):
        value = sanitize_float(bucket.get(key))
        if value is not None:
            return int(round(value))
    return None


def record_profile_history(profile: dict, refresh_reason: str = "refresh") -> None:
    init_history_db()
    now = iso_utc_now()
    pid = profile_id(profile)
    provider = provider_key(profile)
    name = str(profile.get("name") or "Account")
    connection = sqlite3.connect(hub_core.HISTORY_DB_FILE)
    try:
        usage_buckets = [
            bucket for bucket in (profile.get("usageDailyBuckets") or [])
            if isinstance(bucket, dict)
        ]
        if provider == "claude" and any(
            history_bucket_source(profile, bucket) == "claude-code-jsonl-v2"
            for bucket in usage_buckets
        ):
            # v2 is a complete, globally deduplicated rebuild. Remove the full
            # legacy source first so days that disappeared after deduplication
            # cannot survive beside the corrected series.
            connection.execute(
                "delete from usage_history where profile_id = ? "
                "and source like 'claude-code-jsonl%'",
                (pid,),
            )
        for bucket in usage_buckets:
            if not isinstance(bucket, dict):
                continue
            day = day_from_bucket(bucket)
            if not day:
                continue
            bucket_json = json.dumps(bucket, sort_keys=True, default=str)
            source = history_bucket_source(profile, bucket)
            connection.execute(
                """
                insert into usage_history (
                    profile_id, profile_name, provider, bucket_day, tokens, active_minutes,
                    message_count, source, bucket_hash, bucket_json, first_seen_utc, last_seen_utc
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(profile_id, bucket_day, source, bucket_hash) do update set
                    profile_name = excluded.profile_name,
                    provider = excluded.provider,
                    tokens = excluded.tokens,
                    active_minutes = excluded.active_minutes,
                    message_count = excluded.message_count,
                    bucket_json = excluded.bucket_json,
                    last_seen_utc = excluded.last_seen_utc
                """,
                (
                    pid,
                    name,
                    provider,
                    day,
                    tokens_from_bucket(bucket),
                    minutes_from_bucket(bucket),
                    history_message_count(bucket),
                    source,
                    history_bucket_hash(bucket),
                    bucket_json,
                    now,
                    now,
                ),
            )

        refreshed_at = iso_from_value(profile.get("lastLimitsRefreshUtc")) or now
        weekly_reset = profile.get("weeklyResetEstimateUtc") or profile.get("weeklyLimitResetUtc")
        connection.execute(
            """
            insert or ignore into limit_history (
                profile_id, profile_name, provider, refreshed_at_utc, refresh_reason, state,
                short_used_percent, short_left_percent, short_reset_utc, short_label,
                weekly_used_percent, weekly_left_percent, weekly_reset_utc, weekly_label,
                weekly_estimate_utc,
                reset_credits_available, limit_reached_type, last_error
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            on conflict(profile_id, refreshed_at_utc, refresh_reason) do update set
                short_label = excluded.short_label,
                weekly_label = excluded.weekly_label
            """,
            (
                pid,
                name,
                provider,
                refreshed_at,
                refresh_reason,
                effective_state(profile),
                sanitize_float(profile.get("shortLimitUsedPercent")),
                percent_left(profile.get("shortLimitUsedPercent")),
                iso_from_value(profile.get("shortLimitResetUtc")),
                str(profile.get("shortLimitLabel") or ""),
                sanitize_float(profile.get("weeklyLimitUsedPercent")),
                percent_left(profile.get("weeklyLimitUsedPercent")),
                iso_from_value(profile.get("weeklyLimitResetUtc")),
                str(profile.get("weeklyLimitLabel") or ""),
                iso_from_value(weekly_reset),
                str(profile.get("resetCreditsAvailable") or ""),
                str(profile.get("limitReachedType") or ""),
                str(profile.get("lastLimitsError") or profile.get("lastUsageError") or ""),
            ),
        )
        _record_detected_plan(connection, pid, detected_plan(profile), now)
        connection.commit()
    finally:
        connection.close()


_NOT_A_PLAN = ("not reported", "not exposed", "desktop only", "subscription", "api key", "none")


def detected_plan(profile: dict) -> str:
    """The plan tier the provider reported on the last refresh, or "" when it named none."""
    text = account_plan_label(profile)
    text = text.split(" (", 1)[0].strip()
    if not text or any(marker in text.lower() for marker in _NOT_A_PLAN):
        return ""
    return text[:40]


def _latest_plan(connection: sqlite3.Connection, pid: str) -> str:
    row = connection.execute(
        "select plan from plan_changes where profile_id = ? "
        "order by effective_day desc, case source when 'manual' then 0 else 1 end limit 1",
        (pid,),
    ).fetchone()
    return str(row[0]) if row else ""


def _record_detected_plan(connection: sqlite3.Connection, pid: str, plan: str, now: str) -> None:
    """Start a plan period when the provider reports a plan different from the current one."""
    if not plan or _latest_plan(connection, pid).lower() == plan.lower():
        return
    connection.execute(
        "insert or replace into plan_changes (profile_id, effective_day, plan, source, recorded_utc) "
        "values (?, ?, ?, 'detected', ?)",
        (pid, dt.date.today().isoformat(), plan, now),
    )


def plan_change_entries(profiles: list[dict]) -> list[dict]:
    """Every saved plan change for these accounts, oldest first."""
    init_history_db()
    allowed = {profile_id(profile) for profile in profiles}
    connection = sqlite3.connect(hub_core.HISTORY_DB_FILE)
    try:
        rows = connection.execute(
            "select profile_id, effective_day, plan, source from plan_changes order by profile_id, effective_day"
        ).fetchall()
    finally:
        connection.close()
    return [
        {"profileId": str(pid), "day": str(day), "plan": str(plan), "source": str(source)}
        for pid, day, plan, source in rows
        if str(pid) in allowed
    ]


def save_plan_change(pid: str, day: str, plan: str) -> None:
    """Record, by hand, the plan an account moved to on a day."""
    dt.date.fromisoformat(day)
    plan = str(plan or "").strip()[:40]
    if not plan:
        raise ValueError("Name the plan.")
    init_history_db()
    connection = sqlite3.connect(hub_core.HISTORY_DB_FILE)
    try:
        connection.execute(
            "insert or replace into plan_changes (profile_id, effective_day, plan, source, recorded_utc) "
            "values (?, ?, ?, 'manual', ?)",
            (pid, day, plan, iso_utc_now()),
        )
        connection.commit()
    finally:
        connection.close()


def remove_plan_change(pid: str, day: str) -> None:
    init_history_db()
    connection = sqlite3.connect(hub_core.HISTORY_DB_FILE)
    try:
        connection.execute("delete from plan_changes where profile_id = ? and effective_day = ?", (pid, day))
        connection.commit()
    finally:
        connection.close()


def seed_history_from_profiles(profiles: list[dict]) -> None:
    for profile in profiles:
        record_profile_history(profile, refresh_reason="seed")


def history_usage_entries(profiles: list[dict], iso_day: str | None = None) -> list[dict]:
    init_history_db()
    profiles_by_id = {profile_id(profile): profile for profile in profiles}
    allowed = set(profiles_by_id)
    query = (
        "select profile_id, profile_name, provider, bucket_day, tokens, active_minutes, "
        "message_count, source, bucket_json from usage_history"
    )
    params: list[object] = []
    if iso_day is not None:
        query += " where bucket_day = ?"
        params.append(iso_day)
    query += " order by bucket_day, profile_name, provider"
    connection = sqlite3.connect(hub_core.HISTORY_DB_FILE)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(query, params).fetchall()
    finally:
        connection.close()

    # Each refresh appends a NEW cumulative snapshot for the same day (the bucket
    # hash changes as the day's tokens grow), so a single day can have many rows.
    # Keep only the largest snapshot per (profile, day, source) — summing every
    # snapshot over-counts tokens and minutes massively (e.g. "201h active/day").
    best: dict[tuple, dict] = {}
    for row in rows:
        pid = str(row["profile_id"])
        if pid not in allowed:
            continue
        profile = profiles_by_id.get(pid) or {"id": pid, "name": row["profile_name"], "provider": row["provider"]}
        try:
            bucket = json.loads(str(row["bucket_json"] or "{}"))
        except json.JSONDecodeError:
            bucket = {}
        entry = {
            "profileId": pid,
            "profile": profile,
            "day": str(row["bucket_day"] or ""),
            "tokens": int(row["tokens"] or 0),
            "minutes": None if row["active_minutes"] is None else int(row["active_minutes"]),
            "messageCount": None if row["message_count"] is None else int(row["message_count"]),
            "source": str(row["source"] or ""),
            "bucket": bucket,
        }
        key = (pid, entry["day"], entry["source"])
        current = best.get(key)
        if current is None or entry["tokens"] >= current["tokens"]:
            best[key] = entry
    return list(best.values())


def history_limit_count() -> int:
    init_history_db()
    connection = sqlite3.connect(hub_core.HISTORY_DB_FILE)
    try:
        row = connection.execute("select count(*) from limit_history").fetchone()
        return int(row[0] if row else 0)
    finally:
        connection.close()


def history_limit_entries(
    profiles: list[dict],
    since_utc: str | None = None,
) -> list[dict]:
    """Return normalized limit snapshots for benchmark interval analysis.

    The rows contain only provider percentages, reset timestamps, and state.
    Account credentials and provider payloads never enter this table.
    """
    init_history_db()
    allowed = {profile_id(profile) for profile in profiles}
    if not allowed:
        return []
    query = (
        "select profile_id, provider, refreshed_at_utc, refresh_reason, state, "
        "short_used_percent, short_left_percent, short_reset_utc, short_label, "
        "weekly_used_percent, weekly_left_percent, weekly_reset_utc, weekly_label, "
        "weekly_estimate_utc, reset_credits_available, limit_reached_type "
        "from limit_history"
    )
    params: list[object] = []
    if since_utc:
        query += " where refreshed_at_utc >= ?"
        params.append(str(since_utc))
    query += " order by profile_id, refreshed_at_utc, id"
    connection = sqlite3.connect(hub_core.HISTORY_DB_FILE)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(query, params).fetchall()
    finally:
        connection.close()
    output: list[dict] = []
    for row in rows:
        pid = str(row["profile_id"] or "")
        if pid not in allowed:
            continue
        output.append({
            "profileId": pid,
            "provider": str(row["provider"] or ""),
            "refreshedAtUtc": str(row["refreshed_at_utc"] or ""),
            "refreshReason": str(row["refresh_reason"] or ""),
            "state": str(row["state"] or ""),
            "shortUsedPercent": row["short_used_percent"],
            "shortLeftPercent": row["short_left_percent"],
            "shortResetUtc": str(row["short_reset_utc"] or ""),
            "shortLabel": str(row["short_label"] or ""),
            "weeklyUsedPercent": row["weekly_used_percent"],
            "weeklyLeftPercent": row["weekly_left_percent"],
            "weeklyResetUtc": str(row["weekly_reset_utc"] or ""),
            "weeklyLabel": str(row["weekly_label"] or ""),
            "weeklyEstimateUtc": str(row["weekly_estimate_utc"] or ""),
            "resetCreditsAvailable": str(row["reset_credits_available"] or ""),
            "limitReachedType": str(row["limit_reached_type"] or ""),
        })
    return output
