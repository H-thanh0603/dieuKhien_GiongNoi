"""What push-to-talk settles without Google, or with less of it (shortcuts.py)."""

import asyncio
import json
import stat

from test_live_ptt import FakeApi, FakeEar, run

from freefall.live import ptt, shortcuts

SEARCH = "tìm nhạc không lời trên youtube"
OPEN = [{"functionCall": {"name": "open", "args": {"name": "https://www.youtube.com/results?search_query=x"}}}]
ACT = [{"functionCall": {"name": "act", "args": {"lines": ["press k"]}}}]
LOOK = [{"functionCall": {"name": "look_at_screen", "args": {}}}]


def say(words, monkeypatch, tmp_path, turns=(), **kw):
    api = FakeApi(ptt.OTHER, turns=list(turns))
    calls, shown, backend = run(api, monkeypatch, tmp_path, ear=FakeEar(words), **kw)
    return api, calls, shown, backend


def images(body):
    return sum(p.get("inlineData", {}).get("mimeType") == "image/jpeg" for t in body["contents"] for p in t["parts"])


def test_a_whole_known_sentence_asks_nobody(monkeypatch, tmp_path):
    for words, expected in (
        ("Cuộn xuống.", ("act", {"lines": ["press pagedown"]})),
        ("cuộn xuống giúp tôi đi", ("act", {"lines": ["press pagedown"]})),
        ("mở YouTube", ("open", {"name": "https://www.youtube.com"})),
    ):
        api, calls, _, backend = say(words, monkeypatch, tmp_path)
        assert calls == [expected], words
        assert not hasattr(api, "input") and not api.bodies and backend.dollars == 0
    row = json.loads((tmp_path / "freefall-live/ptt.jsonl").read_text().splitlines()[-1])
    assert row["route"] == "local" and row["choice"] == "open_youtube"


def test_anything_more_or_less_than_the_sentence_goes_to_the_models(monkeypatch, tmp_path):
    commands = ptt.load_commands()
    for words in ("đừng cuộn xuống", "cuộn xuống rồi bấm vào đó", "cuộn", "đóng tab", "dừng lại", ""):
        assert shortcuts.match(words, commands) is None, words
    monkeypatch.setenv("FREEFALL_PTT_LOCAL", "0")
    assert shortcuts.match("cuộn xuống", commands) is None


def test_a_users_own_command_is_local_only_for_the_phrases_given(tmp_path):
    path = tmp_path / "commands.json"
    path.write_text(
        json.dumps(
            [
                {"id": "docs", "say": "mở Docs", "when": "open docs", "open": "https://docs.google.com", "phrases": ["mở docs"]},
                {"id": "pause", "say": "dán", "when": "paste", "keys": ["ctrl+v"]},
            ]
        )
    )
    commands = ptt.load_commands(str(path))
    assert shortcuts.match("mở docs", commands).id == "docs"
    assert shortcuts.match("tạm dừng", commands) is None  # no longer the built-in thing


def test_a_search_starts_without_the_picture_and_stays_without(monkeypatch, tmp_path):
    api, calls, _, _ = say(SEARCH, monkeypatch, tmp_path, turns=[OPEN, []])
    assert [c[0] for c in calls] == ["open"]
    assert [images(b) for b in api.bodies] == [0, 0]
    assert api.bodies[0]["generationConfig"]["mediaResolution"] == "MEDIA_RESOLUTION_MEDIUM"


def test_the_helper_may_ask_to_see(monkeypatch, tmp_path):
    api, calls, _, _ = say("mở video của Sơn Tùng", monkeypatch, tmp_path, turns=[LOOK, ACT, []])
    assert [c[0] for c in calls] == ["act"]  # looking is not a tool of the agent's
    assert [images(b) for b in api.bodies] == [0, 1, 1]  # only the newest picture each time
    assert not (tmp_path / "freefall-live/learned.json").exists()  # it took the screen: not remembered


