"""Display enumeration and cursor position on Linux (X11 via mss + libX11).

Coordinates are physical pixels with the origin at the primary display's
top-left, Y growing down, matching the Windows backend and mss's capture
rectangles. Scale is reported as 1.0: on X11 there is no separate point
space to convert from, and under XWayland the X11 geometry is the only
geometry an X11 client can see.

Wayland sessions have no X11 root window to capture: mss then talks to
XWayland and may return a geometry whose grab is empty/black. Real Wayland
capture lives in the Rust Linux client (ScreenCast portal + PipeWire);
this module exists so the Python CLI capture path works on X11 (and
Xvfb) instead of falling through to the macOS Quartz backend.
"""

from __future__ import annotations

import ctypes

from ..types import DisplayGeometry


def _monitors_from_mss() -> list[dict]:
    import mss

    with mss.MSS() as sct:
        # monitors[0] is the bounding box of all monitors; [1:] are real ones.
        return [dict(m) for m in sct.monitors[1:]]


def displays_from_monitors(monitors: list[dict]) -> list[DisplayGeometry]:
    """mss monitor dicts (real ones, without the all-monitors entry) -> geometries."""
    rects: list[tuple[float, float, float, float]] = []
    for mon in monitors:
        width = float(mon.get("width") or 0)
        height = float(mon.get("height") or 0)
        if width <= 0 or height <= 0:
            continue
        rects.append((float(mon.get("left") or 0), float(mon.get("top") or 0), width, height))
    # mss does not promise the primary monitor is first: the one at (0, 0) is.
    main_idx = next((i for i, (x, y, _w, _h) in enumerate(rects) if x == 0 and y == 0), 0)
    found = [
        DisplayGeometry(
            display_id=i + 1,
            x=x,
            y=y,
            width_pt=w,
            height_pt=h,
            scale=1.0,
            is_main=i == main_idx,
        )
        for i, (x, y, w, h) in enumerate(rects)
    ]
    found.sort(key=lambda d: (not d.is_main, d.x, d.y))
    return found


def list_displays() -> list[DisplayGeometry]:
    return displays_from_monitors(_monitors_from_mss())


def cursor_position() -> tuple[float, float]:
    """Root-window pointer position via libX11; (0.0, 0.0) when unavailable."""
    try:
        x11 = ctypes.CDLL("libX11.so.6")
    except OSError:
        return (0.0, 0.0)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XDefaultScreen.restype = ctypes.c_int
    x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
    x11.XRootWindow.restype = ctypes.c_ulong
    x11.XRootWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XQueryPointer.restype = ctypes.c_int
    x11.XQueryPointer.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint),
    ]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = x11.XOpenDisplay(None)
    if not display:
        return (0.0, 0.0)
    try:
        root = x11.XRootWindow(display, x11.XDefaultScreen(display))
        root_x, root_y = ctypes.c_int(), ctypes.c_int()
        win_x, win_y = ctypes.c_int(), ctypes.c_int()
        root_ret, win_ret = ctypes.c_ulong(), ctypes.c_ulong()
        mask_ret = ctypes.c_uint()
        ok = x11.XQueryPointer(
            display,
            root,
            ctypes.byref(root_ret),
            ctypes.byref(win_ret),
            ctypes.byref(root_x),
            ctypes.byref(root_y),
            ctypes.byref(win_x),
            ctypes.byref(win_y),
            ctypes.byref(mask_ret),
        )
        if not ok:
            return (0.0, 0.0)
        return (float(root_x.value), float(root_y.value))
    finally:
        x11.XCloseDisplay(display)
