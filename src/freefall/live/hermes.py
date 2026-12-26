"""Hand a job to Hermes Agent (github.com/NousResearch/hermes-agent) and bring
its answer back: reminders, memory, research, long tasks.

One `hermes chat` per job, the words on stdin, in one conversation for a few
hours so a follow-up is understood. Hermes runs it as a single query: nobody is
there to approve, so a command it flags as dangerous is not run
(approvals.single_query_mode). Never --yolo, never -z.

On only when the launcher sets FREEFALL_HERMES=1. The caller has the user
confirm the sentence first (ptt.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import time
from contextlib import suppress
from pathlib import Path

from . import phone

IDLE_NEW_S = 6 * 3600  # a quiet conversation this old is not picked up again
TIMEOUT_S = 600


def available() -> bool:
    return os.environ.get("FREEFALL_HERMES") == "1" and phone.tool() is not None


def _model_args() -> list[str]:
    """Another model than Hermes's default, for a new conversation."""
    args = []
    if model := os.environ.get("FREEFALL_HERMES_MODEL"):
        args += ["-m", model]
    if provider := os.environ.get("FREEFALL_HERMES_PROVIDER"):
        args += ["--provider", provider]
    return args


def _state() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return base / "freefall-live" / "hermes-session.json"


def _resume() -> str | None:
    try:
        saved = json.loads(_state().read_text())
        if time.time() - saved["t"] < IDLE_NEW_S and saved["model"] == _model_args():
            return str(saved["id"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _remember(session: str | None) -> None:
    path = _state()
    with suppress(OSError):
        if session is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)
        path.write_text(json.dumps({"id": session, "t": time.time(), "model": _model_args()}))


def brief(telegram: str | None) -> str:
    """What Hermes is told at the start of a conversation."""
    lines = [
        "Đây là yêu cầu người dùng nói qua Freefall trên máy tính của họ. Câu trả lời cuối được đưa lên màn hình "
        "và gửi vào Telegram của họ: trả lời ngắn gọn bằng tiếng Việt."
    ]
    if telegram:
        lines.append(
            f'Nhắc lịch hoặc hẹn giờ: tạo cron với deliver="{telegram}"; câu nhắc cố định thì dùng no_agent=true '
            "với một script in ra câu đó."
        )
    return "\n".join(lines) + "\n\nYêu cầu: "


async def _run(args: list[str], text: str) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        phone.tool(),
        "chat",
        "--query-file",
        "-",
        "-Q",
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=Path.home(),  # not whatever project this was started in
        env=phone.clean_env(),
        start_new_session=True,
    )
    try:
        async with asyncio.timeout(TIMEOUT_S):
            out, err = await proc.communicate(text.encode())
    except BaseException:  # too long, or the user stopped it
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


async def ask(task: str) -> tuple[bool, str]:
    """(worked, what Hermes answered). TimeoutError after ten minutes."""
    session, code, out, err = _resume(), 2, "", ""
    if session:
        code, out, err = await _run(["--resume", session], task)
    if code == 2:  # no conversation, or refused before anything ran
        telegram = await asyncio.to_thread(phone.only_dm)
        code, out, err = await _run(_model_args(), brief(telegram) + task)
    found = re.search(r"^session_id: (\S+)", err, re.MULTILINE)
    _remember(found.group(1) if found and code == 0 else None)
    # Without the previews of files it wrote, which -Q still prints.
    reply = "\n".join(line for line in out.splitlines() if not line.lstrip().startswith(("┊", "│"))).strip()
    if code and not reply:
        reply = (err.strip().splitlines() or ["Hermes báo lỗi"])[-1]
    return code == 0, reply or "(Hermes không trả lời)"
