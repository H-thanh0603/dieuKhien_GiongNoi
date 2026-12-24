"""The always-on live session: one realtime model hears the user and watches
the screen; its function calls become Freefall line commands.

    mic PCM ──────────────┐
    screen frames (≤fps) ─┼─> LiveBackend (Gemini Live / OpenAI Realtime / Qwen)
                          │         │ tool calls          │ transcripts, audio
                          │         v                     v
                          │   act / find / check / say / task   -> client bubble, speaker
                          │     │      │      │            └─ delegate -> planner loop
                          │     │      │      └─ Decider (Decisions API)
                          │     │      └─ Resolver: AX tree -> grounding model
                          │     └─ Session.live_act -> safety gate -> computer.commands
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

from PIL import Image, ImageChops

from .. import draw
from ..commands import POINTER, VERB_ALIASES, Command, Rejected, parse_line
from ..config import split_spec
from ..decide.base import Question
from ..decide.local import risky
from ..platforms import resolve_platform
from ..types import Frame, Message, ToolSpec
from . import appclick, desktop, hermes, phone, speak, web_task
from . import page as webpage
from .gate import SpeechGate
from .limit import Spend
from .base import PRICES, LiveBackend, LiveEvent, Usage
from .resolve import Found, Resolver


def _delegates() -> bool:
    """FREEFALL_LIVE_DELEGATE=0 keeps every job with the live model."""
    return os.environ.get("FREEFALL_LIVE_DELEGATE") != "0"


def _user_notes() -> str:
    """The launcher's notes file, without comment lines."""
    path = os.environ.get("FREEFALL_LIVE_NOTES")
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(8000)
    except OSError:
        return ""
    return "\n".join(line for line in text.splitlines() if line.strip() and not line.startswith("#"))[:2000]


def live_prompt(platform: str | None = None, speak: bool = False) -> str:
    """The live model's instructions for the client's OS."""
    platform = resolve_platform(platform)
    machine = {"windows": "Windows PC", "linux": "Linux PC"}.get(platform, "Mac")
    mod = "cmd" if platform == "macos" else "ctrl"
    prompt = f"""You are Freefall, a voice and screen assistant on the user's {machine}. You hear the user live and see their screen as a video (about one frame per second; the newest frame is the current screen).

A request may arrive in pieces, split by a pause: join a fragment with what was just said before acting. Act with tools as soon as the request is clear, even mid-sentence; harmless steps need no permission. If you did not clearly catch the words, or they are not a request, call no tool; use say to ask again. Keep spoken replies to a few words and never read out coordinates.

Tools:
- act(lines): run Freefall command lines in order, one per item:
    click @"target"    double @"target"    move @"target"    scroll @"target" 0 5
    type "text"        press enter         press {mod}+a       wait 300
  @"target" is a short description of a visible element ("search field", "Search button", "second result"); Freefall locates it. A ref from find (@t1) also works. Never write pixel coordinates.
  To fill a field: click @"the field", then type "text", then press enter if it should submit.
- find(target): check whether an element exists and where; returns a ref like t1.
- check(question): yes/no question about the current screen, answered by a fast verifier. Use it to confirm an outcome instead of guessing.
- say(text): show a short message on screen (for things the user must read).
- draw(lines): draw on the user's screen to show where, never acting, one line per item:
    circle @"target" 30    step 1 @"target" "Type here"    label @"target" "This one"    arrow 40 40 @"target"
    answer "a written answer with details"    clear
  @"target" becomes the target's centre. Drawings fade after a few seconds; Esc clears them.
- task(op, text): op "delegate" hands long or multi-app jobs to the planner (it works while you keep talking; you get a note when it ends), "add" notes a task for later, "status" lists tasks, "stop" stops the delegated job.

If a tool fails, fix it or tell the user in a few words. If the user corrects you, follow the correction. Spelled letters ("J E V") mean that exact word."""
    if not _delegates():
        prompt = "\n".join(line for line in prompt.split("\n") if not line.startswith("- task("))
        prompt += "\nYou are the only one working: do long jobs yourself, step by step, with act."
    if platform == "linux":
        prompt += (
            "\nThe desktop is GNOME on Linux: the Super key opens the app overview (press cmd), "
            "where the user can search. Keys and typing go to the focused window, which is often the terminal "
            "running you: before a shortcut such as ctrl+t or ctrl+l, open or click the window you mean. "
            "Call act at once when asked for something on the computer. "
            "Prefer keys to menus. With a YouTube video in front: press k (play or pause), press j or press l "
            "(10 seconds back or forward), press 0 (restart), press m (mute), press f (full screen), press shift+n "
            "(next video), press shift+. (0.25 faster, twice for 1.5x from normal), press shift+, (slower). "
            "In the browser: press ctrl+t, ctrl+w, ctrl+l, ctrl+tab, alt+left (back). If another window has the "
            "focus, click the page's title first, not the video. "
            "Never say something is open or done unless a tool result confirms it; if it failed, say so plainly. "
        )
        prompt += (
            "The user hears you, so answer in one short sentence."
            if speak
            else "The user cannot hear you (spoken replies are off): use say for anything they need to read."
        )
        prompt += " Reply in the user's language."
    if desktop.enabled(platform):
        prompt += (
            "\nTo open or switch to an app or a web page, always call open. Never press cmd to search for an "
            "app: typing in the overview does not work here. New tab: open the browser, then press ctrl+t. "
            "For a song or video: open https://www.youtube.com/results?search_query=WORDS (spaces as +), "
            'wait, then click @"first video in the results".'
        )
    if notes := _user_notes():
        prompt += f"\nThe user's own notes (their names for things and habits); trust them:\n{notes}"
    if spoken := os.environ.get("FREEFALL_LIVE_LANGUAGE"):
        prompt += (
            f"\nThe user speaks {spoken}, often with English words and names mixed in (go home, search, "
            "YouTube, chess.com): hear those as English. Never hear the audio as a third language. "
            f"Everything you say or write to them is in {spoken}; keep their English words in English and say "
            "them the English way. Before opening a web address or acting on a name you are not sure you heard "
            "right, say what you heard and ask."
        )
    return prompt


LIVE_PROMPT = live_prompt()

