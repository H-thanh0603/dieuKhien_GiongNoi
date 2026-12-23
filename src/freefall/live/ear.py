"""The local ear of push-to-talk: Vietnamese speech to text on this CPU.

Gipformer 1.5 (g-group-ai-lab, CC BY-NC 4.0: not for commercial use) through
sherpa-onnx. Optional: without it, push-to-talk sends the audio alone.

    uv pip install -e '.[live-linux]'
    python -m freefall.live.ear        # the model, about 71 MB, checked by hash

Words worth listening for can be added, one per line, in the file that
FREEFALL_PTT_HOTWORDS names.
"""

from __future__ import annotations

import hashlib
import io
import os
import struct
import sys
import urllib.request
import wave
from pathlib import Path
from typing import Iterator

REPO = "g-group-ai-lab/gipformer1.5-68M-rnnt"
REVISION = "c9afce3d7b1920daf60b32685e7aa3dca2c6fe52"
FILES = {
    "encoder.int8.onnx": "b528768939c7711a889be81a718ea7f2ee50d0d2d384d53f399e15b44bd9408c",
    "decoder.int8.onnx": "e0a156b5454722a524230f9e35d5d928cfcdd3723437b418e5bd5e04f1c3a101",
    "joiner.int8.onnx": "12636559d135315f002a1e1b477077d415e888477378db0fd450aee5b21ac551",
    "tokens.txt": "f536d03c2e95ebd2930cf0abec88e823bd17d3c1933da7ae6a82db3b80605e15",
    "bpe.model": "289dbb44527c13c419ae3a4d8ce6a349f01a97f8777e69934a77e3692d2f10db",
}
# Command vocabulary, mostly the English words and names said inside Vietnamese.
HOTWORDS = (
    "chess chấm com",
    "youtube",
    "telegram",
    "gmail",
    "chrome",
    "pause video",
    "full screen",
    "next",
    "mở tab",
    "đóng tab",
    "tắt tiếng",
)


def model_dir() -> Path:
    default = Path.home() / ".local/share/freefall-live/models/gipformer"
    return Path(os.environ.get("FREEFALL_PTT_EAR_DIR") or default).expanduser()


def hotwords() -> list[str]:
    words = list(HOTWORDS)
    path = os.environ.get("FREEFALL_PTT_HOTWORDS")
    if path and Path(path).expanduser().is_file():
        lines = Path(path).expanduser().read_text().splitlines()
        words += [w.strip() for w in lines if w.strip() and not w.startswith("#")]
    return words


def _fields(data: bytes) -> Iterator[tuple[int, int, bytes]]:
    """(number, wire type, payload) of a protobuf message."""
    at = 0

    def varint() -> int:
        nonlocal at
        value = shift = 0
        while True:
            byte = data[at]
            at += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7

    while at < len(data):
        key = varint()
        number, kind = key >> 3, key & 7
        if kind == 0:
            varint()
            yield number, kind, b""
            continue
        if kind == 2:
            size = varint()
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
        else:
            raise ValueError("unknown protobuf wire type")
        yield number, kind, data[at : at + size]
        at += size


def bpe_vocab(model: bytes) -> str:
    """ "piece<TAB>score" lines from a sentencepiece model, for the hotwords."""
    lines = []
    for number, kind, piece in _fields(model):
        if number == 1 and kind == 2:
            parts = {n: payload for n, _, payload in _fields(piece)}
            score = struct.unpack("<f", parts[2])[0] if 2 in parts else 0.0
            lines.append(f"{parts.get(1, b'').decode()}\t{score}\n")
    return "".join(lines)


def install(directory: Path | None = None) -> Path:
    """Download the model files; a file whose hash differs is not kept."""
    directory = directory or model_dir()
    directory.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        target = directory / name
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            continue
        print(f"tải {name}…", flush=True)
        part = directory / f"{name}.part"
        urllib.request.urlretrieve(f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}", part)
        if hashlib.sha256(part.read_bytes()).hexdigest() != digest:
            part.unlink()
            raise RuntimeError(f"{name}: sai mã kiểm tra, không dùng")
        part.replace(target)
    (directory / "bpe.vocab").write_text(bpe_vocab((directory / "bpe.model").read_bytes()))
    return directory


class Ear:
    def __init__(self, directory: Path | None = None):
        import numpy
        import sherpa_onnx

        d = directory or model_dir()
        missing = [n for n in [*FILES, "bpe.vocab"] if not (d / n).is_file()]
        if missing:
            raise FileNotFoundError(f"thiếu model ở {d} (chạy: python -m freefall.live.ear)")
        # The model's pieces are upper case.
        (d / "hotwords.txt").write_text("".join(f"{w.upper()}\n" for w in hotwords()))
        self.np = numpy
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"),
            decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"),
            tokens=str(d / "tokens.txt"),
            num_threads=2,
            decoding_method="modified_beam_search",
            max_active_paths=8,
            hotwords_file=str(d / "hotwords.txt"),
            hotwords_score=2.0,
            modeling_unit="bpe",
            bpe_vocab=str(d / "bpe.vocab"),
        )

    def hear(self, sound: bytes) -> str:
        """The words in a PCM16 mono WAV, lower case."""
        np = self.np
        with wave.open(io.BytesIO(sound)) as w:
            rate = w.getframerate()
            samples = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
        at = np.arange(0, len(samples), rate / 16000)
        samples = np.interp(at, np.arange(len(samples)), samples).astype(np.float32)
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, samples)
        self.recognizer.decode_stream(stream)
        return stream.result.text.strip().lower()


def load() -> Ear | None:
    """The ear, or None with the reason on stderr."""
    try:
        return Ear()
    except Exception as exc:  # not installed, no model, a broken file
        print(f"   [live] không có tai nghe tại máy, chỉ gửi âm thanh: {exc}", file=sys.stderr, flush=True)
        return None


if __name__ == "__main__":
    print(f"xong: {install()}")
