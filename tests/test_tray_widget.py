"""Best Next tray widget preferences and compact layout tests."""

from __future__ import annotations

import time

from PySide6.QtWidgets import QApplication

from ai_account_hub import data
from ai_account_hub.ui.theme import ThemeManager
from ai_account_hub.ui.tray_widget import (
    BestNextTrayPopup,
    TRAY_SETTING_DEFAULTS,
    TrayWidgetSettingsDialog,
    normalize_tray_settings,
    visible_tray_profiles,
)


def _profiles() -> list[dict]:
    return [
        {
            "id": f"cursor:test-{index}",
            "name": name,
            "provider": "cursor",
            "accountPlan": "Pro",
            "weeklyLimitUsedPercent": str(10 + index * 10),
            "shortLimitUsedPercent": str(20 + index * 10),
        }
        for index, name in enumerate(("Primary", "Second", "Third", "Fourth"))
    ]


def test_tray_settings_normalize_invalid_saved_values() -> None:
    assert normalize_tray_settings(None) == TRAY_SETTING_DEFAULTS

    settings = normalize_tray_settings(
        {
            "trayWidgetWidth": "347",
            "trayNextAccounts": 99,
            "trayShowWeekly": "false",
            "trayShowSession": "yes",
            "trayShowRefresh": None,
        }
    )

    assert settings["trayWidgetWidth"] == 360
    assert settings["trayNextAccounts"] == 3
    assert settings["trayShowWeekly"] is False
    assert settings["trayShowSession"] is True
    assert settings["trayShowRefresh"] is True


def test_tray_settings_dialog_returns_selected_values_and_resets() -> None:
    app = QApplication.instance() or QApplication([])
    dialog = TrayWidgetSettingsDialog(
        {
            "trayWidgetWidth": 300,
            "trayNextAccounts": 0,
            "trayShowProviderPlan": False,
            "trayShowWeekly": False,
            "trayShowSession": True,
            "trayShowRefresh": False,
            "trayShowDashboard": False,
        }
    )
    try:
        assert dialog.values()["trayWidgetWidth"] == 300
        assert dialog.values()["trayNextAccounts"] == 0
        assert dialog.values()["trayShowWeekly"] is False

        dialog._reset_defaults()
        assert dialog.values() == TRAY_SETTING_DEFAULTS
    finally:
        dialog.close()
        app.processEvents()


def test_tray_popup_applies_compact_visibility_settings_without_stale_rows() -> None:
    app = QApplication.instance() or QApplication([])
    theme = ThemeManager(app)
    profiles = _profiles()
    popup = BestNextTrayPopup(theme)
    try:
        popup.set_profiles(profiles)
        popup.show()
        app.processEvents()
        full_height = popup.height()

        assert popup.width() == 320
        assert len(popup._next_rows) == 2
        assert not popup.weekly_label.isHidden()
        assert not popup.session_label.isHidden()

        popup.apply_settings(
            {
                "trayWidgetWidth": 300,
                "trayNextAccounts": 0,
                "trayShowProviderPlan": False,
                "trayShowWeekly": False,
                "trayShowSession": False,
                "trayShowRefresh": False,
                "trayShowDashboard": False,
            }
        )
        app.processEvents()

        assert popup.width() == 300
        assert popup.height() < full_height
        assert popup.hero_sub.isHidden()
        assert popup.weekly_label.isHidden()
        assert popup.weekly_bar.isHidden()
        assert popup.session_label.isHidden()
        assert popup.session_bar.isHidden()
        assert popup.refresh_button.isHidden()
        assert popup.footer.isHidden()
        assert popup.next_host.isHidden()
        assert popup._next_rows == []
    finally:
        popup.close()
        app.processEvents()


def test_tray_settings_survive_the_existing_settings_store() -> None:
    previous = data.load_settings()
    selected = normalize_tray_settings(
        {
            "trayWidgetWidth": 300,
            "trayNextAccounts": 1,
            "trayShowWeekly": False,
        }
    )
    try:
        data.save_settings({**previous, **selected})
        loaded = data.load_settings()
        assert {key: loaded[key] for key in selected} == selected
    finally:
        data.save_settings(previous)


