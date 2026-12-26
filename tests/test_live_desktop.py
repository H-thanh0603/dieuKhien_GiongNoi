"""Opening apps for the live model on a GNOME desktop."""

from freefall.live import desktop


def _write(directory, name, body):
    (directory / name).write_text("[Desktop Entry]\nType=Application\n" + body, encoding="utf-8")


def _installed(tmp_path):
    _write(tmp_path, "google-chrome.desktop", "Name=Google Chrome\nGenericName=Web Browser\n")
    _write(tmp_path, "org.gnome.Settings.desktop", "Name=Settings\nName[vi]=Cài đặt\n")
    _write(tmp_path, "telegram-desktop_telegram-desktop.desktop", "Name=Telegram\n")
    _write(tmp_path, "hidden.desktop", "Name=Ghost\nNoDisplay=true\n")
    return desktop.apps([tmp_path])


def test_apps_are_found_by_spoken_name(tmp_path):
    installed = _installed(tmp_path)
    for said, app_id in [
        ("telegram", "telegram-desktop_telegram-desktop.desktop"),
        ("Chrome", "google-chrome.desktop"),
        ("cài đặt", "org.gnome.Settings.desktop"),
        ("Settings", "org.gnome.Settings.desktop"),
    ]:
        assert desktop.find_app(said, installed)[0] == app_id, said
    assert desktop.find_app("mở", installed) is None
    assert desktop.find_app("ghost", installed) is None
    assert desktop.find_app("rm -rf /", installed) is None


def test_a_pinned_app_is_raised_and_another_is_launched(tmp_path, monkeypatch):
    installed = _installed(tmp_path)
    pinned = "['google-chrome.desktop']"
    monkeypatch.setattr(desktop, "_output", lambda *a: pinned if "gsettings" in a else "google-chrome.desktop")
    chrome = desktop.plan("chrome", installed)
    assert chrome["start"] is None and chrome["key"] == "cmd+1" and chrome["what"] == "Google Chrome"
    assert chrome["launch"][:2] == ["gio", "launch"]
    assert desktop.plan("trình duyệt", installed)["key"] == "cmd+1"
    telegram = desktop.plan("Telegram", installed)
    assert telegram["key"] is None and telegram["start"][:2] == ["gio", "launch"]
    page = desktop.plan("https://www.youtube.com/results?search_query=a+b", installed)
    assert page["start"][:2] == ["gio", "open"] and page["key"] == "cmd+1"
    assert "error" in desktop.plan("file:///etc/passwd", installed)


def test_only_a_linux_launcher_turns_it_on(monkeypatch):
    monkeypatch.delenv("FREEFALL_LIVE_OPEN", raising=False)
    assert not desktop.enabled("linux")
    monkeypatch.setenv("FREEFALL_LIVE_OPEN", "1")
    assert desktop.enabled("linux") and not desktop.enabled("macos")


def test_started_apps_do_not_inherit_keys(monkeypatch):
    seen = {}
    monkeypatch.setenv("GEMINI_API_KEY", "secret")
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda argv, **kw: seen.update(kw))
    desktop.start(["gio", "open", "https://example.com"])
    assert "GEMINI_API_KEY" not in seen["env"] and seen["start_new_session"]


def _agent(mode, seen, monkeypatch, answers):
    """Just enough of a LiveAgent to drive `tool_open`."""
    from types import MethodType, SimpleNamespace

    from freefall.live.agent import LiveAgent

    async def emit(kind, **data):
        seen.append(data.get("text"))

    async def act(lines):
        seen.append(lines[0])
        return {"ok": True}

    async def in_front(what, wait_s=2.5):
        return answers.pop(0)

    monkeypatch.setenv("FREEFALL_LIVE_OPEN", "1")
    monkeypatch.setattr(desktop, "close_overview", lambda: None)
    monkeypatch.setattr(desktop, "bring_up", lambda steps: None)  # no window list: the dock and the screen
    monkeypatch.setattr(desktop, "start", lambda argv: seen.append(argv[0]))
    steps = {"start": None, "key": "cmd+1", "what": "Chrome", "launch": ["gio", "launch"], "app": "Chrome"}
    monkeypatch.setattr(desktop, "plan", lambda name: steps)
    agent = SimpleNamespace(
        s=SimpleNamespace(platform="linux", mode=mode, emit=emit), tool_act=act, _in_front=in_front, _log=lambda t: None
    )
    agent._ways_to_open = MethodType(LiveAgent._ways_to_open, agent)
    return lambda: LiveAgent.tool_open(agent, "chrome")


