"""One Statistics snapshot for both windows: the Codex/Claude analytics plus Grok Build and
Antigravity work in the same shape, with each turn's behaviour fields."""
from __future__ import annotations

from ai_account_hub.core.benchmark_analytics import DEFAULT_HISTORY_DAYS

from .behaviour import behaviour_fields, demo_behaviour
from .provider_analytics import demo_snapshot, provider_snapshot


def with_provider_work(snapshot: dict, profiles: list[dict], days: int = DEFAULT_HISTORY_DAYS,
                       demo: bool = False) -> dict:
    """Add Grok Build and Antigravity rows and tasks, then mark sessions, context fill and redone turns."""
    extra = demo_snapshot(profiles, days) if demo else provider_snapshot(profiles, days)
    merged = {**snapshot,
              "modelUsageRows": [*snapshot.get("modelUsageRows", []), *extra["modelUsageRows"]],
              "tasks": [*snapshot.get("tasks", []), *extra["tasks"]],
              "limitSegments": [*snapshot.get("limitSegments", []), *extra["limitSegments"]]}
    if demo:
        demo_behaviour(merged["tasks"])
    behaviour_fields(merged["tasks"])
    return merged
