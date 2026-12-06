"""Tray popup placement from winbar's click report (Linux/XWayland)."""

from __future__ import annotations

import time

from ai_account_hub import tray_anchor
from ai_account_hub.tray_anchor import (
    FALLBACK_BAR_HEIGHT,
    parse_activation,
    popup_position,
    resolve_placement,
    work_area,
)

LEFT = (0, 0, 2133, 1200)     # DP-1
RIGHT = (2133, 0, 2133, 1200)  # HDMI-A-1


def _reply(**overrides):
    values = {
        "found": True,
        "output": "HDMI-A-1",
        "icon": (3846, 1150, 32, 40),
        "out": RIGHT,
        "bar": 54,
        "edge": "bottom",
        "ts": int(time.time() * 1000),
    }
    values.update(overrides)
    return (
        values["found"], values["output"], *values["icon"], *values["out"],
        values["bar"], values["edge"], values["ts"],
    )


# ---------------------------------------------------------------- parsing


def test_parse_activation_reads_all_thirteen_fields() -> None:
    activation = parse_activation(_reply(ts=1234))
    assert activation is not None
    assert activation.output == "HDMI-A-1"
    assert activation.icon == (3846, 1150, 32, 40)
    assert activation.output_rect == RIGHT
    assert activation.bar_height == 54
    assert activation.edge == "bottom"
    assert activation.timestamp_ms == 1234


def test_parse_activation_rejects_not_found_short_and_broken_replies() -> None:
    assert parse_activation(None) is None
    assert parse_activation(_reply(found=False)) is None
    assert parse_activation(_reply()[:12]) is None
    assert parse_activation(_reply(out=(0, 0, 0, 0))) is None
    assert parse_activation(_reply(bar="tall")) is None
    # Unknown edges fall back to the usual bottom bar.
    assert parse_activation(_reply(edge="diagonal")).edge == "bottom"
    assert parse_activation(_reply(bar=-5)).bar_height == 0


def test_freshness_uses_epoch_milliseconds() -> None:
    now = 1_800_000_000_000
    assert parse_activation(_reply(ts=now - 500)).is_fresh(now)
    assert not parse_activation(_reply(ts=now - 3500)).is_fresh(now)
    assert parse_activation(_reply(ts=now - 20_000)).is_fresh(now, max_age_ms=30_000)
    # A slightly-ahead clock is tolerated, a far-future stamp is not.
    assert parse_activation(_reply(ts=now + 400)).is_fresh(now)
    assert not parse_activation(_reply(ts=now + 5000)).is_fresh(now)


# ---------------------------------------------------------------- geometry


def test_bottom_bar_popup_sits_above_the_bar_centred_on_the_icon() -> None:
    x, y = popup_position((320, 300), RIGHT, icon=(3000, 1150, 32, 40), bar_height=54)
    assert y == 1200 - 54 - 8 - 300
    assert x == 3016 - 160


def test_popup_is_clamped_inside_the_output_with_margin() -> None:
    # Icon near the right edge of the right output.
    x, _y = popup_position((320, 300), RIGHT, icon=(4230, 1150, 32, 40))
    assert x == 2133 + 2133 - 8 - 320
    # Icon near the left edge of the right output: never spills onto DP-1.
    x, _y = popup_position((320, 300), RIGHT, icon=(2135, 1150, 32, 40))
    assert x == 2133 + 8
    # Same rules on the left output.
    x, _y = popup_position((320, 300), LEFT, icon=(4, 1150, 32, 40))
    assert x == 8
    x, _y = popup_position((320, 300), LEFT, icon=(2100, 1150, 32, 40))
    assert x == 2133 - 8 - 320


def test_top_bar_popup_opens_below_the_bar() -> None:
    x, y = popup_position((320, 300), LEFT, icon=(1000, 4, 32, 40), bar_height=54, edge="top")
    assert y == 54 + 8
    assert x == 1016 - 160


def test_side_bars_open_beside_the_bar() -> None:
    x, y = popup_position((320, 300), LEFT, icon=(4, 600, 40, 32), bar_height=48, edge="left")
    assert x == 48 + 8
    assert y == 616 - 150
    x, _y = popup_position((320, 300), RIGHT, icon=(4220, 600, 40, 32), bar_height=48, edge="right")
    assert x == 4266 - 48 - 8 - 320


def test_fallback_without_icon_is_the_bottom_right_corner_above_the_bar() -> None:
    x, y = popup_position((320, 300), RIGHT)
    assert (x, y) == (4266 - 8 - 320, 1200 - FALLBACK_BAR_HEIGHT - 8 - 300)


def test_oversized_popup_pins_to_the_top_left_margin() -> None:
    assert popup_position((5000, 5000), RIGHT, icon=(3000, 1150, 32, 40)) == (2133 + 8, 8)


def test_work_area_removes_the_bar_from_each_edge() -> None:
    assert work_area(RIGHT, 54, "bottom") == (2133, 0, 2133, 1146)
    assert work_area(LEFT, 54, "top") == (0, 54, 2133, 1146)
    assert work_area(LEFT, 40, "left") == (40, 0, 2093, 1200)
    assert work_area(LEFT, 40, "right") == (0, 0, 2093, 1200)


# ---------------------------------------------------------------- resolution


def test_resolve_prefers_a_fresh_winbar_activation() -> None:
    activation = parse_activation(_reply())
    placement = resolve_placement(activation, [LEFT, RIGHT], primary=LEFT)
    assert placement.source == "winbar"
    assert placement.output_rect == RIGHT
    assert placement.position((320, 300)) == (3862 - 160, 1200 - 54 - 8 - 300)


def test_resolve_falls_back_for_stale_or_missing_activations() -> None:
    stale = parse_activation(_reply(ts=int(time.time() * 1000) - 10_000))
    placement = resolve_placement(stale, [LEFT, RIGHT], window_center=(500, 500), primary=RIGHT)
    assert placement.source == "fallback"
    assert placement.output_rect == LEFT  # the main window's output
    assert placement.bar_height == FALLBACK_BAR_HEIGHT

    placement = resolve_placement(None, [LEFT, RIGHT], window_center=None, primary=RIGHT)
    assert placement.output_rect == RIGHT  # primary output
    assert placement.position((320, 300)) == (4266 - 8 - 320, 1200 - 54 - 8 - 300)

    placement = resolve_placement(None, [LEFT, RIGHT], window_center=(9000, 9000), primary=None)
    assert placement.output_rect == LEFT  # first output as the last resort
    assert resolve_placement(None, [], primary=None) is None


def test_resolve_can_ignore_age_for_signal_rail_output() -> None:
    stale = parse_activation(_reply(ts=1))
    placement = resolve_placement(stale, [LEFT, RIGHT], primary=LEFT, require_fresh=False)
    assert placement.source == "winbar"
    assert placement.work_area == (2133, 0, 2133, 1146)


def test_query_returns_none_without_winbar(monkeypatch) -> None:
    # No session bus / no winbar service: never raises, just no activation.
    monkeypatch.setattr(tray_anchor, "WINBAR_SERVICE", "dev.winbar.DoesNotExist")
    assert tray_anchor.query_last_activation("") is None
    assert tray_anchor.query_own_activation() is None
