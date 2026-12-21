"""Text agent: caller text in → tool calls via `app.queue.service` → short Malayalam reply.

Fallback rule (CLAUDE.md section 9): if the LLM fails, times out, returns nothing, or loops
past the tool-call cap, the caller always gets a fixed reply. The first failed turn asks the
caller to say it again and gives the LLM another go; only a second failed turn in a row
creates a callback (when caller ID is known). Otherwise callbacks come only from the LLM's
create_callback tool, when the caller asks for one.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.config import Settings
from app.queue.service import QueueService, utc_now
from app.voice import replies
from app.voice.context import CallContext
from app.voice.llm import GeminiClient, LLMClient, LLMError, Message, ToolResult
from app.voice.prompt import build_system_prompt
from app.voice.tools import QueueTools, ToolResultData

logger = logging.getLogger(__name__)

MAX_MODEL_CALLS_PER_TURN = 4
# A reply with this promises a callback; it must be backed by create_callback this turn.
CALLBACK_PROMISE = "തിരിച്ചു വിളിക്കും"
# Caller words that ask for a call or the barber. Right after a re-ask, create_callback
# runs only when the caller's text has one of these; otherwise the caller is offered one.
CALLBACK_REQUEST_WORDS = ("വിളി", "സംസാരിക്ക", "ബാർബർ", "ചേട്ടനോട്", "കോൾ", "call")
CALLBACK_BLOCKED = "offer_callback_first"


@dataclass(frozen=True)
class ToolCallRecord:
    name: str
    args: dict[str, object]
    result: ToolResultData
    latency_ms: float


@dataclass(frozen=True)
class AgentTurn:
    reply: str
    tool_calls: list[ToolCallRecord]
    llm_latency_ms: list[float]
    fallback: bool = False

    @property
    def total_latency_ms(self) -> float:
        return sum(self.llm_latency_ms) + sum(t.latency_ms for t in self.tool_calls)


@dataclass
class CallSession:
    ctx: CallContext
    system_prompt: str
    history: list[Message] = field(default_factory=list)


class Agent:
    def __init__(
        self,
        llm: LLMClient,
        tools: QueueTools,
        *,
        clock: Callable[[], datetime] = utc_now,
        max_model_calls: int = MAX_MODEL_CALLS_PER_TURN,
    ) -> None:
        self._llm = llm
        self._tools = tools
        self._clock = clock
        self._max_model_calls = max_model_calls

    def start_call(
        self, *, caller_phone: str | None, call_id: str | None = None
    ) -> tuple[CallSession, str]:
        """Open a call. Returns the session and the agent's first line (after the notice)."""
        now = self._clock()
        settings = self._tools.shop_settings()
        prompt = build_system_prompt(
            now_local=now.astimezone(ZoneInfo(settings.timezone)),
            settings=settings,
            barbers=self._tools.list_barbers(),
            services=self._tools.list_services(),
        )
        ctx = CallContext(
            call_id=call_id or uuid.uuid4().hex[:12],
            caller_phone=caller_phone,
            started_at=now,
        )
        logger.info("call=%s started caller_id=%s", ctx.call_id, caller_phone is not None)
        return CallSession(ctx=ctx, system_prompt=prompt), replies.GREETING

    def handle_turn(self, session: CallSession, text: str) -> AgentTurn:
        session.ctx.turn += 1
        session.history.append(Message(role="user", text=text))
        records: list[ToolCallRecord] = []
        llm_ms: list[float] = []

        for _ in range(self._max_model_calls):
            try:
                result = self._llm.generate(
                    session.system_prompt, session.history, self._tools.specs
                )
            except LLMError as exc:
                return self._fallback(session, records, llm_ms, f"llm_error: {exc}")
            except Exception as exc:  # never leave the caller in silence
                return self._fallback(session, records, llm_ms, f"llm_crash: {type(exc).__name__}")
            llm_ms.append(result.latency_ms)
            session.history.append(
                Message(
                    role="model",
                    text=result.text,
                    tool_calls=result.tool_calls,
                    provider_payload=result.provider_payload,
                )
            )
            if not result.tool_calls:
                if not result.text:
                    return self._fallback(session, records, llm_ms, "empty_reply")
                session.ctx.failed_turns = 0
                reply, outcome = self._guard_reply(session, result.text, records)
                session.ctx.last_reply = reply
                session.ctx.last_turn_asked = _asked_question(reply, records)
                turn = AgentTurn(reply=reply, tool_calls=records, llm_latency_ms=llm_ms)
                self._log_turn(session, turn, outcome)
                return turn

            tool_results: list[ToolResult] = []
            for call in result.tool_calls:
                start = time.perf_counter()
                if call.name == "create_callback" and _unasked_callback(session.ctx, text):
                    data: ToolResultData = {"error": CALLBACK_BLOCKED}
                else:
                    data = self._tools.run(session.ctx, call)
                elapsed = (time.perf_counter() - start) * 1000
                records.append(ToolCallRecord(call.name, call.args, data, elapsed))
                tool_results.append(ToolResult(name=call.name, result=data, call_id=call.id))
            session.history.append(Message(role="tool", tool_results=tool_results))

        return self._fallback(session, records, llm_ms, "tool_loop_cap")

    @staticmethod
    def _guard_reply(
        session: CallSession, text: str, records: list[ToolCallRecord]
    ) -> tuple[str, str]:
        """Rules the prompt alone did not hold in test chats, enforced in code.

        - Never promise a callback no tool created: ask the caller instead.
        - Never give up (still-unclear) on the first unclear turn: re-ask first.
        - Never create a callback nobody asked for right after a re-ask: offer it instead.
        - Never offer a callback again once the caller turned one down: close politely.
        The caller hears the replacement, so the history holds it, not the model's text.
        """
        ctx = session.ctx
        created = any(
            r.name == "create_callback" and r.result.get("created") is True for r in records
        )
        if _is_callback_offer(ctx.last_reply) and not created:
            ctx.callback_declined = True
        blocked = any(
            r.name == "create_callback" and r.result.get("error") == CALLBACK_BLOCKED
            for r in records
        )
        if blocked and not created:
            replacement, guard = replies.STILL_UNCLEAR, "unasked_callback"
        elif CALLBACK_PROMISE in text and not created:
            replacement, guard = replies.ASK_CALLBACK, "callback_claim"
        elif _is_still_unclear(text) and ctx.callback_declined:
            replacement, guard = replies.CLOSING, "no_second_offer"
        elif _is_still_unclear(text) and not ctx.last_turn_asked:
            replacement, guard = replies.RE_ASK, "re_ask_first"
        else:
            return text, "reply"
        session.history[-1] = Message(role="model", text=replacement)
        return replacement, f"reply (guard: {guard})"

    def _fallback(
        self,
        session: CallSession,
        records: list[ToolCallRecord],
        llm_ms: list[float],
        reason: str,
    ) -> AgentTurn:
        ctx = session.ctx
        ctx.failed_turns += 1
        if ctx.failed_turns == 1:
            reply, outcome = replies.SAY_AGAIN, f"fallback ({reason}) say_again"
        else:
            created = self._create_fallback_callback(ctx)
            reply = replies.SYSTEM_TROUBLE if created else replies.SYSTEM_TROUBLE_HIDDEN_ID
            outcome = f"fallback ({reason}) callback={created}"
            ctx.failed_turns = 0
        session.history.append(Message(role="model", text=reply))
        ctx.last_reply = reply
        ctx.last_turn_asked = _asked_question(reply, records)
        turn = AgentTurn(reply=reply, tool_calls=records, llm_latency_ms=llm_ms, fallback=True)
        self._log_turn(session, turn, outcome)
        return turn

    def _create_fallback_callback(self, ctx: CallContext) -> bool:
        try:
            return self._tools.create_fallback_callback(ctx, "AI സഹായിക്ക് മനസ്സിലായില്ല; തിരിച്ചു വിളിക്കുക")
        except Exception:
            logger.exception("call=%s fallback callback failed", ctx.call_id)
            return False

    @staticmethod
    def _log_turn(session: CallSession, turn: AgentTurn, outcome: str) -> None:
        # No transcript text and no phone numbers in logs (CLAUDE.md section 21).
        logger.info(
            "call=%s turn=%d tools=%s llm_ms=%s total_ms=%.0f outcome=%s",
            session.ctx.call_id,
            session.ctx.turn,
            [t.name for t in turn.tool_calls],
            [round(ms) for ms in turn.llm_latency_ms],
            turn.total_latency_ms,
            outcome,
        )


