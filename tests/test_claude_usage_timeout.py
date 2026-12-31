"""The Claude usage check has time to read a week of local sessions."""

from __future__ import annotations

import subprocess

from ai_account_hub import core as L
from ai_account_hub.engine import CLAUDE_USAGE_TIMEOUT, HubEngine


def test_usage_check_waits_longer_than_a_busy_read(monkeypatch, tmp_path) -> None:
    seen = {}

    def capture(executable, args, cwd, env=None, timeout=60):
        seen.update(args=args, timeout=timeout)
        return subprocess.CompletedProcess(args, 0, '{"result": "Current session: 10% used"}', "")

    monkeypatch.setattr(L, "run_capture", capture)
    engine = HubEngine.__new__(HubEngine)
    engine.claude_code_path = "claude"
    result = engine._run_claude_usage_probe({"provider": "claude", "workspace": str(tmp_path), "codexHome": str(tmp_path)})

    assert result["ok"] is True
    assert result["parsed"]["sessionUsedPercent"] == 10
    assert seen["args"][:2] == ["-p", "/usage"]
    # Measured at 28-34 s for 5 GB of sessions, and 59 s with other work on the disk.
    assert seen["timeout"] == CLAUDE_USAGE_TIMEOUT >= 120