OPEN_TOOL = ToolSpec(
    "open",
    "Open an installed app, or a web page in the browser, and bring it to the front.",
    {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "The app's name, or an http(s) address."}},
        "required": ["name"],
    },
)

# Keys that undo themselves when pressed twice, and how long one is remembered.
TOGGLES = {"press k", "press f", "press m", "press space"}
TOGGLE_S = 8
TOOLS = [
    ToolSpec(
        "act",
        'Run Freefall command lines in order (click @"target", type "text", press KEY, scroll, wait). Use @"description" or a find ref instead of coordinates.',
        {
            "type": "object",
            "properties": {
                "lines": {"type": "array", "items": {"type": "string"}, "description": "One command per item."}
            },
            "required": ["lines"],
        },
    ),
    ToolSpec(
        "find",
        "Locate a visible UI element by description. Returns a ref (t1, t2...) for act, or found=false.",
        {"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]},
    ),
    ToolSpec(
        "check",
        "Ask a fast verifier a yes/no question about the current screen, e.g. 'Does the result list show Jev?'.",
        {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
    ),
    ToolSpec(
        "say",
        "Show a short message to the user on screen.",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    ),
    ToolSpec(
        "draw",
        'Draw on the user\'s screen to show where (circle, arrow, step badge, label, answer card, clear). Never acts. Use @"description" for a place.',
        {
            "type": "object",
            "properties": {
                "lines": {"type": "array", "items": {"type": "string"}, "description": "One draw line per item."}
            },
            "required": ["lines"],
        },
    ),
    ToolSpec(
        "task",
        "Task list and delegation. op: delegate (planner runs a long job in the background), add, status, stop.",
        {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["delegate", "add", "status", "stop"]},
                "text": {"type": "string"},
            },
            "required": ["op"],
        },
    ),
]

_VERB = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?([A-Za-z_]+)\b")
REF = re.compile(r'(?:(?<=^)|(?<=[\s(,]))@(?:"([^"]+)"|\'([^\']+)\'|(t\d+)\b)')
# Lines whose @"target" / @tN become coordinates: pointer actions, and
# Guide's `point` (it shows a place, never acts), whose target is only the
# word right after it: `point "instruction"` is text and stays verbatim.
REF_VERBS = POINTER | {"point"}
RAW_TOLERANCE_PX = 16


@dataclass
class LiveMetrics:
    started_t: float = 0.0
    frames_sent: int = 0
    frames_skipped: int = 0
    crops_sent: int = 0
    audio_s: float = 0.0
    tool_calls: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    decisions: int = 0
    decision_tokens: int = 0
    interrupts: int = 0
    errors: list[str] = field(default_factory=list)
    speech_events: list[tuple[float, bool]] = field(default_factory=list)


def voiced(pcm: bytes, threshold: float = 0.01) -> bool:
    """Cheap energy check on PCM16LE (RMS over full scale)."""
    import array
    import math

    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2][:4800])  # first 100 ms is plenty
    if not a:
        return False
    return math.sqrt(sum(x * x for x in a[::4]) / len(a[::4])) / 32768 > threshold


def diff_box(
    prev: Image.Image | None, cur: Image.Image, threshold: int = 24
) -> tuple[float, tuple[int, int, int, int] | None]:
    """(changed fraction 0..1, bounding box in `cur` pixels) between frames."""
    if prev is None or prev.size != cur.size:
        return 1.0, (0, 0, cur.width, cur.height)
    w = 160
    h = max(1, round(cur.height * w / cur.width))
    a = prev.convert("L").resize((w, h))
    b = cur.convert("L").resize((w, h))
    d = ImageChops.difference(a, b).point(lambda v: 255 if v > threshold else 0)
    box = d.getbbox()
    if box is None:
        return 0.0, None
    sx, sy = cur.width / w, cur.height / h
    full = (int(box[0] * sx), int(box[1] * sy), int(box[2] * sx) + 1, int(box[3] * sy) + 1)
    frac = (box[2] - box[0]) * (box[3] - box[1]) / (w * h)
    return frac, full


SEEN_S = 2.5  # how long the screen gets to react before "nothing changed"


def screen_changed(before: bytes, after: bytes) -> bool:
    """Whether anything moved between two screenshots, leaving out the top bar
    and the notification banner under it (Freefall's own words appear there)."""
    if before == after:
        return False
    with Image.open(BytesIO(before)) as one, Image.open(BytesIO(after)) as two:
        if one.size != two.size:
            return True
        w = 480  # fine enough for a small icon to count
        h = max(1, round(one.height * w / one.width))
        moved = ImageChops.difference(one.convert("L").resize((w, h)), two.convert("L").resize((w, h)))
    moved = moved.point(lambda v: 255 if v > 24 else 0)
    moved.paste(0, (0, 0, w, round(h * 0.04)))
    moved.paste(0, (round(w * 0.3), 0, round(w * 0.7), round(h * 0.2)))
    return moved.histogram()[255] >= 6


def _before_acting(agent: Any) -> Frame | None:
    """The screen to compare with afterwards. Only for push-to-talk really
    acting: a live model looks at the screen itself."""
    if not getattr(getattr(agent, "backend", None), "hears_utterances", False) or agent.s.mode != "drive":
        return None
    ring = getattr(agent.s, "ring", None)
    return ring.newest() if ring is not None else None


async def _moved(ring: Any, before: Frame) -> bool:
    """A key press or a click proves nothing by itself: look for any change."""
    end = time.monotonic() + SEEN_S
    while True:
        now = ring.newest()
        if now is not None and now.seq > before.seq:
            try:
                if await asyncio.to_thread(screen_changed, before.jpeg, now.jpeg):
                    return True
            except OSError:
                return True  # an unreadable frame proves nothing either way
        if time.monotonic() >= end:
            return False
        await asyncio.sleep(0.15)


def _app_in_front() -> bool:
    """The window the user is at is an app of its own, readable for clicking."""
    if not appclick.available():
        return False
    front = next((w for w in desktop.windows() or [] if w.get("focused")), None)
    return front is not None and not desktop.web_or_terminal(front)


# Outcome words that mean the line did not run. They also appear inside text
# the user asked to type, so only the outcome is inspected, never the command.
_ACT_FAIL = ("denied", "error", "skipped", "busy", "refused")


