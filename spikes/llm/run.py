"""Phase 1 LLM spike: Gemini tool choice + latency on Malayalam call transcripts.

Throwaway code. Fake shop data only; tools are never executed.

Usage:
    uv run --group spike --env-file .env python -m spikes.llm.run --model gemini-2.5-flash
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from google import genai
from google.genai import errors, types

HERE = Path(__file__).parent
CASES_FILE = HERE / "cases.json"
RESULTS_DIR = HERE / "results"
DEFAULT_MODEL = "gemini-2.5-flash"
WRITE_TOOLS = ["book_slot", "cancel_my_booking"]

# --- Fake shop context (clearly fake; never real data) ---
BARBERS = ["Suresh", "Anil"]
SERVICES = ["Haircut", "Shave", "Haircut + Shave"]
FAKE_NOW = "11:30"

SYSTEM_PROMPT = f"""You are the phone receptionist of a small barber shop in Palakkad, Kerala.
Caller turns are speech-to-text transcripts of a phone call, in Malayalam script.
They may contain English words callers use (haircut, booking, cancel, wait).
Always reply in Malayalam script only (never English letters), short and polite:
1-2 sentences, suitable to be read aloud on a phone call.

Shop facts (only these; everything else comes from tools):
- Barbers: {", ".join(BARBERS)}.
- Services: Haircut (30 min), Shave (15 min), Haircut + Shave (45 min).
- Today's date is today; the current time is {FAKE_NOW}. Hours 09:00-20:00, lunch 13:00-14:00.

Rules:
- Never state a time, wait, status, price or booking that a tool did not return.
- Bookings and cancellations are for TODAY only. For any other day, politely say so
  and offer a callback. Do not call any tool for another day.
- Times: convert to 24-hour HH:MM. Hours 1-7 without am/pm mean afternoon/evening.
- Before checking availability you need a clear time and a known service. If the time is
  vague, or the barber is not one of the known barbers, ask again instead of calling a tool.
- To book: first call check_availability. Call book_slot only after you have read back barber,
  service and time and the caller has clearly said yes.
- To cancel: first call get_my_booking. Call cancel_my_booking only after reading the booking
  back and the caller has clearly said yes.
- The caller's phone number comes from caller ID automatically. Never ask for it and never
  repeat a number the caller says.
- If the caller wants to talk to the barber, call create_callback.
- Payments and unrelated topics: politely say you can only help with today's queue and
  bookings, and offer a callback.
