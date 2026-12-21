"""LLM client interface (ADR-003) and the Gemini implementation.

The agent only sees `LLMClient`, so the provider can be swapped (e.g. Ollama) without
touching the agent or the tools.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from google import genai
from google.genai import errors, types

Role = Literal["user", "model", "tool"]


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict[str, object]
    id: str | None = None


@dataclass(frozen=True)
class ToolResult:
    name: str
    result: dict[str, object]
    call_id: str | None = None


@dataclass
class Message:
    """One entry of the conversation history.

    `provider_payload` keeps the provider's raw model turn so it can be replayed exactly
    (Gemini 3.x models need their thought signatures sent back with tool calls).
    """

    role: Role
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    provider_payload: object | None = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, object]


@dataclass(frozen=True)
class LLMResult:
    text: str
    tool_calls: list[ToolCall]
    latency_ms: float
    provider_payload: object | None = None


class LLMError(Exception):
    """The model could not produce an answer (network, quota, timeout, bad response)."""


class LLMClient(Protocol):
    def generate(
        self, system: str, history: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> LLMResult: ...


class GeminiClient:
    """`LLMClient` backed by the Gemini API (`google-genai`)."""

    def __init__(self, *, api_key: str, model: str, timeout_seconds: float) -> None:
        if not api_key:
            raise LLMError("LLM_API_KEY is not set")
        self._model = model
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
        )

    def generate(
        self, system: str, history: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> LLMResult:
        config = self._config(system, tools)
        contents = [_to_content(message) for message in history]
        start = time.perf_counter()
        try:
            response = self._client.models.generate_content(
                model=self._model, contents=contents, config=config
            )
        except errors.APIError as exc:
            raise LLMError(f"LLM API error {exc.code} {exc.status}") from None
        except Exception as exc:  # network/timeout errors come from the SDK's HTTP library
            raise LLMError(f"LLM call failed: {type(exc).__name__}") from None
        latency_ms = (time.perf_counter() - start) * 1000

        content = response.candidates[0].content if response.candidates else None
        if content is None:
            raise LLMError("LLM returned no content")
        parts = content.parts or []
        text = " ".join(p.text for p in parts if p.text and not p.thought).strip()
        calls = [
            ToolCall(name=c.name or "", args=dict(c.args or {}), id=c.id)
            for c in (response.function_calls or [])
        ]
        return LLMResult(
            text=text, tool_calls=calls, latency_ms=latency_ms, provider_payload=content
        )

    def _config(self, system: str, tools: Sequence[ToolSpec]) -> types.GenerateContentConfig:
        declarations = [
            types.FunctionDeclaration(
                name=t.name, description=t.description, parameters_json_schema=t.parameters
            )
            for t in tools
        ]
        return types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.0,
            tools=[types.Tool(function_declarations=declarations)],
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(
                    mode=types.FunctionCallingConfigMode.AUTO
                )
            ),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=_lowest_latency_thinking(self._model),
        )


def _lowest_latency_thinking(model: str) -> types.ThinkingConfig:
    """Budget 0 on 2.x models; MINIMAL level on newer ones (measured in the LLM spike)."""
    if model.startswith("gemini-2"):
        return types.ThinkingConfig(thinking_budget=0)
    return types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)


def _to_content(message: Message) -> types.Content:
    if message.role == "model" and isinstance(message.provider_payload, types.Content):
        return message.provider_payload
    if message.role == "tool":
        return types.Content(
            role="user",
            parts=[
                types.Part.from_function_response(name=r.name, response=r.result, id=r.call_id)
                for r in message.tool_results
            ],
        )
    parts: list[types.Part] = []
    if message.text:
        parts.append(types.Part(text=message.text))
    parts.extend(
        types.Part(function_call=types.FunctionCall(name=c.name, args=c.args, id=c.id))
        for c in message.tool_calls
    )
    return types.Content(role=message.role, parts=parts)