def _squash(text: str) -> str:
    return "".join(text.split())


def _is_still_unclear(text: str) -> bool:
    return _squash(replies.STILL_UNCLEAR) in _squash(text)


def _is_callback_offer(text: str) -> bool:
    return any(_squash(r) in _squash(text) for r in (replies.STILL_UNCLEAR, replies.ASK_CALLBACK))


def _is_re_ask(text: str) -> bool:
    """The caller was asked to say it again (by the LLM or the pipeline)."""
    return any(_squash(r) in _squash(text) for r in (replies.RE_ASK, replies.SAY_AGAIN))


def _asked_question(reply: str, records: list[ToolCallRecord]) -> bool:
    """The reply asked the caller to clarify: a re-ask, or the model's own question
    (no tool this turn, ends with "?") that is not a general "what do you need?".
    A callback offer is not a re-ask: the caller's yes to it must create the callback."""
    if _is_callback_offer(reply):
        return False
    if _is_re_ask(reply):
        return True
    text = reply.strip()
    general = _squash(text).endswith(_squash(replies.GREETING))
    return not records and text.endswith("?") and not general


def _unasked_callback(ctx: CallContext, caller_text: str) -> bool:
    """Right after a re-ask, a callback needs the caller's own words asking for one."""
    if not ctx.last_turn_asked:
        return False
    lowered = caller_text.lower()
    return not any(word in lowered for word in CALLBACK_REQUEST_WORDS)


def create_agent(
    settings: Settings,
    service: QueueService,
    *,
    clock: Callable[[], datetime] = utc_now,
) -> Agent:
    """Build the agent with the LLM from settings (ADR-003)."""
    llm = GeminiClient(
        api_key=settings.llm_api_key.get_secret_value(),
        model=settings.llm_model,
        timeout_seconds=settings.llm_timeout_seconds,
    )
    return Agent(llm, QueueTools(service, clock), clock=clock)