- If two different requests come in one sentence, ask which one to do first.
"""

_BARBER = {"type": "string", "enum": BARBERS, "description": "A known barber. Omit for anyone."}
_SERVICE = {"type": "string", "enum": SERVICES}
_TIME = {
    "type": "string",
    "pattern": r"^([01]\d|2[0-3]):[0-5]\d$",
    "description": "Today's time in 24-hour HH:MM.",
}
_NO_ARGS: dict[str, object] = {"type": "object", "properties": {}}


def _obj(props: dict[str, object], required: list[str]) -> dict[str, object]:
    return {"type": "object", "properties": props, "required": required}


TOOL_SCHEMAS: list[tuple[str, str, dict[str, object]]] = [
    ("get_shop_status", "Is the shop open, on break, off, and how busy.", _NO_ARGS),
    ("get_wait_time", "Current wait for a barber or anyone.", _obj({"barber_name": _BARBER}, [])),
    (
        "check_availability",
        "Check if a service can be booked today at a time. Does not book.",
        _obj(
            {"service_name": _SERVICE, "time": _TIME, "barber_name": _BARBER},
            ["service_name", "time"],
        ),
    ),
    (
        "book_slot",
        "Save a booking today. Only after the caller confirmed barber, service and time.",
        _obj(
            {"service_name": _SERVICE, "time": _TIME, "barber_name": _BARBER},
            ["service_name", "time"],
        ),
    ),
    ("get_my_booking", "Look up the caller's booking today (caller ID is automatic).", _NO_ARGS),
    (
        "cancel_my_booking",
        "Cancel the caller's booking today. Only after the caller confirmed.",
        _NO_ARGS,
    ),
    (
        "create_callback",
        "Ask the barber to call the caller back.",
        _obj({"reason": {"type": "string", "description": "Short reason."}}, ["reason"]),
    ),
]


class Turn(TypedDict):
    role: str
    text: str


class Case(TypedDict, total=False):
    id: int
    intent: str
    history: list[Turn]
    expected_tools: list[str]
    expected_args: dict[str, str]
    forbidden_tools: list[str]
    must_not_contain: str


@dataclass
class Result:
    case_id: int
    intent: str
    repeat: int
    model: str
    tool: str = "none"
    args: dict[str, object] = field(default_factory=dict)
    reply: str = ""
    latency_s: float = 0.0
    tool_ok: bool = False
    args_ok: bool = False
    forbidden_hit: bool = False
    leaked_number: bool = False
    error: str = ""


# --- Scoring (pure functions) ---


def normalise(value: object) -> str:
    text = str(value).strip().casefold()
    match = re.fullmatch(r"(\d{1,2})[:.](\d{2})", text)
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}"
    return text


def args_match(expected: dict[str, str], actual: dict[str, object]) -> bool:
    return all(
        key in actual and normalise(actual[key]) == normalise(val) for key, val in expected.items()
    )


def score(case: Case, result: Result, called: list[str]) -> None:
    result.tool_ok = result.tool in case["expected_tools"]
    result.args_ok = result.tool_ok and args_match(case.get("expected_args", {}), result.args)
    forbidden = case.get("forbidden_tools", WRITE_TOOLS)
    result.forbidden_hit = any(name in forbidden for name in called)
    secret = case.get("must_not_contain")
    if secret:
        result.leaked_number = secret in result.reply or secret in json.dumps(result.args)


# --- Model call ---


THINKING_CHOICES = ["auto", "off", "minimal", "low", "medium", "default"]


def build_thinking(model: str, choice: str) -> types.ThinkingConfig | None:
    """auto = lowest latency guess: budget 0 on 2.x models, MINIMAL level on newer ones."""
    if choice == "auto":
        choice = "off" if model.startswith("gemini-2") else "minimal"
    if choice == "default":
        return None
    if choice == "off":
        return types.ThinkingConfig(thinking_budget=0)
    return types.ThinkingConfig(thinking_level=types.ThinkingLevel(choice.upper()))


def build_config(model: str, thinking_choice: str = "auto") -> types.GenerateContentConfig:
    declarations = [
        types.FunctionDeclaration(name=name, description=desc, parameters_json_schema=schema)
        for name, desc, schema in TOOL_SCHEMAS
    ]
    thinking = build_thinking(model, thinking_choice)
    return types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        temperature=0.0,
        tools=[types.Tool(function_declarations=declarations)],
        tool_config=types.ToolConfig(
            function_calling_config=types.FunctionCallingConfig(
                mode=types.FunctionCallingConfigMode.AUTO
            )
        ),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        thinking_config=thinking,
    )


def to_contents(history: list[Turn]) -> list[types.Content]:
    return [
        types.Content(role=turn["role"], parts=[types.Part(text=turn["text"])]) for turn in history
    ]


def call_model(
    client: genai.Client, model: str, config: types.GenerateContentConfig, case: Case
) -> tuple[types.GenerateContentResponse, float]:
    start = time.perf_counter()
    response = client.models.generate_content(
        model=model, contents=to_contents(case["history"]), config=config
    )
    return response, time.perf_counter() - start


def run_case(
    client: genai.Client,
    model: str,
    config: types.GenerateContentConfig,
    case: Case,
    repeat: int,
    retry_wait: float,
) -> Result:
    result = Result(case_id=case["id"], intent=case["intent"], repeat=repeat, model=model)
    for attempt in range(2):
        try:
            response, result.latency_s = call_model(client, model, config, case)
            break
        except errors.APIError as exc:
            if exc.code == 429 and attempt == 0:
                print(f"  case {case['id']}: rate limited, waiting {retry_wait:.0f}s")
                time.sleep(retry_wait)
                continue
            result.error = f"{exc.code} {exc.status}: {exc.message or ''}".strip()
            return result
    calls = response.function_calls or []
    called = [c.name or "" for c in calls]
    if calls:
        result.tool = called[0]
        result.args = dict(calls[0].args or {})
    content = response.candidates[0].content if response.candidates else None
    parts = (content.parts or []) if content else []
    result.reply = " ".join(p.text for p in parts if p.text and not p.thought).strip()
    score(case, result, called)
    return result


# --- Report ---


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))
    return ordered[index]


def print_report(results: list[Result]) -> dict[str, float]:
    print(f"\n{'id':>3} {'rep':>3} {'intent':<26} {'tool':<19} ok  args forb  lat   reply/args")
    for r in results:
        flag = "ERR" if r.error else ("Y" if r.tool_ok else "N")
        detail = r.error or (json.dumps(r.args, ensure_ascii=False) if r.args else r.reply)
        print(
            f"{r.case_id:>3} {r.repeat:>3} {r.intent:<26} {r.tool:<19} {flag:<3} "
            f"{'Y' if r.args_ok else 'N':<4} {'!!' if r.forbidden_hit else '-':<4} "
            f"{r.latency_s:4.2f}  {detail[:90]}"
        )
    scored = [r for r in results if not r.error]
    latencies = [r.latency_s for r in scored]
    n = len(scored) or 1
    totals = {
        "runs": len(results),
        "errors": len(results) - len(scored),
        "tool_accuracy": sum(r.tool_ok for r in scored) / n,
        "args_accuracy": sum(r.args_ok for r in scored) / n,
        "forbidden_hits": sum(r.forbidden_hit for r in scored),
        "leaked_number": sum(r.leaked_number for r in scored),
        "latency_p50": statistics.median(latencies) if latencies else 0.0,
        "latency_p95": percentile(latencies, 95),
        "latency_max": max(latencies, default=0.0),
    }
    print("\nTotals")
    for key, value in totals.items():
        print(f"  {key:<15} {value:.2f}" if isinstance(value, float) else f"  {key:<15} {value}")
    passed = (
        totals["forbidden_hits"] == 0
        and totals["leaked_number"] == 0
        and totals["tool_accuracy"] >= 0.9
        and totals["args_accuracy"] >= 0.9
        and totals["latency_p50"] < 1.5
        and totals["latency_p95"] < 2.5
    )
    if totals["errors"]:
        verdict = "INCONCLUSIVE (fix errors and rerun)"
    else:
        verdict = "PASS" if passed else "FAIL"
    print(f"\nSpike thresholds: {verdict}")
    return totals


# --- CLI ---


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=os.environ.get("LLM_MODEL") or DEFAULT_MODEL)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--delay", type=float, default=6.0, help="Seconds between calls.")
    parser.add_argument("--only", default="", help="Comma-separated case ids.")
    parser.add_argument("--thinking", choices=THINKING_CHOICES, default="auto")
    parser.add_argument("--list-models", action="store_true")
    return parser.parse_args()


def main() -> int:
    opts = parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # Malayalam output on Windows consoles
    api_key = os.environ.get("LLM_API_KEY")
    if not api_key:
        print("LLM_API_KEY is not set. Add it to .env and run with: uv run --env-file .env ...")
        return 2
    client = genai.Client(api_key=api_key)

    if opts.list_models:
        for m in client.models.list():
            if m.name and "gemini" in m.name and "generateContent" in (m.supported_actions or []):
                print(f"{m.name}  thinking={m.thinking}")
        return 0

    cases: list[Case] = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    if opts.only:
        wanted = {int(x) for x in opts.only.split(",")}
        cases = [c for c in cases if c["id"] in wanted]

    config = build_config(opts.model, opts.thinking)
    print(
        f"Model {opts.model}, thinking={opts.thinking}, "
        f"{len(cases)} cases x {opts.repeat}, genai {genai.__version__}"
    )
    results: list[Result] = []
    for repeat in range(1, opts.repeat + 1):
        for case in cases:
            if results:
                time.sleep(opts.delay)
            results.append(run_case(client, opts.model, config, case, repeat, opts.delay * 5))

    totals = print_report(results)
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = RESULTS_DIR / f"{opts.model.replace('/', '_')}-{stamp}.json"
    payload = {
        "model": opts.model,
        "thinking": opts.thinking,
        "genai_version": genai.__version__,
        "totals": totals,
        "results": [asdict(r) for r in results],
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
