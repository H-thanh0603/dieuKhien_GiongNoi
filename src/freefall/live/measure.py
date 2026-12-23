"""Measure push-to-talk on your own voice: `python -m freefall.live.measure`.

Read each sentence aloud; it is sent to the decision model and compared with
what it should pick. Nothing is clicked or typed. The microphone stays open for the
whole run, as in push-to-talk: opening a Bluetooth microphone takes a second or
two, and per-sentence recording lost the first words. The recordings are kept
(owner-only) so a wrong answer can be listened to, and `--replay DIR` runs
them again without the microphone. `--no-ear` leaves out the local recogniser.
"""

from __future__ import annotations

import argparse
import array
import asyncio
import math
import os
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import ear as local_ear
from .gate import level
from .ptt import NOT_A_COMMAND, OTHER, SURE, Api, decision_cost, decision_input, load_commands, wav

SENTENCES = (
    ("Mở chess.com cho anh", "open_chess"),
    ("Mở YouTube lên", "open_youtube"),
    ("Mở Telegram", "open_telegram"),
    ("Mở Gmail giúp anh", "open_gmail"),
    ("Mở Chrome", "open_chrome"),
    ("Pause video lại đi", "pause"),
    ("Tua nhanh gấp rưỡi", "speed_150"),
    ("Cho nó chạy nhanh hơn chút", "faster"),
    ("Next sang bài tiếp theo", "next_video"),
    ("Full screen đi", "fullscreen"),
    ("Tắt tiếng video", "mute"),
    ("Quay lại trang trước", "back"),
    ("Mở tab mới", "new_tab"),
    ("Đóng tab này đi", "close_tab"),
    ("Kéo xuống dưới xíu", "scroll_down"),
    ("Search bài hát của Trúc Nhân trên YouTube", OTHER),
    ("Gõ vào ô chat là hôm nay anh về sớm", OTHER),
    ("Mở Telegram rồi vào group công ty", OTHER),
    ("Hôm nay tôi sẽ go home sớm", NOT_A_COMMAND),
    ("Đừng tắt video nha", NOT_A_COMMAND),
)


RATE = 24000
PREROLL_S, TAIL_S = 0.3, 0.3
QUIET_DB = -40  # speech into a working microphone is well above this


class Mic:
    """One recording for the whole run; `cut` takes a piece of it."""

    def __init__(self):
        self.data = bytearray()
        self.rec = subprocess.Popen(
            ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--container", "raw", "-"],
            stdout=subprocess.PIPE,
        )
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        while chunk := self.rec.stdout.read1(4800):
            self.data += chunk

    def now(self) -> int:
        return len(self.data) // 2 * 2

    def cut(self, start: int) -> bytes:
        return bytes(self.data[max(0, start - int(PREROLL_S * RATE) * 2) : self.now()])

    def close(self) -> None:
        self.rec.terminate()
        self.rec.wait(timeout=5)


def loudest_db(pcm: bytes) -> float:
    """The loudest tenth of a second, in dB under full scale."""
    a = array.array("h", pcm[: len(pcm) // 2 * 2])
    step = RATE // 10
    peak = max((level(a[i : i + step].tobytes()) for i in range(0, len(a), step)), default=0.0)
    return 20 * math.log10(max(peak, 1e-5))


def acted(commands, choice: str, confidence: float) -> str:
    """What push-to-talk would do with this answer."""
    command = commands.get(choice)
    if command is not None and confidence >= command.sure:
        return choice
    return NOT_A_COMMAND if choice == NOT_A_COMMAND and confidence >= SURE else OTHER


async def run(sentences=SENTENCES, replay: Path | None = None, use_ear: bool = True) -> int:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        print("Thiếu GEMINI_API_KEY", file=sys.stderr)
        return 1
    api, commands = Api(key), load_commands()
    ear = local_ear.load() if use_ear else None
    print(f"{len(sentences)} câu. Giọng của bạn được gửi lên Google. Ctrl+C để dừng.")
    print("Tai tại máy: " + ("Gipformer" if ear else "không dùng") + "\n")
    right, wrong_action, times, cost, done = 0, [], [], 0.0, 0
    mic = None
    if replay is None:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        kept = state / "freefall-live/ptt-test" / time.strftime("%Y%m%d-%H%M%S")
        kept.mkdir(parents=True, mode=0o700, exist_ok=True)
        print(f"Bản ghi được giữ ở {kept} để nghe lại.")
        mic = Mic()
    try:
        if mic is not None:
            print("Đang mở mic…")
            time.sleep(2)
            if not mic.now():
                print("Mic không gửi âm thanh (pw-record).", file=sys.stderr)
                return 1
        for i, (sentence, want) in enumerate(sentences, 1):
            print(f"[{i}/{len(sentences)}] Đọc: “{sentence}”")
            if mic is None:
                sound = (replay / f"{i:02}.wav").read_bytes()
            else:
                input("   Enter, rồi nói… ")
                start = mic.now()
                input("   🎤 đang nghe, Enter khi nói xong… ")
                time.sleep(TAIL_S)
                pcm = mic.cut(start)
                sound = wav(pcm, RATE)
                (kept / f"{i:02}.wav").write_bytes(sound)
                loud = loudest_db(pcm)
                note = " · QUÁ NHỎ" if loud < QUIET_DB else ""
                print(f"   dài {len(pcm) / RATE / 2:.1f}s · to nhất {loud:.0f} dB{note}")
            started = time.monotonic()
            words = ear.hear(sound) if ear else ""
            if words:
                print(f"   nghe: {words}")
            try:
                choice, confidence, used = await api.decide("gemini-decision-2", decision_input(sound, words), commands)
            except Exception as exc:
                print(f"   lỗi: {exc}\n")
                continue
            took = time.monotonic() - started
            does = acted(commands, choice, confidence)
            done += 1
            right += does == want
            times.append(took)
            cost += decision_cost(used)
            if does != want and does != OTHER:
                wrong_action.append(f"{sentence} → {does}")
            print(f"   {'✓' if does == want else '✗'} {choice} ({confidence:.0%}, {took:.1f}s)\n")
    finally:
        if mic is not None:
            mic.close()
        await api.close()
        if done:
            print(f"Đúng {right}/{done} · trung vị {statistics.median(times):.1f}s · ~${cost:.5f}")
            print(f"Làm SAI việc (nguy hiểm hơn là không hiểu): {len(wrong_action)}")
            for line in wrong_action:
                print(f"   {line}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--replay", type=Path, help="run the recordings in this folder again")
    parser.add_argument("--no-ear", action="store_true", help="send the audio alone")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(run(replay=args.replay, use_ear=not args.no_ear))
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
