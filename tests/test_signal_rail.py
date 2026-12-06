"""Custom Signal Rail notification rendering and stacking tests."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ai_account_hub.ui.account_notifications import AccountNotification
from ai_account_hub.ui.signal_rail import (
    MAX_VISIBLE,
    SignalRailManager,
    SignalRailToast,
)
from ai_account_hub.ui.theme import ThemeManager


def _wait_until(predicate, timeout_ms: int = 1200, step_ms: int = 20) -> bool:
    elapsed = 0
    while elapsed < timeout_ms:
        if predicate():
            return True
        QTest.qWait(step_ms)
        elapsed += step_ms
    return bool(predicate())


def _notice(index: int = 1, kind: str = "warning") -> AccountNotification:
    return AccountNotification(
        "5-hour limit running low",
        "12% remains in the active session.",
        kind,
        profile_id=f"codex:{index}",
        provider_key="codex",
        provider_label="Codex",
        account_name=f"Codex Account {index}",
        value_text="12%",
        percent_left=12,
        meta="Resets in 42m",
    )


def test_signal_rail_renders_structured_event_fields() -> None:
    app = QApplication.instance() or QApplication([])
    theme = ThemeManager(app)
    toast = SignalRailToast(_notice(), theme.tokens, 30000)
    try:
        toast.show_at(QPoint(40, 40), True)
        QTest.qWait(240)
        assert toast.card.width() == 320
        assert toast.title.full_text() == "5-hour limit running low"
        assert toast.account.full_text() == "Codex Account 1 | Codex"
        assert toast.message.full_text() == "12% remains in the active session."
        assert toast.value.text() == "12%"
        assert toast.meta.full_text() == "Resets in 42m"
        assert toast.progress.isVisible()
        assert not toast.avatar._pixmap.isNull()
    finally:
        toast.dismiss(immediate=True)
        app.processEvents()


def test_signal_rail_stack_caps_at_three_and_stays_in_work_area() -> None:
    app = QApplication.instance() or QApplication([])
    theme = ThemeManager(app)
    screen = QApplication.primaryScreen()
    available = screen.availableGeometry()
    anchor = QRect(available.right() - 20, available.bottom() + 5, 16, 16)
    manager = SignalRailManager(theme.tokens, anchor_rect=lambda: anchor)
    try:
        for index in range(4):
            assert manager.show_notification(_notice(index), 30000)

        assert len(manager.active_toasts) == MAX_VISIBLE
        assert _wait_until(
            lambda: all(
                toast.windowOpacity() == 1.0
                for toast in manager.active_toasts
            )
        )
        geometries = [toast.frameGeometry() for toast in manager.active_toasts]
        assert all(rect.left() >= available.left() for rect in geometries)
        assert all(rect.right() <= available.right() for rect in geometries)
        assert all(rect.top() >= available.top() for rect in geometries)
        assert all(rect.bottom() <= available.bottom() for rect in geometries)
        assert len({(rect.x(), rect.y()) for rect in geometries}) == MAX_VISIBLE
    finally:
        manager.close_all()
        app.processEvents()


def test_signal_rail_without_tray_geometry_uses_bottom_right_anchor() -> None:
    app = QApplication.instance() or QApplication([])
    theme = ThemeManager(app)
    available = QApplication.primaryScreen().availableGeometry()
    manager = SignalRailManager(theme.tokens, anchor_rect=lambda: QRect())
    try:
        assert manager.show_notification(_notice(), 30000)
        QTest.qWait(240)
        geometry = manager.active_toasts[0].frameGeometry()
        assert geometry.right() <= available.right()
        assert geometry.bottom() <= available.bottom()
        assert geometry.right() >= available.right() - 12
        assert geometry.bottom() >= available.bottom() - 12
    finally:
        manager.close_all()
        app.processEvents()


def test_signal_rail_hover_pause_preserves_remaining_timeout() -> None:
    app = QApplication.instance() or QApplication([])
    theme = ThemeManager(app)
    toast = SignalRailToast(_notice(), theme.tokens, 1500)
    try:
        toast.show_at(QPoint(50, 50), True)
        QTest.qWait(120)
        toast._pause_timer()
        remaining = toast._remaining_ms
        assert 250 <= remaining < 1500
        assert not toast._dismiss_timer.isActive()
        QTest.qWait(180)
        assert toast.isVisible()
        toast._resume_timer()
        assert toast._dismiss_timer.isActive()
    finally:
        toast.dismiss(immediate=True)
        app.processEvents()
