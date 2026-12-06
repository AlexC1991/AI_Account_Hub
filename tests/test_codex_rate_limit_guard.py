"""Regression tests for Codex rollover verification across app-server runs."""

from __future__ import annotations

import datetime as dt

from ai_account_hub import core as L
from ai_account_hub import data
from ai_account_hub.ui.main_window import MainWindow
from ai_account_hub.ui.screens.accounts_screen.actions import _ActionsMixin
from ai_account_hub.ui.screens.accounts_screen.workers import RefreshWorker
from ai_account_hub.ui.screens.accounts_screen.workers import _guard_log_message


UTC = dt.timezone.utc


def _at(base: dt.datetime, *, minutes: float = 0, hours: float = 0) -> str:
    return (base + dt.timedelta(minutes=minutes, hours=hours)).isoformat()


def _profile(base: dt.datetime, *, reset_hours: float = 2) -> dict:
    return {
        "provider": "codex",
        "name": "Test Codex",
        "limitReachedType": "rate_limit_reached",
        "shortLimitLabel": "5h",
        "shortLimitUsedPercent": "100",
        "shortLimitResetUtc": _at(base, hours=reset_hours),
        "weeklyLimitLabel": "Weekly",
        "weeklyLimitUsedPercent": "18",
        "weeklyLimitResetUtc": _at(base, hours=120),
        "weeklyResetEstimateUtc": _at(base, hours=120),
        "weeklyResetEstimateSource": "api",
    }


def _result(
    observed_at: dt.datetime,
    *,
    short_used: float | None = 1,
    short_reset: str | None = None,
    weekly_used: float | None = 18,
    weekly_reset: str | None = None,
    reset_outcome: str | None = None,
    clean: bool = True,
) -> dict:
    short_window = None if short_used is None else {
        "label": "5h",
        "usedPercent": short_used,
        "windowDurationMins": 300,
        "resetsAtIso": short_reset or _at(observed_at, hours=5),
    }
    weekly_window = None if weekly_used is None else {
        "label": "Weekly",
        "usedPercent": weekly_used,
        "windowDurationMins": 10080,
        "resetsAtIso": weekly_reset or _at(observed_at, hours=168),
    }
    return {
        "ok": True,
        "refreshedAtIso": observed_at.isoformat(),
        "resetOutcome": reset_outcome,
        "rateLimitDiagnostics": {
            "sampleCount": 5,
            "usableSamples": 5,
            "blockedSamples": 0 if clean else 2,
            "selectedBlocked": False,
            "disagreement": not clean,
        },
        "rateLimits": {
            "planType": "plus",
            "rateLimitReachedType": None,
            "shortWindow": short_window,
            "weeklyWindow": weekly_window,
        },
        "usage": {},
    }


def test_first_suspicious_ready_snapshot_enters_checking_and_preserves_limits() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    previous_reset = profile["shortLimitResetUtc"]
    result = _result(base)

    L.set_profile_limits_from_result(profile, result)

    assert profile["limitReachedType"] == "rate_limit_reached"
    assert profile["shortLimitUsedPercent"] == "100"
    assert profile["shortLimitResetUtc"] == previous_reset
    assert profile["codexLimitVerificationState"] == "pending"
    assert result["rateLimitGuard"]["preservedWindows"] == ["short"]
    assert _guard_log_message(profile, result).startswith("Ignored an unconfirmed")


def test_stable_reset_anchor_confirms_after_three_clean_observations() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    stable_reset = _at(base, hours=5)

    for minutes in (0, 4, 9):
        L.set_profile_limits_from_result(
            profile,
            _result(base + dt.timedelta(minutes=minutes), short_reset=stable_reset),
        )

    assert profile["shortLimitUsedPercent"] == "1"
    assert profile["limitReachedType"] == ""
    assert profile["codexLimitVerificationState"] == ""
    assert profile["codexRolloverCandidates"] == {}


def test_stable_anchor_with_advancing_usage_confirms_early() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    stable_reset = _at(base, hours=5)

    L.set_profile_limits_from_result(profile, _result(base, short_used=0, short_reset=stable_reset))
    L.set_profile_limits_from_result(
        profile,
        _result(base + dt.timedelta(minutes=3), short_used=2, short_reset=stable_reset),
    )

    assert profile["shortLimitUsedPercent"] == "2"
    assert profile["codexLimitVerificationState"] == ""


def test_second_codex_report_accepts_moving_reset_anchor() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    profile["shortLimitUsedPercent"] = "10"
    profile["weeklyLimitUsedPercent"] = "100"
    profile["weeklyLimitResetUtc"] = _at(base, hours=120)

    for minutes in (0, 1):
        observed = base + dt.timedelta(minutes=minutes)
        L.set_profile_limits_from_result(
            profile,
            _result(observed, short_used=10, weekly_used=0, weekly_reset=_at(observed, hours=168)),
        )

    assert profile["weeklyLimitUsedPercent"] == "0"
    assert profile["codexLimitVerificationState"] == ""
    assert profile["codexRolloverCandidates"] == {}


def test_second_codex_report_keeps_usage_accumulated_after_reset() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    profile["shortLimitUsedPercent"] = "10"
    profile["weeklyLimitUsedPercent"] = "100"

    L.set_profile_limits_from_result(
        profile,
        _result(base, short_used=10, weekly_used=0, weekly_reset=_at(base, hours=168)),
    )
    observed = base + dt.timedelta(minutes=1)
    L.set_profile_limits_from_result(
        profile,
        _result(observed, short_used=10, weekly_used=4, weekly_reset=_at(observed, hours=168)),
    )

    assert profile["weeklyLimitUsedPercent"] == "4"
    assert profile["codexLimitVerificationState"] == ""
    assert profile["codexRolloverCandidates"] == {}


