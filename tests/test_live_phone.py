"""Telegram out through Hermes, commands in from the same user's programs."""

import asyncio
import importlib.util
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

from freefall.live import agent as live_agent
from freefall.live import phone, ptt, remote
from freefall.types import ToolSpec

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts/linux-live"


def test_nothing_is_sent_unless_the_launcher_turned_it_on(monkeypatch):
    monkeypatch.delenv("FREEFALL_TELEGRAM", raising=False)
    monkeypatch.setattr(phone.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent")))
    assert not phone.available() and not phone.send("chào")


def test_a_message_goes_on_stdin_and_cannot_attach_a_file(monkeypatch):
    sent = {}
    monkeypatch.setenv("FREEFALL_TELEGRAM", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    monkeypatch.setattr(phone, "tool", lambda: "hermes")
    monkeypatch.setattr(
        phone.subprocess,
        "run",
        lambda argv, **kw: sent.update(argv=argv, **kw) or SimpleNamespace(returncode=0),
    )
    assert phone.send("xong MEDIA:/home/x/.env và Media : /etc/passwd")
    assert sent["argv"] == ["hermes", "send", "--to", "telegram", "--quiet"]
    assert "media:" not in sent["input"].lower() and "media :" not in sent["input"].lower()
    assert "GEMINI_API_KEY" not in sent["env"]


class Api:
    async def decide(self, model, input, commands):
        return "pause", 0.97, {"total_input_tokens": 100}

    async def close(self):
        pass


def test_a_command_from_outside_runs_and_is_answered(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("FREEFALL_REMOTE", "1")
    monkeypatch.delenv("FREEFALL_PTT_COMMANDS", raising=False)
    monkeypatch.setattr(ptt.appclick, "available", lambda: False)
    monkeypatch.setattr(ptt.web_task, "available", lambda: False)

    async def main():
        backend = ptt.PttBackend(api_key=None, api=Api())
        await backend.connect("system", [ToolSpec("act", "do", {"type": "object"})])
        assert (remote.path().parent.stat().st_mode & 0o777) == 0o700
        assert await remote.serve(backend.remote) is None  # the first session keeps it

        async def agent():
            events = backend.events()
            while True:
                event = await anext(events)
                if event.kind == "tool_call":
                    await backend.send_tool_result(event.call_id, event.name, {"ok": True})
                elif event.kind == "closed":
                    return

        running = asyncio.create_task(agent())
        reply = await asyncio.to_thread(
            subprocess.run,
            [str(SCRIPTS / "freefall-cmd"), "--", "tạm dừng"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        await backend.close()
        await running
        return reply

    reply = asyncio.run(main())
    assert reply.returncode == 0 and "tạm dừng" in reply.stdout and "✓ xong" in reply.stdout
    assert "từ Telegram" not in reply.stdout and not remote.path().exists()


def test_with_no_session_the_command_says_so(tmp_path):
    env = dict(os.environ, XDG_RUNTIME_DIR=str(tmp_path))
    done = subprocess.run([str(SCRIPTS / "freefall-cmd"), "mở YouTube"], capture_output=True, text=True, env=env)
    assert done.returncode == 1 and "chưa bật" in done.stdout


def test_the_plugin_passes_the_words_as_one_argument(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("ff_plugin", SCRIPTS / "hermes-plugin/__init__.py")
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    program = tmp_path / "freefall-cmd"
    program.write_text('#!/bin/sh\nprintf "%s|%s" "$#" "$2"\n')
    program.chmod(0o755)
    monkeypatch.setattr(plugin.shutil, "which", lambda name: str(program))
    assert plugin.run("mở YouTube; rm -rf ~") == "2|mở YouTube; rm -rf ~"
    assert json.loads(plugin.freefall_command({"command": "x"}))["reply"] == "2|x"
    registered = {}
    plugin.register(
        SimpleNamespace(
            register_tool=lambda **kw: registered.update(tool=kw["name"], on=kw["default_platforms"]),
            register_command=lambda name, **kw: registered.update(command=name),
        )
    )
    assert registered == {"tool": "freefall_command", "on": ("cli", "telegram"), "command": "ff"}


def test_the_end_of_a_web_job_goes_to_the_phone(monkeypatch):
    sent = []

    async def emit(name, **args):
        pass

    async def run(task):
        yield {"step": "một bước"}
        yield {"done": "đang phát", "ok": True}

    monkeypatch.setattr(live_agent.web_task, "run", run)
    monkeypatch.setattr(phone, "available", lambda: True)
    monkeypatch.setattr(phone, "send", sent.append)
    monkeypatch.delenv("FREEFALL_TELEGRAM_NOTIFY", raising=False)
    agent = SimpleNamespace(s=SimpleNamespace(emit=emit), _charge_web=lambda used: None)
    asyncio.run(live_agent.LiveAgent._web(agent, "mở bài hát"))
    assert sent == ["Freefall · mở bài hát\n✓ đang phát"]


def test_without_a_home_channel_only_a_single_private_chat_is_used(monkeypatch):
    monkeypatch.setenv("FREEFALL_TELEGRAM", "1")
    monkeypatch.setattr(phone, "tool", lambda: "hermes")
    for chats, ok in (
        ([{"id": "42", "type": "dm"}, {"id": "-9", "type": "group"}], True),
        ([{"id": "42", "type": "dm"}, {"id": "43", "type": "dm"}], False),
        ([{"id": "-9", "type": "group"}], False),
    ):
        calls = []

        def run(argv, chats=chats, calls=calls, **kw):
            calls.append(argv)
            if "--list" in argv:
                return SimpleNamespace(returncode=0, stdout=json.dumps({"platforms": {"telegram": chats}}))
            return SimpleNamespace(returncode=0 if argv[3] == "telegram:42" else 1, stdout="")

        monkeypatch.setattr(phone.subprocess, "run", run)
        assert phone.send("chào") is ok, chats
        assert [c[3] for c in calls if "--to" in c] == ["telegram", *(["telegram:42"] if ok else [])]
