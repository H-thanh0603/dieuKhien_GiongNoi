"""Open an app or a web page on a GNOME desktop, for the live model.

Typing an app's name into the Activities overview does not work for the Linux
client: it types by pasting, and Wayland gives the clipboard tool no focus
while the overview is up. So apps are opened by their desktop entry instead.
Wayland gives a window opened from the background no focus. With the WinRects
GNOME Shell extension (part of cua-driver) its window is found and activated
through D-Bus. Without it, an app pinned to the dock is raised with Super+<its
position>.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

# Spoken names that no desktop entry carries.
BROWSER_WORDS = {"browser", "web browser", "trình duyệt", "trình duyệt web"}
# GNOME translates these through gettext, so their entries hold English only.
ALIASES = {
    "cài đặt": "org.gnome.Settings.desktop",
    "thiết lập": "org.gnome.Settings.desktop",
    "tệp": "org.gnome.Nautilus.desktop",
    "quản lý tệp": "org.gnome.Nautilus.desktop",
    "thư mục": "org.gnome.Nautilus.desktop",
    "máy tính": "org.gnome.Calculator.desktop",
    # Program names the model tends to guess.
    "gnome-control-center": "org.gnome.Settings.desktop",
    "system settings": "org.gnome.Settings.desktop",
    "gnome-terminal": "org.gnome.Ptyxis.desktop",
}


def enabled(platform: str | None) -> bool:
    """Only for a brain on the machine it drives (the launcher sets this)."""
    return platform == "linux" and os.environ.get("FREEFALL_LIVE_OPEN") == "1"


def _fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _data_dirs() -> list[Path]:
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    rest = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share:/var/lib/snapd/desktop"
    return [Path(d) / "applications" for d in [home, *rest.split(":")] if d]


def _entry(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    inside = False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    for line in lines:
        if line.startswith("["):
            inside = line.strip() == "[Desktop Entry]"
        elif inside and "=" in line:
            key, _, value = line.partition("=")
            values.setdefault(key.strip(), value.strip())
    return values


def apps(dirs: list[Path] | None = None) -> list[tuple[str, Path, list[str], list[str]]]:
    """(desktop id, path, names, other words) of every app the menu would show."""
    found = {}
    for directory in dirs if dirs is not None else _data_dirs():
        for path in sorted(directory.glob("*.desktop")):
            if path.name in found:
                continue  # an earlier directory overrides
            e = _entry(path)
            hidden = e.get("NoDisplay") == "true" or e.get("Hidden") == "true"
            if e.get("Type") != "Application" or hidden:
                found[path.name] = None
                continue
            names = [v for k, v in e.items() if k == "Name" or k.startswith("Name[vi")]
            other = [v for k, v in e.items() if k.split("[")[0] in ("GenericName", "Keywords")]
            found[path.name] = (path.name, path, names, other)
    return [a for a in found.values() if a]


def find_app(wanted: str, installed: list) -> tuple[str, Path, str] | None:
    """The app a spoken name means: (desktop id, path, its name)."""
    want = _fold(wanted)
    if not want:
        return None
    alias = next((a for a in installed if a[0] == ALIASES.get(want)), None)
    if alias:
        return alias[0], alias[1], alias[2][0]

    def score(app) -> int:
        app_id, _, names, other = app
        folded = [_fold(n) for n in names]
        stem = _fold(app_id.removesuffix(".desktop"))
        words = {w for n in folded for w in n.split()}
        if want in folded:
            return 100
        if len(want) >= 3 and all(w in words for w in want.split()):
            return 80
        if len(want) >= 3 and want.replace(" ", "-") in stem:
            return 60
        if any(want in _fold(o).split(";") for o in other):
            return 40
        return 0

    best = max(installed, key=lambda a: (score(a), -len(a[0])), default=None)
    if best is None or not score(best):
        return None
    return best[0], best[1], best[2][0] if best[2] else best[0]


def _output(*argv: str) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def dock_key(app_id: str) -> str | None:
    """ "cmd+4" when the app is the fourth one pinned to the dock."""
    try:
        pinned = ast.literal_eval(_output("gsettings", "get", "org.gnome.shell", "favorite-apps"))
        place = list(pinned).index(app_id) + 1
    except (ValueError, SyntaxError, TypeError):
        return None
    return f"cmd+{place}" if place <= 9 else None


def default_browser() -> str:
    return _output("xdg-settings", "get", "default-web-browser")


def _spawn(*argv: str) -> None:
    """Start an app that outlives the brain and sees none of its keys."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not (k.startswith("FREEFALL_") or k.endswith("_API_KEY") or k in ("VIRTUAL_ENV", "PYTHONHOME"))
    }
    subprocess.Popen(
        argv,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def close_overview() -> None:
    """A window opened under the Activities overview does not get the focus."""
    _output(
        "gdbus",
        "call",
        "--session",
        "--dest",
        "org.gnome.Shell",
        "--object-path",
        "/org/gnome/Shell",
        "--method",
        "org.freedesktop.DBus.Properties.Set",
        "org.gnome.Shell",
        "OverviewActive",
        "<false>",
    )


def app_names(limit: int = 150) -> list[str]:
    """What the model may open, so it prefers an installed app to a web page."""
    return sorted({a[2][0] for a in apps() if a[2]})[:limit]


def plan(name: str, installed: list | None = None) -> dict:
    """What opening `name` takes: a command to start, a dock key to press, or
    both. `{"error": ...}` when nothing matches. Only web addresses and
    installed apps: never a command line."""
    name = name.strip()
    if name.startswith(("http://", "https://")):
        if any(c.isspace() for c in name):
            return {"error": "encode spaces in the address"}
        browser = default_browser()
        installed = installed if installed is not None else apps()
        app = next((a[2][0] for a in installed if a[0] == browser), "web browser")
        start = ["gio", "open", name]
        return {"start": start, "key": dock_key(browser), "what": name, "launch": None, "app": app}
    if _fold(name) in BROWSER_WORDS:
        app_id = default_browser()
        installed = installed if installed is not None else apps()
        match = next(((a[0], a[1], a[2][0]) for a in installed if a[0] == app_id), None)
    else:
        match = find_app(name, installed if installed is not None else apps())
    if match is None:
        return {"error": f"no installed app is called {name!r}"}
    app_id, path, title = match
    key = dock_key(app_id)
    # The dock key starts an app that is not running, so it is enough alone.
    launch = ["gio", "launch", str(path)]
    return {"start": None if key else launch, "key": key, "what": title, "launch": launch, "app": title}


def start(argv: list[str]) -> None:
    _spawn(*argv)


# ------------------------------------------------------------ bringing to front
_WINRECTS = ["busctl", "--user", "--json=short", "call", "org.gnome.Shell", "/org/cua/WinRects", "org.cua.WinRects"]


def _winrects(*args: str):
    """One call to the extension; None when it is not there."""
    try:
        out = subprocess.run([*_WINRECTS, *args], capture_output=True, text=True, timeout=3, check=True).stdout
        return json.loads(out)["data"][0]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError):
        return None


