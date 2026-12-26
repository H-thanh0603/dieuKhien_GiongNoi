"""Commands from another program of the same user, into the running
push-to-talk session: a Telegram bot's handler, a shortcut, a script.

A Unix socket in a directory only this user can open; nothing listens on the
network. One JSON line in ({"text"}), one out ({"reply"}). Standard library
only: scripts/linux-live/freefall-cmd loads this file by its path.

On only when the launcher sets FREEFALL_REMOTE=1. FREEFALL_REMOTE=0 turns it
off.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
from contextlib import suppress
from pathlib import Path
from typing import Awaitable, Callable

MAX_CHARS = 500
REPLY_S = 90


def path() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "freefall-cmd" / "sock"


def _listening(at: Path) -> bool:
    with socket.socket(socket.AF_UNIX) as probe:
        try:
            probe.connect(str(at))
        except OSError:
            return False
    return True


async def serve(handle: Callable[[str], Awaitable[str]]) -> asyncio.AbstractServer | None:
    """Listen for commands; None when another session already does."""
    at = path()
    at.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    at.parent.chmod(0o700)
    if _listening(at):
        return None
    at.unlink(missing_ok=True)

    async def client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(5):
                line = await reader.readline()
            text = str(json.loads(line)["text"]).strip()
            reply = await handle(text[:MAX_CHARS]) if text else "không có lệnh"
            writer.write(json.dumps({"reply": reply}, ensure_ascii=False).encode() + b"\n")
            await writer.drain()
        except (OSError, ValueError, KeyError, TypeError, TimeoutError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_unix_server(client, path=str(at))
    at.chmod(0o600)
    return server


def close(server: asyncio.AbstractServer) -> None:
    server.close()
    with suppress(OSError):
        path().unlink(missing_ok=True)


def ask(text: str) -> str:
    """Send one command and wait for what came of it. OSError when no session."""
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(REPLY_S)
        s.connect(str(path()))
        with s.makefile("rwb") as f:
            f.write(json.dumps({"text": text}, ensure_ascii=False).encode() + b"\n")
            f.flush()
            line = f.readline()
    if not line:
        raise OSError("phiên đóng giữa chừng")
    return str(json.loads(line)["reply"])
