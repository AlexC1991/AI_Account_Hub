"""Node-level contract tests for Codex rate-limit window normalization."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NORMALIZER = ROOT / "scripts" / "codex-rate-limit-normalizer.mjs"


def _normalize(snapshot: dict) -> dict:
    script = (
        "import { normalizeRateLimits } from " + json.dumps(NORMALIZER.as_uri()) + ";"
        "const input = JSON.parse(process.argv[1]);"
        "console.log(JSON.stringify(normalizeRateLimits(input)));"
    )
    process = subprocess.run(
        ["node", "--input-type=module", "-e", script, json.dumps(snapshot)],
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    return json.loads(process.stdout)


def _window(duration: int | None, used: float) -> dict:
    return {
        "windowDurationMins": duration,
        "usedPercent": used,
        "resetsAt": 1_800_000_000,
    }


def test_lone_weekly_window_is_not_duplicated_into_short_slot() -> None:
    value = _normalize({"rateLimits": {"primary": _window(10080, 7)}})

    assert value["shortWindow"] is None
    assert value["weeklyWindow"]["usedPercent"] == 7


def test_five_hour_and_weekly_windows_are_mapped_by_duration() -> None:
    value = _normalize({
        "rateLimits": {
            "primary": _window(10080, 30),
            "secondary": _window(300, 40),
        }
    })

    assert value["shortWindow"]["usedPercent"] == 40
    assert value["weeklyWindow"]["usedPercent"] == 30


def test_durationless_legacy_windows_preserve_order_without_duplication() -> None:
    value = _normalize({
        "rateLimits": {
            "primary": _window(None, 10),
            "secondary": _window(None, 20),
        }
    })

    assert value["shortWindow"]["usedPercent"] == 10
    assert value["weeklyWindow"]["usedPercent"] == 20
