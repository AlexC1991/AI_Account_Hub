"""Compact Best Next popup shown from the AI Account Hub system tray."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from ai_account_hub import core as L
from ai_account_hub import data
from ai_account_hub import platform_adapter
from ai_account_hub import tray_anchor
from ai_account_hub.ui.account_notifications import AccountNotification
from ai_account_hub.ui.signal_rail import SignalRailManager, _corner_point
from ai_account_hub.ui.tokens import severity_color
from ai_account_hub.ui.widgets import (
    Avatar,
    ElidedLabel,
    NetworkLogo,
    SeverityBar,
    StatusPill,
    make_button,
    network_icon,
)


TRAY_SETTING_DEFAULTS = {
    "trayWidgetWidth": 320,
    "trayShowWeekly": True,
    "trayShowSession": True,
    "trayShowProviderPlan": True,
    "trayShowRefresh": True,
    "trayShowDashboard": True,
    "trayNextAccounts": 2,
    "trayExcludedProviders": [],
    "trayExcludedAccounts": [],
}
TRAY_WIDGET_WIDTHS = (300, 320, 360)
# A tray click that arrives right after the flyout closed because it lost
# focus is the same click that took the focus away: treat it as "close".
_REOPEN_GRACE_S = 0.6
# The context menu is itself a tray activation; allow the time it takes to
# pick "Show Best Next" before falling back to the corner.
_MENU_ACTIVATION_MAX_AGE_MS = 30000

_logger = logging.getLogger(__name__)


def _setting_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def normalize_tray_settings(raw: dict | None) -> dict:
    """Return a complete, bounded set of widget preferences."""

    source = raw if isinstance(raw, dict) else {}
    settings = dict(TRAY_SETTING_DEFAULTS)
    try:
        requested_width = int(source.get("trayWidgetWidth", settings["trayWidgetWidth"]))
    except (TypeError, ValueError):
        requested_width = settings["trayWidgetWidth"]
    settings["trayWidgetWidth"] = min(
        TRAY_WIDGET_WIDTHS,
        key=lambda width: abs(width - requested_width),
    )

    for key in (
        "trayShowWeekly",
        "trayShowSession",
        "trayShowProviderPlan",
        "trayShowRefresh",
        "trayShowDashboard",
    ):
        settings[key] = _setting_bool(source.get(key), settings[key])

    try:
        next_accounts = int(source.get("trayNextAccounts", settings["trayNextAccounts"]))
    except (TypeError, ValueError):
        next_accounts = settings["trayNextAccounts"]
    settings["trayNextAccounts"] = max(0, min(3, next_accounts))

    def normalized_list(key: str, *, lower: bool = False) -> list[str]:
        value = source.get(key, [])
        items = value if isinstance(value, (list, tuple, set)) else [value]
        cleaned = {
            (str(item).strip().lower() if lower else str(item).strip())
            for item in items
            if str(item).strip()
        }
        return sorted(cleaned, key=str.lower)

    settings["trayExcludedProviders"] = normalized_list(
        "trayExcludedProviders",
        lower=True,
    )
    settings["trayExcludedAccounts"] = normalized_list("trayExcludedAccounts")
    return settings


def visible_tray_profiles(profiles: list[dict], settings: dict | None) -> list[dict]:
    """Filter only the tray popup; dashboard profiles remain untouched."""

    normalized = normalize_tray_settings(settings)
    excluded_providers = set(normalized["trayExcludedProviders"])
    excluded_accounts = set(normalized["trayExcludedAccounts"])
    return [
        profile
        for profile in profiles
        if isinstance(profile, dict)
        and data.provider_key(profile).lower() not in excluded_providers
        and data.profile_id(profile) not in excluded_accounts
    ]


class TrayWidgetSettingsDialog(QDialog):
    """Small preferences dialog for the information shown in Best Next."""

    def __init__(
        self,
        settings: dict | None = None,
        profiles: list[dict] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._profiles = [profile for profile in (profiles or []) if isinstance(profile, dict)]
        self._provider_checks: dict[str, QCheckBox] = {}
        self._account_checks: dict[str, QCheckBox] = {}
        self.setObjectName("traySettingsDialog")
        self.setWindowTitle("Widget settings")
        self.setModal(True)
        self.setMinimumWidth(380)
        self._build()
        self._set_values(normalize_tray_settings(settings))

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)

        title = QLabel("Best Next widget")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        note = QLabel("Choose the size and account details shown when the tray widget opens.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)

        form = QFormLayout()
        form.setContentsMargins(0, 2, 0, 0)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        self.width_combo = QComboBox()
        self.width_combo.addItem("Compact (300 px)", 300)
        self.width_combo.addItem("Balanced (320 px)", 320)
        self.width_combo.addItem("Comfortable (360 px)", 360)
        form.addRow("Popup width", self.width_combo)

        self.next_combo = QComboBox()
        self.next_combo.addItem("Hidden", 0)
        self.next_combo.addItem("1 account", 1)
        self.next_combo.addItem("2 accounts", 2)
        self.next_combo.addItem("3 accounts", 3)
        form.addRow("Next options", self.next_combo)
        layout.addLayout(form)

        self.provider_plan = QCheckBox("Show provider and plan")
        self.weekly = QCheckBox("Show weekly limit")
        self.session = QCheckBox("Show 5-hour limit")
        self.refresh = QCheckBox("Show Refresh button")
        self.dashboard = QCheckBox("Show Open dashboard button")
        for checkbox in (
            self.provider_plan,
            self.weekly,
            self.session,
            self.refresh,
            self.dashboard,
        ):
            layout.addWidget(checkbox)

        visibility_title = QLabel("VISIBLE IN BEST NEXT")
        visibility_title.setObjectName("sectionLabel")
        layout.addWidget(visibility_title)
        visibility_note = QLabel(
            "Hide a provider or individual account from this widget only."
        )
        visibility_note.setObjectName("faint")
        layout.addWidget(visibility_note)

        self.visibility_scroll = QScrollArea()
        self.visibility_scroll.setObjectName("trayVisibilityScroll")
        self.visibility_scroll.setWidgetResizable(True)
        self.visibility_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.visibility_scroll.setFixedHeight(170)
        visibility_host = QWidget()
        visibility_host.setObjectName("trayVisibilityHost")
        visibility_layout = QVBoxLayout(visibility_host)
        visibility_layout.setContentsMargins(10, 8, 10, 8)
        visibility_layout.setSpacing(5)
        self._build_visibility_controls(visibility_layout)
        visibility_layout.addStretch(1)
        self.visibility_scroll.setWidget(visibility_host)
        layout.addWidget(self.visibility_scroll)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        reset = make_button("Reset defaults", "ghost")
        reset.clicked.connect(self._reset_defaults)
        cancel = make_button("Cancel", "ghost")
        cancel.clicked.connect(self.reject)
        save = make_button("Save", "primary")
        save.clicked.connect(self.accept)
        actions.addWidget(reset)
        actions.addStretch(1)
        actions.addWidget(cancel)
        actions.addWidget(save)
        layout.addLayout(actions)

    def _build_visibility_controls(self, layout: QVBoxLayout) -> None:
        grouped: dict[str, list[dict]] = {}
        for profile in sorted(
            self._profiles,
            key=lambda item: (
                data.provider_label(item).lower(),
                str(item.get("name") or "").lower(),
            ),
        ):
            grouped.setdefault(data.provider_key(profile).lower(), []).append(profile)

        if not grouped:
            empty = QLabel("No accounts have been added yet.")
            empty.setObjectName("muted")
            layout.addWidget(empty)
            return

        for provider, accounts in grouped.items():
            provider_check = QCheckBox(
                f"{data.provider_label(accounts[0])} ({len(accounts)})"
            )
            provider_check.setProperty("visibilityProvider", "true")
            provider_check.toggled.connect(
                lambda checked, key=provider: self._set_provider_children_enabled(
                    key,
                    checked,
                )
            )
            self._provider_checks[provider] = provider_check
            layout.addWidget(provider_check)

            for profile in accounts:
                pid = data.profile_id(profile)
                account_check = QCheckBox(str(profile.get("name") or "Account"))
                account_check.setProperty("visibilityAccount", "true")
                account_check.setContentsMargins(18, 0, 0, 0)
                account_check.setToolTip(
                    f"{data.provider_label(profile)} | {data.account_plan(profile)}"
                )
                self._account_checks[pid] = account_check
                layout.addWidget(account_check)

    def _set_provider_children_enabled(self, provider: str, enabled: bool) -> None:
        for profile in self._profiles:
            if data.provider_key(profile).lower() == provider:
                checkbox = self._account_checks.get(data.profile_id(profile))
                if checkbox is not None:
                    checkbox.setEnabled(enabled)

    def _set_values(self, settings: dict) -> None:
        width_index = self.width_combo.findData(settings["trayWidgetWidth"])
        self.width_combo.setCurrentIndex(max(0, width_index))
        next_index = self.next_combo.findData(settings["trayNextAccounts"])
        self.next_combo.setCurrentIndex(max(0, next_index))
        self.provider_plan.setChecked(settings["trayShowProviderPlan"])
        self.weekly.setChecked(settings["trayShowWeekly"])
        self.session.setChecked(settings["trayShowSession"])
        self.refresh.setChecked(settings["trayShowRefresh"])
        self.dashboard.setChecked(settings["trayShowDashboard"])
        excluded_providers = set(settings["trayExcludedProviders"])
        excluded_accounts = set(settings["trayExcludedAccounts"])
        for provider, checkbox in self._provider_checks.items():
            checkbox.blockSignals(True)
            checkbox.setChecked(provider not in excluded_providers)
            checkbox.blockSignals(False)
            self._set_provider_children_enabled(provider, checkbox.isChecked())
        for pid, checkbox in self._account_checks.items():
            checkbox.setChecked(pid not in excluded_accounts)

    def _reset_defaults(self) -> None:
        self._set_values(dict(TRAY_SETTING_DEFAULTS))

    def values(self) -> dict:
        return normalize_tray_settings(
            {
                "trayWidgetWidth": self.width_combo.currentData(),
                "trayNextAccounts": self.next_combo.currentData(),
                "trayShowProviderPlan": self.provider_plan.isChecked(),
                "trayShowWeekly": self.weekly.isChecked(),
                "trayShowSession": self.session.isChecked(),
                "trayShowRefresh": self.refresh.isChecked(),
                "trayShowDashboard": self.dashboard.isChecked(),
                "trayExcludedProviders": [
                    provider
                    for provider, checkbox in self._provider_checks.items()
                    if not checkbox.isChecked()
                ],
                "trayExcludedAccounts": [
                    pid
                    for pid, checkbox in self._account_checks.items()
                    if not checkbox.isChecked()
                ],
            }
        )


def remaining_capacity(profile: dict) -> tuple[float | None, float | None, float]:
    """Return weekly, session and conservative usable capacity percentages."""

    weekly = data.percent_left(profile.get("weeklyLimitUsedPercent"))
    session = data.percent_left(profile.get("shortLimitUsedPercent"))
    known = [value for value in (weekly, session) if value is not None]
    if len(known) == 2:
        usable = min(known)
    elif known:
        usable = known[0]
    else:
        # Providers such as Cursor expose readiness but no comparable quota.
        # Keep them behind measured ready accounts without inventing a value.
        usable = -1.0
    return weekly, session, usable


def _in_use_set(value: str | set[str] | None) -> set[str]:
    if isinstance(value, set):
        return {str(item) for item in value if str(item)}
    return {str(value)} if value else set()


def rank_profiles(profiles: list[dict], in_use_id: str | set[str] = "") -> list[dict]:
    """Rank usable accounts first, then choose the healthiest remaining quota."""

    state_rank = {"ready": 5, "idle": 4, "checking": 3, "not_ready": 2, "login": 1, "error": 0}
    in_use_ids = _in_use_set(in_use_id)
    ordered = sorted(
        (profile for profile in profiles if isinstance(profile, dict)),
        key=lambda profile: str(profile.get("name") or "").lower(),
    )

    def score(profile: dict) -> tuple[int, int, float, float, float]:
        state = data.account_state(profile)
        weekly, session, usable = remaining_capacity(profile)
        available_next = int(state == "ready" and data.profile_id(profile) not in in_use_ids)
        return (
            state_rank.get(state, -1),
            available_next,
            usable,
            weekly if weekly is not None else -1.0,
            session if session is not None else -1.0,
        )

    return sorted(ordered, key=score, reverse=True)


def _status(profile: dict, in_use_id: str | set[str]) -> tuple[str, str]:
    state = data.account_state(profile)
    if state == "ready" and data.profile_id(profile) in _in_use_set(in_use_id):
        return "In use", "inuse"
    label = L.status_label(state)
    if state == "not_ready":
        countdown = _compact_countdown(L.ready_countdown(profile))
        if countdown:
            label = f"{label} {countdown}"
    return label, data.STATE_PILL.get(state, "idle")


def _compact_countdown(value: str) -> str:
    text = str(value or "").strip()
    parts = text.split(":")
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        hours, minutes = int(parts[0]), int(parts[1])
        return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"
    return text


def _left_text(value: float | None) -> str:
    return "Not exposed" if value is None else f"{value:.0f}%"


@dataclass(frozen=True)
class TrayMenuEntry:
    """One account line of the tray context menu."""

    pid: str
    text: str
    enabled: bool


def _menu_escape(text: str) -> str:
    # QAction treats "&" as a mnemonic marker.
    return str(text).replace("&", "&&")


def tray_menu_entry_text(profile: dict, in_use_id: str | set[str] = "") -> str:
    """``● Name — Ready · 5h 62% · wk 40%`` or ``○ Name — Not Ready 2h 05m``."""

    state = data.account_state(profile)
    status_text, _kind = _status(profile, in_use_id)
    usable = state == "ready"
    parts = [status_text]
    if usable:
        weekly, session, _usable = remaining_capacity(profile)
        if session is not None:
            parts.append(f"5h {session:.0f}%")
        if weekly is not None:
            parts.append(f"wk {weekly:.0f}%")
    name = str(profile.get("name") or "Account")
    dot = "●" if usable else "○"
    return f"{dot} {name} — " + " · ".join(parts)


def tray_menu_model(
    profiles: list[dict],
    in_use_id: str | set[str] = "",
    settings: dict | None = None,
) -> tuple[str, list[TrayMenuEntry]]:
    """Header line and per-account entries, in Best Next order.

    Uses the same visibility filter and ranking as the Best Next popup, so the
    menu stays useful when no popup can be shown.
    """

    visible = visible_tray_profiles(profiles, settings)
    ranked = rank_profiles(visible, in_use_id)
    if ranked:
        header = f"Best next: {ranked[0].get('name') or 'Account'}"
    elif profiles:
        header = "Best next: no visible accounts"
    else:
        header = "Best next: no accounts yet"
    entries = [
        TrayMenuEntry(
            data.profile_id(profile),
            tray_menu_entry_text(profile, in_use_id),
            data.account_state(profile) == "ready",
        )
        for profile in ranked
    ]
    return header, entries


class _TrayAccountRow(QPushButton):
    selected = Signal(str)

    def __init__(
        self,
        profile: dict,
        in_use_id: str | set[str],
        show_details: bool = True,
    ) -> None:
        super().__init__()
        self.profile = profile
        self.pid = data.profile_id(profile)
        self.setObjectName("trayAccountRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(46 if show_details else 38)

        row = QHBoxLayout(self)
        row.setContentsMargins(9, 4, 9, 4)
        row.setSpacing(8)

        row.addWidget(
            Avatar(
                data.provider_color(profile),
                data.provider_monogram(profile),
                size=26,
                radius=7,
                icon_path=data.provider_icon_path(profile),
            )
        )

        copy = QVBoxLayout()
        copy.setSpacing(1)
        name = ElidedLabel(str(profile.get("name") or "Account"))
        name.setObjectName("trayAccountName")
        copy.addWidget(name)
        if show_details:
            weekly, session, _usable = remaining_capacity(profile)
            if weekly is None and session is None:
                detail = f"{data.provider_label(profile)} | {data.account_plan(profile)}"
            else:
                detail = f"Week {_left_text(weekly)} | Session {_left_text(session)}"
            sub = ElidedLabel(detail)
            sub.setObjectName("faint")
            copy.addWidget(sub)
        row.addLayout(copy, 1)

        status_text, status_kind = _status(profile, in_use_id)
        pill = StatusPill(status_text, status_kind)
        pill.setMaximumWidth(112)
        row.addWidget(pill, 0, Qt.AlignVCenter)
        self.clicked.connect(lambda _checked=False: self.selected.emit(self.pid))


class BestNextTrayPopup(QWidget):
    """Small theme-aware account chooser anchored to the Windows tray."""

    refresh_requested = Signal()
    dashboard_requested = Signal()
    switch_requested = Signal(str)

    def __init__(self, theme_manager, settings: dict | None = None) -> None:
        # Qt.Popup needs a mapped transient parent and a triggering input
        # event on Wayland; opened from a StatusNotifierItem tray (or with the
        # main window hidden) it never maps. There the chooser is a small
        # frameless top-level that the compositor places and that hides itself
        # when it loses focus, matching the popup's click-away behaviour.
        adapter = platform_adapter.current()
        self._toplevel_mode = adapter.is_wayland()
        # Under XWayland on COSMIC only override-redirect windows keep the
        # position the Hub asks for. Qt.Popup already is one; the explicit
        # bypass hint also makes Qt give it X focus directly instead of asking
        # the window manager, which ignores activation of such windows.
        self._x11_flyout = (not self._toplevel_mode) and adapter.overlays_bypass_window_manager()
        flags = (
            Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            if self._toplevel_mode
            else Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        )
        if self._x11_flyout:
            flags |= Qt.X11BypassWindowManagerHint
        super().__init__(None, flags)
        self._was_active = False
        self._focus_seen = False
        self.hidden_by_focus_loss_at = 0.0
        self._anchor_deadline = 0.0
        self._handoff_done = False
        self._focus_watch = QTimer(self)
        self._focus_watch.setInterval(40)
        self._focus_watch.timeout.connect(self._check_x11_focus)
        if self._toplevel_mode:
            self.setWindowTitle("Best Next - AI Account Hub")
        self.setObjectName("trayPopup")
        self._settings = normalize_tray_settings(settings)
        self.setFixedWidth(self._settings["trayWidgetWidth"])
        self.setMaximumHeight(370)
        self._tm = theme_manager
        self._all_profiles: list[dict] = []
        self._profiles: list[dict] = []
        self._ranked: list[dict] = []
        self._selected_id = ""
        self._in_use_ids: set[str] = set()
        self._refreshing = False
        self._render_signature: tuple = ()
        self._next_rows: list[_TrayAccountRow] = []
        self._build()
        self.apply_settings(self._settings)

    def showEvent(self, event) -> None:
        self._was_active = False
        super().showEvent(event)
        if self._x11_flyout:
            self._focus_seen = False
            self._handoff_done = False
            self._anchor_deadline = time.monotonic() + 1.5
            QTimer.singleShot(0, self.grab_x11_focus)
            self._focus_watch.start()

    def hideEvent(self, event) -> None:
        self._focus_watch.stop()
        if self._x11_flyout:
            from ai_account_hub.ui import x11_focus

            x11_focus.unmap_keyboard_anchor()
        super().hideEvent(event)

    def grab_x11_focus(self) -> None:
        """Give the override-redirect flyout the real keyboard (Esc, Tab, Enter).

        The compositor only sends keys to XWayland while one of its managed
        windows is active, so a 1x1 managed anchor is mapped first; once the
        compositor has activated it, ``_check_x11_focus`` moves the X focus on
        to the flyout (see ``x11_focus``).
        """

        if not (self._x11_flyout and self.isVisible()):
            return
        from ai_account_hub.ui import x11_focus

        x11_focus.focus_window(int(self.winId()))
        # Same X11 app id as the main window (LinuxAdapter.prepare_main_window).
        x11_focus.map_keyboard_anchor(
            (platform_adapter.DESKTOP_FILE_NAME, platform_adapter.DESKTOP_FILE_NAME), "AI Account Hub"
        )

    def _check_x11_focus(self) -> None:
        # Flyout behaviour: close once the focus moves to any other window
        # (another app, the Hub dashboard, the desktop). COSMIC sets the X
        # focus to None when a Wayland window is activated, and clicks on
        # Wayland surfaces never reach XWayland's pointer grab, so the focus
        # change is the reliable "clicked outside" signal.
        if not self.isVisible():
            self._focus_watch.stop()
            return
        from ai_account_hub.ui import x11_focus

        focused = x11_focus.input_focus()
        if focused is None:
            self._focus_watch.stop()
            return
        popup = int(self.winId())
        anchor = x11_focus.keyboard_anchor_id()
        if anchor and focused == anchor:
            # The compositor activated the anchor: XWayland has the keyboard.
            x11_focus.focus_window(popup)
            self._handoff_done = True
            return
        if focused == popup:
            # Only count it once the anchor handoff happened: until then the
            # compositor may briefly clear the X focus while it deactivates
            # the previous window.
            if self._handoff_done or not anchor or time.monotonic() > self._anchor_deadline:
                self._focus_seen = True
            return
        if self._focus_seen:
            self.hidden_by_focus_loss_at = time.monotonic()
            self.hide()
        elif time.monotonic() > self._anchor_deadline:
            # No activation arrived (no window manager, or it refused): keep
            # the flyout open; Esc/second tray click still close it.
            self._focus_watch.stop()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if not self._toplevel_mode or event.type() != QEvent.Type.ActivationChange:
            return
        if self.isActiveWindow():
            self._was_active = True
        elif self._was_active and self.isVisible():
            self.hide()

    def keyPressEvent(self, event) -> None:
        if self._toplevel_mode and event.key() == Qt.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QFrame()
        header.setObjectName("trayHeader")
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(12, 7, 10, 7)
        header_row.setSpacing(9)
        self.logo = NetworkLogo(self._tm.tokens["accent"], size=24)
        header_row.addWidget(self.logo)

        header_copy = QVBoxLayout()
        header_copy.setSpacing(0)
        title = QLabel("Best account now")
        title.setObjectName("trayTitle")
        self.summary = QLabel("No accounts loaded")
        self.summary.setObjectName("faint")
        header_copy.addWidget(title)
        header_copy.addWidget(self.summary)
        header_row.addLayout(header_copy, 1)

        self.refresh_button = make_button("Refresh", "ghost")
        self.refresh_button.setFixedHeight(28)
        self.refresh_button.clicked.connect(lambda _checked=False: self.refresh_requested.emit())
        header_row.addWidget(self.refresh_button)
        outer.addWidget(header)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(8, 8, 8, 8)
        body_layout.setSpacing(6)

        self.hero = QFrame()
        self.hero.setObjectName("card")
        self.hero.setProperty("selected", "true")
        hero_layout = QVBoxLayout(self.hero)
        hero_layout.setContentsMargins(9, 8, 9, 8)
        hero_layout.setSpacing(5)

        identity = QHBoxLayout()
        identity.setSpacing(9)
        self.hero_avatar = Avatar(
            data.provider_color({"provider": "codex"}),
            data.provider_monogram({"provider": "codex"}),
            size=30,
            radius=8,
        )
        identity.addWidget(self.hero_avatar)
        hero_copy = QVBoxLayout()
        hero_copy.setSpacing(1)
        self.hero_name = ElidedLabel("No accounts yet")
        self.hero_name.setObjectName("trayHeroName")
        self.hero_sub = ElidedLabel("Add an account from the dashboard")
        self.hero_sub.setObjectName("faint")
        hero_copy.addWidget(self.hero_name)
        hero_copy.addWidget(self.hero_sub)
        identity.addLayout(hero_copy, 1)
        self.hero_status = StatusPill("Idle", "idle")
        self.hero_status.setMaximumWidth(112)
        identity.addWidget(self.hero_status, 0, Qt.AlignTop)
        hero_layout.addLayout(identity)

        self.weekly_label, self.weekly_value, self.weekly_bar = self._metric("Weekly left")
        hero_layout.addWidget(self.weekly_label)
        hero_layout.addWidget(self.weekly_bar)
        self.session_label, self.session_value, self.session_bar = self._metric("5h session left")
        hero_layout.addWidget(self.session_label)
        hero_layout.addWidget(self.session_bar)

        self.switch_button = make_button("Switch & open", "primary")
        self.switch_button.setFixedHeight(28)
        self.switch_button.clicked.connect(self._emit_switch)
        hero_layout.addWidget(self.switch_button)
        body_layout.addWidget(self.hero)

        self.next_label = QLabel("NEXT OPTIONS")
        self.next_label.setObjectName("sectionLabel")
        body_layout.addWidget(self.next_label)
        self.next_host = QWidget()
        self.next_layout = QVBoxLayout(self.next_host)
        self.next_layout.setContentsMargins(0, 0, 0, 0)
        self.next_layout.setSpacing(4)
        body_layout.addWidget(self.next_host)
        outer.addWidget(body)

        self.footer = QFrame()
        self.footer.setObjectName("trayFooter")
        footer_layout = QHBoxLayout(self.footer)
        footer_layout.setContentsMargins(8, 5, 8, 5)
        footer_layout.setSpacing(7)
        footer_layout.addStretch(1)
        self.dashboard_button = make_button("Open dashboard", "ghost")
        self.dashboard_button.setFixedHeight(28)
        self.dashboard_button.clicked.connect(
            lambda _checked=False: self.dashboard_requested.emit()
        )
        footer_layout.addWidget(self.dashboard_button)
        outer.addWidget(self.footer)

    def _metric(self, caption: str) -> tuple[QWidget, QLabel, SeverityBar]:
        host = QWidget()
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        label = QLabel(caption.upper())
        label.setObjectName("faint")
        value = QLabel("-")
        value.setObjectName("trayMetricValue")
        row.addWidget(label)
        row.addStretch(1)
        row.addWidget(value)
        bar = SeverityBar(self._tm.tokens, height=5)
        return host, value, bar

    def set_profiles(self, profiles: list[dict], in_use_id: str | set[str] = "") -> None:
        self._all_profiles = list(profiles)
        self._in_use_ids = _in_use_set(in_use_id)
        self._apply_profile_filter()
        self._render()

    def _apply_profile_filter(self) -> None:
        self._profiles = visible_tray_profiles(self._all_profiles, self._settings)
        self._ranked = rank_profiles(self._profiles, self._in_use_ids)
        available_ids = {data.profile_id(profile) for profile in self._ranked}
        if self._selected_id not in available_ids:
            self._selected_id = data.profile_id(self._ranked[0]) if self._ranked else ""

    @property
    def widget_settings(self) -> dict:
        return dict(self._settings)

    def apply_settings(self, settings: dict | None) -> None:
        self._settings = normalize_tray_settings(settings)
        self.setFixedWidth(self._settings["trayWidgetWidth"])
        self.setMaximumHeight(420 if self._settings["trayNextAccounts"] == 3 else 370)
        self.refresh_button.setVisible(self._settings["trayShowRefresh"])
        self.hero_sub.setVisible(self._settings["trayShowProviderPlan"])
        self.weekly_label.setVisible(self._settings["trayShowWeekly"])
        self.weekly_bar.setVisible(self._settings["trayShowWeekly"])
        self.session_label.setVisible(self._settings["trayShowSession"])
        self.session_bar.setVisible(self._settings["trayShowSession"])
        self.footer.setVisible(self._settings["trayShowDashboard"])
        self._apply_profile_filter()
        self._render_signature = ()
        self._render()

    def select_best(self) -> None:
        self._ranked = rank_profiles(self._profiles, self._in_use_ids)
        self._selected_id = data.profile_id(self._ranked[0]) if self._ranked else ""
        self._render()

    def set_refreshing(self, active: bool) -> None:
        self._refreshing = bool(active)
        self.refresh_button.setEnabled(not active)
        self._update_summary()

    def set_theme(self, tokens: dict[str, str]) -> None:
        self.logo.set_accent(tokens["accent"])
        self.weekly_bar.set_theme(tokens)
        self.session_bar.set_theme(tokens)
        self._render()

    def tick(self) -> None:
        if self.isVisible() and self._profile_signature() != self._render_signature:
            self._ranked = rank_profiles(self._profiles, self._in_use_ids)
            self._render()

    def _selected_profile(self) -> dict | None:
        return next(
            (profile for profile in self._profiles if data.profile_id(profile) == self._selected_id),
            None,
        )

    def _select(self, pid: str) -> None:
        self._selected_id = pid
        self._render()

    def _render(self) -> None:
        self._update_summary()
        profile = self._selected_profile()
        if profile is None:
            has_accounts = bool(self._all_profiles)
            self.hero_avatar.setVisible(False)
            self.hero_name.setText("No visible accounts" if has_accounts else "No accounts yet")
            self.hero_sub.setText(
                "Change widget settings to include one"
                if has_accounts
                else "Add an account from the dashboard"
            )
            self.hero_status.setText("Idle")
            self.hero_status.set_kind("idle")
            self.weekly_value.setText("-")
            self.session_value.setText("-")
            self.weekly_bar.set_percent_left(None)
            self.session_bar.set_percent_left(None)
            self.switch_button.setEnabled(False)
            self.switch_button.setText("No account selected")
        else:
            self.hero_avatar.setVisible(True)
            self.hero_avatar.set_identity(
                data.provider_color(profile),
                data.provider_monogram(profile),
                data.provider_icon_path(profile),
            )
            self.hero_name.setText(str(profile.get("name") or "Account"))
            self.hero_sub.setText(f"{data.provider_label(profile)} | {data.account_plan(profile)}")
            status_text, status_kind = _status(profile, self._in_use_ids)
            self.hero_status.setText(status_text)
            self.hero_status.set_kind(status_kind)

            weekly, session, _usable = remaining_capacity(profile)
            self._set_metric(self.weekly_value, self.weekly_bar, weekly)
            self._set_metric(self.session_value, self.session_bar, session)
            ready = data.account_state(profile) == "ready"
            self.switch_button.setEnabled(ready)
            self.switch_button.setText("Switch & open" if ready else "Unavailable")

        self._rebuild_next_rows()
        self._render_signature = self._profile_signature()
        self.adjustSize()

    def _profile_signature(self) -> tuple:
        return tuple(
            (
                data.profile_id(profile),
                data.account_state(profile),
                _status(profile, self._in_use_ids)[0],
                str(profile.get("weeklyLimitUsedPercent") or ""),
                str(profile.get("shortLimitUsedPercent") or ""),
                data.profile_id(profile) in self._in_use_ids,
            )
            for profile in self._profiles
        )

    def _set_metric(self, label: QLabel, bar: SeverityBar, value: float | None) -> None:
        label.setText(_left_text(value))
        label.setStyleSheet(
            f"color:{severity_color(self._tm.tokens, value)};font-size:11px;font-weight:700;"
        )
        bar.set_percent_left(value)

    def _update_summary(self) -> None:
        if self._refreshing:
            self.summary.setText("Refreshing account limits...")
            return
        total = len(self._profiles)
        ready = sum(1 for profile in self._profiles if data.account_state(profile) == "ready")
        if self._all_profiles and not total:
            self.summary.setText("No accounts selected")
        else:
            self.summary.setText(f"{ready} ready | {total} account{'s' if total != 1 else ''}")

    def _rebuild_next_rows(self) -> None:
        while self.next_layout.count():
            item = self.next_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._next_rows.clear()

        alternatives = [
            profile for profile in self._ranked
            if data.profile_id(profile) != self._selected_id
        ][: self._settings["trayNextAccounts"]]
        self.next_label.setVisible(bool(alternatives))
        self.next_host.setVisible(bool(alternatives))
        for profile in alternatives:
            row = _TrayAccountRow(
                profile,
                self._in_use_ids,
                show_details=self._settings["trayShowProviderPlan"],
            )
            row.selected.connect(self._select)
            self._next_rows.append(row)
            self.next_layout.addWidget(row)

    def _emit_switch(self) -> None:
        if self._selected_id:
            self.switch_requested.emit(self._selected_id)


class TrayController(QObject):
    """Own the optional OS tray entry, popup, and notification delivery.

    The controller still exists without a tray host so Signal Rail can work,
    but ``available`` remains false and the main window will not hide itself.
    """

    restore_requested = Signal()
    refresh_requested = Signal()
    switch_requested = Signal(str)
    auto_refresh_requested = Signal(bool)
    exit_requested = Signal()
    popup_opening = Signal()
    settings_requested = Signal()
    notification_settings_requested = Signal()
    notification_activated = Signal(str)

    def __init__(
        self,
        parent: QWidget,
        theme_manager,
        auto_refresh: bool,
        widget_settings: dict | None = None,
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._tm = theme_manager
        self._widget_settings = normalize_tray_settings(widget_settings)
        self.tray: QSystemTrayIcon | None = None
        self.menu: QMenu | None = None
        self.popup: BestNextTrayPopup | None = None
        self.auto_action = None
        self._menu_anchor = None
        self._menu_account_actions: list = []
        self._menu_signature: tuple = ()
        self._profiles: list[dict] = []
        self._in_use_ids: set[str] = set()
        adapter = platform_adapter.current()
        # XWayland (COSMIC): Qt knows neither the SNI icon position nor the
        # Wayland bar, so placement comes from winbar's click report or the
        # bottom-right fallback above the bar.
        self._anchor_mode = adapter.tray_anchor_supported()
        self._placement: tray_anchor.Placement | None = None
        self._toast_manager = SignalRailManager(
            self._tm.tokens,
            anchor_rect=self._tray_geometry,
            parent=self,
            work_area=self._rail_work_area if self._anchor_mode else None,
        )
        self._toast_manager.activated.connect(
            lambda pid: self.notification_activated.emit(pid)
        )
        self._auto_refresh = bool(auto_refresh)
        self._tray_watch: QTimer | None = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self._build(bool(auto_refresh))
        else:
            # A tray host (panel applet / StatusNotifierWatcher) may start after
            # the Hub. Keep checking so tray-only controls appear once it does;
            # until then the window stays a normal taskbar/dock window.
            self._tray_watch = QTimer(self)
            self._tray_watch.setInterval(5000)
            self._tray_watch.timeout.connect(self._check_late_tray)
            self._tray_watch.start()

    def _check_late_tray(self) -> None:
        if self.tray is not None or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self._tray_watch is not None:
            self._tray_watch.stop()
        self._build(self._auto_refresh)
        self.popup_opening.emit()

    @property
    def available(self) -> bool:
        return self.tray is not None and self.tray.isVisible()

    @property
    def widget_settings(self) -> dict:
        return dict(self._widget_settings)

    def _build(self, auto_refresh: bool) -> None:
        self.popup = BestNextTrayPopup(self._tm, self._widget_settings)
        self.popup.dashboard_requested.connect(lambda: self.restore_requested.emit())
        self.popup.refresh_requested.connect(lambda: self.refresh_requested.emit())
        self.popup.switch_requested.connect(lambda pid: self.switch_requested.emit(pid))

        icon = network_icon(self._tm.tokens["accent"])
        self.tray = QSystemTrayIcon(icon, self._parent)
        self.tray.setToolTip("AI Account Hub")
        self.tray.activated.connect(self._activated)

        self.menu = QMenu(self._parent)
        open_action = self.menu.addAction("Open AI Account Hub")
        self._menu_anchor = open_action
        open_action.triggered.connect(lambda _checked=False: self.restore_requested.emit())
        best_action = self.menu.addAction("Show Best Next")
        best_action.triggered.connect(lambda _checked=False: self.show_popup("menu"))
        settings_action = self.menu.addAction("Widget settings...")
        settings_action.triggered.connect(lambda _checked=False: self._request_settings())
        notification_action = self.menu.addAction("Notification settings...")
        notification_action.triggered.connect(
            lambda _checked=False: self._request_notification_settings()
        )
        self.menu.addSeparator()
        refresh_action = self.menu.addAction("Refresh all accounts")
        refresh_action.triggered.connect(lambda _checked=False: self.refresh_requested.emit())
        self.auto_action = self.menu.addAction("Auto-refresh")
        self.auto_action.setCheckable(True)
        self.auto_action.setChecked(auto_refresh)
        self.auto_action.triggered.connect(
            lambda checked=False: self.auto_refresh_requested.emit(bool(checked))
        )
        self.menu.addSeparator()
        exit_action = self.menu.addAction("Exit AI Account Hub")
        exit_action.triggered.connect(lambda _checked=False: self.exit_requested.emit())
        self._update_menu_accounts()
        self.tray.setContextMenu(self.menu)
        self.tray.show()

    def set_profiles(self, profiles: list[dict], in_use_ids: set[str]) -> None:
        ready = sum(1 for profile in profiles if data.account_state(profile) == "ready")
        self._profiles = list(profiles)
        self._in_use_ids = _in_use_set(in_use_ids)
        if self.tray is not None:
            self.tray.setToolTip(f"AI Account Hub - {ready}/{len(profiles)} ready")
        if self.popup is not None:
            self.popup.set_profiles(profiles, in_use_ids)
        self._update_menu_accounts()

    def _update_menu_accounts(self) -> None:
        """Keep "Best next" and one switch action per visible account at the
        top of the tray menu. Rebuilt only when the rendered text changes."""

        if self.menu is None or self._menu_anchor is None:
            return
        header, entries = tray_menu_model(self._profiles, self._in_use_ids, self._widget_settings)
        signature = (header, tuple(entries))
        if signature == self._menu_signature:
            return
        self._menu_signature = signature
        for action in self._menu_account_actions:
            self.menu.removeAction(action)
            action.deleteLater()
        self._menu_account_actions = []

        def add(action) -> None:
            self.menu.insertAction(self._menu_anchor, action)
            self._menu_account_actions.append(action)

        from PySide6.QtGui import QAction

        title = QAction(_menu_escape(header), self.menu)
        title.setEnabled(False)
        add(title)
        for entry in entries:
            action = QAction(_menu_escape(entry.text), self.menu)
            action.setEnabled(entry.enabled)
            action.setData(entry.pid)
            action.triggered.connect(
                lambda _checked=False, pid=entry.pid: self.switch_requested.emit(pid)
            )
            add(action)
        separator = QAction(self.menu)
        separator.setSeparator(True)
        add(separator)

    @property
    def menu_account_actions(self) -> list:
        return list(self._menu_account_actions)

    def set_theme(self, tokens: dict[str, str]) -> None:
        icon = network_icon(tokens["accent"])
        if self.tray is not None:
            self.tray.setIcon(icon)
        if self.popup is not None:
            self.popup.set_theme(tokens)
        self._toast_manager.set_theme(tokens)

    def set_refreshing(self, active: bool) -> None:
        if self.popup is not None:
            self.popup.set_refreshing(active)

    def set_auto_refresh(self, enabled: bool) -> None:
        self._auto_refresh = bool(enabled)
        if self.auto_action is not None:
            self.auto_action.setChecked(bool(enabled))

    def apply_widget_settings(self, settings: dict | None) -> None:
        self._widget_settings = normalize_tray_settings(settings)
        if self.popup is not None:
            self.popup.apply_settings(self._widget_settings)
            if self.popup.isVisible():
                self._position_popup()
        self._update_menu_accounts()

    def tick(self) -> None:
        if self.popup is not None:
            self.popup.tick()
        self._update_menu_accounts()

    def toggle_popup(self, source: str = "tray") -> None:
        if self.popup is None:
            return
        if self.popup.isVisible():
            self.popup.hide()
        elif (
            source == "tray"
            and time.monotonic() - self.popup.hidden_by_focus_loss_at < _REOPEN_GRACE_S
        ):
            # The click on the tray icon is what took focus from the flyout;
            # like Windows, a second click on the icon closes it.
            self.popup.hidden_by_focus_loss_at = 0.0
        else:
            self.show_popup(source)

    def show_popup(self, source: str = "menu") -> None:
        if self.popup is None:
            return
        if self._anchor_mode:
            self._placement = self._resolve_placement(
                tray_anchor.FRESH_ACTIVATION_MS if source == "tray" else _MENU_ACTIVATION_MAX_AGE_MS
            )
        self.popup_opening.emit()
        self.popup.select_best()
        self.popup.adjustSize()
        if self._anchor_mode:
            # Override-redirect windows appear exactly where they are mapped;
            # place before showing so the flyout never flashes elsewhere.
            self._position_popup()
        self.popup.show()
        self.popup.raise_()
        self.popup.activateWindow()
        # Windows can apply its own first-show geometry to Qt.Popup windows.
        # Position after showing, then once more after the native frame settles.
        self._position_popup()
        QTimer.singleShot(0, self._reposition_visible_popup)
        QTimer.singleShot(80, self._reposition_visible_popup)

    def hide_popup(self) -> None:
        if self.popup is not None:
            self.popup.hide()

    def _request_settings(self) -> None:
        self.hide_popup()
        self.settings_requested.emit()

    def _request_notification_settings(self) -> None:
        self.hide_popup()
        self.notification_settings_requested.emit()

    def show_notification(
        self,
        title: str,
        message: str,
        kind: str = "info",
        timeout_ms: int = 9000,
    ) -> bool:
        notification = AccountNotification(
            str(title),
            str(message),
            str(kind),
            value_text=("Ready" if kind == "success" else "Notice"),
            percent_left=(100.0 if kind == "success" else None),
            meta="AI Account Hub",
        )
        return self.show_account_notification(notification, timeout_ms)

    def show_account_notification(
        self,
        notification: AccountNotification,
        timeout_ms: int | None = None,
    ) -> bool:
        # Signal Rail is the branded primary surface. Native messages are only
        # a best-effort fallback because OS notification settings may suppress
        # them or render them without the account/quota context.
        if self._toast_manager.show_notification(notification, timeout_ms):
            return True
        return self._show_native_notification(
            notification.title,
            notification.message,
            notification.kind,
            timeout_ms or 9000,
        )

    def _show_native_notification(
        self,
        title: str,
        message: str,
        kind: str,
        timeout_ms: int,
    ) -> bool:
        if self.tray is None or not QSystemTrayIcon.supportsMessages():
            return False
        icon = (
            QSystemTrayIcon.MessageIcon.Warning
            if kind in {"warning", "danger"}
            else QSystemTrayIcon.MessageIcon.Information
        )
        self.tray.showMessage(str(title), str(message), icon, int(timeout_ms))
        return True

    def minimize(self, window: QWidget) -> bool:
        # Never strand the user with a hidden window when the desktop has no
        # system tray (common on some Linux environments).
        if not self.available:
            return False
        self.hide_popup()
        window.hide()
        return True

    def close(self) -> None:
        if self._tray_watch is not None:
            self._tray_watch.stop()
        self._toast_manager.close_all()
        if self.popup is not None:
            self.popup.close()
        if self.tray is not None:
            self.tray.hide()

    def _tray_geometry(self) -> QRect | None:
        if self.tray is None:
            return None
        geometry = self.tray.geometry()
        return geometry if geometry.isValid() else None

    def _activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_popup("tray")
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.restore_requested.emit()

    def _reposition_visible_popup(self) -> None:
        if self.popup is None or not self.popup.isVisible():
            return
        self.popup.adjustSize()
        self._position_popup()
        self.popup.raise_()

    # ---- XWayland placement (winbar click report or corner fallback) ----
    def _output_rects(self) -> list[tuple[int, int, int, int]]:
        rects = []
        for screen in QApplication.screens():
            geometry = screen.geometry()
            rects.append((geometry.x(), geometry.y(), geometry.width(), geometry.height()))
        return rects

    def _main_window_center(self) -> tuple[int, int] | None:
        window = self._parent
        if window is None or not window.isVisible() or window.isMinimized():
            return None
        center = window.frameGeometry().center()
        return center.x(), center.y()

    def _primary_rect(self) -> tuple[int, int, int, int] | None:
        primary = QApplication.primaryScreen()
        if primary is None:
            return None
        geometry = primary.geometry()
        return geometry.x(), geometry.y(), geometry.width(), geometry.height()

    def _resolve_placement(self, max_age_ms: int) -> tray_anchor.Placement | None:
        key = tray_anchor.own_bus_name()
        own = tray_anchor.query_last_activation(key) if key else None
        activation = None
        if own is not None and own.is_fresh(max_age_ms=max_age_ms):
            activation = own
        elif own is None:
            latest = tray_anchor.query_last_activation("")
            if latest is not None and latest.is_fresh():
                activation = latest
        placement = tray_anchor.resolve_placement(
            activation,
            self._output_rects(),
            window_center=self._main_window_center(),
            primary=self._primary_rect(),
        )
        if placement is not None:
            _logger.debug("Tray popup placement: %s", placement)
        return placement

    def _rail_work_area(self) -> tuple[QRect, str] | None:
        """Signal Rail corner on XWayland: the output of the Hub's last tray
        activation (or the primary output), minus the bar."""

        placement = self._placement
        if placement is None:
            key = tray_anchor.own_bus_name()
            activation = tray_anchor.query_last_activation(key) if key else None
            placement = tray_anchor.resolve_placement(
                activation,
                self._output_rects(),
                primary=self._primary_rect(),
                require_fresh=False,
            )
        if placement is None:
            return None
        x, y, width, height = placement.work_area
        corner = {"top": "top-right", "left": "bottom-left"}.get(placement.edge, "bottom-right")
        return QRect(x, y, width, height), corner

    def _position_popup(self) -> None:
        if self.popup is None:
            return
        if self._anchor_mode:
            if self._placement is None:
                self._placement = self._resolve_placement(tray_anchor.FRESH_ACTIVATION_MS)
            if self._placement is not None:
                x, y = self._placement.position((self.popup.width(), self.popup.height()))
                self.popup.move(x, y)
                return
        tray_rect = self.tray.geometry() if self.tray is not None else None
        adapter = platform_adapter.current()
        if tray_rect and tray_rect.isValid():
            anchor = tray_rect.center()
        elif adapter.popup_follows_cursor():
            anchor = QCursor.pos()
        else:
            # Wayland/StatusNotifierItem: no tray geometry and no global cursor
            # position. Use the work-area corner and stop there instead of
            # chasing the cursor.
            primary = QApplication.primaryScreen()
            if primary is None:
                return
            anchor = _corner_point(primary.geometry(), adapter.popup_fallback_corner())
        screen = QApplication.screenAt(anchor)
        screen = screen or QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        screen_rect = screen.geometry()
        width = self.popup.width()
        height = self.popup.height()
        right_side = anchor.x() >= screen_rect.center().x()
        bottom_side = anchor.y() >= screen_rect.center().y()
        x = available.right() - width - 8 if right_side else available.left() + 8
        y = available.bottom() - height - 8 if bottom_side else available.top() + 8
        x = max(available.left() + 4, min(x, available.right() - width - 4))
        y = max(available.top() + 4, min(y, available.bottom() - height - 4))
        self.popup.move(x, y)
