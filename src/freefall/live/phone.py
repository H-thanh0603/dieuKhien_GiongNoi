"""A short message to the user's own Telegram, through Hermes Agent's
`hermes send` (github.com/NousResearch/hermes-agent): no model, no tokens, and
the bot token stays in Hermes's own files.

On only when the launcher sets FREEFALL_TELEGRAM=1, so nothing else (a test, a
brain run by hand) ever messages the user. FREEFALL_TELEGRAM=0 turns it off.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

TIMEOUT_S = 20
MAX_CHARS = 1000


def tool() -> str | None:
    usual = Path.home() / ".local/bin/hermes"
    return shutil.which("hermes") or (str(usual) if os.access(usual, os.X_OK) else None)


def available() -> bool:
    return os.environ.get("FREEFALL_TELEGRAM") == "1" and tool() is not None


def clean(text: str, limit: int = MAX_CHARS) -> str:
    """Words only: `hermes send` attaches the file a "MEDIA:path" names, and a
    page on screen must not be able to make the model send one."""
    return re.sub(r"(?i)media\s*:", "media ", text).strip()[:limit]


def clean_env() -> dict[str, str]:
    """For Hermes: it has its own keys, and ours are not its business."""
    return {k: v for k, v in os.environ.items() if not (k.startswith("FREEFALL_") or k.endswith("_API_KEY"))}


def _hermes(args: list[str], text: str = "") -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            [tool(), "send", *args], input=text, capture_output=True, text=True, timeout=TIMEOUT_S, env=clean_env()
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def only_dm() -> str | None:
    """Without a home channel: the one private chat the bot knows, if there is
    exactly one. With several, nobody is picked."""
    done = _hermes(["--list", "--json"])
    try:
        chats = json.loads(done.stdout)["platforms"]["telegram"]
        dms = [str(c["id"]) for c in chats if c.get("type") == "dm"]
    except (AttributeError, ValueError, KeyError, TypeError):
        return None
    return f"telegram:{dms[0]}" if len(dms) == 1 else None


def send(text: str, limit: int = MAX_CHARS) -> bool:
    """To the user's Telegram: the home channel Hermes has, else their private
    chat with the bot. Blocks."""
    text = clean(text, limit)
    if not text or not available():
        return False
    target: str | None = "telegram"
    for _ in range(2):
        done = _hermes(["--to", target, "--quiet"], text)
        if done is None:
            return False
        if done.returncode == 0:
            return True
        if target != "telegram" or not (target := only_dm()):
            break
    return False
