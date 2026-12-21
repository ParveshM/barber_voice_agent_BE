"""Scripted stand-in for the LLM: returns queued results and records what it was sent."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.voice.llm import LLMError, LLMResult, Message, ToolCall, ToolSpec


def say(text: str) -> LLMResult:
    return LLMResult(text=text, tool_calls=[], latency_ms=5.0)


def call(name: str, **args: object) -> LLMResult:
    return LLMResult(text="", tool_calls=[ToolCall(name=name, args=dict(args))], latency_ms=5.0)


@dataclass
class FakeLLM:
    script: list[LLMResult | Exception]
    seen_histories: list[list[Message]] = field(default_factory=list)
    seen_systems: list[str] = field(default_factory=list)

    def generate(
        self, system: str, history: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> LLMResult:
        self.seen_systems.append(system)
        self.seen_histories.append(list(history))
        if not self.script:
            raise LLMError("fake script exhausted")
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step
