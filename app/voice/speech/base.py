"""Speech interfaces (ADR-002): STT and TTS, each behind one interface.

Audio crosses the boundary as raw PCM16 little-endian mono bytes plus a sample rate, the
format Pipecat frames and Asterisk carry, so no conversion layer is needed later.

Callers only see these protocols and errors; providers live in their own modules.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, Protocol

STT_SAMPLE_RATES: Final = frozenset({8_000, 16_000, 24_000, 48_000})


@dataclass(frozen=True)
class Transcript:
    text: str
    latency_ms: float


class STTError(Exception):
    """Speech could not be turned into text (model load, bad audio)."""


class TTSError(Exception):
    """Text could not be turned into speech (network, auth, quota, timeout, bad response)."""


class SpeechToText(Protocol):
    def warm_up(self) -> None:
        """Load the model now (app start-up) so the first caller does not wait."""
        ...

    def transcribe(self, pcm: bytes, sample_rate: int) -> Transcript:
        """Transcribe one finished utterance of PCM16 mono audio."""
        ...


class TextToSpeech(Protocol):
    sample_rate: int

    def warm_up(self) -> None:
        """Create the client now (app start-up) so the first reply does not wait."""
        ...

    def stream(self, text: str) -> Iterator[bytes]:
        """Yield PCM16 mono chunks at `sample_rate` as soon as each one is ready."""
        ...
