"""Linux display/capture/doctor selection. Skipped on other platforms."""

from __future__ import annotations

import os
import sys

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux-only")


def test_displays_from_monitors():
    from freefall.capture.displays_linux import displays_from_monitors

    displays = displays_from_monitors(
        [
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
            {"left": -1920, "top": 0, "width": 1920, "height": 1080},
            {"left": 0, "top": 0, "width": 0, "height": 0},
        ]
    )
    assert len(displays) == 2
    assert displays[0].is_main and displays[0].width_pt == 1920 and displays[0].scale == 1.0
    assert displays[1].x == -1920


def test_linux_displays_and_cursor_when_display_present():
    if not os.environ.get("DISPLAY"):
        pytest.skip("no X11 DISPLAY in this environment")

    from freefall.capture.displays import list_displays, pick_display

    displays = list_displays()
    assert displays, "expected at least one Linux display"
    assert displays[0].is_main
    assert all(d.width_pt > 0 and d.height_pt > 0 and d.scale == 1.0 for d in displays)
    assert pick_display(0) in displays


def test_linux_capture_backend_selection():
    from freefall.capture import backends

    assert isinstance(backends.make_backend("auto"), backends.MSSBackend)
    assert isinstance(backends.make_backend("mss"), backends.MSSBackend)
    with pytest.raises(backends.CaptureError, match="macOS-only"):
        backends.make_backend("sck")


def test_linux_doctor_permission_rows_need_no_macos_fixes():
    from freefall.cli import _perm_checks_linux

    rows = _perm_checks_linux()
    names = [name for name, _status, _why in rows]
    assert names == ["Screen capture", "Input injection", "Microphone"]
    assert all(status not in {"MISSING", "DENIED", "ERROR"} and "Quartz" not in status for _n, status, _w in rows)


def test_linux_live_input_backend_refused_with_client_hint():
    from freefall.act.backend import live_backend

    with pytest.raises(RuntimeError, match="freefall-linux"):
        live_backend()