def test_words_that_point_at_the_screen_take_the_picture(monkeypatch, tmp_path):
    api, _, _, _ = say("mở bài thứ hai", monkeypatch, tmp_path, turns=[[{"text": "Dạ."}]])
    assert images(api.bodies[0]) == 1


def test_the_same_job_twice_is_remembered(monkeypatch, tmp_path):
    for _ in range(2):
        api, calls, _, _ = say(SEARCH, monkeypatch, tmp_path, turns=[OPEN, []])
        assert api.bodies
    api, calls, shown, backend = say(SEARCH, monkeypatch, tmp_path)
    assert calls == [("open", OPEN[0]["functionCall"]["args"])]
    assert not api.bodies and not hasattr(api, "input") and backend.dollars == 0 and "đã nhớ" in shown
    file = tmp_path / "freefall-live/learned.json"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600


    async def forget():
        backend = ptt.PttBackend(api_key=None, api=FakeApi(), ear=FakeEar("quên lệnh đó"))
        assert backend.learned.recall(SEARCH)  # as after replaying it
        await backend._handle("audio", b"", 1.0)
        assert backend.learned.recall(SEARCH) is None

    asyncio.run(forget())


def test_a_dry_run_neither_learns_nor_forgets(monkeypatch, tmp_path):
    for _ in range(2):
        say(SEARCH, monkeypatch, tmp_path, turns=[OPEN, []])
    file = tmp_path / "freefall-live/learned.json"
    before = file.read_text()

    async def dry():
        backend = ptt.PttBackend(api_key=None, api=FakeApi(), ear=FakeEar(SEARCH))
        backend.acting = lambda: False
        work = asyncio.create_task(backend._handle("audio", b"", 1.0))
        event = await backend.out.get()
        while event.kind != "tool_call":
            event = await backend.out.get()
        await backend.send_tool_result(event.call_id, event.name, {"ok": False, "error": "dry-run mode"})
        await work

    asyncio.run(dry())
    assert file.read_text() == before


def test_a_remembered_job_that_fails_is_forgotten(monkeypatch, tmp_path):
    for _ in range(2):
        say(SEARCH, monkeypatch, tmp_path, turns=[OPEN, []])
    api, _, shown, _ = say(SEARCH, monkeypatch, tmp_path, results={"open": {"ok": False, "error": "no"}})
    assert not api.bodies and "đã quên" in shown
    assert json.loads((tmp_path / "freefall-live/learned.json").read_text()) == {}


def test_what_failed_or_could_do_harm_is_not_remembered(monkeypatch, tmp_path):
    enter = [{"functionCall": {"name": "act", "args": {"lines": ['type "xin chào"', "press enter"]}}}]
    for _ in range(2):
        say("gõ xin chào", monkeypatch, tmp_path, turns=[enter, []])
        say(SEARCH, monkeypatch, tmp_path, turns=[OPEN, []], results={"open": {"ok": False, "error": "no"}})
    assert not (tmp_path / "freefall-live/learned.json").exists()
    for lines in (["press enter"], ["press delete"], ["press ctrl+w"], ['click @"Gửi"'], ['type "a"'], []):
        assert not shortcuts.replayable("act", {"lines": lines}), lines
    assert not shortcuts.replayable("page", {"op": "click"})


def test_a_file_someone_edited_cannot_add_a_dangerous_step(tmp_path):
    file = tmp_path / "learned.json"
    file.write_text(json.dumps({"mở x": {"seen": 9, "calls": [["act", {"lines": ["press enter"]}]]}}))
    assert shortcuts.Learned(file).recall("mở x") is None


def test_more_sentences_for_a_built_in_command(tmp_path):
    path = tmp_path / "commands.json"
    path.write_text(json.dumps([{"id": "scroll_down", "phrases": ["vụn xuống"]}]))
    commands = ptt.load_commands(str(path))
    assert shortcuts.match("vụn xuống", commands).keys == ("press pagedown",)
    assert shortcuts.match("cuộn xuống", commands).id == "scroll_down"
