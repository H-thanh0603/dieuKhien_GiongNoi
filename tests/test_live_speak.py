"""The local voice, and the short memory of push-to-talk."""

import asyncio
import hashlib
import io
import tarfile
from types import SimpleNamespace

import pytest

from freefall.live import agent as live_agent
from freefall.live import ptt, speak
from freefall.types import ToolSpec


def test_marks_and_addresses_are_not_read_and_long_text_is_cut():
    assert speak.spoken("🪽 ✓ **Xong** xem https://x.y/z?a=1 nhé") == "Xong xem đường dẫn nhé"
    long = "Câu một. " * 80
    assert len(speak.spoken(long)) <= speak.MAX_CHARS and speak.spoken(long).endswith(".")


def test_english_words_are_spelled_for_the_voice():
    assert speak.spoken("Mở tab YouTube cho Hermes") == "Mở táp diu túp cho hơ mét"


def test_phonemes_keep_the_pauses(monkeypatch):
    monkeypatch.setattr(
        speak.subprocess, "run", lambda argv, input, **kw: SimpleNamespace(stdout=f" {input.strip()}\n")
    )
    assert speak.phonemes("một, hai") == "^" + speak.unicodedata.normalize("NFD", "một, hai.") + "$"


def test_silent_unless_turned_on(monkeypatch, tmp_path):
    monkeypatch.delenv("FREEFALL_SPEAK", raising=False)
    monkeypatch.setenv("FREEFALL_SPEAK_DIR", str(tmp_path))
    assert asyncio.run(speak.chunks("chào")) == []


def test_an_archive_with_another_hash_is_not_opened(monkeypatch, tmp_path):
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:bz2") as tar:
        tar.addfile(tarfile.TarInfo(f"{speak.NAME}/{speak.MODEL}"))
    monkeypatch.setattr(speak.urllib.request, "urlretrieve", lambda url, to: to.write_bytes(packed.getvalue()))
    with pytest.raises(RuntimeError):
        speak.install(tmp_path / speak.NAME)
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(speak, "SHA256", hashlib.sha256(packed.getvalue()).hexdigest())
    assert (speak.install(tmp_path / speak.NAME) / speak.MODEL).is_file()


class Api:
    def __init__(self):
        self.bodies = []

    async def decide(self, model, input, commands):
        return ptt.OTHER, 0.9, {}

    async def generate(self, model, body):
        self.bodies.append(body)
        return {"candidates": [{"content": {"role": "model", "parts": [{"text": "Bạn muốn video nào?"}]}}]}

    async def close(self):
        pass


def test_the_helper_is_told_what_came_before_and_replies_are_read(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.delenv("FREEFALL_REMOTE", raising=False)
    for module in (ptt.appclick, ptt.web_task, ptt.phone, ptt.hermes):
        monkeypatch.setattr(module, "available", lambda: False)

    async def chunks(text):
        return [text.encode()]

    monkeypatch.setattr(ptt.speak, "available", lambda: True)
    monkeypatch.setattr(ptt.speak, "chunks", chunks)
    api, seen = Api(), []

    async def main():
        backend = ptt.PttBackend(api_key=None, api=api)
        await backend.connect("system", [ToolSpec("say", "s", {"type": "object"})])
        events = backend.events()
        for said in ("tìm video mèo", "cái thứ hai"):
            await backend.send_text(said)
            while (event := await anext(events)).kind != "turn_complete":
                seen.append(event)
        await backend.close()

    asyncio.run(asyncio.wait_for(main(), 20))
    first, second = (b["contents"][0]["parts"][0]["text"] for b in api.bodies)
    assert "Earlier" not in first and "tìm video mèo" in second and "Bạn muốn video nào?" in second
    kinds = [e.kind for e in seen]
    assert kinds[0] == "interrupted" and kinds.count("audio_out") == 2


def test_the_agent_reads_a_question_out_only_when_the_client_plays(monkeypatch):
    played = []

    async def chunks(text):
        return [b"pcm"]

    async def emit(name, **args):
        pass

    async def emit_media(kind, data):
        played.append(data)

    monkeypatch.setattr(live_agent.speak, "chunks", chunks)
    for plays, count in ((False, 0), (True, 1)):
        played.clear()
        agent = SimpleNamespace(speak=plays, s=SimpleNamespace(emit=emit, emit_media=emit_media))
        asyncio.run(live_agent.LiveAgent._voice(agent, "gì cơ?"))
        assert len(played) == count