def windows() -> list[dict] | None:
    """Open windows, bottom to top; None when they cannot be listed."""
    found = _winrects("GetRects")
    try:
        return None if found is None else sorted(json.loads(found), key=lambda w: w.get("stacking", 0))
    except (ValueError, TypeError, AttributeError):
        return None


def activate(window_id: int) -> bool:
    """Bring a window to the front; True when it then has the focus."""
    return _winrects("Activate", "u", str(int(window_id))) is True


def _program(pid: int) -> str:
    try:
        argv0 = Path(f"/proc/{int(pid)}/cmdline").read_bytes().split(b"\0")[0]
    except (OSError, ValueError):
        return ""
    return Path(argv0.decode(errors="replace")).name.casefold()


def _is_app(window: dict, app: str, programs: set[str]) -> bool:
    """By the window's title ("x - Google Chrome", "Telegram (5)") or its program.
    Never by a title that only mentions the app: a terminal often does."""
    title, name = _fold(window.get("title") or ""), _fold(app)
    if title == name or title.startswith(f"{name} (") or title.endswith((f"- {name}", f"— {name}")):
        return True
    return _program(window.get("pid") or 0) in programs


def _programs(steps: dict) -> set[str]:
    names = {_fold(steps["app"]), _fold(steps["app"]).replace(" ", "-")}
    launch = steps.get("launch")
    if launch:
        words = _entry(Path(launch[-1])).get("Exec", "").split()
        if words:
            names.add(Path(words[0]).name.casefold())
    return names - {"env", "flatpak", "snap", "sh", "bash"}


