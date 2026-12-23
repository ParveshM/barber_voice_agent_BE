"""CallProcessor in a real Pipecat pipeline and output transport, with fake STT, LLM and TTS.

The fake output "plays" audio in real time, so interruptions land where a caller's would.
"""

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field

import pytest
from pipecat.frames.frames import (
    Frame,
    OutputAudioRawFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import TransportParams
from pipecat.workers.runner import WorkerRunner

from app.voice import replies
from app.voice.agent import CUT_OFF_NOTE, Agent
from app.voice.llm import LLMError, LLMResult
from app.voice.pipeline import processor as processor_module
from app.voice.pipeline.processor import CallProcessor, _Utterance
from app.voice.pipeline.stt import SpeechNotTranscribedFrame
from app.voice.speech.base import TTSError
from tests.voice.conftest import CALLER, Shop
from tests.voice.fake_llm import FakeLLM, call, say

SLOT = {"service_name": "Haircut", "time": "16:00", "barber_name": "Suresh"}
READ_BACK = "ഇന്ന് നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഹെയർകട്ട്, ബുക്ക് ചെയ്യട്ടെ?"
RATE = 24_000


class FakeTTS:
    sample_rate = RATE

    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.seconds: dict[str, float] = {}
        self.spoken: list[str] = []

    def warm_up(self) -> None: ...

    def stream(self, text: str) -> Iterator[bytes]:
        if self.failures:
            self.failures -= 1
            raise TTSError("down")
        self.spoken.append(text)
        for _ in range(round(self.seconds.get(text, 0.1) / 0.05)):
            yield b"\x10\x10" * (RATE // 20)


class Speaker(BaseOutputTransport):
    async def start(self, frame: Frame) -> None:
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def write_frame(self, frame: Frame) -> bool:
        if isinstance(frame, OutputAudioRawFrame):
            await asyncio.sleep(frame.num_frames / frame.sample_rate)
        return True


@dataclass
class Caller:
    """Drives one call from the caller's side."""

    worker: PipelineWorker
    processor: CallProcessor
    tts: FakeTTS
    ended: list[bool] = field(default_factory=list)

    async def start_talking(self) -> None:
        await self.worker.queue_frame(VADUserStartedSpeakingFrame(start_secs=0.2))

    async def stop_talking(self, text: str | None) -> None:
        if text:
            frame = TranscriptionFrame(text=text, user_id="", timestamp="", result=12.0)
            frame.finalized = True
            await self.worker.queue_frame(frame)
            await asyncio.sleep(0.02)
        await self.worker.queue_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2))

    async def say(self, text: str | None) -> None:
        await self.start_talking()
        await asyncio.sleep(0.02)
        await self.stop_talking(text)

    async def until(self, condition: Callable[[], object], timeout: float = 5.0) -> None:
        async with asyncio.timeout(timeout):
            while not condition():
                await asyncio.sleep(0.01)

    async def playing(self, text: str) -> None:
        def is_playing() -> bool:
            u = self.processor._utterance
            return self.tts.spoken[-1:] == [text] and u is not None and u.started_at is not None

        await self.until(is_playing)

    async def turns_done(self, count: int) -> None:
        await self.until(lambda: len(self.processor.timings.turns) >= count)


@pytest.fixture(autouse=True)
def _fast_turns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(processor_module, "END_OF_TURN_PAUSE_SECONDS", 0.05)
    monkeypatch.setattr(processor_module, "NO_WORDS_TIMEOUT_SECONDS", 0.3)