def test_opened_is_only_said_once_the_screen_shows_it(monkeypatch):
    import asyncio
    from contextlib import nullcontext

    def run(mode, answers):
        seen = []
        return asyncio.run(_agent(mode, seen, monkeypatch, answers)()), seen

    result, seen = run("drive", [False, True])
    assert result["ok"] and seen == ["press cmd+1", "Đã mở Chrome"]

    result, seen = run("drive", [True])
    assert result["ok"] and seen == ["Chrome đang ở trước mặt rồi"]

    result, seen = run("drive", [False] * 7)
    click = 'click @"the Chrome icon in the dock at the bottom of the screen"'
    assert not result["ok"] and seen[:3] == ["press cmd+1", click, "gio"]
    assert seen[-1].startswith("Chưa mở được")

    result, seen = run("dry-run", [])
    assert not result["ok"] and "KHÔNG mở" in seen[0] and len(seen) == 1


def _screen(monkeypatch, *states):
    """Windows as they are listed one call after another; the last repeats."""
    states, raised, started = list(states), [], []
    monkeypatch.setattr(desktop, "windows", lambda: states.pop(0) if len(states) > 1 else states[0])
    monkeypatch.setattr(desktop, "activate", lambda i: raised.append(i) or True)
    monkeypatch.setattr(desktop, "start", lambda argv: started.append(argv[-1]))
    monkeypatch.setattr(desktop, "_program", lambda pid: {7: "chrome", 8: "ptyxis", 9: "telegram"}.get(pid, ""))
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    return raised, started


def _win(id, title, pid):
    return {"id": id, "title": title, "pid": pid, "stacking": id}


def _page(url):
    return {"start": ["gio", "open", url], "key": None, "what": url, "launch": None, "app": "Google Chrome"}


def test_the_window_that_got_the_page_is_raised(monkeypatch):
    term = _win(1, "chess chat — claude", 8)
    old = [_win(2, "Docs - Google Chrome", 7), _win(3, "Mail - Google Chrome", 7), term]
    new = [_win(2, "Chess.com - Play Chess - Google Chrome", 7), _win(3, "Mail - Google Chrome", 7), term]
    raised, started = _screen(monkeypatch, old, old, new)
    assert desktop.bring_up(_page("https://www.chess.com")) is True
    assert raised == [2] and started == ["https://www.chess.com"]


def test_a_site_already_shown_is_raised_without_a_second_tab(monkeypatch):
    raised, started = _screen(monkeypatch, [_win(2, "Chess.com - Play - Google Chrome", 7)])
    assert desktop.bring_up(_page("https://www.chess.com/")) is True
    assert raised == [2] and not started
    assert desktop.bring_up(_page("https://www.chess.com/play?x=1")) is True and started  # a search still runs


def test_a_running_app_is_raised_and_a_terminal_naming_it_is_not(monkeypatch):
    steps = {"start": None, "key": "cmd+5", "what": "Telegram", "launch": ["gio", "launch", "/no"], "app": "Telegram"}
    term, chat = _win(1, "fix telegram - Telegram notes", 8), _win(4, "Mẹ – (2)", 9)
    raised, started = _screen(monkeypatch, [term, chat])
    assert desktop.bring_up(steps) is True and raised == [4] and not started
    raised, started = _screen(monkeypatch, [term], [term], [term, chat])
    assert desktop.bring_up(steps) is True and raised == [4] and started == ["/no"]


def test_no_window_is_not_a_success(monkeypatch):
    raised, _ = _screen(monkeypatch, [])
    assert desktop.bring_up(_page("https://x.vn/a"), wait_s=0.05) is False and not raised
    monkeypatch.setattr(desktop, "windows", lambda: None)
    assert desktop.bring_up(_page("https://x.vn/a")) is None


def test_shortcuts_go_to_the_window_they_belong_to(monkeypatch):
    monkeypatch.setattr(desktop, "default_browser", lambda: "google-chrome.desktop")
    monkeypatch.setattr(desktop, "apps", lambda: [("google-chrome.desktop", None, ["Google Chrome"], [])])
    term = dict(_win(1, "youtube notes", 8), focused=True)
    video = _win(2, "Bài hát - YouTube - Google Chrome", 7)
    mail = _win(3, "Mail - Google Chrome", 7)
    raised, _ = _screen(monkeypatch, [video, mail, term])
    assert desktop.aim("youtube") is None and raised == [2]
    assert desktop.aim("browser") is None and raised == [2, 3]
    assert "không phải trình duyệt" in desktop.aim("this_browser") and raised == [2, 3]
    raised, _ = _screen(monkeypatch, [mail, term])
    assert "YouTube" in desktop.aim("youtube") and not raised
    raised, _ = _screen(monkeypatch, [dict(video, focused=True)])
    assert desktop.aim("youtube") is None and desktop.aim("this_browser") is None and not raised
    monkeypatch.setattr(desktop, "windows", lambda: None)
    assert desktop.aim("youtube") is None


