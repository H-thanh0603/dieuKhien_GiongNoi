"""Keep silence out of the live session: it is billed like speech.

An energy gate that learns the room's noise level, so a quiet microphone is
not mistaken for silence. It keeps a little audio from before the voice (the
first consonant) and enough after it for the model's own end-of-turn detector.
It errs on the side of sending.
"""

from __future__ import annotations

import array
import math
from collections import deque

BYTES_PER_S = 48000  # PCM16 mono at 24 kHz


def level(pcm: bytes) -> float:
    """RMS over full scale."""
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    if not a:
        return 0.0
    return math.sqrt(sum(x * x for x in a[::4]) / len(a[::4])) / 32768


class SpeechGate:
    FLOOR_MAX = 0.015  # a loud room never raises the bar past this floor
    WINDOW = 300  # chunks the noise level is read from (30 s of 100 ms)

    def __init__(self, hang_s: float = 1.8, preroll_s: float = 0.6, quietest: float = 0.0015, ratio: float = 2.4):
        self.hang_s, self.preroll_s = hang_s, preroll_s
        self.quietest, self.ratio = quietest, ratio
        self.heard: deque[float] = deque(maxlen=self.WINDOW)
        self.recent: deque[bool] = deque(maxlen=3)
        self.quiet_for = math.inf  # seconds since the last chunk of voice
        self.before: deque[bytes] = deque()

    def floor(self) -> float:
        """The room: the level a tenth of the recent audio stays under (the
        gaps between words are enough of that)."""
        ordered = sorted(self.heard)
        return min(ordered[len(ordered) // 10], self.FLOOR_MAX)

    def feed(self, pcm: bytes) -> list[bytes]:
        """The chunks to send now: none while nobody is talking."""
        seconds = len(pcm) / BYTES_PER_S
        now = level(pcm)
        self.heard.append(now)
        bar = max(self.quietest, self.floor() * self.ratio)
        self.recent.append(now > bar)
        talking = self.quiet_for <= self.hang_s
        # Two loud chunks of the last three open it (a click or a knock does
        # not); once open, one is enough to stay.
        if now > bar and (talking or sum(self.recent) >= 2):
            out = [*self.before, pcm]
            self.before.clear()
            self.quiet_for = 0.0
            return out
        self.quiet_for += seconds
        if self.quiet_for <= self.hang_s:
            return [pcm]
        self.before.append(pcm)
        while sum(map(len, self.before)) > self.preroll_s * BYTES_PER_S:
            self.before.popleft()
        return []
