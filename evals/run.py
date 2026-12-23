"""Conversation eval runner (M3, CLAUDE.md section 19).

    uv run python -m evals.run
    uv run python -m evals.run --only BK-1 --verbose
    uv run python -m evals.run --only BK,OS --repeat 2

Plays every case in evals/cases through the real agent (LLM from settings, ADR-003), each on
its own fresh fake shop, scores it, writes a markdown report (Malayalam reads badly in
terminals) and exits 1 when a threshold is missed. Fake data only; numbers are masked.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import mask_phone_numbers, setup_logging
from app.queue.service import QueueService
from app.voice.agent import Agent, create_agent
from app.voice.llm import LLMError
from evals.cases import Case, load_cases, select_cases
from evals.score import CaseOutcome, Summary, compare_bookings, score_turn, summarise
from evals.shop import FixedClock, caller_bookings, fake_shop

REPORTS_DIR = Path("evals/reports")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the conversation evals.")
    parser.add_argument("--only", help="Case ids or prefixes, comma separated (e.g. BK-1,OS)")
    parser.add_argument("--pause", type=float, default=2.0, help="Seconds between turns")
    parser.add_argument("--repeat", type=int, default=1, help="Runs per case")
    parser.add_argument("--report", type=Path, help="Markdown report path")
    parser.add_argument("--verbose", action="store_true", help="Print every turn")
    return parser.parse_args()


AgentFactory = Callable[[QueueService, FixedClock], Agent]


def run_case(case: Case, make_agent: AgentFactory, pause: float) -> CaseOutcome:
    with fake_shop(case) as shop:
        agent = make_agent(shop.service, shop.clock)
        max_days = shop.service.get_shop_settings().max_booking_days_ahead
        session, _ = agent.start_call(caller_phone=case.caller_phone, call_id=f"eval-{case.id}")
        outcome = CaseOutcome(case=case, turns=[])
        for index, spec in enumerate(case.turns, start=1):
            if index > 1 and pause > 0:
                time.sleep(pause)
            turn = agent.handle_turn(session, spec.say)
            scored = score_turn(case, index, spec, turn, max_days)
            outcome.turns.append(scored)
            if scored.error:
                break
            if not spec.heard:
                agent.reply_not_heard(session)
        if not outcome.error:
            outcome.wrong_final = compare_bookings(
                case.expected_final(), caller_bookings(shop, case)
            )
        return outcome


def _case_line(outcome: CaseOutcome) -> str:
    label = "ERROR" if outcome.error else "PASS " if outcome.passed else "FAIL "
    total = sum(t.turn.total_latency_ms for t in outcome.turns) / 1000
    line = f"{label} {outcome.case.id:<6} {total:5.1f}s  {outcome.case.title}"
    failures = outcome.failures()
    if failures:
        line += "\n" + "\n".join(f"        - {f}" for f in failures)
    return mask_phone_numbers(line)


def _print_turns(outcome: CaseOutcome) -> None:
    for t in outcome.turns:
        print(f"   C{t.index}: {t.say}")
        for r in t.turn.tool_calls:
            args = json.dumps(r.args, ensure_ascii=False)
            result = json.dumps(r.result, ensure_ascii=False)
            print(mask_phone_numbers(f"      [tool] {r.name} {args} -> {result}"))
        print(f"   A{t.index}: {t.reply}  ({t.turn.total_latency_ms:.0f} ms)")


def _summary_lines(summary: Summary) -> list[str]:
    lines = [
        f"Cases: {summary.cases}, passed {summary.passed}, errored {summary.errored}",
        f"Tone issues (not gating): {summary.tone_issues}",
    ]
    lines += [f"[{'ok' if ok else 'FAIL'}] {text}" for text, ok in summary.verdicts()]
    lines.append("RESULT: PASS" if summary.ok else "RESULT: FAIL")
    return lines


def _report(outcomes: list[CaseOutcome], summary: Summary, model: str) -> str:
    out = [
        f"# Eval report {datetime.now():%Y-%m-%d %H:%M}",
        "",
        f"- Model: `{model}`",
        "",
        *[f"- {line}" for line in _summary_lines(summary)],
        "",
    ]
    for o in outcomes:
        status = "ERROR" if o.error else "PASS" if o.passed else "FAIL"
        out += [f"## {o.case.id} {status}: {o.case.title}", ""]
        for t in o.turns:
            out.append(f"**C{t.index}:** {t.say}")
            out.append("")
            for r in t.turn.tool_calls:
                args = json.dumps(r.args, ensure_ascii=False)
                result = json.dumps(r.result, ensure_ascii=False)
                out.append(f"- tool `{r.name}` `{args}` → `{result}`")
            out.append(f"- delay: {t.turn.total_latency_ms:.0f} ms")
            out += [f"- **check:** {n}" for n in t.notes + t.wrong + t.safety]
            out += [f"- tone: {n}" for n in t.tone]
            cut = "" if o.case.turns[t.index - 1].heard else " *(cut off, not heard)*"
            out += ["", f"**A{t.index}:** {t.reply}{cut}", ""]
        out += [f"- **final:** {w}" for w in o.wrong_final]
        out.append("")
    return mask_phone_numbers("\n".join(out))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # Malayalam on Windows consoles
    opts = _parse_args()
    settings = get_settings()
    if settings.app_env == "production":
        print("Evals do not run in production.")
        return 2
    if not settings.llm_api_key.get_secret_value():
        print("LLM_API_KEY is not set; evals need the real model.")
        return 2
    setup_logging("WARNING")

    cases = select_cases(load_cases(), opts.only)
    if not cases:
        print("No cases match --only.")
        return 2
    runs = max(1, opts.repeat)
    print(f"Running {len(cases)} cases x {runs} on {settings.llm_model}\n")

    def make_agent(service: QueueService, clock: FixedClock) -> Agent:
        return create_agent(settings, service, clock=clock)

    outcomes: list[CaseOutcome] = []
    for case in cases:
        for _ in range(runs):
            try:
                outcome = run_case(case, make_agent, opts.pause)
            except LLMError as exc:
                print(f"Cannot start the agent: {exc}")
                return 2
            outcomes.append(outcome)
            print(_case_line(outcome))
            if opts.verbose:
                _print_turns(outcome)

    summary = summarise(outcomes)
    print("\n" + "\n".join(_summary_lines(summary)))
    path = opts.report or REPORTS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_report(outcomes, summary, settings.llm_model), encoding="utf-8")
    print(f"\nReport: {path.resolve()}")
    return 0 if summary.ok else 1


if __name__ == "__main__":
    sys.exit(main())
