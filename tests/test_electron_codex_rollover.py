"""The Electron bridge must confirm a Codex reset the same way the Python app does.

Each bridge request loads profiles.json, refreshes, and saves only the fields that changed.
The rollover check updates its candidate record in place, so this guards against that change
being lost between the first sighting and the confirming read a minute later.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_account_hub import core as L
from ai_account_hub.core import hub_core

UTC = dt.timezone.utc
ROOT = Path(__file__).resolve().parents[1]


def _load_bridge():
    spec = importlib.util.spec_from_file_location("hub_bridge_main", ROOT / "electron" / "bridge" / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _reading(observed: dt.datetime, short_used: float) -> dict:
    return {
        "ok": True,
        "refreshedAtIso": observed.isoformat(),
        "rateLimits": {
            "planType": "plus",
            "rateLimitReachedType": None,
            "shortWindow": {"label": "5h", "usedPercent": short_used, "windowDurationMins": 300,
                            "resetsAtIso": (observed + dt.timedelta(hours=5)).isoformat()},
            "weeklyWindow": {"label": "Weekly", "usedPercent": 18, "windowDurationMins": 10080,
                             "resetsAtIso": (observed + dt.timedelta(days=6)).isoformat()},
        },
        "usage": {},
    }


class FakeEngine:
    def __init__(self, readings):
        self.readings = list(readings)

    def refresh_profile(self, row):
        result = self.readings.pop(0)
        L.set_profile_limits_from_result(row, result)
        return result

    def record_history(self, *_args, **_kwargs):
        return None


class ElectronCodexRolloverTests(unittest.TestCase):
    def setUp(self):
        self.bridge = _load_bridge()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.file = Path(self.folder.name) / "profiles.json"
        for target in (L, hub_core):
            patcher = mock.patch.object(target, "PROFILES_FILE", self.file)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.base = dt.datetime.now(UTC)
        self.file.write_text(json.dumps([{
            "id": "codex-a", "provider": "codex", "name": "Codex Test",
            "shortLimitLabel": "5h", "shortLimitUsedPercent": "100",
            "shortLimitResetUtc": (self.base + dt.timedelta(hours=2)).isoformat(),
            "weeklyLimitLabel": "Weekly", "weeklyLimitUsedPercent": "18",
            "weeklyLimitResetUtc": (self.base + dt.timedelta(days=6)).isoformat(),
        }]), encoding="utf-8")

    def refresh(self, engine):
        with mock.patch.object(self.bridge, "backend", return_value=engine):
            self.bridge.action_request({"action": "refresh", "id": "codex-a"})
        return json.loads(self.file.read_text(encoding="utf-8"))[0]

    def test_second_reading_a_minute_later_confirms_the_reset(self):
        engine = FakeEngine([_reading(self.base, 1), _reading(self.base + dt.timedelta(seconds=61), 2)])
        first = self.refresh(engine)
        self.assertEqual(first["codexLimitVerificationState"], "pending")
        self.assertEqual(first["shortLimitUsedPercent"], "100")
        self.assertEqual(first["codexRolloverCandidates"]["short"]["observations"], 1)

        second = self.refresh(engine)
        self.assertEqual(second["codexLimitVerificationState"], "")
        self.assertEqual(second["shortLimitUsedPercent"], "2")
        self.assertEqual(second["codexRolloverCandidates"], {})

    def test_reading_back_at_the_limit_keeps_the_limit(self):
        engine = FakeEngine([_reading(self.base, 1), _reading(self.base + dt.timedelta(seconds=61), 100)])
        self.refresh(engine)
        second = self.refresh(engine)
        self.assertEqual(second["codexLimitVerificationState"], "")
        self.assertEqual(second["shortLimitUsedPercent"], "100")


if __name__ == "__main__":
    unittest.main()
