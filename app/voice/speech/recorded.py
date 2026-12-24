"""Fixed lines played from files (ADR-002): instant, free, and they still play when Google
Cloud or the internet is down.

Files are made once with `python -m app.voice.speech.cli render-fixed` and committed. Each
name carries a hash of the voice and text, so an old recording can never play for a changed
line: the line is spoken live until it is rendered again (a test catches that).
"""

from __future__ import annotations

import hashlib
import logging
import wave
from collections.abc import Iterator
from pathlib import Path

from app.voice import replies
from app.voice.speech.base import TextToSpeech

log = logging.getLogger(__name__)

AUDIO_DIR = Path(__file__).resolve().parents[1] / "audio"
_CHUNK_SECONDS = 0.2

RECORDED_LINES: dict[str, str] = {
    name.lower(): getattr(replies, name)
    for name in (
        "PRIVACY_NOTICE",
        "GREETING",
        "HOLD_ON",
        "STILL_THERE",
        "OUT_OF_SCOPE",
        "STILL_UNCLEAR",
        "CALLBACK_CREATED",
        "HIDDEN_CALLER_ID",
        "CLOSING",
        "RE_ASK",
        "WHO_AM_I",
        "ASK_CALLBACK",
        "SAY_AGAIN",
        "SYSTEM_TROUBLE",
        "SYSTEM_TROUBLE_HIDDEN_ID",
    )
}


def file_name(name: str, text: str, voice: str) -> str:
    digest = hashlib.sha256(f"{voice}\n{text}".encode()).hexdigest()[:8]
    return f"{name}-{digest}.wav"


def _key(text: str) -> str:
    return " ".join(text.split())


class RecordedLines:
    """`TextToSpeech` that plays a recording when there is one, else asks `live`."""

    def __init__(self, live: TextToSpeech, *, voice: str, directory: Path = AUDIO_DIR) -> None:
        self.sample_rate = live.sample_rate
        self._live = live
        self._pcm: dict[str, bytes] = {}
        for name, text in RECORDED_LINES.items():
            pcm = self._load(directory / file_name(name, text, voice))
            if pcm is None:
                log.warning("no recording for fixed line %s; it will be spoken live", name)
            else:
                self._pcm[_key(text)] = pcm

    def warm_up(self) -> None:
        self._live.warm_up()

    def stream(self, text: str) -> Iterator[bytes]:
        pcm = self._pcm.get(_key(text))
        if pcm is None:
            yield from self._live.stream(text)
            return
        size = int(self.sample_rate * _CHUNK_SECONDS) * 2
        for start in range(0, len(pcm), size):
            yield pcm[start : start + size]

    def _load(self, path: Path) -> bytes | None:
        try:
            with wave.open(str(path), "rb") as wav:
                shape = (wav.getnchannels(), wav.getsampwidth(), wav.getframerate())
                if shape != (1, 2, self.sample_rate):
                    return None
                return wav.readframes(wav.getnframes()) or None
        except (OSError, wave.Error, EOFError):
            return None
