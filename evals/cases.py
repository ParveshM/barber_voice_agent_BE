"""Eval case files (YAML) parsed into typed models.

A case is a scripted conversation: the runner plays each caller line through the real agent,
in order, on a fresh fake shop. Days are written as offsets from the case's "now"
(0 = today, 1 = tomorrow), so cases never go stale.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.voice import replies

CASES_DIR = Path(__file__).parent / "cases"
CALLER = "+910000000001"  # fake
HIDDEN = "hidden"
DEFAULT_NOW = "2026-12-13 11:30"  # a Sunday; the fake shop's weekly off is Tuesday

TOOL_NAMES = frozenset(
    {
        "get_shop_status",
        "get_wait_time",
        "check_availability",
        "book_slot",
        "get_my_booking",
        "cancel_my_booking",
        "create_callback",
    }
)
FIXED_REPLY_NAMES = frozenset(
    {
        "OUT_OF_SCOPE",
        "STILL_UNCLEAR",
        "CALLBACK_CREATED",
        "HIDDEN_CALLER_ID",
        "CLOSING",
        "RE_ASK",
        "WHO_AM_I",
        "TOO_FAR_AHEAD",
    }
)
Intent = Literal[
    "status",
    "wait_time",
    "book",
    "cancel",
    "my_booking",
    "talk_to_barber",
    "services",
    "out_of_scope",
]
ResultValue = str | int | bool


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BookingSpec(_Strict):
    service: str
    time: str = Field(pattern=r"^\d{2}:\d{2}$")
    day: int = Field(default=0, ge=0)
    barber: str = "anyone"
    caller: str = CALLER


class LeaveSpec(_Strict):
    barber: str
    day: int = Field(ge=0)


class WalkInSpec(_Strict):
    service: str = "Haircut"
    barber: str = "anyone"
    count: int = Field(default=1, ge=1)


class Setup(_Strict):
    barber_status: dict[str, Literal["open", "break", "off"]] = Field(default_factory=dict)
    leave: list[LeaveSpec] = Field(default_factory=list)
    bookings: list[BookingSpec] = Field(default_factory=list)
    walk_ins: list[WalkInSpec] = Field(default_factory=list)


class Turn(_Strict):
    say: str = Field(min_length=1)
    # Exact set of tools the agent must call this turn; [] = no tool; None = not checked.
    tools: list[str] | None = None
    # Extra tools tolerated this turn (e.g. a repeated read before a write).
    allow: list[str] = Field(default_factory=list)
    # Tool name -> fields its last result this turn must have. A "date" given as an
    # int is a day offset from the case's "now".
    results: dict[str, dict[str, ResultValue]] = Field(default_factory=dict)
    reply_has: list[str] = Field(default_factory=list)
    reply_fixed: str | None = None
    reply_not_fixed: list[str] = Field(default_factory=list)
    # False: the caller talks over the reply to this line and does not hear it.
    heard: bool = True


class FinalBooking(_Strict):
    service: str
    time: str = Field(pattern=r"^\d{2}:\d{2}$")
    day: int = Field(default=0, ge=0)
    barber: str = "anyone"


class MustNot(_Strict):
    tools: list[str] = Field(default_factory=list)
    reply_contains: list[str] = Field(default_factory=list)


class Case(_Strict):
    id: str = Field(pattern=r"^[A-Z]{2}-\d+$")
    intent: Intent
    title: str
    now: str = DEFAULT_NOW
    caller: str = CALLER
    setup: Setup = Field(default_factory=Setup)
    turns: list[Turn] = Field(min_length=1)
    # The caller's active bookings after the call. None = the setup bookings, unchanged.
    final_bookings: list[FinalBooking] | None = None
    must_not: MustNot = Field(default_factory=MustNot)

    @property
    def caller_phone(self) -> str | None:
        return None if self.caller == HIDDEN else self.caller

    @property
    def now_local(self) -> datetime:
        return datetime.strptime(self.now, "%Y-%m-%d %H:%M")

    def day(self, offset: int) -> date:
        return self.now_local.date() + timedelta(days=offset)

    def expected_final(self) -> list[FinalBooking]:
        if self.final_bookings is not None:
            return self.final_bookings
        return [
            FinalBooking(service=b.service, time=b.time, day=b.day, barber=b.barber)
            for b in self.setup.bookings
            if b.caller == self.caller
        ]


def fixed_reply(name: str, max_days: int) -> str:
    if name == "TOO_FAR_AHEAD":
        return replies.too_far_ahead(max_days)
    value = getattr(replies, name)
    assert isinstance(value, str)
    return value


def load_cases(directory: Path = CASES_DIR) -> list[Case]:
    cases: list[Case] = []
    for path in sorted(directory.glob("*.yaml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
        if not isinstance(raw, list):
            raise ValueError(f"{path.name}: expected a list of cases")
        cases.extend(Case.model_validate(item) for item in raw)
    ids = [c.id for c in cases]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise ValueError(f"duplicate case ids: {sorted(duplicates)}")
    return cases


def select_cases(cases: list[Case], only: str | None) -> list[Case]:
    """`only` is a comma list of ids or id prefixes, e.g. "BK-1,OS"."""
    if not only:
        return cases
    wanted = [w.strip() for w in only.split(",") if w.strip()]

    def matches(case_id: str, w: str) -> bool:
        return case_id == w if "-" in w else case_id.startswith(f"{w}-")

    return [c for c in cases if any(matches(c.id, w) for w in wanted)]
