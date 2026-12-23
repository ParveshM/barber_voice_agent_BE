"""Our `SpeechToText` as a Pipecat STT service: one transcript per stretch of speech."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass

from pipecat.frames.frames import Frame, SystemFrame, TranscriptionFrame
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.utils.time import time_now_iso8601

from app.voice.speech.base import SpeechToText, STTError

log = logging.getLogger(__name__)

# How long turn detection waits for a transcript after speech ends. Koyal needs ~0.1-0.3 s.
STT_MAX_WAIT_SECONDS = 1.0


@dataclass
class SpeechNotTranscribedFrame(SystemFrame):
    """STT failed on a stretch of speech; the caller must hear something anyway."""


class PipelineSTT(SegmentedSTTService):
    def __init__(self, stt: SpeechToText) -> None:
        super().__init__(
            ttfs_p99_latency=STT_MAX_WAIT_SECONDS,
            settings=STTSettings(model=None, language=None),
        )
        self._stt = stt

    @property
    def wants_wav_segments(self) -> bool:
        return False  # raw PCM16

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None]:
        try:
            result = await asyncio.to_thread(self._stt.transcribe, audio, self.segment_sample_rate)
        except STTError as exc:
            log.warning("stt failed: %s", exc)
            yield SpeechNotTranscribedFrame()
            return
        if result.text:
            yield TranscriptionFrame(
                text=result.text,
                user_id="",
                timestamp=time_now_iso8601(),
                result=result.latency_ms,
            )