def test_provider_and_account_exclusions_only_filter_the_widget() -> None:
    profiles = _profiles()
    settings = normalize_tray_settings(
        {
            "trayExcludedProviders": ["cursor"],
            "trayExcludedAccounts": ["codex:keep-out"],
        }
    )
    mixed = [
        *profiles,
        {
            "id": "codex:keep",
            "name": "Visible Codex",
            "provider": "codex",
        },
        {
            "id": "codex:keep-out",
            "name": "Hidden Codex",
            "provider": "codex",
        },
    ]

    visible = visible_tray_profiles(mixed, settings)

    assert [profile["name"] for profile in visible] == ["Visible Codex"]
    assert len(mixed) == 6


def test_settings_dialog_exposes_provider_and_individual_account_toggles() -> None:
    app = QApplication.instance() or QApplication([])
    profiles = _profiles()
    dialog = TrayWidgetSettingsDialog(
        {
            "trayExcludedProviders": ["cursor"],
            "trayExcludedAccounts": ["cursor:test-2"],
        },
        profiles,
    )
    try:
        assert set(dialog._provider_checks) == {"cursor"}
        assert not dialog._provider_checks["cursor"].isChecked()
        assert all(not checkbox.isEnabled() for checkbox in dialog._account_checks.values())
        assert not dialog._account_checks["cursor:test-2"].isChecked()

        dialog._provider_checks["cursor"].setChecked(True)
        dialog._account_checks["cursor:test-1"].setChecked(False)
        values = dialog.values()
        assert values["trayExcludedProviders"] == []
        assert values["trayExcludedAccounts"] == ["cursor:test-1", "cursor:test-2"]
    finally:
        dialog.close()
        app.processEvents()


# ---------------------------------------------------------------- tray menu


def _menu_profiles(monkeypatch) -> list[dict]:
    from ai_account_hub.ui import tray_widget

    states = {"cursor:ready": "ready", "cursor:busy": "not_ready", "cursor:inuse": "ready"}
    monkeypatch.setattr(tray_widget.data, "account_state", lambda p: states.get(p["id"], "idle"))
    monkeypatch.setattr(tray_widget.L, "ready_countdown", lambda p: "02:05:10")
    return [
        {"id": "cursor:busy", "name": "Busy", "provider": "cursor",
         "weeklyLimitUsedPercent": "90", "shortLimitUsedPercent": "100"},
        {"id": "cursor:ready", "name": "Tom & Jerry", "provider": "cursor",
         "weeklyLimitUsedPercent": "60", "shortLimitUsedPercent": "38"},
        {"id": "cursor:inuse", "name": "Work", "provider": "cursor",
         "weeklyLimitUsedPercent": "10"},
    ]


def test_tray_menu_model_lists_best_next_and_every_visible_account(monkeypatch) -> None:
    from ai_account_hub.ui.tray_widget import tray_menu_model

    profiles = _menu_profiles(monkeypatch)
    header, entries = tray_menu_model(profiles, {"cursor:inuse"}, None)
    assert header == "Best next: Tom & Jerry"
    assert [entry.pid for entry in entries] == ["cursor:ready", "cursor:inuse", "cursor:busy"]
    assert entries[0].text == "● Tom & Jerry — Ready · 5h 62% · wk 40%"
    assert entries[0].enabled
    # Unknown session quota is left out rather than invented.
    assert entries[1].text == "● Work — In use · wk 90%"
    # Not-ready accounts show the countdown and cannot be switched to.
    assert entries[2].text == "○ Busy — Not Ready 2h 05m"
    assert not entries[2].enabled

    header, entries = tray_menu_model(
        profiles, set(), {"trayExcludedAccounts": ["cursor:ready", "cursor:inuse", "cursor:busy"]}
    )
    assert header == "Best next: no visible accounts" and entries == []
    assert tray_menu_model([], set(), None) == ("Best next: no accounts yet", [])


