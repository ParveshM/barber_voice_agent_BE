"""Typed chat with the agent, for local and staging testing only (M3).

    uv run python -m app.voice.chat --caller +910000000001
    uv run python -m app.voice.chat --hidden
    uv run python -m app.voice.chat --caller +910000000001 --transcript chats/test1.md

Uses the database from DATABASE_URL and the real LLM from settings. Prints the tool calls
and per-turn latency so you can see what the agent did. Terminals draw Malayalam badly, so
--transcript also writes each turn to a UTF-8 markdown file to read in an editor or browser.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import mask_phone_numbers, setup_logging
from app.queue.service import create_queue_service
from app.voice import replies
from app.voice.agent import AgentTurn, create_agent
from app.voice.llm import LLMError

_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
_EXIT_WORDS = {"exit", "quit", "q"}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Chat with the barber shop agent by typing.")
    who = parser.add_mutually_exclusive_group(required=True)
    who.add_argument("--caller", help="Test caller ID in E.164, e.g. +910000000001")
    who.add_argument("--hidden", action="store_true", help="Simulate a hidden caller ID")
    parser.add_argument(
        "--transcript",
        type=Path,
        help="Also append the conversation to this UTF-8 markdown file (e.g. chats/test1.md)",
    )
    return parser.parse_args()


def transcript_header(call_id: str, caller: str | None, opening: str, now: datetime) -> str:
    who = mask_phone_numbers(caller) if caller else "hidden"
    started = now.strftime("%Y-%m-%d %H:%M")
    return f"# Chat {call_id}\n\n- Started: {started}\n- Caller ID: {who}\n\n**AI:** {opening}\n\n"


def transcript_turn(text: str, turn: AgentTurn) -> str:
    lines = [f"**You:** {text}", ""]
    for call in turn.tool_calls:
        args = json.dumps(call.args, ensure_ascii=False)
        result = json.dumps(call.result, ensure_ascii=False)
        lines.append(f"- tool `{call.name}` `{args}` → `{result}` ({call.latency_ms:.0f} ms)")
    llm = ", ".join(f"{ms:.0f}" for ms in turn.llm_latency_ms) or "-"
    flag = " **FALLBACK**" if turn.fallback else ""
    lines.append(f"- time: llm {llm} ms, total {turn.total_latency_ms:.0f} ms{flag}")
    lines += ["", f"**AI:** {turn.reply}", "", ""]
    return "\n".join(lines)


def _append(path: Path | None, text: str) -> None:
    if path is None:
        return
    with path.open("a", encoding="utf-8") as file:
        file.write(text)


def _print_turn(turn: AgentTurn) -> None:
    for call in turn.tool_calls:
        args = json.dumps(call.args, ensure_ascii=False)
        result = json.dumps(call.result, ensure_ascii=False)
        print(f"   [tool] {call.name} {args} -> {result} ({call.latency_ms:.0f} ms)")
    llm = ", ".join(f"{ms:.0f}" for ms in turn.llm_latency_ms) or "-"
    flag = "  [FALLBACK]" if turn.fallback else ""
    print(f"   [time] llm {llm} ms, total {turn.total_latency_ms:.0f} ms{flag}")
    print(f"AI: {turn.reply}\n")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # Malayalam on Windows consoles
    sys.stdin.reconfigure(encoding="utf-8")
    opts = _parse_args()
    settings = get_settings()
    if settings.app_env == "production":
        print("The typed chat is disabled in production.")
        return 2
    if opts.caller and not _E164.match(opts.caller):
        print("--caller must be E.164, e.g. +910000000001")
        return 2
    setup_logging("WARNING")

    service, close_db = create_queue_service(settings.database_url)
    try:
        agent = create_agent(settings, service)
    except LLMError as exc:
        close_db()
        print(f"Cannot start the agent: {exc}")
        return 2
    try:
        session, greeting = agent.start_call(caller_phone=None if opts.hidden else opts.caller)
        print(f"(call {session.ctx.call_id}; type 'exit' to hang up)\n")
        opening = f"{replies.PRIVACY_NOTICE} {greeting}"
        print(f"AI: {opening}\n")
        if opts.transcript:
            opts.transcript.parent.mkdir(parents=True, exist_ok=True)
            print(f"(transcript: {opts.transcript.resolve()})\n")
        _append(
            opts.transcript,
            transcript_header(session.ctx.call_id, opts.caller, opening, datetime.now()),
        )
        while True:
            try:
                text = input("You: ").strip()
            except EOFError:
                break
            if not text:
                continue
            if text.lower() in _EXIT_WORDS:
                break
            turn = agent.handle_turn(session, text)
            _print_turn(turn)
            _append(opts.transcript, transcript_turn(text, turn))
            if turn.fallback:
                print("(call ended by fallback)")
                break
    finally:
        close_db()
    return 0


if __name__ == "__main__":
    sys.exit(main())