def test_second_successful_provider_report_is_authoritative() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    stable_reset = _at(base, hours=5)

    L.set_profile_limits_from_result(profile, _result(base, short_reset=stable_reset))
    L.set_profile_limits_from_result(profile, _result(base + dt.timedelta(minutes=1), short_reset=stable_reset, clean=False))

    assert profile["shortLimitUsedPercent"] == "1"
    assert profile["codexLimitVerificationState"] == ""


def test_provider_blocked_reading_cancels_pending_verification() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    L.set_profile_limits_from_result(profile, _result(base))
    blocked = _result(base + dt.timedelta(minutes=2), short_used=100)
    blocked["rateLimits"]["rateLimitReachedType"] = "rate_limit_reached"

    L.set_profile_limits_from_result(profile, blocked)

    assert profile["shortLimitUsedPercent"] == "100"
    assert profile["codexLimitVerificationState"] == ""
    assert profile["codexRolloverCandidates"] == {}


def test_elapsed_reset_accepts_new_snapshot_without_verification() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base, reset_hours=-0.1)

    L.set_profile_limits_from_result(profile, _result(base))

    assert profile["shortLimitUsedPercent"] == "1"
    assert profile["codexLimitVerificationState"] == ""


def test_reset_credit_bypasses_verification() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)

    L.set_profile_limits_from_result(profile, _result(base, reset_outcome="reset"))

    assert profile["shortLimitUsedPercent"] == "1"
    assert profile["lastResetOutcome"] == "reset"
    assert profile["codexLimitVerificationState"] == ""


def test_old_duplicate_weekly_short_slot_is_cleared_not_guarded() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    profile["shortLimitLabel"] = "Weekly"
    profile["shortLimitUsedPercent"] = "100"
    profile["shortLimitResetUtc"] = profile["weeklyLimitResetUtc"]
    profile["weeklyLimitUsedPercent"] = "100"
    result = _result(base, short_used=None, weekly_used=0)

    L.set_profile_limits_from_result(profile, result)

    assert profile["shortLimitLabel"] == "5h"
    assert profile["shortLimitUsedPercent"] == ""
    assert profile["shortLimitResetUtc"] == ""
    assert result["rateLimitGuard"]["preservedWindows"] == ["weekly"]


def test_pending_rollover_poll_due_uses_persisted_schedule() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    L.set_profile_limits_from_result(profile, _result(base))

    assert not L.codex_rollover_poll_due(profile, base + dt.timedelta(seconds=59))
    assert L.codex_rollover_poll_due(profile, base + dt.timedelta(seconds=60))


def test_failed_pending_poll_is_deferred_instead_of_hot_looping() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    L.set_profile_limits_from_result(profile, _result(base))

    L.set_profile_limits_from_result(profile, {"ok": False, "error": "probe failed"})

    due = L.parse_iso_datetime(profile["codexRolloverPollDueUtc"])
    assert due is not None
    assert due > dt.datetime.now(UTC) + dt.timedelta(seconds=50)


def test_rollover_verification_poll_runs_when_auto_refresh_is_off() -> None:
    class Accounts:
        def __init__(self) -> None:
            self.polls = 0

        def tick(self) -> None:
            pass

        def refresh_due_rollovers(self) -> bool:
            self.polls += 1
            return True

    class Window:
        def __init__(self) -> None:
            self.accounts = Accounts()
            self._tray_controller = None
            self._auto_on = False

        def _community_upload_due(self) -> bool:
            return False

    window = Window()
    MainWindow._tick(window)

    assert window.accounts.polls == 1


def test_non_exhausted_usage_recalculation_is_accepted_immediately() -> None:
    base = dt.datetime.now(UTC)
    profile = _profile(base)
    profile["limitReachedType"] = ""
    profile["shortLimitUsedPercent"] = "73"

    result = _result(base)
    L.set_profile_limits_from_result(profile, result)

    assert profile["shortLimitUsedPercent"] == "1"
    assert "rateLimitGuard" not in result


def test_subset_refresh_worker_never_saves_subset_as_profile_file(monkeypatch) -> None:
    profile = {"id": "one", "name": "One"}
    monkeypatch.setattr(data, "refresh_one", lambda _profile, reason: {"ok": True})
    monkeypatch.setattr(data, "profile_id", lambda item: str(item["id"]))
    monkeypatch.setattr(
        data,
        "save_profiles",
        lambda _profiles: (_ for _ in ()).throw(AssertionError("worker saved subset")),
    )

    RefreshWorker([profile], reason="manual").run()


def test_refresh_completion_persists_full_screen_collection(monkeypatch) -> None:
    saved: list[list[dict]] = []

    class _Emitter:
        def emit(self, *_args) -> None:
            pass

    class _Screen(_ActionsMixin):
        def __init__(self) -> None:
            self._profiles = [{"id": "one"}, {"id": "two"}]
            self.refreshing = _Emitter()
            self.profiles_changed = _Emitter()

        def _append_log(self, _line: str) -> None:
            pass

        def refresh(self) -> None:
            pass

    monkeypatch.setattr(data, "save_profiles", lambda profiles: saved.append(list(profiles)))

    _Screen()._on_refresh_done()

    assert [[item["id"] for item in profiles] for profiles in saved] == [["one", "two"]]
