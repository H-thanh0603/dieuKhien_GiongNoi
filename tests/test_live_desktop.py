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