def _site(url: str) -> list[str]:
    """Words of the address a page title is likely to hold."""
    host = urlsplit(url).hostname or ""
    return [p for p in host.split(".") if p not in ("www", "com", "net", "org", "vn", "io", "co")]


def _shows(window: dict, app: str, words: list[str]) -> bool:
    title = _fold(window.get("title") or "").removesuffix(_fold(app))
    return any(w in title for w in words)


def bring_up(steps: dict, wait_s: float = 6.0, settle_s: float = 2.5) -> bool | None:
    """Open what `plan` found and give it the focus. True when a window of it
    has the focus, False when none could be raised, None when windows cannot be
    listed here (nothing has been started then). Blocks."""
    before = windows()
    if before is None:
        return None
    app, page = steps["app"], steps["what"].startswith("http")
    programs = _programs(steps)

    def of_app(found: list[dict]) -> list[dict]:
        return [w for w in found if _is_app(w, app, programs)]

    if page:
        words = _site(steps["what"])
        parts = urlsplit(steps["what"])
        # The bare site is already a window's page: show it, open no second tab.
        if parts.path in ("", "/") and not parts.query:
            there = [w for w in of_app(before) if _shows(w, app, words)]
            if there:
                return activate(there[-1]["id"])
    elif running := of_app(before):
        return activate(running[-1]["id"])
    start(steps["start"] or steps["launch"])
    titles = {w["id"]: w.get("title") for w in before}
    began = time.monotonic()
    while (spent := time.monotonic() - began) < wait_s:
        time.sleep(0.2)
        now = of_app(windows() or [])
        if page:
            # The window that got the tab now shows the site; failing that, any
            # whose title changed, once the page has had time to name itself.
            found = [w for w in now if titles.get(w["id"]) != w.get("title") and _shows(w, app, words)]
            if not found and spent >= settle_s:
                found = [w for w in now if titles.get(w["id"]) != w.get("title")] or now
        else:
            found = now
        if found:
            return activate(found[-1]["id"])
    return False


TERMINALS = {"ptyxis", "gnome-terminal-server", "kgx", "konsole", "xterm", "alacritty", "kitty", "tilix"}


def _browser() -> str:
    default = default_browser()
    return next((a[2][0] for a in apps() if a[0] == default), "web browser")


def web_or_terminal(window: dict) -> bool:
    """Whether "click X" said over this window means the web page: it is the
    browser, or a terminal (where the request was typed)."""
    programs = _programs({"app": _browser(), "launch": None})
    return _is_app(window, _browser(), programs) or _program(window.get("pid") or 0) in TERMINALS


def aim(target: str) -> str | None:
    """Put the window a shortcut is meant for in front, so it is not typed into
    whatever happens to have the focus. `youtube`: a browser window showing
    YouTube. `browser`: any browser window. `this_browser`: only the window in
    front, if it is a browser (for keys that destroy something).

    None when it is in front now (or windows cannot be listed here, as before),
    else why the keys must not be pressed. Blocks."""
    found = windows()
    if found is None:
        return None
    app = _browser()
    programs = _programs({"app": app, "launch": None})
    suitable = [w for w in found if _is_app(w, app, programs)]
    if target == "youtube":
        ours = f"youtube - {_fold(app)}"
        suitable = [w for w in suitable if _fold(w.get("title") or "").endswith(ours)]
    if any(w.get("focused") for w in suitable):
        return None
    if target == "this_browser":
        return "cửa sổ đang đứng không phải trình duyệt"
    if not suitable:
        return (
            "không thấy cửa sổ nào đang hiện YouTube" if target == "youtube" else "không thấy trình duyệt nào đang mở"
        )
    if not activate(suitable[-1]["id"]):
        return "không đưa được cửa sổ lên trước"
    time.sleep(0.3)  # the keys must not overtake the window
    return None
