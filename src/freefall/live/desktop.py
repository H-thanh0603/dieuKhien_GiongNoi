"""Open an app or a web page on a GNOME desktop, for the live model.

Typing an app's name into the Activities overview does not work for the Linux
client: it types by pasting, and Wayland gives the clipboard tool no focus
while the overview is up. So apps are opened by their desktop entry instead.
An app pinned to the dock is raised with Super+<its position>, which GNOME
honours for a running app too; launching its entry again often does not.
"""

from __future__ import annotations

import ast
import os
import subprocess
import unicodedata
from pathlib import Path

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
