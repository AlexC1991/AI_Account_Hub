"""Transition and deduplication tests for native account notifications."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from ai_account_hub import data
from ai_account_hub.ui.account_notifications import (
    AccountNotificationMonitor,
    NOTIFICATION_SETTING_DEFAULTS,
    NotificationSettingsDialog,
    normalize_notification_settings,
)


def _profile(
    *,
    state: str = "ready",
    weekly_used: int = 50,
    session_used: int = 50,
) -> dict:
    return {
        "id": "codex:test",
        "name": "Codex Test",
        "provider": "codex",
        "testState": state,
        "weeklyLimitUsedPercent": str(weekly_used),
        "shortLimitUsedPercent": str(session_used),
    }


def test_low_warning_crosses_once_and_rearms_after_recovery(monkeypatch) -> None:
    monkeypatch.setattr(data, "account_state", lambda profile: profile["testState"])
    monitor = AccountNotificationMonitor({"notificationLowThreshold": 15})

    assert monitor.evaluate([_profile(session_used=80)], {"codex:test"}) == []
    first = monitor.evaluate([_profile(session_used=86)], {"codex:test"})
    assert len(first) == 1
    assert first[0].title == "5-hour limit running low"
    assert first[0].message == "14% remains in the active session."
    assert first[0].profile_id == "codex:test"
    assert first[0].provider_key == "codex"
    assert first[0].account_name == "Codex Test"
    assert first[0].value_text == "14%"
    assert first[0].percent_left == 14

    assert monitor.evaluate([_profile(session_used=90)], {"codex:test"}) == []
    assert monitor.evaluate([_profile(session_used=70)], {"codex:test"}) == []
    second = monitor.evaluate([_profile(session_used=87)], {"codex:test"})
    assert len(second) == 1


def test_switching_into_an_already_low_account_warns(monkeypatch) -> None:
    monkeypatch.setattr(data, "account_state", lambda profile: profile["testState"])
    monitor = AccountNotificationMonitor({"notificationLowThreshold": 15})
    low = _profile(session_used=92)

    assert monitor.evaluate([low], set()) == []
    events = monitor.evaluate([low], {"codex:test"})
    assert len(events) == 1
    assert events[0].kind == "warning"


def test_low_warning_copy_distinguishes_weekly_and_both_windows(monkeypatch) -> None:
    monkeypatch.setattr(data, "account_state", lambda profile: profile["testState"])

    weekly_monitor = AccountNotificationMonitor({"notificationLowThreshold": 15})
    weekly_monitor.evaluate([_profile(weekly_used=80, session_used=40)], {"codex:test"})
    weekly = weekly_monitor.evaluate(
        [_profile(weekly_used=87, session_used=40)],
        {"codex:test"},
    )
    assert weekly[0].title == "Weekly usage running low"
    assert weekly[0].message == "13% remains in this weekly window."

    both_monitor = AccountNotificationMonitor({"notificationLowThreshold": 15})
    both_monitor.evaluate([_profile(weekly_used=80, session_used=80)], {"codex:test"})
    both = both_monitor.evaluate(
        [_profile(weekly_used=88, session_used=90)],
        {"codex:test"},
    )
    assert both[0].title == "Account nearly exhausted"
    assert both[0].message == "Both usage windows are below the warning threshold."


def test_reset_and_ready_transition_are_combined_for_any_account(monkeypatch) -> None:
    monkeypatch.setattr(data, "account_state", lambda profile: profile["testState"])
    monitor = AccountNotificationMonitor()

    monitor.evaluate(
        [_profile(state="not_ready", weekly_used=100, session_used=100)],
        set(),
    )
    events = monitor.evaluate(
        [_profile(state="ready", weekly_used=5, session_used=0)],
        set(),
    )

    assert len(events) == 1
    assert events[0].title == "Account ready again"
    assert events[0].kind == "success"
    assert events[0].value_text == "100%"
    assert events[0].percent_left == 100
    assert "5-hour usage is back to 100% left" in events[0].message
    assert "weekly usage is back to 95% left" in events[0].message


def _titles(events) -> list[str]:
    return [event.title for event in events]


def test_reset_gives_one_card_once_a_reading_shows_usage_is_back(monkeypatch) -> None:
    monkeypatch.setattr(data, "account_state", lambda profile: profile["testState"])
    monitor = AccountNotificationMonitor()
    active = {"codex:test"}

    monitor.evaluate([_profile(state="not_ready", session_used=100)], active)
    # The reset time passed, but the provider still answers with the old reading.
    assert monitor.evaluate([_profile(state="ready", session_used=100)], active) == []
    assert monitor.evaluate([_profile(state="checking", session_used=100)], active) == []
    events = monitor.evaluate([_profile(state="ready", session_used=15)], active)
    assert _titles(events) == ["Account ready again"]
    assert events[0].value_text == "85%"
    assert monitor.evaluate([_profile(state="ready", session_used=15)], active) == []


def test_five_hour_reset_is_quiet_while_weekly_is_used_up(monkeypatch) -> None:
    monkeypatch.setattr(data, "account_state", lambda profile: profile["testState"])
    monitor = AccountNotificationMonitor()
    active = {"codex:test"}

    monitor.evaluate([_profile(state="not_ready", session_used=90, weekly_used=100)], active)
    assert (
        monitor.evaluate([_profile(state="not_ready", session_used=0, weekly_used=100)], active)
        == []
    )
    events = monitor.evaluate([_profile(state="ready", session_used=0, weekly_used=0)], active)
    assert _titles(events) == ["Account ready again"]


def test_held_account_that_is_still_limited_gives_no_card(monkeypatch) -> None:
    monkeypatch.setattr(data, "account_state", lambda profile: profile["testState"])
    monitor = AccountNotificationMonitor()
    active = {"codex:test"}

    monitor.evaluate([_profile(state="not_ready", session_used=100)], active)
    assert monitor.evaluate([_profile(state="ready", session_used=100)], active) == []
    assert monitor.evaluate([_profile(state="not_ready", session_used=100)], active) == []


def test_active_ready_to_not_ready_transition_warns_once(monkeypatch) -> None:
    monkeypatch.setattr(data, "account_state", lambda profile: profile["testState"])
    monitor = AccountNotificationMonitor()
    monitor.evaluate([_profile(state="ready")], {"codex:test"})

    events = monitor.evaluate(
        [_profile(state="not_ready", session_used=100)],
        {"codex:test"},
    )
    assert len(events) == 1
    assert events[0].title == "Active account limit reached"
    assert events[0].kind == "danger"
    assert events[0].value_text == "0%"
    assert monitor.evaluate(
        [_profile(state="not_ready", session_used=100)],
        {"codex:test"},
    ) == []


def test_failed_check_is_not_a_reading(monkeypatch) -> None:
    monkeypatch.setattr(data, "account_state", lambda profile: profile["testState"])
    active = {"codex:test"}

    def titles(*steps, start_active=active):
        monitor = AccountNotificationMonitor()
        monitor.evaluate([_profile(**steps[0])], start_active)
        return [
            event.title
            for step in steps[1:]
            for event in monitor.evaluate([_profile(**step)], active)
        ]

    # A limit reached around a failed check still has its card.
    assert titles(
        {"session_used": 80},
        {"state": "error", "session_used": 80},
        {"state": "not_ready", "session_used": 100},
    ) == ["Active account limit reached"]
    assert titles(
        {"state": "not_ready", "session_used": 100},
        {"state": "error", "session_used": 100},
        {"session_used": 2},
    ) == ["Account ready again"]
    # So does switching to a low account.
    assert titles(
        {"session_used": 92},
        {"state": "error", "session_used": 92},
        {"session_used": 92},
        start_active=set(),
    ) == ["5-hour limit running low"]
    # Used up all week with a check failing now and then: nothing to report.
    out = {"state": "not_ready", "session_used": 0, "weekly_used": 100}
    assert titles(out, *[{**out, "state": "error"}, out] * 4) == []


def test_notification_settings_dialog_and_normalization() -> None:
    assert normalize_notification_settings(None) == NOTIFICATION_SETTING_DEFAULTS
    app = QApplication.instance() or QApplication([])
    dialog = NotificationSettingsDialog(
        {
            "notificationsEnabled": False,
            "notificationLowThreshold": 19,
            "notificationReadyEnabled": False,
        }
    )
    try:
        values = dialog.values()
        assert values["notificationsEnabled"] is False
        assert values["notificationLowThreshold"] == 20
        assert values["notificationReadyEnabled"] is False
        assert not dialog.threshold.isEnabled()

        dialog._reset_defaults()
        assert dialog.values() == NOTIFICATION_SETTING_DEFAULTS
    finally:
        dialog.close()
        app.processEvents()