def _escaped(text: str, i: int) -> bool:
    """Whether the quote at text[i] is escaped: an odd run of backslashes
    before it. quote() writes a name ending in a backslash as two backslashes
    and then the closing quote, which is not escaped."""
    n = 0
    while i - n - 1 >= 0 and text[i - n - 1] == "\\":
        n += 1
    return n % 2 == 1


def _trailing_group(text: str) -> str | None:
    """The text inside the last balanced parenthesis group at the end of
    `text`, or None. Parentheses inside double-quoted text (element names,
    typed text; inner quotes are backslash-escaped) do not count."""
    if not text.endswith(")"):
        return None
    depth, quoted = 0, False
    for i in range(len(text) - 1, -1, -1):
        c = text[i]
        if c == '"' and not _escaped(text, i):
            quoted = not quoted
        elif quoted:
            continue
        elif c == ")":
            depth += 1
        elif c == "(":
            depth -= 1
            if depth == 0:
                return text[i + 1 : -1]
    return None


def act_failed(status: str) -> bool:
    """True when one `act` result says that line did not run.

    A result is either a bare outcome (`busy: ...`, `denied: ...`) or a command
    plus the outcome the brain appends (`type "busy" (ok)`,
    `click 1 2 (denied: risk 1.00 (not confirmed))`).
    """
    text = (status or "").strip()
    if not text or text == "no result":
        return True
    # Only the brain's own trailing group counts: a reason can quote an
    # element name such as button "Send (ok)", which must never read as ok.
    outcome = _trailing_group(text)
    if outcome is None or not outcome.startswith((*_ACT_FAIL, "ok", "pointer ")):
        # No outcome group the brain wrote (bare "busy: ...", or a status
        # that cannot be read): fail closed, so it never lets a batch go on.
        return not text.endswith("(ok)")
    if outcome.startswith("ok"):
        return False
    if outcome.startswith("pointer "):
        kind = outcome.split()[1].rstrip(",") if len(outcome.split()) > 1 else ""
        return kind not in {"done", "pressed"}
    return outcome.startswith(_ACT_FAIL)


