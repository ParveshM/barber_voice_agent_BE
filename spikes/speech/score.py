"""Score every results/stt_*.json against phrases.json and write results/summary.md.

    uv run --project spikes/speech python spikes/speech/score.py

Per run (model x rate): CER, WER, key-word accuracy (the words the agent needs: times, days,
names, services, loanwords), median and slowest delay, and real-time factor (delay / audio).
"""

from __future__ import annotations

import json
import statistics
import sys
from dataclasses import dataclass

import jiwer
from common import RESULTS_DIR, Phrase, load_phrases, normalise


@dataclass
class RunScore:
    name: str
    clips: int
    cer: float
    wer: float
    key_accuracy: float
    median_s: float
    slowest_s: float
    rtf: float
    load_s: float
    missed: list[str]


def key_hits(phrase: Phrase, text: str) -> tuple[int, list[str]]:
    """How many key words appear (any accepted spelling); spaces ignored, as Malayalam joins."""
    squashed = normalise(text).replace(" ", "")
    hits, missed = 0, []
    for options in phrase.keys:
        if any(normalise(o).replace(" ", "") in squashed for o in options):
            hits += 1
        else:
            missed.append(options[0])
    return hits, missed


def score_run(path_name: str, data: dict, phrases: dict[str, Phrase]) -> RunScore:
    rows = [r for r in data["rows"] if r["phrase_id"] in phrases]
    refs = [normalise(phrases[r["phrase_id"]].text) for r in rows]
    hyps = [normalise(r["text"]) or "-" for r in rows]
    total_keys = sum(len(phrases[r["phrase_id"]].keys) for r in rows)
    hit_total, missed_all = 0, []
    for r in rows:
        hits, missed = key_hits(phrases[r["phrase_id"]], r["text"])
        hit_total += hits
        missed_all += [f"{r['clip']}: {m}" for m in missed]
    delays = [r["seconds"] for r in rows]
    audio = sum(r["audio_seconds"] for r in rows)
    return RunScore(
        name=path_name,
        clips=len(rows),
        cer=jiwer.cer(refs, hyps),
        wer=jiwer.wer(refs, hyps),
        key_accuracy=hit_total / total_keys if total_keys else 0.0,
        median_s=statistics.median(delays),
        slowest_s=max(delays),
        rtf=sum(delays) / audio if audio else 0.0,
        load_s=data["meta"].get("load_seconds", 0.0),
        missed=missed_all,
    )


def summary(scores: list[RunScore]) -> str:
    lines = [
        "| Run | Clips | Key words | CER | WER | Median delay | Slowest | RTF | Load |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for s in scores:
        lines.append(
            f"| {s.name} | {s.clips} | {s.key_accuracy:.0%} | {s.cer:.1%} | {s.wer:.1%} | "
            f"{s.median_s:.2f} s | {s.slowest_s:.2f} s | {s.rtf:.2f} | {s.load_s:.0f} s |"
        )
    for s in scores:
        if s.missed:
            lines += ["", f"Missed key words, {s.name}:", *[f"- {m}" for m in s.missed]]
    return "\n".join(lines)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    phrases = load_phrases()
    runs = sorted(RESULTS_DIR.glob("stt_*.json"))
    if not runs:
        print("No STT results yet. Run stt_run.py first.")
        return 2
    scores = [
        score_run(p.stem.removeprefix("stt_"), json.loads(p.read_text("utf-8")), phrases)
        for p in runs
    ]
    text = summary(scores)
    (RESULTS_DIR / "summary.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
