"""Per-turn delays of one call (CLAUDE.md section 9, latency logging).

Numbers only: transcripts and phone numbers never reach these log lines.
"""

from __future__ import annotations

import logging
import math
from dataclasses import asdict, dataclass, field

log = logging.getLogger(__name__)


@dataclass
class TurnTiming:
    """Milliseconds. `reply_ms` is what the caller feels: they stop, the AI starts."""

    turn_wait_ms: float = 0.0  # caller stopped → we decided the turn is over (includes STT)
    stt_ms: float = 0.0
    llm_ms: float = 0.0
    tools_ms: float = 0.0
    tts_first_ms: float = 0.0
    reply_ms: float | None = None  # None: no reply was played
    interrupted: bool = False
    filler: bool = False  # "one moment" was said first; not counted as the reply

    def as_dict(self) -> dict[str, float | bool | None]:
        return {k: round(v) if isinstance(v, float) else v for k, v in asdict(self).items()}


@dataclass
class CallTimings:
    call_id: str
    turns: list[TurnTiming] = field(default_factory=list)

    def add(self, turn: TurnTiming) -> None:
        self.turns.append(turn)
        fields = " ".join(f"{k}={v}" for k, v in turn.as_dict().items())
        log.info("call=%s voice_turn=%d %s", self.call_id, len(self.turns), fields)

    def log_summary(self) -> None:
        replies = [t.reply_ms for t in self.turns if t.reply_ms is not None]
        log.info(
            "call=%s ended voice_turns=%d replies=%d reply_p50_ms=%.0f reply_p95_ms=%.0f",
            self.call_id,
            len(self.turns),
            len(replies),
            percentile(replies, 50),
            percentile(replies, 95),
        )


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile; 0.0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(1, math.ceil(pct / 100 * len(ordered))) - 1]
