"""Minimal Xlib access for override-redirect popups under XWayland.

An override-redirect window is placed exactly where it asks (COSMIC ignores
the position of every managed window), but no window manager ever activates
it, so on its own it never receives real key presses: the Wayland compositor
only sends the keyboard to XWayland while one of XWayland's *managed* windows
is focused, and XWayland then delivers keys to the X input focus.

So the flyout borrows the keyboard through a tiny managed "anchor" window:
the anchor is mapped (the compositor activates it, which hands the keyboard to
XWayland), then the X input focus is moved from the anchor to the popup. The
anchor is 1x1, undecorated and unmapped again as soon as the popup closes or
the user moves on. Every call degrades to a no-op when libX11 or the display
is unavailable.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os

_logger = logging.getLogger(__name__)

_REVERT_TO_PARENT = 2
_CURRENT_TIME = 0
_XA_ATOM = 4
_XA_STRING = 31
_PROP_MODE_REPLACE = 0


class _Xlib:
    def __init__(self) -> None:
        self.lib = None
        self.display = None
        self.root = 0
        self.anchor = 0
        self.anchor_mapped = False
        name = ctypes.util.find_library("X11") or "libX11.so.6"
        try:
            lib = ctypes.CDLL(name)
        except OSError:
            _logger.debug("libX11 is not available", exc_info=True)
            return
        vp, ul = ctypes.c_void_p, ctypes.c_ulong
        lib.XOpenDisplay.restype = vp
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XDefaultRootWindow.restype = ul
        lib.XDefaultRootWindow.argtypes = [vp]
        lib.XSetInputFocus.argtypes = [vp, ul, ctypes.c_int, ul]
        lib.XGetInputFocus.argtypes = [vp, ctypes.POINTER(ul), ctypes.POINTER(ctypes.c_int)]
        lib.XRaiseWindow.argtypes = [vp, ul]
        lib.XFlush.argtypes = [vp]
        lib.XSync.argtypes = [vp, ctypes.c_int]
        lib.XCreateSimpleWindow.restype = ul
        lib.XCreateSimpleWindow.argtypes = [
            vp, ul, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ul, ul,
        ]
        lib.XInternAtom.restype = ul
        lib.XInternAtom.argtypes = [vp, ctypes.c_char_p, ctypes.c_int]
        lib.XChangeProperty.argtypes = [vp, ul, ul, ul, ctypes.c_int, ctypes.c_int, vp, ctypes.c_int]
        lib.XMapWindow.argtypes = [vp, ul]
        lib.XUnmapWindow.argtypes = [vp, ul]
        display_name = os.environ.get("DISPLAY", "")
        display = lib.XOpenDisplay(display_name.encode() if display_name else None)
        if not display:
            return
        self.lib = lib
        self.display = display
        self.root = int(lib.XDefaultRootWindow(display))

    @property
    def ok(self) -> bool:
        return self.lib is not None and bool(self.display)

    def atom(self, name: str) -> int:
        return int(self.lib.XInternAtom(self.display, name.encode(), 0))

    def set_atoms(self, window: int, prop: str, kind: int, values: list[int]) -> None:
        array = (ctypes.c_ulong * len(values))(*values)
        self.lib.XChangeProperty(
            self.display, window, self.atom(prop), kind, 32, _PROP_MODE_REPLACE, array, len(values)
        )

    def set_string(self, window: int, prop: str, kind: int, value: bytes) -> None:
        buffer = ctypes.create_string_buffer(value, len(value))
        self.lib.XChangeProperty(
            self.display, window, self.atom(prop), kind, 8, _PROP_MODE_REPLACE, buffer, len(value)
        )

    def ensure_anchor(self, wm_class: tuple[str, str], title: str) -> int:
        if self.anchor:
            return self.anchor
        window = int(self.lib.XCreateSimpleWindow(self.display, self.root, 0, 0, 1, 1, 0, 0, 0))
        if not window:
            return 0
        instance, klass = wm_class
        self.set_string(window, "WM_CLASS", _XA_STRING, f"{instance}\0{klass}\0".encode())
        self.set_string(window, "WM_NAME", _XA_STRING, title.encode("latin-1", "replace"))
        self.set_string(window, "_NET_WM_NAME", self.atom("UTF8_STRING"), title.encode())
        # No decorations (Motif hints: flags=decorations, decorations=0).
        self.set_atoms(window, "_MOTIF_WM_HINTS", self.atom("_MOTIF_WM_HINTS"), [2, 0, 0, 0, 0])
        self.set_atoms(
            window,
            "_NET_WM_STATE",
            _XA_ATOM,
            [self.atom("_NET_WM_STATE_SKIP_TASKBAR"), self.atom("_NET_WM_STATE_SKIP_PAGER")],
        )
        self.set_atoms(window, "_NET_WM_WINDOW_TYPE", _XA_ATOM, [self.atom("_NET_WM_WINDOW_TYPE_UTILITY")])
        self.anchor = window
        return window


_XLIB: _Xlib | None = None


def _xlib() -> _Xlib | None:
    global _XLIB
    if _XLIB is None:
        _XLIB = _Xlib()
    return _XLIB if _XLIB.ok else None


def focus_window(window_id: int) -> bool:
    """Raise ``window_id`` and give it X keyboard focus."""

    xlib = _xlib()
    if xlib is None or not window_id:
        return False
    try:
        xlib.lib.XRaiseWindow(xlib.display, ctypes.c_ulong(int(window_id)))
        xlib.lib.XSetInputFocus(
            xlib.display, ctypes.c_ulong(int(window_id)), _REVERT_TO_PARENT, _CURRENT_TIME
        )
        xlib.lib.XSync(xlib.display, 0)
        return True
    except Exception:
        _logger.debug("XSetInputFocus failed", exc_info=True)
        return False


def input_focus() -> int | None:
    """Current X focus window id (0 = None, 1 = PointerRoot), or None if unknown."""

    xlib = _xlib()
    if xlib is None:
        return None
    window = ctypes.c_ulong(0)
    revert = ctypes.c_int(0)
    try:
        xlib.lib.XGetInputFocus(xlib.display, ctypes.byref(window), ctypes.byref(revert))
    except Exception:
        return None
    return int(window.value)


def map_keyboard_anchor(
    wm_class: tuple[str, str] = ("ai-account-hub", "ai-account-hub"),
    title: str = "AI Account Hub",
) -> int:
    """Map the 1x1 managed anchor so the compositor hands XWayland the keyboard.

    Returns the anchor's window id (0 when unavailable).
    """

    xlib = _xlib()
    if xlib is None:
        return 0
    try:
        window = xlib.ensure_anchor(wm_class, title)
        if window and not xlib.anchor_mapped:
            xlib.lib.XMapWindow(xlib.display, window)
            xlib.lib.XSync(xlib.display, 0)
            xlib.anchor_mapped = True
        return window
    except Exception:
        _logger.debug("Keyboard anchor unavailable", exc_info=True)
        return 0


def unmap_keyboard_anchor() -> None:
    xlib = _xlib()
    if xlib is None or not xlib.anchor or not xlib.anchor_mapped:
        return
    try:
        xlib.lib.XUnmapWindow(xlib.display, xlib.anchor)
        xlib.lib.XSync(xlib.display, 0)
    except Exception:
        _logger.debug("Could not unmap the keyboard anchor", exc_info=True)
    xlib.anchor_mapped = False


def keyboard_anchor_id() -> int:
    xlib = _xlib()
    return xlib.anchor if xlib is not None else 0


def set_wm_class(window_id: int, instance: str, klass: str) -> bool:
    """Set WM_CLASS on a not-yet-mapped window (the compositor's X11 app id)."""

    xlib = _xlib()
    if xlib is None or not window_id:
        return False
    try:
        xlib.set_string(int(window_id), "WM_CLASS", _XA_STRING, f"{instance}\0{klass}\0".encode())
        xlib.lib.XSync(xlib.display, 0)
        return True
    except Exception:
        _logger.debug("Could not set WM_CLASS", exc_info=True)
        return False
