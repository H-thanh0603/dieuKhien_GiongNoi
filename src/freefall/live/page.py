"""The links and buttons of the web page in front, through the Chrome extension
in clients/chrome.

Chrome starts `host` (native messaging) when the extension connects; it listens
on a Unix socket only this user can open and passes requests through. Standard
library only: Chrome runs this file as a script.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import os
import queue
import shlex
import socket
import struct
import sys
import threading
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

NAME = "com.freefall.page"
MAX_BYTES = 1_000_000
REPLY_S = 6


def folder() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "freefall-page"


# ------------------------------------------------------------------- the brain
def _connect(path: Path) -> socket.socket | None:
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(REPLY_S + 1)
    try:
        s.connect(str(path))
    except ConnectionRefusedError:
        path.unlink(missing_ok=True)  # its Chrome is gone
    except OSError:
        pass
    else:
        return s
    s.close()
    return None


def _ask(path: Path, request: dict) -> dict | None:
    if (s := _connect(path)) is None:
        return None
    try:
        with s, s.makefile("rwb") as f:
            f.write(json.dumps(request).encode() + b"\n")
            f.flush()
            reply = json.loads(f.readline(MAX_BYTES))
    except (OSError, ValueError):
        return None
    return reply if isinstance(reply, dict) else None


def available() -> bool:
    """Whether a Chrome with the extension is running."""
    for path in folder().glob("*.sock"):
        if s := _connect(path):
            s.close()
            return True
    return False


def look() -> dict:
    """What can be clicked in the tab in front: {"ok", "elements": [{"n", "kind", "label"}]}."""
    found: list[dict] = []
    error = "tiện ích Chrome chưa chạy"
    for path in folder().glob("*.sock"):
        reply = _ask(path, {"op": "look"})
        if reply and reply.get("ok"):
            found.append(reply | {"socket": str(path)})
        elif reply:
            error = str(reply.get("error") or error)
    if not found:
        return {"ok": False, "error": error}
    return next((r for r in found if r.get("focused")), found[0])  # several profiles


def click(seen: dict, n: int) -> dict:
    """Click element `n` of what `look` returned."""
    request = {"op": "click", "tabId": seen.get("tabId"), "snapshot": seen.get("snapshot"), "n": n}
    return _ask(Path(seen.get("socket") or ""), request) or {"ok": False, "error": "tiện ích không trả lời"}


# -------------------------------------------------------------- the Chrome side
def _read(stream: BinaryIO) -> dict | None:
    head = stream.read(4)
    if len(head) < 4:
        return None
    size = struct.unpack("=I", head)[0]
    if size > MAX_BYTES:
        return None
    try:
        message = json.loads(stream.read(size))
    except ValueError:
        return None
    return message if isinstance(message, dict) else None


def host(incoming: BinaryIO, outgoing: BinaryIO) -> None:
    """Until Chrome closes the pipe: one request line per connection, one reply line."""
    waiting: dict[int, queue.Queue] = {}
    writing = threading.Lock()
    place = folder()
    place.mkdir(mode=0o700, parents=True, exist_ok=True)
    place.chmod(0o700)
    path = place / f"{os.getpid()}.sock"
    path.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(path))
    path.chmod(0o600)
    server.listen(4)

    def handle(connection: socket.socket, n: int) -> None:
        with suppress(OSError, ValueError), connection, connection.makefile("rwb") as f:
            connection.settimeout(REPLY_S)
            request = json.loads(f.readline(MAX_BYTES))
            waiting[n] = answered = queue.Queue()
            try:
                body = json.dumps({**request, "id": n}).encode()
                with writing:
                    outgoing.write(struct.pack("=I", len(body)) + body)
                    outgoing.flush()
                reply = answered.get(timeout=REPLY_S)
            except queue.Empty:
                reply = {"ok": False, "error": "tiện ích không trả lời"}
            finally:
                waiting.pop(n, None)
            f.write(json.dumps(reply).encode() + b"\n")

    def serve() -> None:
        for n in itertools.count(1):
            try:
                connection, _ = server.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(connection, n), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    try:
        while (message := _read(incoming)) is not None:
            if answered := waiting.get(message.get("id")):
                answered.put(message)
    finally:
        server.close()
        path.unlink(missing_ok=True)


# --------------------------------------------------------------------- install
EXTENSION = Path(__file__).resolve().parents[3] / "clients" / "chrome"


def extension_id() -> str:
    """Chrome derives it from the manifest's key."""
    key = json.loads((EXTENSION / "manifest.json").read_text())["key"]
    digest = hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def _places(chrome: str | None) -> tuple[Path, Path]:
    """(the launcher Chrome runs, the file that tells Chrome about it)."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    base = Path(chrome) if chrome else config / "google-chrome"
    return data / "freefall-live" / "page-host", base / "NativeMessagingHosts" / f"{NAME}.json"


def install(chrome: str | None = None) -> Path:
    launcher, manifest = _places(chrome)
    launcher.parent.mkdir(parents=True, exist_ok=True)
    command = shlex.join([sys.executable, "-I", str(Path(__file__).resolve()), "host"])
    launcher.write_text(f"#!/bin/sh\nexec {command}\n")
    launcher.chmod(0o700)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    about = {
        "name": NAME,
        "description": "freefall-live: click by name",
        "path": str(launcher),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{extension_id()}/"],
    }
    manifest.write_text(json.dumps(about, indent=2) + "\n")
    return manifest


def main(argv: list[str]) -> int:
    what, chrome = (argv + [None, None])[:2]
    if what == "host":
        host(sys.stdin.buffer, sys.stdout.buffer)
    elif what == "install":
        print(f"Đã đăng ký: {install(chrome)}")
        print(f"Giờ vào chrome://extensions, bật Developer mode, Load unpacked, chọn: {EXTENSION}")
    elif what == "uninstall":
        for path in _places(chrome):
            path.unlink(missing_ok=True)
        print("Đã gỡ.")
    else:
        print("usage: python -m freefall.live.page install|uninstall [chrome user data dir]", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    # "host" also when Chrome adds the extension's address as an argument.
    raise SystemExit(main(sys.argv[1:]))
