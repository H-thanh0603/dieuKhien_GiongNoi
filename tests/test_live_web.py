"""Clicking in an app window, and jobs on the web."""

import asyncio
import json
from types import SimpleNamespace

from freefall.live import agent as live_agent
from freefall.live import appclick, desktop, ptt, web_task

TREE = {
    "role": "window",
    "name": "Cài đặt",
    "children": [
        {"ref_id": "@s:e1", "role": "button", "name": "Tìm kiếm", "available_actions": ["Click", "SetFocus"]},
        {"ref_id": "@s:e2", "role": "option", "name": "Bluetooth", "available_actions": ["Select"]},
        {"ref_id": "@s:e3", "role": "textfield", "name": "", "value": "bí mật", "available_actions": ["Click"]},
        {"children": [{"ref_id": "@s:e4", "role": "switch", "description": "Wi-Fi", "available_actions": ["Click"]}]},
    ],
}


def test_only_what_can_be_pressed_is_offered_and_never_a_fields_contents():
    found = appclick.elements(TREE)
    assert [(e["n"], e["kind"], e["label"], e["ref"]) for e in found] == [
        (0, "button", "Tìm kiếm", "@s:e1"),
        (1, "switch", "Wi-Fi", "@s:e4"),
    ]
    assert "bí mật" not in json.dumps(found, ensure_ascii=False)


def test_the_window_in_front_is_read_and_pressed(monkeypatch):
    calls = []
    window = {"id": 7, "pid": 42, "title": "Cài đặt", "focused": True}
    monkeypatch.setattr(desktop, "windows", lambda: [window])
    replies = {
        "list-windows": [{"id": "w-a", "pid": 1, "title": "x"}, {"id": "w-b", "pid": 42, "title": "Cài đặt"}],
        "snapshot": {"tree": TREE},
        "click": {},
    }
    monkeypatch.setattr(appclick, "_run", lambda *args: calls.append(args) or replies[args[0]])
    seen = appclick.look()
    assert appclick.click(seen, 1) == {"ok": True}
    assert calls[1][:3] == ("snapshot", "--window-id", "w-b") and calls[-1] == ("click", "@s:e4")
    assert not appclick.click(seen, 9)["ok"]


def test_what_cannot_be_read_is_left_to_the_helper(monkeypatch):
    monkeypatch.setattr(desktop, "windows", lambda: [{"id": 7, "pid": 42, "focused": True}])
    monkeypatch.setattr(appclick, "_run", lambda *args: None)
    assert appclick.look() == {"ok": True, "elements": []}


class Node:
    def __init__(self, text="", **attributes):
        self.attributes, self.ax_node, self.text = attributes, None, text

    def get_all_children_text(self, max_depth=-1):
        return self.text


def test_a_web_job_stops_before_anything_irreversible():
    from freefall.decide.local import risky

    page = {1: Node("Mua ngay"), 2: Node("Tìm kiếm"), 3: Node(type="password"), 4: Node(**{"aria-label": "Sign in"})}

    def why(action):
        return web_task.refusal([action], page, risky)

    assert "Mua ngay" in why({"click": {"index": 1}})
    assert why({"click": {"index": 2}}) is None and why({"navigate": {"url": "https://x.vn"}}) is None
    assert why({"input": {"index": 3, "text": "a"}}) and why({"input": {"index": 2, "text": "a"}}) is None
    assert why({"click": {"index": 4}}) and why({"click": {"coordinate_x": 1, "coordinate_y": 2}})


def test_the_scripting_and_file_actions_are_removed():
    assert {"evaluate", "upload_file", "read_file", "write_file", "replace_file"} <= set(web_task.BLOCKED_ACTIONS)
    assert web_task.VERSION.startswith("0.9.")


def test_a_web_job_runs_beside_the_session_and_is_charged(monkeypatch):
    said = []

    async def emit(name, **args):
        said.append(args["text"])

    async def run(task):
        yield {"step": "mở YouTube"}
        yield {"done": "đang phát", "ok": True, "in_tokens": 1_000_000, "out_tokens": 0}

    monkeypatch.setattr(web_task, "available", lambda: True)
    monkeypatch.setattr(web_task, "run", run)

    async def main():
        agent = SimpleNamespace(
            s=SimpleNamespace(mode="drive", emit=emit),
            tasks=set(),
            spend=SimpleNamespace(over_day=lambda: None),
            backend=SimpleNamespace(dollars=0.0),
            _charge=lambda: None,
        )
        for name in ("_web", "_charge_web"):
            setattr(agent, name, getattr(live_agent.LiveAgent, name).__get__(agent))
        assert (await live_agent.LiveAgent.tool_web_task(agent, "mở bài của Trúc Nhân"))["ok"]
        assert not (await live_agent.LiveAgent.tool_web_task(agent, "việc khác"))["ok"]  # one at a time
        await agent.web_job
        assert not (await live_agent.LiveAgent.tool_web_task(agent, stop=True))["ok"]  # nothing left to stop
        agent.s.mode = "dry-run"
        assert not (await live_agent.LiveAgent.tool_web_task(agent, "x"))["ok"]
        return agent.backend.dollars

    assert asyncio.run(main()) == ptt.PRICES[web_task.model()]["in_image"]
    assert said[0].startswith("🌐 bắt đầu") and said[-1] == "🌐 ✓ đang phát"


def test_the_task_ends_at_its_last_line_even_if_the_runner_lingers(monkeypatch, tmp_path):
    runner = tmp_path / "python"
    runner.write_text('#!/bin/sh\necho noise\necho \'{"done": "x", "ok": true}\'\nexec sleep 30\n')
    runner.chmod(0o755)
    monkeypatch.setattr(web_task, "python", lambda: runner)
    monkeypatch.setattr(web_task, "chrome", lambda: 1)

    async def main():
        async with asyncio.timeout(10):
            return [event async for event in web_task.run("việc")]

    assert asyncio.run(main()) == [{"done": "x", "ok": True}]
