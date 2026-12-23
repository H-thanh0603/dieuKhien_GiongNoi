"""Jobs for Hermes Agent: confirmed at the machine, then run beside the session."""

import asyncio
from types import SimpleNamespace

from freefall.live import agent as live_agent
from freefall.live import hermes, phone, ptt
from freefall.types import ToolSpec


class Api:
    """The decision model and the helper: the helper always wants Hermes."""

    def __init__(self, confirm=("other", 0.9)):
        self.confirm, self.asked, self.declared = confirm, [], []

    async def decide(self, model, input, commands):
        return ptt.OTHER, 0.9, {}

    async def _choose(self, model, input, questions):
        self.asked.append(input)
        return (*self.confirm, {})

    async def generate(self, model, body):
        names = [d["name"] for d in body["tools"][0]["functionDeclarations"]]
        self.declared.append(names)
        call = {"functionCall": {"name": "ask_hermes", "args": {"task": "nhắc tôi 9h tối ôn bài"}}}
        return {"candidates": [{"content": {"role": "model", "parts": [call]}}]}

    async def close(self):
        pass


def talk(monkeypatch, tmp_path, requests, api=None):
    """Run requests ("text", or ("remote", text)); (tool calls, what was shown)."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.delenv("FREEFALL_PTT_COMMANDS", raising=False)
    monkeypatch.delenv("FREEFALL_REMOTE", raising=False)
    for module, ok in ((ptt.appclick, False), (ptt.web_task, False), (ptt.phone, False), (ptt.hermes, True)):
        monkeypatch.setattr(module, "available", lambda ok=ok: ok)
    api = api or Api()
    calls, shown = [], []

    async def main():
        backend = ptt.PttBackend(api_key=None, api=api)
        await backend.connect("system", [ToolSpec("say", "s", {"type": "object"})])
        events = backend.events()

        async def turn():
            while True:
                event = await anext(events)
                if event.kind == "tool_call":
                    calls.append((event.name, event.args))
                    await backend.send_tool_result(event.call_id, event.name, {"ok": True})
                elif event.kind == "transcript_out":
                    shown.append(event.text.strip())
                elif event.kind == "turn_complete":
                    return

        for request in requests:
            if isinstance(request, tuple):
                reply = asyncio.create_task(backend.remote(request[1]))
                await turn()
                await reply
            else:
                await backend.send_text(request)
                await turn()
        await backend.close()

    asyncio.run(asyncio.wait_for(main(), 20))
    return calls, "\n".join(shown)


def test_nothing_is_sent_until_the_user_agrees(monkeypatch, tmp_path):
    calls, shown = talk(monkeypatch, tmp_path, ["nhờ Hermes nhắc tôi 9h tối ôn bài"])
    assert calls == [] and "Nói “đồng ý”" in shown


def test_agreeing_sends_the_sentence_that_was_read_back(monkeypatch, tmp_path):
    api = Api()
    calls, _ = talk(monkeypatch, tmp_path, ["nhờ Hermes ...", "Đồng ý."], api)
    assert calls == [("ask_hermes", {"task": "nhắc tôi 9h tối ôn bài"})] and api.asked == []


def test_refusing_drops_it_and_a_later_yes_does_nothing(monkeypatch, tmp_path):
    calls, shown = talk(monkeypatch, tmp_path, ["nhờ Hermes ...", "hủy", "đồng ý"], Api())
    assert all(name != "ask_hermes" for name, _ in calls) and "đã bỏ" in shown


def test_an_unsure_answer_is_not_agreement(monkeypatch, tmp_path):
    for confirm, sent in ((("yes", 0.95), True), (("yes", 0.5), False), (("other", 0.99), False)):
        calls, _ = talk(monkeypatch, tmp_path, ["nhờ Hermes ...", "ừ thì được đấy"], Api(confirm))
        assert bool(calls) is sent, confirm


def test_a_command_from_outside_can_neither_ask_nor_agree(monkeypatch, tmp_path):
    api = Api()
    calls, shown = talk(monkeypatch, tmp_path, [("remote", "nhờ Hermes xóa hết")], api)
    assert calls == [] and "trên máy" in shown and "ask_hermes" not in api.declared[0]
    calls, _ = talk(monkeypatch, tmp_path, ["nhờ Hermes ...", ("remote", "đồng ý")])
    assert calls == []


def fake_hermes(monkeypatch, tmp_path, script):
    program = tmp_path / "hermes"
    program.write_text("#!/bin/sh\n" + script)
    program.chmod(0o755)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(phone, "tool", lambda: str(program))
    monkeypatch.setattr(phone, "only_dm", lambda: "telegram:42")


def test_the_conversation_is_resumed_until_the_model_changes(monkeypatch, tmp_path):
    fake_hermes(
        monkeypatch,
        tmp_path,
        'echo "$@" >> "$(dirname "$0")/argv"; cat >> "$(dirname "$0")/in"; echo >> "$(dirname "$0")/in"\n'
        'echo xong; echo "session_id: s1" >&2\n',
    )
    monkeypatch.setenv("FREEFALL_HERMES_MODEL", "m1")
    monkeypatch.delenv("FREEFALL_HERMES_PROVIDER", raising=False)
    assert asyncio.run(hermes.ask("một")) == (True, "xong")
    asyncio.run(hermes.ask("hai"))
    monkeypatch.setenv("FREEFALL_HERMES_MODEL", "m2")
    asyncio.run(hermes.ask("ba"))
    argv = (tmp_path / "argv").read_text().splitlines()
    assert argv == [
        "chat --query-file - -Q -m m1",
        "chat --query-file - -Q --resume s1",
        "chat --query-file - -Q -m m2",
    ]
    said = (tmp_path / "in").read_text()
    assert said.count('deliver="telegram:42"') == 2 and "Yêu cầu: một" in said and "\nhai\n" in said
    assert "--yolo" not in " ".join(argv)


def test_a_failure_is_reported_and_not_resumed(monkeypatch, tmp_path):
    fake_hermes(monkeypatch, tmp_path, 'echo "HTTP 404"; echo "session_id: s1" >&2; exit 1\n')
    assert asyncio.run(hermes.ask("một")) == (False, "HTTP 404")
    assert hermes._resume() is None


def test_stopping_kills_the_job(monkeypatch, tmp_path):
    fake_hermes(monkeypatch, tmp_path, 'sleep 30 & echo $! > "$(dirname "$0")/pid"; wait\n')

    async def main():
        job = asyncio.create_task(hermes.ask("lâu"))
        while not (tmp_path / "pid").exists() or not (tmp_path / "pid").read_text().strip():
            await asyncio.sleep(0.05)
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        await asyncio.sleep(0.2)

    asyncio.run(asyncio.wait_for(main(), 20))
    try:
        with open(f"/proc/{(tmp_path / 'pid').read_text().strip()}/stat") as f:
            assert f.read().split()[2] == "Z"
    except FileNotFoundError:
        pass


def test_the_answer_reaches_the_window_and_the_phone(monkeypatch):
    said, sent = [], []

    async def emit(name, **args):
        said.append(args["text"])

    async def ask(task):
        return True, "dòng một\ndòng hai"

    monkeypatch.setattr(live_agent.hermes, "ask", ask)
    monkeypatch.setattr(phone, "available", lambda: True)
    monkeypatch.setattr(phone, "send", lambda text, limit: sent.append(text))
    monkeypatch.delenv("FREEFALL_TELEGRAM_NOTIFY", raising=False)
    asyncio.run(live_agent.LiveAgent._hermes(SimpleNamespace(s=SimpleNamespace(emit=emit)), "tìm hiểu"))
    assert said == ["🪽 ✓ dòng một dòng hai"] and sent == ["Hermes · tìm hiểu\ndòng một\ndòng hai"]


def test_previews_of_written_files_are_left_out(monkeypatch, tmp_path):
    fake_hermes(monkeypatch, tmp_path, "printf '  ┊ review diff\\n  │ +print(1)\\nĐã đặt nhắc.\\n'\n")
    assert asyncio.run(hermes.ask("một")) == (True, "Đã đặt nhắc.")
