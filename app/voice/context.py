"""Per-call state shared by the agent and its tools (in memory, one object per call)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

# (service_id, "YYYY-MM-DD", "HH:MM", barber_id or None) of a slot check_availability found free.
SlotKey = tuple[int, str, str, int | None]


@dataclass
class CallContext:
    """Facts the backend knows about the call. Never filled by the LLM.

    `caller_phone` comes only from caller ID (None when the number is hidden).
    `turn` counts caller turns; write tools use it to prove the agent spoke to the caller
    (read-back) between looking something up and changing it.
    """

    call_id: str
    caller_phone: str | None
    started_at: datetime
    turn: int = 0
    failed_turns: int = 0  # consecutive turns the LLM could not finish
    last_reply: str = ""  # what the caller heard last turn (for reply guards)
    callback_declined: bool = False  # caller turned down a callback offer in this call
    last_turn_asked: bool = False  # last reply asked the caller to clarify (a re-ask)
    checked_slots: dict[SlotKey, int] = field(default_factory=dict)
    # "YYYY-MM-DD HH:MM" → (booking id, turn it was read out)
    seen_bookings: dict[str, tuple[int, int]] = field(default_factory=dict)
