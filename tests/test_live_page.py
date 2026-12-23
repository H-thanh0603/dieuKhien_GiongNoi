"""Click by name: the native messaging host, and what the agent will not click."""

import asyncio
import json
import os
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

from freefall.decide.local import risky
from freefall.live import page
from freefall.live.agent import LiveAgent

ELEMENTS = [{"n": 0, "kind": "link", "label": "Video mới"}, {"n": 1, "kind": "button", "label": "Xóa video"}]


def _chrome(pipe_in, pipe_out, seen):
    """Stands where Chrome does: answers what the host writes."""
    while len(head := pipe_out.read(4)) == 4:
        request = json.loads(pipe_out.read(struct.unpack("=I", head)[0]))
        seen.append(request)
        if request["op"] == "look":
            reply = {"ok": True, "tabId": 5, "snapshot": "s1", "focused": True, "elements": ELEMENTS}
        else:
            reply = {"ok": True}
        body = json.dumps({**reply, "id": request["id"]}).encode()
        pipe_in.write(struct.pack("=I", len(body)) + body)
        pipe_in.flush()


def test_requests_pass_through_the_host(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert not page.available() and not page.look()["ok"]
    host = subprocess.Popen(
        [sys.executable, "-I", page.__file__, "host", "chrome-extension://x/"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    seen = []
    threading.Thread(target=_chrome, args=(host.stdin, host.stdout, seen), daemon=True).start()
    try:
        for _ in range(100):
            if page.available():
                break
            time.sleep(0.05)
        sock = next(page.folder().glob("*.sock"))
        assert os.stat(sock).st_mode & 0o777 == 0o600 and os.stat(sock.parent).st_mode & 0o777 == 0o700
        found = page.look()
        assert found["elements"] == ELEMENTS
        assert page.click(found, 0) == {"ok": True, "id": seen[-1]["id"]}
        assert seen[-1] == {"op": "click", "tabId": 5, "snapshot": "s1", "n": 0, "id": seen[-1]["id"]}
    finally:
        host.stdin.close()
        host.wait(timeout=5)
    assert not list(page.folder().glob("*.sock")) and not page.available()


def test_install_tells_chrome_where_the_host_is(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    manifest = json.loads(page.install(str(tmp_path / "chrome")).read_text())
    assert manifest["name"] == page.NAME and os.access(manifest["path"], os.X_OK)
    (origin,) = manifest["allowed_origins"]
    assert origin == f"chrome-extension://{page.extension_id()}/" and len(page.extension_id()) == 32
    assert page.main(["uninstall", str(tmp_path / "chrome")]) == 0
    assert not (tmp_path / "chrome/NativeMessagingHosts" / f"{page.NAME}.json").exists()


def _agent(mode, clicks, monkeypatch, target_app=None):
    monkeypatch.delenv("FREEFALL_LIVE_OPEN", raising=False)
    monkeypatch.setattr(page, "look", lambda: {"ok": True, "tabId": 1, "elements": ELEMENTS, "socket": "x"})
    monkeypatch.setattr(page, "click", lambda seen, n: clicks.append(n) or {"ok": True})
    session = SimpleNamespace(
        mode=mode, platform="linux", target_app=target_app, clock=SimpleNamespace(now=lambda: 1.0)
    )
    agent = SimpleNamespace(s=session, act_lock=asyncio.Lock())

    def call(**kw):
        return asyncio.run(LiveAgent.tool_page(agent, **kw))

    return call


def test_the_agent_clicks_only_in_drive_and_never_what_cannot_be_undone(monkeypatch):
    clicks = []
    call = _agent("drive", clicks, monkeypatch)
    assert call(op="click", n=0)["ok"] is False  # nothing looked at yet
    assert call(op="look") == {"ok": True, "elements": ELEMENTS}
    assert not call(op="click", n=1)["ok"] and not call(op="click", n=7)["ok"] and not clicks
    assert call(op="click", n=0)["ok"] and clicks == [0]
    dry = _agent("dry-run", clicks, monkeypatch)
    dry(op="look")
    assert not dry(op="click", n=0)["ok"] and clicks == [0]
    assert not _agent("drive", clicks, monkeypatch, target_app="Notes")(op="look")["ok"]


def test_vietnamese_names_of_risky_buttons_are_recognised():
    for name in ("Gửi", "Xóa video", "Xoá", "Thanh toán", "Đăng nhập", "Đăng xuất", "Mua ngay", "Rời nhóm"):
        assert risky(name), name
    for name in ("Đăng ký", "Tìm kiếm", "Trang chủ", "Gợi ý", "Mùa hè"):
        assert not risky(name), name
