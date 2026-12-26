"""What the Linux launcher's session does not do on a model's word alone: press
a dialog's yes button, or go to a website it does not know.

The words of the risk gate ("send", "delete", "pay") do not cover "OK" or
"Xác nhận", which agree to whatever the text beside them says. And an address
is where a page's hidden instructions would send what the model has read, so a
host outside the list below is asked about.

The user says yes in the client's confirmation window, which no model can
answer for them. FREEFALL_LIVE_ASK=1 (the Linux launcher) turns it on.
~/.config/freefall/known-sites.txt adds hosts, one a line.
"""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

YES_BUTTON = re.compile(r"^\W*(?:(?:nút|button)\W+)?(?:ok|okay|xác nhận|đồng ý|confirm|agree|i agree)\b")

# Exact hosts ("www." aside): a whole domain would take in pages anybody can put up.
KNOWN = frozenset(
    "google.com google.com.vn mail.google.com drive.google.com calendar.google.com maps.google.com "
    "news.google.com translate.google.com youtube.com m.youtube.com music.youtube.com facebook.com "
    "chess.com chat.com chatgpt.com claude.ai gemini.google.com github.com wikipedia.org vi.wikipedia.org "
    "en.wikipedia.org web.telegram.org".split()
)
REDIRECTS = ("/url", "/redirect", "/l.php")  # a known host that hands the visitor on

# An address written in text that gets typed: with a scheme, or a name ending like one.
ADDRESS = re.compile(
    r"https?://[^\s\"'<>]+|(?<![@\w.-])(?:[a-z0-9-]+\.)+(?:com|net|org|io|vn|ai|app|dev|xyz|info|me|co|ru|cn|top|site|link|click|online|store|tk|cc|biz|live|de|uk|jp|kr)"
    r"\b(?:/[^\s\"'<>]*)?",
    re.I,
)


def on() -> bool:
    return os.environ.get("FREEFALL_LIVE_ASK") == "1"


def yes_button(label: str) -> bool:
    return bool(YES_BUTTON.match(" ".join(unicodedata.normalize("NFC", label or "").casefold().split())))


def _host(name: str) -> str:
    return name.casefold().rstrip(".").removeprefix("www.")


def added() -> set[str]:
    path = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "freefall/known-sites.txt"
    try:
        lines = path.read_text().splitlines()
    except (OSError, ValueError):
        return set()
    return {_host(w.strip()) for w in lines if w.strip() and not w.startswith("#")}


def stranger(address: str) -> str:
    """The host to ask about before going to `address`, or "" for a known one
    (and for what is no web address at all, like an app's name)."""
    address = address.strip()
    if "://" not in address:
        if not ADDRESS.fullmatch(address):
            return ""
        address = "https://" + address
    try:
        parts = urlsplit(address)
        host = _host(parts.hostname or "")
    except ValueError:
        return address[:80]
    if parts.scheme not in ("http", "https"):
        return ""
    if not host:
        return address[:80]
    # A name before "@" reads like the host and is not one.
    if parts.username is None and parts.path not in REDIRECTS and (host in KNOWN or host in added()):
        return ""
    return host


def typed_stranger(text: str) -> str:
    """The first unknown host written in text about to be typed, or ""."""
    return next((h for found in ADDRESS.findall(text) if (h := stranger(found.rstrip(".,;:)")))), "")
