"""Build and run one voice call. M5 (phone) reuses this with its own transport."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner

from app.voice.agent import Agent
from app.voice.pipeline.processor import VAD_START_SECONDS, VAD_STOP_SECONDS, CallProcessor
from app.voice.pipeline.stt import PipelineSTT
from app.voice.speech.base import SpeechToText, STTError, TextToSpeech, TTSError

log = logging.getLogger(__name__)

IN_RATE = 16_000
MAX_QUIET_SECONDS = 60  # nobody spoke for this long: the line is dead, hang up


@dataclass(frozen=True)
class VoiceServices:
    """What every call shares. Built once: loading speech models takes seconds."""

    agent: Agent
    stt: SpeechToText
    tts: TextToSpeech

    async def warm_up(self) -> None:
        """Load the model and open connections. Failures surface later, as spoken fallbacks."""
        results = await asyncio.gather(
            asyncio.to_thread(self.stt.warm_up),
            asyncio.to_thread(self.tts.warm_up),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, (STTError, TTSError)):
                log.warning("speech warm-up failed: %s", result)
            elif isinstance(result, BaseException):
                raise result


async def run_call(
    transport: BaseTransport, services: VoiceServices, *, caller_phone: str | None
) -> None:
    """Run the call until either side hangs up."""
    session, greeting = await asyncio.to_thread(
        services.agent.start_call, caller_phone=caller_phone
    )

    async def hang_up() -> None:
        await worker.stop_when_done()

    processor = CallProcessor(
        agent=services.agent,
        session=session,
        greeting=greeting,
        tts=services.tts,
        on_end_call=hang_up,
    )
    vad = SileroVADAnalyzer(
        params=VADParams(start_secs=VAD_START_SECONDS, stop_secs=VAD_STOP_SECONDS)
    )
    worker = PipelineWorker(
        Pipeline(
            [
                transport.input(),
                VADProcessor(vad_analyzer=vad),
                PipelineSTT(services.stt),
                processor,
                transport.output(),
            ]
        ),
        params=PipelineParams(
            audio_in_sample_rate=IN_RATE,
            audio_out_sample_rate=services.tts.sample_rate,
            enable_metrics=False,
            enable_usage_metrics=False,
        ),
        enable_rtvi=False,
        enable_turn_tracking=False,
        idle_timeout_secs=MAX_QUIET_SECONDS,
    )

    @worker.event_handler("on_pipeline_started")
    async def _started(*_: object) -> None:
        processor.start_call()

    @transport.event_handler("on_client_disconnected")
    async def _disconnected(*_: object) -> None:
        # An agent turn already running still finishes: a clear yes just before hanging up
        # must still book.
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    try:
        await runner.run()
    finally:
        processor.timings.log_summary()
