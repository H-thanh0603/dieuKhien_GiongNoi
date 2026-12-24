"""Spoken replies for push-to-talk: Vietnamese text to speech on this CPU.

A Piper voice through sherpa-onnx, which the local ear already uses. The voice
is vais1000 (dataset CC BY 4.0). sherpa-onnx 2 no longer turns text into
sounds itself, so the system's espeak-ng program does. Nothing is sent anywhere.

    python -m freefall.live.speak      # the voice, about 21 MB, checked by hash

On only when the launcher sets FREEFALL_SPEAK=1 (freefall-ptt does);
FREEFALL_SPEAK=0 turns it off. Live mode has its model's own voice.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import unicodedata
import urllib.request
from pathlib import Path

NAME = "vits-piper-vi_VN-vais1000-medium-int8"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{NAME}.tar.bz2"
SHA256 = "60e8b82a27cfb9bfa527f5789f0879d02ec73a7397659973b937c823c326d5dd"
MODEL = "vi_VN-vais1000-medium.onnx"
RATE = 24_000  # what the client plays
CHUNK = RATE  # bytes: half a second
MAX_CHARS = 300
# English words said inside Vietnamese, spelled the way the voice can say them.
SAY_AS = {
    "hermes": "hơ mét",
    "youtube": "diu túp",
    "telegram": "tê lê gram",
    "video": "vi đê ô",
    "tab": "táp",
    "chrome": "crôm",
    "ok": "ô kê",
}


def model_dir() -> Path:
    default = Path.home() / ".local/share/freefall-live/models" / NAME
    return Path(os.environ.get("FREEFALL_SPEAK_DIR") or default).expanduser()


def installed() -> bool:
    d = model_dir()
    return all((d / name).exists() for name in (MODEL, "tokens.txt")) and shutil.which("espeak-ng") is not None


def available() -> bool:
    return os.environ.get("FREEFALL_SPEAK") == "1" and installed()


def spoken(text: str) -> str:
    """The words of a line as they should be heard: no marks or addresses, and
    no more than a few sentences."""
    text = re.sub(r"https?://\S+", "đường dẫn", text)
    text = re.sub(r"[*_#`|<>]|[^\w\s.,:;!?%()/+\-'\"“”]", " ", text)
    text = " ".join(text.split())
    text = re.sub(r"\w+", lambda m: SAY_AS.get(m[0].lower(), m[0]), text)
    if len(text) > MAX_CHARS:
        cut = text[:MAX_CHARS]
        end = max(cut.rfind(mark) for mark in ".!?")
        text = cut[: end + 1] if end > MAX_CHARS // 3 else cut.rsplit(" ", 1)[0]
    return text


def phonemes(text: str) -> str:
    """The text as the voice was taught it: IPA from espeak-ng, the punctuation
    kept for the pauses, between start and end marks."""
    said = []
    for clause, mark in re.findall(r"([^.,;:!?]+)([.,;:!?]?)", text):
        done = subprocess.run(
            ["espeak-ng", "-q", "--ipa", "-v", "vi", "--stdin"],
            input=clause,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        said.append(" ".join(done.stdout.split()) + (mark or "."))
    return "^" + unicodedata.normalize("NFD", " ".join(said)) + "$"


class Voice:
    def __init__(self, directory: Path):
        import numpy
        import sherpa_onnx

        vits = sherpa_onnx.OfflineTtsVitsModelConfig(model=str(directory / MODEL), tokens=str(directory / "tokens.txt"))
        model = sherpa_onnx.OfflineTtsModelConfig(vits=vits, num_threads=2)
        self.np, self.sherpa = numpy, sherpa_onnx
        self.tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model))

    def say(self, text: str) -> bytes:
        """PCM16 mono at RATE."""
        np = self.np
        how = self.sherpa.GenerationConfig()
        how.phoneme_codepoints = [[ord(c) for c in phonemes(text)]]
        audio = self.tts.generate(text, how)
        if not audio.sample_rate:
            raise RuntimeError("model không tạo được tiếng")
        samples = np.asarray(audio.samples, dtype=np.float32)
        at = np.arange(0, len(samples), audio.sample_rate / RATE)
        samples = np.interp(at, np.arange(len(samples)), samples)
        return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()


_voice: Voice | None = None
_lock = asyncio.Lock()


async def chunks(text: str) -> list[bytes]:
    """The line as sound, in pieces for the client; [] when there is no voice.
    A voice that fails is reported and never stops the session."""
    global _voice
    text = spoken(text)
    if not text or not available():
        return []
    try:
        async with _lock:
            if _voice is None:
                _voice = await asyncio.to_thread(Voice, model_dir())
            sound = await asyncio.to_thread(_voice.say, text)
    except Exception as exc:
        print(f"   [live] không đọc thành tiếng được: {exc}", file=sys.stderr, flush=True)
        return []
    return [sound[at : at + CHUNK] for at in range(0, len(sound), CHUNK)]


def install(directory: Path | None = None) -> Path:
    """Download the voice; an archive whose hash differs is not opened."""
    directory = directory or model_dir()
    if (directory / MODEL).is_file():
        return directory
    directory.parent.mkdir(parents=True, exist_ok=True)
    archive = directory.parent / f"{NAME}.tar.bz2.part"
    print("tải giọng đọc…", flush=True)
    urllib.request.urlretrieve(URL, archive)
    try:
        if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
            raise RuntimeError("giọng đọc: sai mã kiểm tra, không dùng")
        with tarfile.open(archive) as tar:
            tar.extractall(directory.parent, filter="data")
        if directory.name != NAME:
            (directory.parent / NAME).rename(directory)
    finally:
        archive.unlink(missing_ok=True)
    return directory


if __name__ == "__main__":
    print(f"xong: {install()}")
