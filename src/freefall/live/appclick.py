"""The buttons of the app window in front, through agent-desktop
(github.com/vercel-labs/agent-desktop), which reads the accessibility tree.

The twin of page.py for windows that are not web pages: `look` lists what can
be pressed, `click` presses one of those, without moving the pointer. Only
elements with a Click action are offered (buttons, switches, menu items, tabs,
links); list rows and files have none, and the screen helper takes those.
agent-desktop's keyboard is never used: on Wayland it would get round the
desktop's consent dialog.

FREEFALL_PTT_APPS=0 turns it off.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import desktop

TIMEOUT_S = 8
MAX = 150  # elements offered to the decision model


def tool() -> str | None:
    """The agent-desktop program; a desktop launcher's PATH may not have it."""
    usual = [Path.home() / ".npm-global/bin/agent-desktop", Path.home() / ".local/bin/agent-desktop"]
    return shutil.which("agent-desktop") or next((str(p) for p in usual if os.access(p, os.X_OK)), None)


def available() -> bool:
    return desktop.enabled("linux") and os.environ.get("FREEFALL_PTT_APPS") != "0" and tool() is not None


def _run(*args: str) -> Any:
    """The `data` of one command, or None. Its snapshots hold what is on the
    screen, so they are kept in memory-backed storage and go at logout."""
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        env["AGENT_DESKTOP_HOME"] = str(Path(runtime) / "freefall-agent-desktop")
    try:
        out = subprocess.run([tool(), *args], capture_output=True, text=True, timeout=TIMEOUT_S, env=env)
        reply = json.loads(out.stdout)
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        return None
    return reply.get("data") or {} if isinstance(reply, dict) and reply.get("ok") else None


def _window_id(front: dict) -> str | None:
    """agent-desktop's id for the window WinRects calls `front`."""
    data = _run("list-windows")
    found = data.get("windows", []) if isinstance(data, dict) else data or []
    same = [w for w in found if w.get("pid") == front.get("pid")]
    titled = [w for w in same if w.get("title") == front.get("title")]
    return (titled or same)[0].get("id") if same else None


def elements(tree: Any) -> list[dict]:
    """What can be pressed, in the order it appears. Never a field's contents."""
    found: list[dict] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for child in node:
                walk(child)
            return
        if not isinstance(node, dict) or len(found) >= MAX:
            return
        label = " ".join(str(node.get("name") or node.get("description") or "").split())[:80]
        if node.get("ref_id") and label and "Click" in (node.get("available_actions") or []):
            found.append(
                {"n": len(found), "kind": str(node.get("role") or "item"), "label": label, "ref": node["ref_id"]}
            )
        walk(node.get("children"))

    walk(tree)
    return found


def look() -> dict:
    """{"ok", "elements": [{"n", "kind", "label", "ref"}]} for the window in front."""
    front = next((w for w in desktop.windows() or [] if w.get("focused")), None)
    if front is None:
        return {"ok": True, "elements": []}
    window = _window_id(front)
    data = window and _run("snapshot", "--window-id", window, "-i", "--compact")
    if not data:
        return {"ok": True, "elements": []}  # not readable: the screen helper takes over
    return {"ok": True, "elements": elements(data.get("tree"))}


def click(seen: dict, n: int) -> dict:
    ref = next((e["ref"] for e in seen.get("elements") or [] if e.get("n") == n), None)
    if ref is None or _run("click", ref) is None:
        return {"ok": False, "error": "không bấm được (cửa sổ có thể vừa đổi)"}
    return {"ok": True}