def test_tray_menu_actions_switch_and_rebuild_only_on_change(monkeypatch) -> None:
    from PySide6.QtWidgets import QSystemTrayIcon

    from ai_account_hub.ui import tray_widget

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    theme = ThemeManager(app)
    parent = tray_widget.QWidget()
    controller = tray_widget.TrayController(parent, theme, auto_refresh=False)
    try:
        assert controller.menu is not None
        texts = [action.text() for action in controller.menu.actions()]
        assert texts[0] == "Best next: no accounts yet"
        assert "Open AI Account Hub" in texts and "Exit AI Account Hub" in texts

        profiles = _menu_profiles(monkeypatch)
        controller.set_profiles(profiles, {"cursor:inuse"})
        actions = controller.menu_account_actions
        assert actions[0].text() == "Best next: Tom && Jerry"
        assert not actions[0].isEnabled()
        assert actions[1].text().startswith("● Tom && Jerry — Ready")
        assert actions[-1].isSeparator()
        assert controller.menu.actions()[len(actions)].text() == "Open AI Account Hub"

        switched: list[str] = []
        controller.switch_requested.connect(switched.append)
        actions[1].trigger()
        assert switched == ["cursor:ready"]

        # Same data: the existing actions are kept (no rebuild).
        controller.set_profiles(profiles, {"cursor:inuse"})
        controller.tick()
        assert controller.menu_account_actions == actions
        # Changed data: rebuilt, without duplicating the static actions.
        controller.set_profiles(profiles[:1], set())
        assert controller.menu_account_actions != actions
        assert [a.text() for a in controller.menu.actions()].count("Open AI Account Hub") == 1
        assert len(controller.menu_account_actions) == 3  # header, one account, separator
    finally:
        controller.close()
        parent.deleteLater()
        app.processEvents()


def test_xwayland_popup_uses_winbar_placement(monkeypatch) -> None:
    from PySide6.QtWidgets import QSystemTrayIcon

    from ai_account_hub import platform_adapter, tray_anchor
    from ai_account_hub.ui import tray_widget

    app = QApplication.instance() or QApplication([])
    adapter = platform_adapter.current()
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(adapter, "tray_anchor_supported", lambda: True)
    queried: list[str] = []

    def fake_query(key: str = ""):
        queried.append(key)
        # Stamped at query time: building the controller can take seconds on a busy suite.
        now = int(time.time() * 1000)
        reply = (True, "HDMI-A-1", 3846, 1150, 32, 40, 2133, 0, 2133, 1200, 54, "bottom", now)
        return tray_anchor.parse_activation(reply) if key == ":1.42" else None

    monkeypatch.setattr(tray_anchor, "own_bus_name", lambda: ":1.42")
    monkeypatch.setattr(tray_anchor, "query_last_activation", fake_query)
    theme = ThemeManager(app)
    parent = tray_widget.QWidget()
    controller = tray_widget.TrayController(parent, theme, auto_refresh=False)
    try:
        placement = controller._resolve_placement(tray_anchor.FRESH_ACTIVATION_MS)
        assert placement.source == "winbar" and queried == [":1.42"]
        assert placement.position((320, 300)) == (3862 - 160, 1200 - 54 - 8 - 300)
        # No popup placement cached yet: the rail follows the last activation.
        area, corner = controller._rail_work_area()
        assert (area.x(), area.y(), area.width(), area.height()) == (2133, 0, 2133, 1146)
        controller._placement = placement
        area, corner = controller._rail_work_area()
        assert (area.x(), area.y(), area.width(), area.height()) == (2133, 0, 2133, 1146)
        assert corner == "bottom-right"

        # Our own activation missing: the latest activation of any item counts
        # only while fresh; otherwise the corner fallback is used.
        monkeypatch.setattr(tray_anchor, "own_bus_name", lambda: ":1.77")
        placement = controller._resolve_placement(tray_anchor.FRESH_ACTIVATION_MS)
        assert placement.source == "fallback"
    finally:
        controller.close()
        parent.deleteLater()
        app.processEvents()
