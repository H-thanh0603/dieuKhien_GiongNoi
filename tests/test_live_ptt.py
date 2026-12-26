"""Push-to-talk: a decision model for known commands, a helper for the rest."""

import asyncio
import base64
import io
import json
import struct
import wave
from pathlib import Path

import pytest

from freefall.live import ear, ptt
from freefall.types import Frame, ToolSpec

RATE = 24000


class FakeApi:
    def __init__(self, choice="pause", confidence=0.97, turns=()):
        self.choice, self.confidence = choice, confidence
        self.turns = list(turns)
        self.bodies = []

    async def decide(self, model, input, commands):
        self.input = input
        if self.choice is None:
            raise RuntimeError("Google trả lỗi 503")
        return self.choice, self.confidence, {"total_input_tokens": 300}

    async def generate(self, model, body):
        self.bodies.append(json.loads(json.dumps(body)))
        parts = self.turns.pop(0) if self.turns else [{"text": "Dạ."}]
        usage = {"promptTokensDetails": [{"modality": "TEXT", "tokenCount": 1000}], "candidatesTokenCount": 10}
        return {"candidates": [{"content": {"role": "model", "parts": parts}}], "usageMetadata": usage}

    async def close(self):
        pass


def run(api, monkeypatch, tmp_path, results=None, audio=RATE * 2, ear=None, heard=None):
    """One spoken request; (tool calls, shown text, backend)."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))  # never the user's own Chrome
    monkeypatch.delenv("FREEFALL_PTT_COMMANDS", raising=False)
    monkeypatch.setattr(ptt, "SETTLE_S", 0)
    # Never what happens to be installed here.
    monkeypatch.setattr(ptt.appclick, "available", lambda: False)
    monkeypatch.setattr(ptt.web_task, "available", lambda: False)

    async def main():
        backend = ptt.PttBackend(api_key=None, api=api, ear=ear)
        await backend.connect("system", [ToolSpec("act", "do", {"type": "object"})])
        await backend.send_frame(Frame(b"jpeg", 10, 10, 0.0, seq=1))
        await backend.send_audio(b"\1\0" * (audio // 2), RATE)
        calls, shown = [], []
        events = backend.events()
        while True:
            event = await asyncio.wait_for(anext(events), 2)
            if event.kind == "tool_call":
                calls.append((event.name, event.args))
                reply = (results or {}).get(event.name, {"ok": True})
                await backend.send_tool_result(event.call_id, event.name, reply)
            elif event.kind == "transcript_in" and heard is not None:
                heard.append(event.text)
            elif event.kind == "transcript_out":
                shown.append(event.text)
            elif event.kind == "turn_complete":
                break
        await backend.close()
        return calls, "".join(shown), backend

    return asyncio.run(main())


def test_a_known_command_runs_without_the_helper(monkeypatch, tmp_path):
    api = FakeApi("speed_150")
    calls, shown, backend = run(api, monkeypatch, tmp_path)
    assert calls == [("act", {"lines": ["press shift+.", "press shift+."], "window": "youtube"})]
    assert not api.bodies and "1,5" in shown
    assert backend.dollars == 300 * 0.10 / 1e6
    with wave.open(io.BytesIO(base64.b64decode(api.input[0]["data"]))) as w:
        assert w.getframerate() == RATE and w.getnframes() == RATE
    row = json.loads((tmp_path / "freefall-live/ptt.jsonl").read_text())
    assert row["route"] == "command" and row["audio_s"] == 1.0


def test_opening_uses_the_open_tool(monkeypatch, tmp_path):
    calls, _, _ = run(FakeApi("open_chess"), monkeypatch, tmp_path)
    assert calls == [("open", {"name": "https://www.chess.com"})]


def test_talk_that_is_not_a_command_does_nothing(monkeypatch, tmp_path):
    api = FakeApi(ptt.NOT_A_COMMAND)
    calls, shown, _ = run(api, monkeypatch, tmp_path)
    assert not calls and not api.bodies and "bỏ qua" in shown


def test_doubt_and_other_requests_go_to_the_helper_with_the_screen(monkeypatch, tmp_path):
    search = [{"functionCall": {"name": "open", "args": {"name": "https://x.vn"}}}]
    for choice, confidence in ((ptt.OTHER, 0.99), ("close_tab", 0.85), ("pause", 0.4), (None, 0)):
        api = FakeApi(choice, confidence, turns=[search, []])
        calls, _, backend = run(api, monkeypatch, tmp_path)
        assert calls == [("open", {"name": "https://x.vn"})], choice
        parts = api.bodies[0]["contents"][0]["parts"]
        assert [p.get("inlineData", {}).get("mimeType") for p in parts[:2]] == ["image/jpeg", "audio/wav"]
        assert len(api.bodies) == 2  # one look to see whether anything is left
        assert backend.dollars > 1000 * 0.25 / 1e6


def test_the_next_step_sees_the_new_screen(monkeypatch, tmp_path):
    first = [{"functionCall": {"name": "open", "args": {"name": "Telegram"}}, "thoughtSignature": "s"}]
    then = [{"functionCall": {"name": "act", "args": {"lines": ["press k"]}}}]
    api = FakeApi(ptt.OTHER, turns=[first, then, []])
    calls, _, _ = run(api, monkeypatch, tmp_path)
    assert [c[0] for c in calls] == ["open", "act"]
    again = api.bodies[1]["contents"]
    assert again[1]["parts"][0]["thoughtSignature"] == "s"
    reply, screen, note = again[2]["parts"]
    assert reply["functionResponse"]["response"] == {"ok": True}
    assert screen["inlineData"]["mimeType"] == "image/jpeg" and note["text"] == ptt.NEXT


def test_a_failed_step_is_reported_by_us_not_by_the_model(monkeypatch, tmp_path):
    call = [{"functionCall": {"name": "open", "args": {"name": "x"}}}]
    api = FakeApi(ptt.OTHER, turns=[call, [{"text": "Xong rồi ạ."}]])
    _, shown, _ = run(api, monkeypatch, tmp_path, results={"open": {"ok": False, "error": "no"}})
    assert len(api.bodies) == 1 and "✗ chưa làm được" in shown and "Xong" not in shown


def test_a_bad_act_line_gets_one_more_go(monkeypatch, tmp_path):
    call = [{"functionCall": {"name": "act", "args": {"lines": ["click x"]}}}]
    claim = [{"text": "Xong rồi ạ."}, {"functionCall": {"name": "say", "args": {"text": "Đã xong"}}}]
    for turns, rounds in (([call, call], 2), ([call, claim], 2)):
        api = FakeApi(ptt.OTHER, turns=list(turns))
        calls, shown, _ = run(api, monkeypatch, tmp_path, results={"act": {"ok": False, "error": "no"}})
        assert len(api.bodies) == rounds and "✗ chưa làm được" in shown
        assert "Xong" not in shown and "say" not in [c[0] for c in calls]


class FakeEar:
    def __init__(self, words):
        self.words = words

    def hear(self, sound):
        if self.words is None:
            raise RuntimeError("broken")
        return self.words


def test_the_local_transcript_goes_along_with_the_audio(monkeypatch, tmp_path):
    api = FakeApi(ptt.OTHER, turns=[[{"text": "Dạ."}]])
    heard = []
    said = "mở telegram của Nam"  # more than a known command: it goes to the models
    run(api, monkeypatch, tmp_path, ear=FakeEar(said), heard=heard)
    assert heard == [said]
    assert [p["type"] for p in api.input] == ["audio", "text"] and api.input[1]["text"] == said
    assert said in api.bodies[0]["contents"][0]["parts"][-1]["text"]
    assert "telegram" not in (tmp_path / "freefall-live/ptt.jsonl").read_text()  # no words in the log


def test_a_hum_is_not_sent_anywhere(monkeypatch, tmp_path):
    api = FakeApi()
    calls, shown, backend = run(api, monkeypatch, tmp_path, ear=FakeEar("ừ"))
    assert not calls and not hasattr(api, "input") and backend.dollars == 0 and "không nghe thấy" in shown


def test_a_broken_ear_leaves_the_audio(monkeypatch, tmp_path):
    api = FakeApi("pause")
    calls, shown, _ = run(api, monkeypatch, tmp_path, ear=FakeEar(None))
    assert calls == [("act", {"lines": ["press k"], "window": "youtube"})] and [p["type"] for p in api.input] == [
        "audio"
    ]
    assert "lỗi" in shown


def test_the_hotword_vocabulary_is_read_from_the_model():
    def piece(word, score):
        body = b"\x0a" + bytes([len(word)]) + word + b"\x15" + struct.pack("<f", score) + b"\x18\x01"
        return b"\x0a" + bytes([len(body)]) + body

    model = piece(b"<unk>", 0) + piece("▁MỞ".encode(), -2.5)
    assert ear.bpe_vocab(model + b"\x12\x02\x08\x01") == "<unk>\t0.0\n▁MỞ\t-2.5\n"


def test_a_download_with_the_wrong_hash_is_not_kept(monkeypatch, tmp_path):
    monkeypatch.setattr(ear.urllib.request, "urlretrieve", lambda url, path: Path(path).write_bytes(b"other"))
    with pytest.raises(RuntimeError, match="sai mã"):
        ear.install(tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_command_that_could_not_run_says_why(monkeypatch, tmp_path):
    refused = {"act": {"ok": False, "error": "không thấy cửa sổ nào đang hiện YouTube"}}
    _, shown, _ = run(FakeApi("pause"), monkeypatch, tmp_path, results=refused)
    assert "✗ chưa làm được: không thấy cửa sổ" in shown
    commands = ptt.load_commands()
    assert commands["close_tab"].window == "this_browser" and commands["scroll_down"].window == ""


class PickingApi(FakeApi):
    def __init__(self, element="e1", sure=0.9, **kw):
        super().__init__("click_on_page", **kw)
        self.element, self.sure = element, sure

    async def pick(self, model, input, criteria):
        self.criteria = criteria
        return self.element, self.sure, {"total_input_tokens": 500}


LOOK = {
    "ok": True,
    "elements": [{"n": 0, "kind": "link", "label": "Trang chủ"}, {"n": 1, "kind": "button", "label": "Đăng ký"}],
}


def _page(monkeypatch, tmp_path, api, results):
    monkeypatch.setattr(ptt.page, "available", lambda: True)
    return run(api, monkeypatch, tmp_path, results=results)


def test_something_named_on_the_page_is_clicked(monkeypatch, tmp_path):
    api = PickingApi()
    calls, shown, backend = _page(monkeypatch, tmp_path, api, {"page": LOOK})
    assert calls == [("page", {"op": "look"}), ("page", {"op": "click", "n": 1})]
    assert api.criteria["e1"] == "button: Đăng ký" and "none" in api.criteria
    assert "đã bấm “Đăng ký”" in shown and not api.bodies
    assert backend.dollars == 800 * 0.10 / 1e6


def test_a_name_that_is_not_clear_on_the_page_goes_to_the_helper(monkeypatch, tmp_path):
    for element, sure in (("none", 0.99), ("e1", 0.3), ("e9", 0.99)):
        api = PickingApi(element, sure, turns=[[{"text": "Dạ."}]])
        calls, _, _ = _page(monkeypatch, tmp_path, api, {"page": LOOK})
        assert calls == [("page", {"op": "look"})] and len(api.bodies) == 1, element


def test_without_the_extension_the_page_command_is_not_offered(monkeypatch, tmp_path):
    offered = {}

    class Api(FakeApi):
        async def decide(self, model, input, commands):
            offered.update(commands)
            return await super().decide(model, input, commands)

    run(Api("pause"), monkeypatch, tmp_path)
    assert "pause" in offered and "click_on_page" not in offered


def test_a_click_of_the_key_sends_nothing(monkeypatch, tmp_path):
    async def main():
        api = FakeApi()
        backend = ptt.PttBackend(api_key=None, api=api)
        await backend.send_audio(b"\0\0" * 1000, RATE)
        return backend.requests.qsize()

    assert asyncio.run(main()) == 0


def test_the_users_own_commands_are_added(tmp_path, capsys):
    path = tmp_path / "c.json"
    path.write_text(
        json.dumps([{"id": "lichess", "say": "mở lichess", "when": "open lichess", "open": "https://lichess.org"}])
    )
    commands = ptt.load_commands(str(path))
    assert commands["lichess"].open == "https://lichess.org" and "pause" in commands
    assert "lichess" in ptt.question(commands)["intent"]["criteria"]
    path.write_text('[{"id": "x", "say": "x", "when": "x"}]')
    assert "x" not in ptt.load_commands(str(path)) and "bỏ qua" in capsys.readouterr().err


def _journal(tmp_path):
    return json.loads((tmp_path / "freefall-live/ptt.jsonl").read_text())


def test_a_screen_that_did_not_change_is_said_and_noted(monkeypatch, tmp_path):
    still = {"act": {"ok": True, "unchanged": True}}
    _, shown, _ = run(FakeApi("scroll_down"), monkeypatch, tmp_path, results=still)
    assert "⚠ màn hình không đổi" in shown
    assert _journal(tmp_path)["outcome"] == "unchanged"


def test_the_helper_is_not_told_that_nothing_changed(monkeypatch, tmp_path):
    press = [{"functionCall": {"name": "act", "args": {"lines": ["press k"]}}}]
    api = FakeApi(ptt.OTHER, turns=[press, []])
    _, shown, _ = run(api, monkeypatch, tmp_path, results={"act": {"ok": True, "unchanged": True}})
    assert "⚠" in shown and "unchanged" not in json.dumps(api.bodies)


def test_the_journal_says_how_each_request_ended(monkeypatch, tmp_path):
    refused = {"act": {"ok": False, "error": "không thấy cửa sổ"}}
    for api, results, outcome in (
        (FakeApi("pause"), None, "ok"),
        (FakeApi("pause"), refused, "failed"),
        (FakeApi(ptt.NOT_A_COMMAND), None, "ignored"),
        (FakeApi(ptt.OTHER), None, "answered"),
    ):
        (tmp_path / "freefall-live/ptt.jsonl").unlink(missing_ok=True)
        run(api, monkeypatch, tmp_path, results=results)
        assert _journal(tmp_path)["outcome"] == outcome
