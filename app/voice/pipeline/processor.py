"""The bridge between Pipecat and our agent.

Pipecat decides when the caller starts and stops talking. This processor then runs one agent
turn at a time in a worker thread, speaks the reply, and tells the agent whether the caller
really heard it. It extends `UserTurnProcessor` instead of following it because system frames
("the turn is over") overtake data frames (the transcript) between processors.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    OutputTransportMessageUrgentFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.turns.user_stop import SpeechTimeoutUserTurnStopStrategy
from pipecat.turns.user_turn_processor import UserTurnProcessor
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from app.voice import replies
from app.voice.agent import Agent, AgentTurn, CallSession
from app.voice.pipeline.stt import SpeechNotTranscribedFrame
from app.voice.pipeline.timing import CallTimings, TurnTiming
from app.voice.speech.base import TextToSpeech, TTSError

log = logging.getLogger(__name__)

# Tuned on real calls. VAD_*: how much speech or silence counts as a change.
VAD_START_SECONDS = 0.2
VAD_STOP_SECONDS = 0.2
END_OF_TURN_PAUSE_SECONDS = 0.6  # on top of VAD_STOP_SECONDS
NO_WORDS_TIMEOUT_SECONDS = 2.0  # speech was detected but no words came
HEARD_FRACTION = 0.8  # a reply played less than this was not heard
MAX_AGENT_SECONDS = 10.0  # no new LLM call starts after this
FILLER_AFTER_SECONDS = 2.5  # the agent is still thinking: say "one moment"
FILLER_AGAIN_AFTER_SECONDS = 5.0  # after the first one was said
QUIET_SECONDS = 10.0  # the caller says nothing: check once, then say bye and hang up
PLAYBACK_GRACE_SECONDS = 5.0


@dataclass
class _Utterance:
    """One reply being spoken."""

    audio_seconds: float = 0.0
    complete: bool = False  # all audio was generated
    started_at: float | None = None  # when it began to play
    played: asyncio.Event = field(default_factory=asyncio.Event)

    def heard(self, cut_at: float) -> bool:
        if not self.complete or self.started_at is None:
            return False
        # The caller began talking VAD_START_SECONDS before we noticed.
        listened = cut_at - self.started_at - VAD_START_SECONDS
        return listened >= HEARD_FRACTION * self.audio_seconds


class CallProcessor(UserTurnProcessor):
    """Runs one call. `on_end_call` hangs up; it is awaited after the last reply played."""

    def __init__(
        self,
        *,
        agent: Agent,
        session: CallSession,
        greeting: str,
        tts: TextToSpeech,
        on_end_call: Callable[[], Awaitable[None]],
    ) -> None:
        super().__init__(
            user_turn_strategies=UserTurnStrategies(
                stop=[
                    SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=END_OF_TURN_PAUSE_SECONDS)
                ]
            ),
            user_turn_stop_timeout=NO_WORDS_TIMEOUT_SECONDS,
        )
        self._agent = agent
        self._session = session
        self._greeting = greeting
        self._tts = tts
        self._on_end_call = on_end_call
        self.timings = CallTimings(call_id=session.ctx.call_id)

        self._one_at_a_time = asyncio.Lock()
        self._texts: list[str] = []
        self._carried: list[str] = []  # words of a turn that never started, for the next one
        self._stt_ms = 0.0
        self._stt_failed = False
        self._speech_ended_at = 0.0
        self._utterance: _Utterance | None = None
        # Set when the caller talks. Each turn gets a new one; a thread event, because the
        # agent and TTS threads check it too.
        self._caller_talking = threading.Event()
        self._interrupted = asyncio.Event()
        self._interrupted_at = 0.0
        self._was_cut_off = False  # the caller talked over the agent (thinking or speaking)
        self._ended = False
        self._quiet_task: asyncio.Task[None] | None = None
        self._checked_caller_is_there = False

        self.add_event_handler("on_user_turn_stopped", self._on_caller_finished)

    # --- Pipecat side ---

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        if isinstance(frame, TranscriptionFrame):
            self._texts.append(frame.text)
            if isinstance(frame.result, float):
                self._stt_ms += frame.result
        elif isinstance(frame, SpeechNotTranscribedFrame):
            self._stt_failed = True
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._speech_ended_at = time.monotonic() - frame.stop_secs
        elif isinstance(frame, BotStartedSpeakingFrame) and self._utterance:
            self._utterance.started_at = self._utterance.started_at or time.monotonic()
        elif isinstance(frame, BotStoppedSpeakingFrame) and self._utterance:
            self._utterance.played.set()
        await super().process_frame(frame, direction)

    async def broadcast_interruption(self) -> None:
        # Before the interruption frame goes out, so no audio is pushed behind it.
        self._interrupted_at = time.monotonic()
        self._caller_talking.set()
        self._interrupted.set()
        await super().broadcast_interruption()

    async def _on_caller_finished(self, *_: object) -> None:
        text = " ".join(t.strip() for t in self._texts if t.strip())
        failed, stt_ms = self._stt_failed, self._stt_ms
        self._texts, self._stt_failed, self._stt_ms = [], False, 0.0
        # A fresh signal for this turn: the old one stays set for a turn still winding down.
        self._caller_talking = threading.Event()
        self._interrupted = asyncio.Event()
        timing = TurnTiming(
            turn_wait_ms=(time.monotonic() - self._speech_ended_at) * 1000, stt_ms=stt_ms
        )
        self.create_task(
            self._answer(
                text,
                failed,
                timing,
                self._speech_ended_at,
                self._caller_talking,
                self._interrupted,
            )
        )

    # --- Call flow ---

    def start_call(self) -> None:
        self.create_task(self._open_call())

    async def _open_call(self) -> None:
        async with self._one_at_a_time:
            stop, interrupted = self._caller_talking, self._interrupted
            timing = TurnTiming()
            await self._show(who="ai", text=f"{replies.PRIVACY_NOTICE} {self._greeting}")
            # The notice always plays to the end; the caller may talk over the greeting.
            ok = await self._speak(
                replies.PRIVACY_NOTICE, timing, threading.Event(), asyncio.Event(), protect=True
            )
            ok = ok and (
                stop.is_set() or await self._speak(self._greeting, timing, stop, interrupted)
            )
            if not ok:
                await self._speech_trouble(stop, interrupted)
        self._watch_for_quiet(stop, interrupted)

    async def _answer(
        self,
        text: str,
        stt_failed: bool,
        timing: TurnTiming,
        speech_ended_at: float,
        stop: threading.Event,
        interrupted: asyncio.Event,
    ) -> None:
        await self._answer_in_turn(text, stt_failed, timing, speech_ended_at, stop, interrupted)
        self._watch_for_quiet(stop, interrupted)

    async def _answer_in_turn(
        self,
        text: str,
        stt_failed: bool,
        timing: TurnTiming,
        speech_ended_at: float,
        stop: threading.Event,
        interrupted: asyncio.Event,
    ) -> None:
        async with self._one_at_a_time:  # the previous turn has finished or stopped
            if self._ended:
                return
            if stop.is_set():
                # The caller went on talking before we started: keep the words for that turn.
                self._carried += [text] if text else []
                return
            text = " ".join([*self._carried, text]).strip()
            self._carried = []
            if text:
                self._checked_caller_is_there = False
                await self._show(who="caller", text=text)
                turn = await self._think(text, timing, stop, interrupted)
                timing.llm_ms = sum(turn.llm_latency_ms)
                timing.tools_ms = sum(t.latency_ms for t in turn.tool_calls)
            elif stt_failed:
                turn = await asyncio.to_thread(self._agent.speech_failed, self._session)
            elif self._was_cut_off:  # a noise cut us off and no words followed
                line = self._agent.say_again(self._session)
                turn = AgentTurn(reply=line, tool_calls=[], llm_latency_ms=[])
            else:
                return
            self._was_cut_off = False
            await self._reply(turn, timing, speech_ended_at, stop, interrupted)
            self.timings.add(timing)
            await self._show_turn(turn, timing)
            if turn.end_call:
                await self._end_call()

    async def _think(
        self, text: str, timing: TurnTiming, stop: threading.Event, interrupted: asyncio.Event
    ) -> AgentTurn:
        """Run the agent; say "one moment" while it takes long."""
        thinking = asyncio.ensure_future(
            asyncio.to_thread(
                self._agent.handle_turn,
                self._session,
                text,
                should_stop=stop.is_set,
                max_seconds=MAX_AGENT_SECONDS,
            )
        )
        for wait in (FILLER_AFTER_SECONDS, FILLER_AGAIN_AFTER_SECONDS):
            done, _ = await asyncio.wait({thinking}, timeout=wait)
            if done or stop.is_set():
                break
            timing.filler = True
            await self._speak(replies.HOLD_ON, TurnTiming(), stop, interrupted)
        return await thinking

    def _watch_for_quiet(self, stop: threading.Event, interrupted: asyncio.Event) -> None:
        """Wait for the caller from now on. `stop` is set as soon as they talk."""
        if not self._ended and not stop.is_set():
            old = self._quiet_task
            if old and old is not asyncio.current_task():
                old.cancel()  # asleep: turns run one at a time and this one just ended
            self._quiet_task = self.create_task(self._caller_is_quiet(stop, interrupted))

    async def _caller_is_quiet(self, stop: threading.Event, interrupted: asyncio.Event) -> None:
        await asyncio.sleep(QUIET_SECONDS)
        async with self._one_at_a_time:
            if self._ended or stop.is_set():
                return
            hang_up = self._checked_caller_is_there
            self._checked_caller_is_there = True
            line = replies.CLOSING if hang_up else self._agent.check_caller_is_there(self._session)
            log.info("call=%s caller quiet hang_up=%s", self._session.ctx.call_id, hang_up)
            await self._show(who="ai", text=line)
            await self._speak(line, TurnTiming(), stop, interrupted)
            if hang_up and not stop.is_set():
                await self._end_call()
        self._watch_for_quiet(stop, interrupted)

    async def cleanup(self) -> None:
        if self._quiet_task and not self._quiet_task.done():
            await self.cancel_task(self._quiet_task)
        await super().cleanup()

    async def _reply(
        self,
        turn: AgentTurn,
        timing: TurnTiming,
        speech_ended_at: float,
        stop: threading.Event,
        interrupted: asyncio.Event,
    ) -> None:
        if stop.is_set():  # the caller talked while the agent was thinking: say nothing
            timing.interrupted = self._was_cut_off = True
            if not turn.stopped:
                self._agent.reply_not_heard(self._session)
            return
        ok = await self._speak(turn.reply, timing, stop, interrupted)
        utterance = self._utterance
        if utterance and utterance.started_at is not None:
            timing.reply_ms = (utterance.started_at - speech_ended_at) * 1000
        if stop.is_set():
            timing.interrupted = True
            if not (utterance and utterance.heard(self._interrupted_at)):
                self._was_cut_off = True
                self._agent.reply_not_heard(self._session)
        elif not ok:
            self._agent.reply_not_heard(self._session)
            if not turn.end_call:
                await self._speech_trouble(stop, interrupted)
        elif not turn.fallback:
            self._agent.reply_spoken(self._session)

    async def _speech_trouble(self, stop: threading.Event, interrupted: asyncio.Event) -> None:
        """TTS failed: say so if it recovers at once, else leave a callback and hang up."""
        while not stop.is_set():
            turn = await asyncio.to_thread(self._agent.speech_failed, self._session)
            await self._show(who="ai", text=turn.reply)
            spoken = await self._speak(turn.reply, TurnTiming(), stop, interrupted)
            if turn.end_call:
                await self._end_call()
                return
            if spoken:
                return

    async def _end_call(self) -> None:
        self._ended = True
        await self._on_end_call()

    # --- Speaking ---

    async def _speak(
        self,
        text: str,
        timing: TurnTiming,
        stop: threading.Event,
        interrupted: asyncio.Event,
        *,
        protect: bool = False,
    ) -> bool:
        """Speak and wait until it was played or cut off. False: TTS failed.

        `protect` keeps the audio playing when the caller talks over it.
        """
        utterance = self._utterance = _Utterance()
        chunks: asyncio.Queue[bytes | TTSError | None] = asyncio.Queue()
        start = time.monotonic()
        producer = asyncio.get_running_loop().run_in_executor(
            None, self._synthesize, text, stop, chunks, asyncio.get_running_loop()
        )
        error: TTSError | None = None
        while (item := await chunks.get()) is not None:
            if isinstance(item, TTSError):
                error = item
                continue
            if stop.is_set():
                continue  # drain
            if utterance.audio_seconds == 0:
                timing.tts_first_ms = (time.monotonic() - start) * 1000
                await self._push_speech(TTSStartedFrame(), protect)
            rate = self._tts.sample_rate
            utterance.audio_seconds += len(item) / 2 / rate
            await self._push_speech(TTSAudioRawFrame(item, rate, 1), protect)
        await producer
        if stop.is_set():
            return True
        if error:
            log.warning("call=%s tts failed: %s", self._session.ctx.call_id, error)
        if utterance.audio_seconds > 0:
            utterance.complete = error is None
            await self._push_speech(TTSStoppedFrame(), protect)
            await self._wait_played(utterance, interrupted)
        return error is None

    def _synthesize(
        self,
        text: str,
        stop: threading.Event,
        chunks: asyncio.Queue[bytes | TTSError | None],
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        """Runs in a thread: `TextToSpeech.stream` blocks."""

        def put(item: bytes | TTSError | None) -> None:
            loop.call_soon_threadsafe(chunks.put_nowait, item)

        try:
            for chunk in self._tts.stream(text):
                if stop.is_set():
                    break
                put(chunk)
        except TTSError as exc:
            put(exc)
        except Exception as exc:  # never leave the caller in silence
            put(TTSError(f"unexpected {type(exc).__name__}"))
        finally:
            put(None)

    async def _push_speech(self, frame: Frame, protect: bool) -> None:
        frame.interruptible = not protect
        await self.push_frame(frame)

    @staticmethod
    async def _wait_played(utterance: _Utterance, interrupted: asyncio.Event) -> None:
        waits = [asyncio.ensure_future(e.wait()) for e in (utterance.played, interrupted)]
        try:
            await asyncio.wait(
                waits,
                timeout=utterance.audio_seconds + PLAYBACK_GRACE_SECONDS,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for wait in waits:
                wait.cancel()

    # --- Test page events (never logged) ---

    async def _show(self, *, who: str, text: str) -> None:
        await self._send({"type": "line", "who": who, "text": text})

    async def _show_turn(self, turn: AgentTurn, timing: TurnTiming) -> None:
        await self._send(
            {
                "type": "turn",
                "reply": turn.reply,
                "tools": [
                    {"name": t.name, "args": t.args, "result": t.result} for t in turn.tool_calls
                ],
                "fallback": turn.fallback,
                "timing": timing.as_dict(),
            }
        )

    async def _send(self, message: dict[str, object]) -> None:
        await self.push_frame(OutputTransportMessageUrgentFrame(message=message))
