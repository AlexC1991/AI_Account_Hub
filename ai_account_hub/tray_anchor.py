"""Where a Linux tray popup should appear: above the tray icon that was clicked.

StatusNotifierItem trays never tell the application where its icon is, and
under XWayland ``QCursor.pos()`` is stale and ``QScreen.availableGeometry()``
ignores Wayland panels. The user's winbar taskbar fills that gap with a small
session-bus API (``dev.winbar.Tray1.GetLastActivation``) that reports the icon
rectangle, its output and the bar height of the most recent click. When winbar
is absent (another panel, an older winbar) the popup falls back to the
bottom-right corner of a sensible output, above a bar of the usual height.

Everything here is plain Python and geometry so it can be unit tested; the
D-Bus call is the only part that needs Qt, and it is imported lazily.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Iterable, Sequence

_logger = logging.getLogger(__name__)

WINBAR_SERVICE = "dev.winbar.Tray"
WINBAR_PATH = "/dev/winbar/Tray"
WINBAR_INTERFACE = "dev.winbar.Tray1"

POPUP_MARGIN = 8          # gap to the bar and to the output edges
FALLBACK_BAR_HEIGHT = 54  # winbar's logical height; also a sane generic value
FRESH_ACTIVATION_MS = 3000
_CLOCK_SKEW_MS = 1000     # tolerate a timestamp slightly in the "future"
_DBUS_TIMEOUT_MS = 250

Rect = tuple[int, int, int, int]  # x, y, width, height (global logical coords)


@dataclass(frozen=True)
class TrayActivation:
    """One ``GetLastActivation`` reply (only built when ``found`` was true)."""

    output: str
    icon: Rect
    output_rect: Rect
    bar_height: int
    edge: str
    timestamp_ms: int

    def age_ms(self, now_ms: float | None = None) -> float:
        now = time.time() * 1000.0 if now_ms is None else float(now_ms)
        return now - float(self.timestamp_ms)

    def is_fresh(self, now_ms: float | None = None, max_age_ms: int = FRESH_ACTIVATION_MS) -> bool:
        age = self.age_ms(now_ms)
        return -_CLOCK_SKEW_MS <= age <= max_age_ms


def parse_activation(reply: Sequence[object] | None) -> TrayActivation | None:
    """Turn the 13-value D-Bus reply into a :class:`TrayActivation`.

    Returns ``None`` for ``found=false``, a malformed reply, or geometry that
    cannot describe a real output.
    """

    if reply is None:
        return None
    values = list(reply)
    if len(values) < 13:
        return None
    try:
        found = bool(values[0])
        output = str(values[1] or "")
        icon = tuple(int(value) for value in values[2:6])
        output_rect = tuple(int(value) for value in values[6:10])
        bar_height = int(values[10])
        edge = str(values[11] or "bottom").strip().lower() or "bottom"
        timestamp_ms = int(values[12])
    except (TypeError, ValueError):
        return None
    if not found or output_rect[2] <= 0 or output_rect[3] <= 0:
        return None
    if edge not in {"bottom", "top", "left", "right"}:
        edge = "bottom"
    return TrayActivation(
        output=output,
        icon=icon,  # type: ignore[arg-type]
        output_rect=output_rect,  # type: ignore[arg-type]
        bar_height=max(0, bar_height),
        edge=edge,
        timestamp_ms=timestamp_ms,
    )


def _clamp(value: int, low: int, high: int) -> int:
    if high < low:  # popup larger than the output: pin to the near edge
        return low
    return max(low, min(value, high))


def popup_position(
    size: tuple[int, int],
    output_rect: Rect,
    *,
    icon: Rect | None = None,
    bar_height: int = FALLBACK_BAR_HEIGHT,
    edge: str = "bottom",
    margin: int = POPUP_MARGIN,
) -> tuple[int, int]:
    """Windows-style placement next to the bar, centred on the tray icon.

    * bottom bar: popup bottom edge ``margin`` above the bar top,
    * top bar: popup top edge ``margin`` below the bar bottom,
    * left/right bar: beside the bar, vertically centred on the icon.

    Without an icon rectangle the popup sits in the output's far corner along
    the bar (bottom-right for a bottom bar), the usual tray position. The
    result is always clamped inside the output with ``margin`` pixels spare.
    """

    width, height = int(size[0]), int(size[1])
    ox, oy, ow, oh = (int(value) for value in output_rect)
    bar = max(0, int(bar_height))
    edge = (edge or "bottom").lower()
    min_x, max_x = ox + margin, ox + ow - margin - width
    min_y, max_y = oy + margin, oy + oh - margin - height

    if edge in {"left", "right"}:
        x = ox + bar + margin if edge == "left" else ox + ow - bar - margin - width
        if icon is not None:
            y = icon[1] + icon[3] // 2 - height // 2
        else:
            y = max_y
    else:
        if edge == "top":
            y = oy + bar + margin
        else:
            y = oy + oh - bar - margin - height
        if icon is not None:
            x = icon[0] + icon[2] // 2 - width // 2
        else:
            x = max_x
    return _clamp(x, min_x, max_x), _clamp(y, min_y, max_y)


def work_area(output_rect: Rect, bar_height: int = FALLBACK_BAR_HEIGHT, edge: str = "bottom") -> Rect:
    """The part of an output that the bar does not cover."""

    ox, oy, ow, oh = (int(value) for value in output_rect)
    bar = max(0, min(int(bar_height), oh if edge in {"top", "bottom"} else ow))
    edge = (edge or "bottom").lower()
    if edge == "top":
        return ox, oy + bar, ow, oh - bar
    if edge == "left":
        return ox + bar, oy, ow - bar, oh
    if edge == "right":
        return ox, oy, ow - bar, oh
    return ox, oy, ow, oh - bar


def output_containing(outputs: Iterable[Rect], point: tuple[int, int] | None) -> Rect | None:
    """First output rectangle that contains ``point`` (None when none does)."""

    if point is None:
        return None
    px, py = point
    for rect in outputs:
        x, y, w, h = rect
        if x <= px < x + w and y <= py < y + h:
            return rect
    return None


@dataclass(frozen=True)
class Placement:
    """Resolved popup anchor: which output, which bar edge, which icon."""

    output_rect: Rect
    icon: Rect | None
    bar_height: int
    edge: str
    source: str  # "winbar" or "fallback"

    def position(self, size: tuple[int, int]) -> tuple[int, int]:
        return popup_position(
            size, self.output_rect, icon=self.icon, bar_height=self.bar_height, edge=self.edge
        )

    @property
    def work_area(self) -> Rect:
        return work_area(self.output_rect, self.bar_height, self.edge)


def resolve_placement(
    activation: TrayActivation | None,
    outputs: Sequence[Rect],
    *,
    window_center: tuple[int, int] | None = None,
    primary: Rect | None = None,
    now_ms: float | None = None,
    require_fresh: bool = True,
) -> Placement | None:
    """Pick the winbar activation when it is usable, otherwise the fallback.

    The fallback output is the one holding the Hub's main window centre, then
    the primary output, then the first known output.
    """

    if activation is not None and (not require_fresh or activation.is_fresh(now_ms)):
        return Placement(
            activation.output_rect,
            activation.icon if activation.icon[2] > 0 and activation.icon[3] > 0 else None,
            activation.bar_height,
            activation.edge,
            "winbar",
        )
    output = output_containing(outputs, window_center) or primary or (outputs[0] if outputs else None)
    if output is None:
        return None
    return Placement(output, None, FALLBACK_BAR_HEIGHT, "bottom", "fallback")


# --------------------------------------------------------------------------
# Session-bus access (Qt, lazy)
# --------------------------------------------------------------------------


def own_bus_name() -> str:
    """Unique session-bus name of this process (Qt registers its SNI with it)."""

    try:
        from PySide6.QtDBus import QDBusConnection

        connection = QDBusConnection.sessionBus()
        if connection.isConnected():
            return str(connection.baseService() or "")
    except Exception:
        _logger.debug("Session bus unavailable", exc_info=True)
    return ""


def query_last_activation(item_key: str = "") -> TrayActivation | None:
    """Ask winbar where ``item_key``'s icon was last clicked (None if unknown)."""

    try:
        from PySide6.QtDBus import QDBus, QDBusConnection, QDBusInterface, QDBusMessage

        connection = QDBusConnection.sessionBus()
        if not connection.isConnected():
            return None
        bus = connection.interface()
        registered = bus.isServiceRegistered(WINBAR_SERVICE)
        if not (registered.value() if hasattr(registered, "value") else registered):
            return None
        interface = QDBusInterface(WINBAR_SERVICE, WINBAR_PATH, WINBAR_INTERFACE, connection)
        if not interface.isValid():
            return None
        interface.setTimeout(_DBUS_TIMEOUT_MS)
        message = interface.call(QDBus.CallMode.Block, "GetLastActivation", str(item_key or ""))
        if message.type() != QDBusMessage.MessageType.ReplyMessage:
            _logger.debug("GetLastActivation failed: %s", message.errorMessage())
            return None
        return parse_activation(message.arguments())
    except Exception:
        _logger.debug("winbar tray API query failed", exc_info=True)
        return None


def query_own_activation() -> TrayActivation | None:
    """This app's last activation, or the latest of any item as a fallback.

    The caller still checks freshness: an activation that is only seconds old
    while we are handling our own tray click is ours.
    """

    key = own_bus_name()
    activation = query_last_activation(key) if key else None
    if activation is None:
        activation = query_last_activation("")
    return activation