class LiveAgent:
    def __init__(
        self,
        session,
        backend: LiveBackend,
        resolver: Resolver,
        decider,
        *,
        crop_below: float = 0.3,
        keepalive_s: float = 60.0,
        idle_gap_s: float = 3.0,
        busy_hold_s: float = 4.0,
        speak: bool = False,
    ):
        self.s = session
        self.backend = backend
        self.resolver = resolver
        self.decider = decider
        self.crop_below = crop_below
        self.keepalive_s = keepalive_s
        # Frame pacing (LiveKit-style): the backend's max fps while the user
        # speaks or the agent acts, one frame per `idle_gap_s` otherwise.
        self.idle_gap_s = idle_gap_s
        self.busy_hold_s = busy_hold_s
        # Spoken replies are opt-in: the model's voice goes to the client only
        # when it asked for it (live.start speak: true); transcripts always do.
        self.speak = speak
        self.sending_audio = False
        self.spend = Spend.from_env()
        self.stopping: asyncio.Task | None = None
        self.gate = SpeechGate() if os.environ.get("FREEFALL_LIVE_GATE") == "1" else None
        idle_gap_s = float(os.environ.get("FREEFALL_LIVE_IDLE_FRAME_S") or idle_gap_s)
        if getattr(backend, "hears_utterances", False):
            # Push-to-talk: the client already cut the request, and frames stay
            # here until one is needed, so keep the newest.
            self.gate, idle_gap_s = None, 1.0
        self.idle_gap_s = idle_gap_s
        self.last_voice_t = -1e9
        self.last_tool_t = -1e9
        self.trace: list[dict[str, Any]] = []
        self.metrics = LiveMetrics()
        self.refs: dict[str, Found] = {}
        self.tasks: set[asyncio.Task] = set()
        self._tool_tasks: dict[str, asyncio.Task] = {}
        self._cancelled_calls: set[str] = set()
        self.loops: list[asyncio.Task] = []
        self.audio_q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=500)
        self.act_lock = asyncio.Lock()
        self.last_act_t: float | None = None
        self.utterances = 0  # requests begun, spoken or typed
        self.toggled: tuple[int, tuple[str, ...], float] | None = None
        self.agent_text = ""
        self.user_text = ""
        self.closed = False

    # ---------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        if reason := self.spend.over_day():
            raise ValueError(reason)
        platform = getattr(self.s, "platform", None)
        tools = TOOLS
        if desktop.enabled(resolve_platform(platform)):
            names = ", ".join(await asyncio.to_thread(desktop.app_names))
            described = f"{OPEN_TOOL.description} Prefer an installed app over its website. Installed: {names}."
            tools = [*TOOLS, ToolSpec(OPEN_TOOL.name, described, OPEN_TOOL.parameters)]
        if not _delegates():
            tools = [t for t in tools if t.name != "task"]
        await self.backend.connect(live_prompt(platform, self.speak), tools)
        self.metrics.started_t = self.s.clock.now()
        self.loops = [
            asyncio.create_task(self._events()),
            asyncio.create_task(self._frames()),
            asyncio.create_task(self._audio()),
        ]

    async def close(self) -> None:
        if not self.closed:
            self._report_usage()
        self.closed = True
        self.cancel_tools()
        # A provider disconnect initiates shutdown from the event loop task itself.
        others = [t for t in self.loops if t is not asyncio.current_task()]
        for t in others:
            t.cancel()
        await asyncio.gather(*others, return_exceptions=True)
        await self.backend.close()

    def cancel_tools(self) -> None:
        for t in list(self.tasks):
            t.cancel()

    def feed_audio(self, pcm: bytes) -> None:
        """Client mic PCM16 24 kHz. Never blocks the receive loop."""
        try:
            self.audio_q.put_nowait(pcm)
        except asyncio.QueueFull:
            pass

    async def typed(self, text: str) -> None:
        """A request typed by the user, with the screen as it is now."""
        newest = self.s.ring.newest()
        if newest is not None:
            await self.backend.send_frame(newest)
        self.last_voice_t = self.s.clock.now()
        self.utterances += 1
        await self.backend.send_text(text)

    # ------------------------------------------------------------------- pumps
    async def _audio(self) -> None:
        while True:
            pcm = await self.audio_q.get()
            if pcm is None:
                return
            chunks = self.gate.feed(pcm) if self.gate else [pcm]
            # The gate hears quieter speech than `voiced`: a fresh screen must
            # go out as soon as the user starts talking.
            if voiced(pcm) or (self.gate and self.gate.quiet_for == 0):
                self.last_voice_t = self.s.clock.now()
            for chunk in chunks:
                self.metrics.audio_s += len(chunk) / 2 / 24000
                await self.backend.send_audio(chunk, 24000)
            # Tell the model the stream paused, or it keeps waiting on the last words.
            end = getattr(self.backend, "end_audio", None)
            if self.gate and end and self.sending_audio and not chunks:
                await end()
            self.sending_audio = bool(chunks)

    def frame_gap(self) -> float:
        """Seconds between frames right now (see __init__)."""
        now = self.s.clock.now()
        busy = now - self.last_voice_t < 1.0 or now - self.last_tool_t < self.busy_hold_s or bool(self.tasks)
        fast = 1.0 / max(0.05, self.backend.max_fps)
        return fast if busy else max(fast, self.idle_gap_s)

    async def _frames(self) -> None:
        """Change-gated frames at <= the backend's fps (paced by activity);
        crops of small changes for backends that bill each image separately."""
        ring = self.s.ring
        last_seq, last_sent, prev = 0, -1e9, None
        while True:
            f = await ring.wait_for(lambda f, after=last_seq: f.seq > after, timeout=5)
            if f is None:
                f = ring.newest()
                idle = getattr(self.backend, "idle_s", 0.0)
                if f is not None and prev is not None and idle > self.keepalive_s:
                    await self.backend.send_frame(f)  # keeps the 120 s idle timer away
                continue
            # Wait out the gap, but wake early when the user starts talking.
            while (wait := self.frame_gap() - (time.monotonic() - last_sent)) > 0:
                await asyncio.sleep(min(wait, 0.1))
            f = ring.newest()
            last_seq = f.seq
            try:
                with Image.open(BytesIO(f.jpeg)) as im:
                    img = im.convert("RGB")
            except Exception:
                continue
            frac, box = diff_box(prev, img)
            if box is None:
                self.metrics.frames_skipped += 1
                continue
            send, note = f, ""
            if self.backend.prefers_crops and prev is not None and frac < self.crop_below:
                send, note = self._crop(f, img, box)
                self.metrics.crops_sent += 1
            if await self.backend.send_frame(send, note):
                self.metrics.frames_sent += 1
                last_sent = time.monotonic()
                prev = img

    def _crop(self, f: Frame, img: Image.Image, box) -> tuple[Frame, str]:
        x0, y0, x1, y1 = box
        pad = 24
        x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
        x1, y1 = min(img.width, x1 + pad), min(img.height, y1 + pad)
        buf = BytesIO()
        img.crop((x0, y0, x1, y1)).save(buf, "JPEG", quality=75)
        note = f"Screen update: only the region x={x0} y={y0} w={x1 - x0} h={y1 - y0} of the {img.width}x{img.height} screen changed; this image is that region."
        return Frame(
            buf.getvalue(), x1 - x0, y1 - y0, f.t, seq=f.seq, meta=dict(f.meta, crop=[x0, y0, x1 - x0, y1 - y0])
        ), note

    async def _events(self) -> None:
        async for ev in self.backend.events():
            try:
                await self._on_event(ev)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.metrics.errors.append(f"{type(exc).__name__}: {exc}"[:200])
            if ev.kind == "closed":
                if self.s.live is self:
                    await self.s.live_stop(disconnected=True)
                return

    async def _on_event(self, ev: LiveEvent) -> None:
        s = self.s
        if ev.kind == "tool_call":
            t = asyncio.create_task(self._tool(ev))
            self.tasks.add(t)
            if ev.call_id:
                self._tool_tasks[ev.call_id] = t

            def _done(task: asyncio.Task, cid: str = ev.call_id) -> None:
                self.tasks.discard(task)
                if cid:
                    self._cancelled_calls.discard(cid)
                    if self._tool_tasks.get(cid) is task:
                        self._tool_tasks.pop(cid, None)

            t.add_done_callback(_done)
        elif ev.kind == "tool_cancel":
            for cid in ev.args.get("ids") or ():
                cid_str = str(cid)
                task = self._tool_tasks.get(cid_str)
                if task is not None and not task.done():
                    self._cancelled_calls.add(cid_str)
                    task.cancel()
        elif ev.kind == "transcript_in":
            self.user_text = (self.user_text + ev.text) if not ev.final else ev.text
            self.trace.append({"t": round(s.clock.now(), 3), "user": self.user_text[-200:]})
            await s.emit("live.transcript", role="user", text=self.user_text[-400:], final=ev.final)
        elif ev.kind == "transcript_out":
            self.agent_text += ev.text
            await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=False)
        elif ev.kind == "audio_out":
            if self.speak:
                await s.emit_media(3, ev.audio)
        elif ev.kind == "activity":
            if os.environ.get("FREEFALL_LIVE_USAGE") == "1" and not ev.active:
                print(f"   [live] {time.strftime('%H:%M:%S')} hết câu nói", file=sys.stderr, flush=True)
            self.metrics.speech_events.append((s.clock.now(), ev.active))
            self.trace.append({"t": round(s.clock.now(), 3), "vad": "start" if ev.active else "end"})
            if ev.active:
                self.user_text = ""
                self.utterances += 1
            await s.emit("live.activity", who="user", active=ev.active)
        elif ev.kind == "interrupted":
            self.metrics.interrupts += 1
            await s.emit("live.activity", who="agent", active=False, interrupted=True)
        elif ev.kind == "turn_complete":
            self._report_usage()
            if self.agent_text.strip():
                self.trace.append({"t": round(s.clock.now(), 3), "agent": self.agent_text[-200:]})
                await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=True)
            self.agent_text = ""
        elif ev.kind == "usage" and ev.usage:
            self.metrics.usage.add(ev.usage)
            self._charge()
        elif ev.kind == "error":
            self.metrics.errors.append(ev.text[:200])

    def _cost(self) -> tuple[float, float]:
        """Estimated dollars so far: (the live model, the helper that locates
        elements and looks for windows)."""
        # A backend that uses several models adds up its own dollars.
        live = getattr(self.backend, "dollars", None)
        if live is None:
            live = self.metrics.usage.cost(self.backend.model)
        g = self.resolver.grounder
        price = PRICES.get(split_spec(g.spec)[1]) if g is not None else None
        if not price:
            return live, 0.0
        return live, (g.input_tokens * price["in_image"] + g.output_tokens * price["out_text"]) / 1e6

    def _charge(self) -> None:
        reason = self.spend.add(sum(self._cost()))
        if reason and self.stopping is None:
            self.stopping = asyncio.create_task(self._stop_for(reason))

    async def _stop_for(self, reason: str) -> None:
        await self.s.live_stop(notify=False)
        await self.s.emit("live.state", on=False, provider=self.backend.name, error=reason)

    def _report_usage(self) -> None:
        """Tokens and estimated cost so far, on the brain's stderr when
        FREEFALL_LIVE_USAGE=1."""
        if os.environ.get("FREEFALL_LIVE_USAGE") != "1":
            return
        u = self.metrics.usage
        if not u.total():
            return
        print(
            f"   [live] token vào: tiếng {u.in_audio}, ảnh {u.in_image}, chữ {u.in_text} · "
            f"ra: tiếng {u.out_audio}, chữ {u.out_text} · ~${sum(self._cost()):.4f} "
            f"(trong đó model phụ ${self._cost()[1]:.4f}) · hôm nay ~${self.spend.today():.2f}",
            file=sys.stderr,
            flush=True,
        )

    # ------------------------------------------------------------------- tools
    async def _tool(self, ev: LiveEvent) -> None:
        t0 = self.s.clock.now()
        self.last_tool_t = t0
        handler = {
            "act": self.tool_act,
            "find": self.tool_find,
            "check": self.tool_check,
            "say": self.tool_say,
            "task": self.tool_task,
            "draw": self.tool_draw,
            "open": self.tool_open,
            "page": self.tool_page,  # push-to-talk only; not offered to any model
            "web_task": self.tool_web_task,  # push-to-talk only
            "send_to_phone": self.tool_send_to_phone,  # push-to-talk only
            "ask_hermes": self.tool_ask_hermes,  # push-to-talk only, after the user confirms
        }.get(ev.name)
        try:
            result = await handler(**ev.args) if handler else {"ok": False, "error": f"unknown tool {ev.name}"}
        except asyncio.CancelledError:
            if ev.call_id in self._cancelled_calls:
                self._cancelled_calls.discard(ev.call_id)
                raise
            result = {"ok": False, "error": "stopped by the user"}
            await self._reply(ev, result)
            raise
        except TypeError as exc:
            result = {"ok": False, "error": f"bad arguments: {exc}"[:200]}
        except Exception as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        done = self.s.clock.now()
        self.last_tool_t = done
        self.metrics.tool_calls.append(
            {"t": t0, "done_t": done, "name": ev.name, "args": ev.args, "ok": bool(result.get("ok", True))}
        )
        self.trace.append(
            {"t": round(t0, 3), "ms": round((done - t0) * 1000), "tool": ev.name, "args": ev.args, "result": result}
        )
        if os.environ.get("FREEFALL_LIVE_USAGE") == "1":
            print(f"   [live] {time.strftime('%H:%M:%S')} {ev.name}: {done - t0:.1f}s", file=sys.stderr, flush=True)
        await self._reply(ev, result)

    async def _reply(self, ev: LiveEvent, result: dict) -> None:
        try:
            await self.backend.send_tool_result(ev.call_id, ev.name, result)
        except Exception as exc:
            self.metrics.errors.append(f"tool reply: {exc}"[:200])

    def _ref(self, found: Found) -> str:
        key = f"t{len(self.refs) + 1}"
        self.refs[key] = found
        return key

    async def tool_find(self, target: str = "") -> dict:
        f = await self.resolver.find(target, wait_s=0.6)
        if f is None:
            return {"ok": True, "found": False, "target": target}
        await self.s.emit(
            "ink.draw",
            shape="circle",
            params={"x": f.x - 14, "y": f.y - 14, "w": 28, "h": 28},
            color="#4285ff",
            ttl_ms=900,
        )
        return {"ok": True, "found": True, "ref": self._ref(f), "label": f.label, "via": f.via}

    async def _resolve_line(self, line: str) -> tuple[str | None, str | None]:
        """Replace @"target" / @tN with coordinates. Returns (line, error)."""
        m_verb = _VERB.match(line)
        verb = VERB_ALIASES.get(m_verb.group(1).lower(), m_verb.group(1).lower()) if m_verb else ""
        resolved = line
        if verb in REF_VERBS and REF.search(resolved):
            parts: list[str] = []
            pos = 0
            target_at = len(line) - len(line[m_verb.end() :].lstrip())
            for m in REF.finditer(resolved):
                if verb == "point" and m.start() != target_at:
                    continue
                parts.append(resolved[pos : m.start()])
                desc = m.group(1) or m.group(2)
                if desc:
                    f = await self.resolver.find(desc)
                    if f is None:
                        return None, f"could not find {desc!r} on screen"
                    if os.environ.get("FREEFALL_LIVE_USAGE") == "1":
                        print(f"   [live] định vị {desc!r}: {f.ms / 1000:.1f}s", file=sys.stderr, flush=True)
                    self._ref(f)
                else:
                    f = self.refs.get(m.group(3))
                    if f is None:
                        return None, f"unknown ref {m.group(3)}"
                parts.append(f"{f.x} {f.y}")
                pos = m.end()
            parts.append(resolved[pos:])
            resolved = "".join(parts)
        frame = self.s.ring.newest()
        p = parse_line(resolved, width=frame.width if frame else None, height=frame.height if frame else None)
        if isinstance(p, Rejected):
            return None, f"bad line {line!r}: {p.reason}"
        if p is None:
            return None, f"not a command: {line!r}"
        if p.verb in POINTER:
            pts = (
                [(p.args["x1"], p.args["y1"]), (p.args["x2"], p.args["y2"])]
                if p.verb == "drag"
                else [(p.args["x"], p.args["y"])]
            )
            for x, y in pts:
                near = any(
                    abs(f.x - x) <= RAW_TOLERANCE_PX and abs(f.y - y) <= RAW_TOLERANCE_PX for f in self.refs.values()
                )
                if not near:
                    return None, f'{line!r}: use @"description" or a find ref, not raw coordinates'
        return resolved, None

    async def tool_act(self, lines: list[str] | str = (), window: str = "") -> dict:
        if isinstance(lines, str):
            lines = [l for l in lines.splitlines() if l.strip()]
        if not lines:
            return {"ok": False, "error": "no lines"}
        done: list[str] = []
        toggle = tuple(l.strip() for l in lines)
        async with self.act_lock:
            # A live model has been seen sending "press f" three times for one
            # request, which undoes it. Push-to-talk asks once per request.
            live = not getattr(getattr(self, "backend", None), "hears_utterances", False)
            asked = getattr(self, "utterances", 0)
            if live and set(toggle) <= TOGGLES and (last := getattr(self, "toggled", None)):
                if last[:2] == (asked, toggle) and self.s.clock.now() - last[2] < TOGGLE_S:
                    return {"ok": True, "done": [], "note": "already pressed; again would undo it. Do not repeat."}
            # Push-to-talk names the window its shortcut belongs to.
            here = desktop.enabled(resolve_platform(getattr(self.s, "platform", None)))
            if window and here and self.s.mode == "drive":
                if why := await asyncio.to_thread(desktop.aim, window):
                    return {"ok": False, "done": done, "error": why}
            before = _before_acting(self)
            for line in lines[:12]:
                resolved, err = await self._resolve_line(line.strip())
                if err:
                    return {"ok": False, "done": done, "error": err}
                out = await self.s.live_act([resolved])
                status = out[-1] if out else "no result"
                done.append(status)
                self.last_act_t = self.s.clock.now()
                if act_failed(status):
                    return {"ok": False, "done": done, "error": status}
            if set(toggle) <= TOGGLES:
                self.toggled = (asked, toggle, self.s.clock.now())
            if before is not None and not await _moved(self.s.ring, before):
                return {"ok": True, "done": done, "unchanged": True}
        return {"ok": True, "done": done}

    async def tool_page(self, op: str = "look", n: int = -1) -> dict:
        """What can be clicked in the window in front, then a click on one of
        those: the web page through the Chrome extension (page.py), another
        app through its accessibility tree (appclick.py)."""
        if getattr(self.s, "target_app", None):
            return {"ok": False, "error": "not while only one app is shared"}
        async with self.act_lock:
            if op == "look":
                here = desktop.enabled(resolve_platform(getattr(self.s, "platform", None)))
                app = here and await asyncio.to_thread(_app_in_front)
                if app:
                    self.page_seen = await asyncio.to_thread(appclick.look)
                else:
                    if here and self.s.mode == "drive" and (why := await asyncio.to_thread(desktop.aim, "browser")):
                        return {"ok": False, "error": why}
                    self.page_seen = await asyncio.to_thread(webpage.look)
                self.page_from = appclick if app else webpage
                return {k: self.page_seen[k] for k in ("ok", "elements", "error") if k in self.page_seen}
            seen = getattr(self, "page_seen", None) or {}
            label = next((e["label"] for e in seen.get("elements") or [] if e.get("n") == n), None)
            if label is None:
                return {"ok": False, "error": "no such element"}
            if risky(label):
                return {"ok": False, "error": "có thể không hoàn tác được, bạn tự bấm nhé"}
            if self.s.mode != "drive":
                return {"ok": False, "error": "chế độ thử: không bấm"}
            before = _before_acting(self)
            result = await asyncio.to_thread(getattr(self, "page_from", webpage).click, seen, n)
            self.last_act_t = self.s.clock.now()
            if before is not None and result.get("ok") and not await _moved(self.s.ring, before):
                result = {**result, "unchanged": True}
            return result

    async def tool_web_task(self, task: str = "", stop: bool = False) -> dict:
        """Start (or stop) a job on a website in Freefall's own browser. It runs
        beside the session and reports as it goes."""
        job = getattr(self, "web_job", None)
        running = job is not None and not job.done()
        if stop:
            if not running:
                return {"ok": False, "error": "không có việc web nào đang chạy"}
            job.cancel()
            await self.s.emit("say", text="🌐 đã dừng việc trên web")
            return {"ok": True}
        refused = (
            "chế độ thử: không làm"
            if self.s.mode != "drive"
            else "chưa cài: scripts/linux-live/install.sh --web"
            if not web_task.available()
            else "đang làm việc web khác (nói “dừng việc trên web”)"
            if running
            else self.spend.over_day() or ("thiếu việc cần làm" if not task.strip() else None)
        )
        if refused:
            return {"ok": False, "error": refused}
        self.web_job = asyncio.create_task(self._web(task.strip()))
        self.tasks.add(self.web_job)  # stopping the session stops it too
        self.web_job.add_done_callback(self.tasks.discard)
        return {"ok": True, "started": True, "note": "it runs by itself and reports to the user; do not call again"}

    async def _web(self, task: str) -> None:
        async def tell(text: str, *, final: bool = False) -> None:
            await self.s.emit("say", text=f"🌐 {text}"[:300])
            if final:
                await LiveAgent._voice(self, text)
            # The end of a job goes to the phone too: the user may have walked away.
            if final and os.environ.get("FREEFALL_TELEGRAM_NOTIFY") != "0" and phone.available():
                await asyncio.to_thread(phone.send, f"Freefall · {task[:100]}\n{text}")

        await tell(f"bắt đầu: {task}")
        try:
            async for event in web_task.run(task):
                if step := event.get("step"):
                    await tell(step)
                elif why := event.get("blocked"):
                    await tell(f"dừng lại, không tự {why}: bạn tự làm bước này", final=True)
                elif error := event.get("error"):
                    await tell(f"✗ {error}", final=True)
                elif "done" in event:
                    result = ("✓ " if event.get("ok") else "✗ chưa xong. ") + str(event.get("done") or "")
                    await tell(result, final=True)
                    self._charge_web(event)
        except OSError as exc:
            await tell(f"✗ {exc}")

    def _charge_web(self, used: dict) -> None:
        price = PRICES.get(web_task.model())
        if price is None or not hasattr(self.backend, "dollars"):
            return
        spent = used.get("in_tokens", 0) * price["in_image"] + used.get("out_tokens", 0) * price["out_text"]
        self.backend.dollars += spent / 1e6
        self._charge()

    async def tool_send_to_phone(self, text: str = "") -> dict:
        """To the user's own Telegram (phone.py)."""
        if self.s.mode != "drive":
            return {"ok": False, "error": "chế độ thử: không gửi"}
        if not await asyncio.to_thread(phone.send, text):
            return {"ok": False, "error": "không gửi được qua Telegram (thử nhắn /sethome cho bot)"}
        await self.s.emit("say", text=f"📱 đã gửi vào Telegram: {phone.clean(text)}"[:300])
        return {"ok": True}

    async def tool_ask_hermes(self, task: str = "", stop: bool = False) -> dict:
        """Start (or stop) a job for Hermes Agent (hermes.py). It runs beside
        the session and reports when it is done."""
        job = getattr(self, "hermes_job", None)
        running = job is not None and not job.done()
        if stop:
            if not running:
                return {"ok": False, "error": "Hermes không có việc nào đang làm"}
            job.cancel()
            await self.s.emit("say", text="🪽 đã thôi chờ Hermes")
            return {"ok": True}
        refused = (
            "chế độ thử: không gửi"
            if self.s.mode != "drive"
            else "chưa bật Hermes"
            if not hermes.available()
            else "Hermes đang làm việc khác (nói “dừng việc của Hermes”)"
            if running
            else ("thiếu việc cần nhờ" if not task.strip() else None)
        )
        if refused:
            return {"ok": False, "error": refused}
        self.hermes_job = asyncio.create_task(self._hermes(task.strip()))
        self.tasks.add(self.hermes_job)  # stopping the session stops it too
        self.hermes_job.add_done_callback(self.tasks.discard)
        await self.s.emit("say", text="🪽 đã gửi cho Hermes, xong sẽ báo")
        return {"ok": True, "started": True}

    async def _hermes(self, task: str) -> None:
        try:
            ok, reply = await hermes.ask(task)
        except TimeoutError:
            ok, reply = False, "quá 10 phút, đã thôi chờ"
        except OSError as exc:
            ok, reply = False, str(exc)
        await self.s.emit("say", text=f"🪽 {'✓' if ok else '✗'} {' '.join(reply.split())}"[:600])
        await LiveAgent._voice(self, reply if ok else "Hơ mét báo lỗi.")
        if os.environ.get("FREEFALL_TELEGRAM_NOTIFY") != "0" and phone.available():
            await asyncio.to_thread(phone.send, f"Hermes · {task[:100]}\n{reply}", 3500)

    async def tool_draw(self, lines: list[str] | str = ()) -> dict:
        """Draw lines only (draw.py), through the same path as act: the brain's
        draw limits, the client's checks. @"target" becomes its centre."""
        if isinstance(lines, str):
            lines = [l for l in lines.splitlines() if l.strip()]
        if not lines:
            return {"ok": False, "error": "no lines"}
        frame = self.s.ring.newest()
        ready: list[str] = []
        for line in lines[:12]:
            line = line.strip()
            while m := REF.search(line):
                desc = m.group(1) or m.group(2)
                f = await self.resolver.find(desc) if desc else self.refs.get(m.group(3))
                if f is None:
                    return {"ok": False, "error": f"could not find {desc or m.group(3)!r} on screen"}
                if desc:
                    self._ref(f)
                line = line[: m.start()] + f"{f.x} {f.y}" + line[m.end() :]
            p = parse_line(line, width=frame.width if frame else None, height=frame.height if frame else None)
            if not isinstance(p, Command) or p.verb not in draw.ALL_DRAW_VERBS:
                reason = p.reason if isinstance(p, Rejected) else "not a draw line"
                return {"ok": False, "error": f"{line!r}: {reason}"}
            ready.append(p.raw)
        async with self.act_lock:
            out = await self.s.live_act(ready)
        return {"ok": not any("denied" in o or "error" in o or "not drawn" in o for o in out), "done": out}

    async def tool_check(self, question: str = "") -> dict:
        if self.last_act_t is not None:
            # look at a frame taken after the last action
            await self.s.ring.wait_for(lambda f: f.t > self.last_act_t + 0.15, timeout=1.2)
        frame = self.s.ring.newest()
        if frame is None:
            return {"ok": False, "error": "no screen frame"}
        q = Question(name="check", kind="predicate", instructions=question or "Is the task done?")
        answers = await asyncio.wait_for(self.decider.decide([q], images=[frame]), 8)
        self.metrics.decisions += 1
        p = answers[0].probability if answers else None
        if p is None:
            return {"ok": False, "error": "no answer"}
        return {"ok": True, "answer": "yes" if p >= 0.5 else "no", "probability": round(p, 2)}

    async def tool_open(self, name: str = "") -> dict:
        s = self.s
        if not desktop.enabled(resolve_platform(getattr(s, "platform", None))):
            return {"ok": False, "error": "open is not available here"}
        steps = await asyncio.to_thread(desktop.plan, name)
        if "error" in steps:
            await s.emit("say", text=f"Không mở được: {steps['error']}"[:300])
            return {"ok": False, "error": steps["error"]}
        what = steps["what"]
        if s.mode != "drive":
            await s.emit("say", text=f"(chạy thử) KHÔNG mở {what}: chế độ {s.mode}"[:300])
            return {"ok": False, "error": f"{s.mode} mode: nothing was opened. Tell the user; do not retry."}
        await asyncio.to_thread(desktop.close_overview)
        raised = await asyncio.to_thread(desktop.bring_up, steps)
        if raised:
            await s.emit("say", text=f"Đã mở {what}"[:300])
            return {"ok": True, "opened": what, "note": "it has the focus; do not open it again"}
        if raised is False:
            await s.emit("say", text=f"Đã gửi lệnh mở {what} nhưng chưa đưa được lên trước"[:300])
            return {"ok": False, "error": f"{what} was not brought to the front. Say so; do not call open again."}
        page = what.startswith("http")
        front = None if page else await self._in_front(what, wait_s=0)
        if front:
            await s.emit("say", text=f"{what} đang ở trước mặt rồi"[:300])
            return {"ok": True, "opened": what, "note": "it was already in front"}
        for how in self._ways_to_open(steps):
            done = await how[1]()
            self._log(f"mở {what} bằng {how[0]}: {done.get('error') or 'đã gửi'}")
            if not done.get("ok", True):
                continue
            front = await self._in_front(what, wait_s=1.0)
            if front is False:  # a slow app gets one more look
                front = await self._in_front(what, wait_s=1.5)
            if front is not False:
                break
        if front:
            await s.emit("say", text=f"Đã mở {what}"[:300])
            return {"ok": True, "opened": what, "note": "seen on screen; do not open it again"}
        if front is None:
            await s.emit("say", text=f"Đã gửi lệnh mở {what}, chưa kiểm tra được"[:300])
            return {"ok": False, "error": "sent but unverified: do not claim it opened, and do not call open again."}
        await s.emit("say", text=f"Chưa mở được {what}: không thấy cửa sổ trên màn hình"[:300])
        return {"ok": False, "error": f"{what} did NOT open. Tell the user so; do not call open again."}

    def _ways_to_open(self, steps: dict) -> list:
        """(name, attempt) in the order to try them, until the screen shows the
        window: the dock's shortcut, a click on its dock icon, its launcher."""

        async def launch(argv):
            desktop.start(argv)
            return {"ok": True}

        if not steps["key"]:  # not pinned to the dock
            return [("trình khởi chạy", lambda: launch(steps["start"]))]
        page = steps["start"]  # a web address: hand it over, then raise the browser

        async def key():
            if page:
                await launch(page)
                await asyncio.sleep(1.0)
            return await self.tool_act([f"press {steps['key']}"])

        async def click():
            icon = f"the {steps['app']} icon in the dock at the bottom of the screen"
            return await self.tool_act([f'click @"{icon}"'])

        ways = [("phím tắt dock", key), ("bấm biểu tượng trên dock", click)]
        if not page:
            ways.append(("trình khởi chạy", lambda: launch(steps["launch"])))
        return ways

    async def _in_front(self, what: str, wait_s: float = 2.5) -> bool | None:
        """Ask a vision model whether `what` is now the window in front; None
        when nobody can say. A key press or a launch proves nothing by itself."""
        grounder = self.resolver.grounder
        if grounder is None:
            return None
        sent = self.s.clock.now()
        await asyncio.sleep(wait_s)
        frame = self.s.ring.newest()
        if frame is None or (wait_s and frame.t <= sent):
            return None
        msgs = [
            Message("system", "You check screenshots. Answer with one word: yes or no."),
            Message(
                "user",
                f"Is a window of {what!r} (or, for a web address, a browser showing that site) open and in front, "
                "as the topmost active window? A dock icon, a thumbnail or a mention in text does not count.",
            ),
        ]
        answer = ""
        try:
            async with asyncio.timeout(15):
                async for chunk in grounder.provider.stream(msgs, images=[frame], max_tokens=200):
                    answer += chunk
        except Exception as exc:
            self._log(f"kiểm tra {what}: {type(exc).__name__}")
            return None
        used = getattr(grounder.provider, "timing", None)
        grounder.input_tokens += getattr(used, "input_tokens", 0) or 0
        grounder.output_tokens += getattr(used, "output_tokens", 0) or 0
        self._log(f"kiểm tra {what} trên màn hình: {answer.strip()[:40]!r}")
        found = re.search(r"\b(yes|no)\b", answer.lower())
        return None if found is None else found[1] == "yes"

    def _log(self, text: str) -> None:
        if os.environ.get("FREEFALL_LIVE_USAGE") == "1":
            print(f"   [live] {text}", file=sys.stderr, flush=True)

    async def _voice(self, text: str) -> None:
        """Read a line out with the local voice (push-to-talk; speak.py)."""
        if getattr(self, "speak", False):
            for chunk in await speak.chunks(text):
                await self.s.emit_media(3, chunk)

    async def tool_say(self, text: str = "") -> dict:
        await self.s.emit("say", text=text[:300])
        await self._voice(text)
        return {"ok": True}

    async def tool_task(self, op: str = "status", text: str = "") -> dict:
        s = self.s
        if op == "delegate":
            if not text.strip():
                return {"ok": False, "error": "delegate needs text"}
            try:
                # The live model wrote this text: never a user task for memory.
                t = await s.start(text, user=False)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            watcher = asyncio.create_task(self._watch_delegate(t["task_id"]))
            self.tasks.add(watcher)
            watcher.add_done_callback(self.tasks.discard)
            return {
                "ok": True,
                "task_id": t["task_id"],
                "state": t["state"],
                "note": "the planner is working; you will get a note when it ends",
            }
        if op == "add":
            t = s.tasks.add(text)
            await s.publish_tasks()
            return {"ok": True, "task_id": t.id}
        if op == "stop":
            await s.stop()
            return {"ok": True}
        return {"ok": True, "tasks": [s.describe(t) for t in s.tasks.list()][-8:]}

    async def _watch_delegate(self, task_id: int) -> None:
        job = self.s.job
        if job is not None:
            await asyncio.gather(job, return_exceptions=True)
        d = self.s.describe(self.s.tasks.get(task_id))
        note = (d.get("notes") or [""])[-1]
        await self.backend.send_text(f"[Freefall note] Delegated task #{task_id} ended ({d['state']}): {note}"[:500])

    # ----------------------------------------------------------------- report
    def summary(self) -> dict[str, Any]:
        m = self.metrics
        mins = max(1e-6, (self.s.clock.now() - m.started_t) / 60)
        return {
            "provider": self.backend.name,
            "frames_sent": m.frames_sent,
            "frames_per_min": round(m.frames_sent / mins, 1),
            "crops_sent": m.crops_sent,
            "audio_s": round(m.audio_s, 1),
            "tool_calls": len(m.tool_calls),
            "usage": json.loads(json.dumps(m.usage.__dict__)),
            "cost_usd": round(m.usage.cost(self.backend.model), 5),
            "resolver": dict(self.resolver.stats),
            "decisions": m.decisions,
            "interrupts": m.interrupts,
            "errors": m.errors[-5:],
        }
