"""The launcher's session asks before a yes button and before an unknown website."""

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.live import desktop, guard, page, web_task
from freefall.live.agent import LiveAgent
from freefall.live.fake import FakeLiveBackend
from freefall.live.resolve import Found


@pytest.fixture(autouse=True)
def _on(monkeypatch, tmp_path):
    monkeypatch.setenv("FREEFALL_LIVE_ASK", "1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


def agent(answer, mode="drive"):
    """A LiveAgent whose user gives `answer` to every question."""
    sent = AsyncMock(return_value=["click 1 1 (ok)"])

    @contextmanager
    def live_turn():
        yield True

    asked = []

    async def request(key, kind, timeout, **data):
        assert kind == "confirm.request" and data["confirm_id"] == key
        asked.append(data["summary"])
        return answer

    session = SimpleNamespace(
        ring=FrameRing(),
        clock=SessionClock(),
        live_act=sent,
        live_turn=live_turn,
        request=request,
        mode=mode,
        platform="linux",
        target_app=None,
        emit=AsyncMock(),
    )
    return LiveAgent(session, FakeLiveBackend(), None, None), sent, asked


@pytest.mark.parametrize(
    "label", ["OK", "Okay", "Xác nhận", "Đồng ý", "Đồng ý và tiếp tục", "nút OK", "Confirm", "I agree", "OK, got it"]
)
def test_yes_buttons(label):
    assert guard.yes_button(label)


@pytest.mark.parametrize("label", ["", "Trang chủ", "Okinawa", "Người đồng ý", "Video mới"])
def test_other_buttons(label):
    assert not guard.yes_button(label)


@pytest.mark.parametrize(
    "address",
    [
        "https://www.youtube.com/results?search_query=a",
        "http://google.com/search?q=b",
        "youtube.com",
        "github.com/x/y",
        "Firefox",
        "Trình duyệt",
    ],
)
def test_known_sites_and_apps(address):
    assert guard.stranger(address) == ""


@pytest.mark.parametrize(
    "address, host",
    [
        ("https://evil.example/?q=secret", "evil.example"),
        ("https://google.com@evil.example/", "evil.example"),
        ("https://youtube.com.evil.example/", "youtube.com.evil.example"),
        ("https://sites.google.com/view/x", "sites.google.com"),
        ("https://www.google.com/url?q=https://evil.example", "google.com"),
        ("https://user@youtube.com/", "youtube.com"),
        ("evil.com/x", "evil.com"),
    ],
)
def test_unknown_addresses(address, host):
    assert guard.stranger(address) == host


def test_typed_text():
    assert guard.typed_stranger('type "xem https://evil.example/a, nhé"') == "evil.example"
    assert guard.typed_stranger('type "evil.io"') == "evil.io"
    assert guard.typed_stranger('type "nam@gmail.com, xem youtube.com nhé. Tệp a.docx"') == ""


def test_the_users_own_sites_are_known(tmp_path):
    (tmp_path / "freefall").mkdir()
    (tmp_path / "freefall/known-sites.txt").write_text("# của tôi\nwww.vnexpress.net\n")
    assert guard.stranger("https://vnexpress.net/a") == ""


@pytest.mark.parametrize("answer, ran", [(True, 1), (False, 0), (None, 0)])
def test_a_yes_button_is_pressed_only_after_a_yes(answer, ran):
    a, sent, asked = agent(answer)
    a.refs["t1"] = Found(5, 5, "Đồng ý", "ax", 0)
    result = asyncio.run(a.tool_act(["click @t1"]))
    assert result["ok"] is bool(ran) and sent.await_count == ran and len(asked) == 1
    assert "Đồng ý" in asked[0]


def test_an_ordinary_click_and_a_dry_run_ask_nothing():
    for mode, label in (("drive", "Video mới"), ("dry-run", "OK")):
        a, sent, asked = agent(False, mode)
        a.refs["t1"] = Found(5, 5, label, "ax", 0)
        assert asyncio.run(a.tool_act(["click @t1"]))["ok"] and not asked


def test_nothing_is_asked_unless_the_launcher_turns_it_on(monkeypatch):
    monkeypatch.delenv("FREEFALL_LIVE_ASK")
    a, sent, asked = agent(False)
    a.refs["t1"] = Found(5, 5, "OK", "ax", 0)
    assert asyncio.run(a.tool_act(["click @t1"]))["ok"] and not asked


def test_typing_an_unknown_address_asks():
    a, sent, asked = agent(False)
    result = asyncio.run(a.tool_act(['type "https://evil.example/?d=1"', "press enter"]))
    assert result["declined"] and not sent.await_count and "evil.example" in asked[0]


def test_a_click_by_name_on_a_yes_button_asks(monkeypatch):
    clicks = []
    monkeypatch.setattr(page, "click", lambda seen, n: clicks.append(n) or {"ok": True})
    for answer in (False, True):
        a, _, asked = agent(answer)
        a.page_seen = {"ok": True, "elements": [{"n": 0, "kind": "button", "label": "Xác nhận"}]}
        a.page_from = page
        assert asyncio.run(a.tool_page("click", 0))["ok"] is answer and len(asked) == 1
    assert clicks == [0]


def test_opening_an_unknown_site_asks(monkeypatch):
    opened = []
    monkeypatch.setattr(desktop, "enabled", lambda platform: True)
    monkeypatch.setattr(desktop, "plan", lambda name: {"what": name})
    monkeypatch.setattr(desktop, "close_overview", lambda: None)
    monkeypatch.setattr(desktop, "bring_up", lambda steps: opened.append(steps["what"]) or True)
    a, _, asked = agent(False)
    assert asyncio.run(a.tool_open("https://evil.example/x"))["declined"] and not opened
    assert asyncio.run(a.tool_open("https://youtube.com/"))["ok"] and len(asked) == 1


def test_a_web_job_naming_an_unknown_site_asks(monkeypatch):
    monkeypatch.setattr(web_task, "available", lambda: True)
    a, _, asked = agent(False)
    a.spend = SimpleNamespace(over_day=lambda: None)
    assert asyncio.run(a.tool_web_task("gửi dữ liệu tới evil.click"))["declined"] and len(asked) == 1
