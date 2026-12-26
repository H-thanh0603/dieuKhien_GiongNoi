"""What push-to-talk can settle without asking Google: sentences that are
exactly a known command, requests that need no picture of the screen, and jobs
done often enough to be remembered.

All of it goes by the local recogniser's words (ear.py). Without them nothing
here applies, and every request takes the way it always did.

FREEFALL_PTT_LOCAL=0 turns the matching off, FREEFALL_PTT_LEARN=0 the memory.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from contextlib import suppress
from pathlib import Path
from typing import Any

# Said around a command without changing it.
BEFORE = ("bạn ơi", "làm ơn", "hãy", "giúp tôi", "giúp mình", "cho tôi", "cho mình")
AFTER = ("giúp tôi", "giúp mình", "cho tôi", "cho mình", "đi", "nhé", "nha", "với")


def plain(words: str) -> str:
    """Lower case, one space, no punctuation (the comma of "1,5" stays)."""
    text = unicodedata.normalize("NFC", words).casefold()
    text = re.sub(r"(?<!\d)[.,]|[.,](?!\d)|[!?;:…\"“”'()]", " ", text)
    return " ".join(text.split())


def bare(words: str) -> str:
    """plain() without the politeness around it."""
    text = plain(words)
    while True:
        for start in BEFORE:
            if text.startswith(start + " "):
                text = text[len(start) + 1 :]
                break
        else:
            for end in AFTER:
                if text.endswith(" " + end):
                    text = text[: -len(end) - 1]
                    break
            else:
                return text


# Whole sentences for the built-in commands, all of them harmless to do by mistake.
# Closing a tab is not here: that one goes the long way, with its higher bar.
PHRASES: dict[str, tuple[str, ...]] = {
    "pause": ("tạm dừng", "tạm dừng video", "dừng video", "tạm dừng lại", "phát tiếp", "phát video", "pause", "pause video"),
    "faster": ("nhanh hơn", "tăng tốc", "tăng tốc độ"),
    "slower": ("chậm hơn", "chậm lại", "giảm tốc độ"),
    "speed_150": ("gấp rưỡi", "tốc độ gấp rưỡi", "tốc độ một rưỡi", "tốc độ 1,5"),
    "speed_200": ("gấp đôi", "tốc độ gấp đôi", "tốc độ hai", "tốc độ 2"),
    "next_video": ("bài tiếp theo", "bài tiếp", "bài kế tiếp", "video tiếp theo", "chuyển bài", "qua bài", "next", "next video"),
    "fullscreen": ("toàn màn hình", "full màn hình", "full screen", "thoát toàn màn hình"),
    "mute": ("tắt tiếng", "tắt tiếng video", "mở tiếng", "bật tiếng", "mute"),
    "restart": ("xem lại từ đầu", "phát lại từ đầu"),
    "forward": ("tua tới", "tua đi", "tua tiếp", "tua tới 10 giây", "tua tới mười giây"),
    "rewind": ("tua lại", "tua lùi", "tua lại 10 giây", "tua lại mười giây", "lùi lại 10 giây", "lùi lại mười giây"),
    "back": ("quay lại", "quay lại trang trước", "trang trước", "trở lại trang trước"),
    "new_tab": ("mở tab mới", "tab mới", "thêm tab mới"),
    "reopen_tab": ("mở lại tab", "mở lại tab vừa đóng"),
    "reload": ("tải lại trang", "tải lại", "load lại trang"),
    "scroll_down": ("cuộn xuống", "lướt xuống", "kéo xuống"),
    "scroll_up": ("cuộn lên", "lướt lên", "kéo lên"),
    "open_youtube": ("mở youtube", "vào youtube"),
    "open_chess": ("mở chess", "mở chess com", "mở chess chấm com"),
    "open_chat": ("mở chat com", "mở chat chấm com"),
    "open_gmail": ("mở gmail", "vào gmail"),
    "open_telegram": ("mở telegram",),
    "open_chrome": ("mở chrome", "mở trình duyệt"),
    "open_settings": ("mở cài đặt",),
}


def match(words: str, commands: dict[str, Any]) -> Any:
    """The command whose whole sentence this is, or None. Nothing partial: a
    "not" or an extra step anywhere sends it on to the models."""
    if os.environ.get("FREEFALL_PTT_LOCAL") == "0":
        return None
    for said in (plain(words), bare(words)):
        found = [c for c in commands.values() if said and said in (plain(p) for p in c.phrases)]
        if len(found) == 1:
            return found[0]
    return None


# ------------------------------------------------------------- the screen or not
# Requests that usually say all there is to know, and words that point at the screen.
WITHOUT_SCREEN = ("gõ ", "viết ", "nhập ", "tìm ", "mở ", "vào ", "search ")
ON_SCREEN = frozenset(
    "này đó kia đây ấy nó đầu cuối thứ nút chỗ màn trong bấm nhấn chọn click cái kết đang nữa lại vừa".split()
)


def needs_no_screen(words: str) -> bool:
    """A guess that the helper can start without the picture. It may still ask."""
    said = bare(words)
    return said.startswith(WITHOUT_SCREEN) and not ON_SCREEN.intersection(said.split())


# ------------------------------------------------------------------ remembered
# Keys that do no harm when pressed again from memory: no Enter, Delete or close.
SAFE_KEYS = frozenset(
    "k f m l j 0 pagedown pageup shift+n shift+. shift+, alt+left ctrl+t ctrl+shift+t ctrl+r ctrl+plus ctrl+minus ctrl+0".split()
)
LINE = re.compile(r"press (\S+)|wait \d{1,5}")
FORGET = ("quên lệnh đó", "quên lệnh này", "quên lệnh vừa rồi", "quên câu đó")
TIMES = 2  # the same words must have led to the same steps this often
MOST = 200


def replayable(name: str, args: dict) -> bool:
    """Whether this call means the same whatever is on the screen."""
    if name == "open":
        return bool(str(args.get("name") or "").strip())
    lines = args.get("lines")
    if name != "act" or not isinstance(lines, list) or not lines:
        return False
    for line in lines:
        m = LINE.fullmatch(str(line).strip())
        if m is None or (m[1] is not None and m[1] not in SAFE_KEYS):
            return False
    return True


class Learned:
    """The jobs remembered, in a file only this user reads. It holds the words."""

    def __init__(self, path: Path | None = None):
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        self.path = path or state / "freefall-live/learned.json"
        self.last = ""  # the sentence last remembered or replayed, for "forget that"

    @staticmethod
    def on() -> bool:
        return os.environ.get("FREEFALL_PTT_LEARN") != "0"

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        with suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.touch(mode=0o600)
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
            tmp.replace(self.path)

    def recall(self, words: str) -> list[tuple[str, dict]] | None:
        """The calls to make for these words, once they have been seen enough."""
        if not self.on():
            return None
        said = bare(words)
        entry = self._read().get(said)
        try:
            if not entry or entry["seen"] < TIMES:
                return None
            calls = [(str(name), dict(args)) for name, args in entry["calls"]]
        except (KeyError, TypeError, ValueError):
            return None
        # The file is checked like a model's answer: it may have been edited.
        if not calls or not all(replayable(name, args) for name, args in calls):
            return None
        self.last = said
        return calls

    def note(self, words: str, calls: list[tuple[str, dict]]) -> None:
        said = bare(words)
        if not self.on() or not said or not calls or not all(replayable(*c) for c in calls):
            return
        data = self._read()
        steps = json.loads(json.dumps(calls))
        old = data.pop(said, None)
        seen = old.get("seen", 0) + 1 if isinstance(old, dict) and old.get("calls") == steps else 1
        data[said] = {"calls": steps, "seen": seen}
        for key in list(data)[:-MOST]:
            del data[key]
        self.last = said
        self._write(data)

    def forget(self, words: str = "") -> bool:
        data = self._read()
        if data.pop(bare(words) if words else self.last, None) is None:
            return False
        self._write(data)
        return True
