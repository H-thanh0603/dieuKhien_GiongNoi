"""Hermes Agent plugin: hand a command to the Freefall session on this computer.

`/ff tạm dừng` runs it directly, with no model in between. The freefall_command
tool lets the agent use the same quick path for requests in plain words. Both
start `freefall-cmd` with the text as one argument (no shell).

Installed by scripts/linux-live/install.sh --hermes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

SCHEMA = {
    "name": "freefall_command",
    "description": (
        "Do one thing on the user's own desktop computer through Freefall, which is quicker and cheaper than "
        "computer_use: play or pause a video, open a site or app, scroll, tabs, click something on screen by its "
        "name, or a job on a website. Give the command in short Vietnamese, as the user would say it. Only when "
        "the user asks for something to happen on their computer. Freefall must be running there."
    ),
    "parameters": {
        "type": "object",
        "properties": {"command": {"type": "string", "description": 'e.g. "tạm dừng", "mở YouTube", "cuộn xuống"'}},
        "required": ["command"],
    },
}
TIMEOUT_S = 100


def run(text: str) -> str:
    text = " ".join((text or "").split())
    if not text:
        return "Dùng: /ff <lệnh>, ví dụ /ff tạm dừng"
    program = shutil.which("freefall-cmd") or str(Path.home() / ".local/bin/freefall-cmd")
    if not os.access(program, os.X_OK):
        return "Chưa cài freefall-cmd (scripts/linux-live/install.sh)."
    try:
        done = subprocess.run([program, "--", text], capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Không chạy được: {type(exc).__name__}"
    return (done.stdout or done.stderr).strip() or "Không có phản hồi."


def freefall_command(args: dict, **_) -> str:
    return json.dumps({"reply": run(str((args or {}).get("command") or ""))}, ensure_ascii=False)


def register(ctx) -> None:
    ctx.register_tool(
        name="freefall_command",
        toolset="freefall",
        schema=SCHEMA,
        handler=freefall_command,
        description=SCHEMA["description"],
        default_platforms=("cli", "telegram"),
    )
    ctx.register_command("ff", handler=run, args_hint="<lệnh>", description="Ra lệnh cho Freefall trên máy")