def run(
    shop: Shop,
    llm: object,
    scenario: Callable[[Caller], Awaitable[None]],
    *,
    tts: FakeTTS | None = None,
    phone: str | None = CALLER,
) -> Caller:
    async def main() -> Caller:
        voice = tts or FakeTTS()
        agent = Agent(llm, shop.tools, clock=shop.clock)
        session, greeting = agent.start_call(caller_phone=phone)
        ended: list[bool] = []

        async def on_end() -> None:
            ended.append(True)

        proc = CallProcessor(
            agent=agent, session=session, greeting=greeting, tts=voice, on_end_call=on_end
        )
        speaker = Speaker(TransportParams(audio_out_enabled=True, audio_out_end_silence_secs=0))
        worker = PipelineWorker(
            Pipeline([proc, speaker]),
            params=PipelineParams(
                audio_out_sample_rate=RATE, enable_metrics=False, enable_usage_metrics=False
            ),
            enable_rtvi=False,
        )
        caller = Caller(worker, proc, voice, ended)
        started = asyncio.Event()

        @worker.event_handler("on_pipeline_started")
        async def _started(*_: object) -> None:
            started.set()

        async def drive() -> None:
            try:
                await asyncio.wait_for(started.wait(), 5)
                await scenario(caller)
            finally:
                await worker.cancel()

        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(worker)
        results = await asyncio.gather(drive(), runner.run(), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return caller

    return asyncio.run(main())


def waiting(shop: Shop) -> list:
    return [b for b in shop.service.get_bookings_by_phone(CALLER) if b.state == "waiting"]


def booking_script() -> list[LLMResult | Exception]:
    return [
        call("check_availability", **SLOT),
        say(READ_BACK),
        call("book_slot", **SLOT),
        say("ബുക്ക് ആയി."),
    ]


def test_spoken_booking_and_timing_log(shop: Shop, caplog: pytest.LogCaptureFixture) -> None:
    async def scenario(c: Caller) -> None:
        c.processor.start_call()
        await c.playing(replies.GREETING)
        await c.until(lambda: not c.processor._one_at_a_time.locked())
        await c.say("നാല് മണിക്ക് ഹെയർകട്ട്")
        await c.turns_done(1)
        await c.say("ആ ശരി")
        await c.turns_done(2)

    with caplog.at_level(logging.INFO, logger="app"):
        caller = run(shop, FakeLLM(booking_script()), scenario)
    assert caller.tts.spoken == [
        replies.PRIVACY_NOTICE,
        replies.GREETING,
        READ_BACK,
        "ബുക്ക് ആയി.",
    ]
    assert len(waiting(shop)) == 1
    for timing in caller.processor.timings.turns:
        assert timing.reply_ms is not None and 0 < timing.reply_ms < 3000
        assert timing.stt_ms == 12.0 and not timing.interrupted
    assert "voice_turn=2" in caplog.text
    assert "ഹെയർകട്ട്" not in caplog.text and CALLER not in caplog.text


def test_yes_over_an_unheard_read_back_books_nothing(shop: Shop) -> None:
    script = booking_script()
    script[2:] = [call("book_slot", **SLOT), say(READ_BACK)]  # a model that ignores the note
    llm = FakeLLM(script)
    tts = FakeTTS()
    tts.seconds[READ_BACK] = 1.5

    async def scenario(c: Caller) -> None:
        await c.say("നാല് മണിക്ക് ഹെയർകട്ട്")
        await c.playing(READ_BACK)
        await asyncio.sleep(0.4)
        await c.say("ശരി")
        await c.turns_done(2)

    caller = run(shop, llm, scenario, tts=tts)
    assert waiting(shop) == []
    assert caller.processor.timings.turns[0].interrupted
    told = [m.text for m in llm.seen_histories[-1] if m.role == "user"]
    assert told[-1] == f"{CUT_OFF_NOTE} ശരി"


def test_yes_over_the_last_word_still_books(shop: Shop) -> None:
    tts = FakeTTS()
    tts.seconds[READ_BACK] = 1.5

    async def scenario(c: Caller) -> None:
        await c.say("നാല് മണിക്ക് ഹെയർകട്ട്")
        await c.playing(READ_BACK)
        await asyncio.sleep(1.45)  # minus 0.2 s of detection: over 80% heard
        await c.say("ശരി")
        await c.turns_done(2)

    run(shop, FakeLLM(booking_script()), scenario, tts=tts)
    assert len(waiting(shop)) == 1


class SlowLLM(FakeLLM):
    """Blocks before the answer at `slow_step` until released."""

    slow_step = 2

    def __init__(self, script: list[LLMResult | Exception]) -> None:
        super().__init__(script)
        self.reached, self.release = threading.Event(), threading.Event()

    def generate(self, system, history, tools):
        if len(self.seen_histories) == self.slow_step:
            self.reached.set()
            self.release.wait(5)
        return super().generate(system, history, tools)


def test_caller_who_keeps_talking_after_yes_stops_the_booking(shop: Shop) -> None:
    script = booking_script()
    script[3:] = [say("ശരി, വേണ്ട.")]
    llm = SlowLLM(script)

    async def scenario(c: Caller) -> None:
        await c.say("നാല് മണിക്ക് ഹെയർകട്ട്")
        await c.turns_done(1)
        await c.say("ശരി")
        await c.until(llm.reached.is_set)
        await c.start_talking()
        await asyncio.sleep(0.05)
        llm.release.set()
        await c.stop_talking("അല്ലെങ്കി വേണ്ട")
        await c.turns_done(3)

    caller = run(shop, llm, scenario)
    assert waiting(shop) == []
    assert caller.tts.spoken[-1] == "ശരി, വേണ്ട."
    results = [r.result for m in llm.seen_histories[-1] for r in m.tool_results]
    assert results[-1] == {"error": "caller_interrupted"}


def test_words_queued_behind_a_slow_turn_reach_the_next_turn(shop: Shop) -> None:
    llm = SlowLLM([say("ഒന്ന്"), say("രണ്ട്")])
    llm.slow_step = 0

    async def scenario(c: Caller) -> None:
        await c.say("ആദ്യം")
        await c.until(llm.reached.is_set)
        await c.say("പിന്നെ")
        await asyncio.sleep(0.3)
        await c.say("അവസാനം")
        await asyncio.sleep(0.3)
        llm.release.set()
        await c.turns_done(2)

    run(shop, llm, scenario)
    assert llm.seen_histories[-1][-1].text == f"{CUT_OFF_NOTE} പിന്നെ അവസാനം"


def test_noise_over_a_reply_gets_say_again(shop: Shop) -> None:
    tts = FakeTTS()
    tts.seconds["ആ, തുറന്നിട്ടുണ്ട്."] = 1.5

    async def scenario(c: Caller) -> None:
        await c.say("കട തുറന്നോ?")
        await c.playing("ആ, തുറന്നിട്ടുണ്ട്.")
        await c.say(None)
        await c.turns_done(2)

    caller = run(shop, FakeLLM([say("ആ, തുറന്നിട്ടുണ്ട്.")]), scenario, tts=tts)
    assert caller.tts.spoken[-1] == replies.SAY_AGAIN
    assert shop.service.list_callbacks() == []


def test_noise_while_nothing_is_said_is_ignored(shop: Shop) -> None:
    async def scenario(c: Caller) -> None:
        await c.say(None)
        await asyncio.sleep(0.8)

    assert run(shop, FakeLLM([]), scenario).tts.spoken == []


def test_two_llm_failures_leave_a_callback_and_hang_up(shop: Shop) -> None:
    async def scenario(c: Caller) -> None:
        await c.say("കട തുറന്നോ?")
        await c.turns_done(1)
        assert c.ended == []
        await c.say("കട തുറന്നോ?")
        await c.until(lambda: c.ended)

    caller = run(shop, FakeLLM([LLMError("x"), LLMError("x")]), scenario)
    assert caller.tts.spoken == [replies.SAY_AGAIN, replies.SYSTEM_TROUBLE]
    assert len(shop.service.list_callbacks()) == 1


def test_stt_failure_asks_again_then_calls_back(shop: Shop) -> None:
    async def scenario(c: Caller) -> None:
        for turn in (1, 2):
            await c.start_talking()
            await c.worker.queue_frame(SpeechNotTranscribedFrame())
            await c.stop_talking(None)
            await c.turns_done(turn)
        await c.until(lambda: c.ended)

    caller = run(shop, FakeLLM([]), scenario)
    assert caller.tts.spoken == [replies.SAY_AGAIN, replies.SYSTEM_TROUBLE]
    assert len(shop.service.list_callbacks()) == 1


def test_tts_failure_once_says_again(shop: Shop) -> None:
    async def scenario(c: Caller) -> None:
        await c.say("കട തുറന്നോ?")
        await c.turns_done(1)

    caller = run(shop, FakeLLM([say("ആ")]), scenario, tts=FakeTTS(failures=1))
    assert caller.tts.spoken == [replies.SAY_AGAIN]
    assert caller.ended == []


def test_tts_down_leaves_a_callback_and_hangs_up(shop: Shop) -> None:
    async def scenario(c: Caller) -> None:
        await c.say("കട തുറന്നോ?")
        await c.until(lambda: c.ended)

    run(shop, FakeLLM([say("ആ")]), scenario, tts=FakeTTS(failures=99))
    assert len(shop.service.list_callbacks()) == 1


def test_talking_over_the_notice_does_not_cut_it(shop: Shop) -> None:
    tts = FakeTTS()
    tts.seconds[replies.PRIVACY_NOTICE] = 1.0
    timing: list[float] = []

    async def scenario(c: Caller) -> None:
        c.processor.start_call()
        await c.playing(replies.PRIVACY_NOTICE)
        start = time.monotonic()
        await c.say("കട തുറന്നോ?")
        await c.playing("ആ, തുറന്നിട്ടുണ്ട്.")
        timing.append(time.monotonic() - start)

    caller = run(shop, FakeLLM([say("ആ, തുറന്നിട്ടുണ്ട്.")]), scenario, tts=tts)
    assert caller.tts.spoken == [replies.PRIVACY_NOTICE, "ആ, തുറന്നിട്ടുണ്ട്."]
    assert timing[0] > 0.8


def test_slow_agent_says_one_moment_first(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(processor_module, "FILLER_AFTER_SECONDS", 0.1)
    llm = SlowLLM([say("ആ, തുറന്നിട്ടുണ്ട്.")])
    llm.slow_step = 0

    async def scenario(c: Caller) -> None:
        await c.say("കട തുറന്നോ?")
        await c.playing(replies.HOLD_ON)
        llm.release.set()
        await c.turns_done(1)

    caller = run(shop, llm, scenario)
    assert caller.tts.spoken == [replies.HOLD_ON, "ആ, തുറന്നിട്ടുണ്ട്."]
    [timing] = caller.processor.timings.turns
    assert timing.filler and not timing.interrupted


def test_quiet_caller_is_checked_once_then_the_call_ends(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(processor_module, "QUIET_SECONDS", 0.3)

    async def scenario(c: Caller) -> None:
        c.processor.start_call()
        await c.until(lambda: c.ended)

    assert run(shop, FakeLLM([]), scenario).tts.spoken == [
        replies.PRIVACY_NOTICE,
        replies.GREETING,
        replies.STILL_THERE,
        replies.CLOSING,
    ]


def test_silence_is_still_noticed_after_an_ignored_noise(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(processor_module, "QUIET_SECONDS", 0.3)

    async def scenario(c: Caller) -> None:
        await c.say(None)
        await c.playing(replies.STILL_THERE)

    run(shop, FakeLLM([]), scenario)


def test_yes_to_are_you_there_books_nothing(shop: Shop, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(processor_module, "QUIET_SECONDS", 0.5)
    script = booking_script()
    script[3:] = [say(READ_BACK)]

    async def scenario(c: Caller) -> None:
        await c.say("നാല് മണിക്ക് ഹെയർകട്ട്")
        await c.playing(replies.STILL_THERE)
        await c.until(lambda: not c.processor._one_at_a_time.locked())
        await c.say("ആ")
        await c.turns_done(2)

    caller = run(shop, FakeLLM(script), scenario)
    assert waiting(shop) == []
    assert caller.ended == []


@pytest.mark.parametrize(
    ("played", "complete", "expected"), [(1.75, True, False), (1.85, True, True), (9, False, False)]
)
def test_heard_needs_80_percent_of_a_complete_reply(
    played: float, complete: bool, expected: bool
) -> None:
    utterance = _Utterance(audio_seconds=2.0, complete=complete, started_at=100.0)
    assert utterance.heard(100.0 + played) is expected


def test_reply_that_never_started_is_not_heard() -> None:
    assert not _Utterance(audio_seconds=1.0, complete=True).heard(time.monotonic())
