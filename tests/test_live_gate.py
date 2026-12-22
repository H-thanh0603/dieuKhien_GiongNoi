"""Silence is kept out of the live session; speech, even quiet, is not."""

import array
import math
import random

from freefall.live.gate import SpeechGate

CHUNK = 2400  # 100 ms at 24 kHz


def _noise(amp, seed):
    r = random.Random(seed)
    return array.array("h", (int(r.uniform(-amp, amp)) for _ in range(CHUNK))).tobytes()


def _voice(amp):
    return array.array("h", (int(amp * math.sin(i / 6)) for i in range(CHUNK))).tobytes()


def _run(gate, chunks):
    return [len(gate.feed(c)) for c in chunks]


def test_silence_is_held_back_and_speech_keeps_its_start_and_tail():
    gate = SpeechGate()
    quiet = [_noise(30, i) for i in range(50)]
    assert sum(_run(gate, quiet)[20:]) == 0
    assert gate.feed(_voice(3000)) == []  # one loud chunk may be a knock
    first = gate.feed(_voice(3000))
    assert len(first) >= 6  # it comes with the half second before it
    tail = _run(gate, quiet[:30])
    assert tail[:17] == [1] * 17 and sum(tail[19:]) == 0


def test_a_quiet_microphone_is_still_heard():
    gate = SpeechGate()
    _run(gate, [_noise(12, i) for i in range(30)])
    # about -46 dBFS: below the old fixed threshold of -40
    assert sum(_run(gate, [_voice(230) for _ in range(20)])) >= 20


def test_a_long_sentence_is_not_cut_as_the_noise_level_adapts():
    gate = SpeechGate()
    _run(gate, [_noise(60, i) for i in range(30)])
    sentence = []
    for i in range(150):  # 15 s of words with short gaps
        sentence.append(_noise(60, i) if i % 8 == 7 else _voice(2500))
    sent = _run(gate, sentence)
    assert all(sent[1:]) and sum(sent) >= len(sentence)


def test_a_knock_in_a_quiet_room_sends_nothing():
    gate = SpeechGate()
    _run(gate, [_noise(30, i) for i in range(40)])
    assert sum(_run(gate, [_voice(5000), _noise(30, 1), _noise(30, 2), _noise(30, 3)])) == 0