def test_act_presses_nothing_when_the_window_is_missing(monkeypatch):
    import asyncio
    from contextlib import nullcontext
    from types import SimpleNamespace

    from freefall.live.agent import LiveAgent

    async def live_act(lines):
        raise AssertionError("nothing may be pressed")

    monkeypatch.setenv("FREEFALL_LIVE_OPEN", "1")
    monkeypatch.setattr(desktop, "aim", lambda window: "không thấy")
    agent = SimpleNamespace(
        s=SimpleNamespace(platform="linux", mode="drive", live_turn=lambda: nullcontext(True), live_act=live_act), act_lock=asyncio.Lock(), denials=0, closed=False, backend=None
    )
    result = asyncio.run(LiveAgent.tool_act(agent, ["press k"], window="youtube"))
    assert result == {"ok": False, "done": [], "error": "không thấy"}


def test_a_live_model_cannot_undo_a_toggle_by_repeating_it(monkeypatch):
    import asyncio
    from contextlib import nullcontext
    from types import SimpleNamespace

    from freefall.live.agent import LiveAgent

    pressed, now = [], [100.0]

    async def live_act(lines):
        pressed.append(lines[0])
        return [lines[0] + " (ok)"]

    async def resolve(line):
        return line, None

    monkeypatch.delenv("FREEFALL_LIVE_OPEN", raising=False)
    agent = SimpleNamespace(
        s=SimpleNamespace(platform="linux", mode="drive", live_turn=lambda: nullcontext(True), live_act=live_act, clock=SimpleNamespace(now=lambda: now[0])),
        act_lock=asyncio.Lock(), denials=0, closed=False,
        backend=SimpleNamespace(),
        utterances=1,
        toggled=None,
        _resolve_line=resolve,
    )

    def press(line):
        return asyncio.run(LiveAgent.tool_act(agent, [line]))

    assert press("press f")["done"] and "note" in press("press f") and pressed == ["press f"]
    press("press pagedown"), press("press pagedown")
    assert pressed.count("press pagedown") == 2  # not a toggle
    agent.utterances = 2
    press("press f")  # asked again
    now[0] += 9
    press("press f")  # long after
    assert pressed.count("press f") == 3
    agent.backend = SimpleNamespace(hears_utterances=True)
    press("press f")
    assert pressed.count("press f") == 4


def test_the_notes_file_reaches_the_prompt_without_its_comments(tmp_path, monkeypatch):
    from freefall.live.agent import live_prompt

    notes = tmp_path / "notes.md"
    notes.write_text("# a comment\nTua nhanh means playback speed.\n", encoding="utf-8")
    monkeypatch.setenv("FREEFALL_LIVE_NOTES", str(notes))
    prompt = live_prompt("linux")
    assert "Tua nhanh means playback speed." in prompt and "a comment" not in prompt


def test_delegation_can_be_turned_off(monkeypatch):
    from freefall.live.agent import live_prompt

    assert "- task(" in live_prompt("linux")
    monkeypatch.setenv("FREEFALL_LIVE_DELEGATE", "0")
    prompt = live_prompt("linux")
    assert "- task(" not in prompt and "- act(" in prompt


def _jpeg(*boxes, size=(960, 540)):
    from io import BytesIO

    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, "black")
    for box in boxes:
        ImageDraw.Draw(image).rectangle(box, fill="white")
    out = BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


def test_a_small_change_counts_and_our_own_notification_does_not():
    from freefall.live.agent import screen_changed

    before = _jpeg()
    assert not screen_changed(before, _jpeg())
    assert screen_changed(before, _jpeg((100, 400, 112, 412)))  # an icon
    assert not screen_changed(before, _jpeg((330, 30, 630, 100)))  # the banner
    assert not screen_changed(before, _jpeg((900, 0, 950, 15)))  # the clock's bar


def test_push_to_talk_looks_whether_a_key_did_anything(monkeypatch):
    import asyncio
    from contextlib import nullcontext
    from types import SimpleNamespace

    from freefall.live import agent as live_agent
    from freefall.types import Frame

    monkeypatch.setattr(live_agent, "SEEN_S", 0.2)
    screen = [Frame(_jpeg(), 960, 540, 0.0, seq=1)]

    def press(effect):
        async def live_act(lines):
            if effect:
                screen[0] = Frame(effect, 960, 540, 1.0, seq=screen[0].seq + 1)
            return [f"{lines[0]} (ok)"]

        async def main():
            agent = SimpleNamespace(
                s=SimpleNamespace(
                    platform="linux",
                    mode="drive", live_turn=lambda: nullcontext(True),
                    live_act=live_act,
                    clock=SimpleNamespace(now=lambda: 0.0),
                    ring=SimpleNamespace(newest=lambda: screen[0]),
                ),
                act_lock=asyncio.Lock(), denials=0, closed=False,
                backend=SimpleNamespace(hears_utterances=True),
            )

            async def resolve(line):
                return line, None

            agent._resolve_line = resolve
            return await live_agent.LiveAgent.tool_act(agent, ["press pagedown"])

        return asyncio.run(main())

    assert press(None)["unchanged"] is True
    assert "unchanged" not in press(_jpeg((100, 100, 300, 300)))
