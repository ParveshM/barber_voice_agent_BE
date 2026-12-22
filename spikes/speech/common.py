"""Shared paths and helpers for the speech spike (throwaway; not part of the app)."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent
AUDIO_DIR = ROOT / "audio"  # raw phone recordings, gitignored
PREPARED_DIR = AUDIO_DIR / "prepared"  # 16k/ and 8k/ mono WAVs at 16 kHz
RESULTS_DIR = ROOT / "results"  # gitignored
SAMPLE_RATE = 16_000
RATES = ("16k", "8k")
CLIP_NAME = re.compile(r"^(spk\d+)_(p\d{2})(?:_[a-z0-9]+)?$")


@dataclass(frozen=True)
class Phrase:
    id: str
    intent: str
    text: str
    keys: list[list[str]]


@dataclass(frozen=True)
class Clip:
    path: Path
    speaker: str
    phrase_id: str


def load_phrases() -> dict[str, Phrase]:
    data = json.loads((ROOT / "phrases.json").read_text(encoding="utf-8"))
    return {p["id"]: Phrase(**p) for p in data["phrases"]}


def load_tts_lines() -> list[dict[str, str]]:
    data = json.loads((ROOT / "phrases.json").read_text(encoding="utf-8"))
    return list(data["tts_lines"])


def prepared_clips(rate: str) -> list[Clip]:
    """Prepared clips for one rate, named spk<N>_p<NN>[_note].wav."""
    clips: list[Clip] = []
    for path in sorted((PREPARED_DIR / rate).glob("*.wav")):
        match = CLIP_NAME.match(path.stem)
        if match:
            clips.append(Clip(path=path, speaker=match.group(1), phrase_id=match.group(2)))
    return clips


def read_wav(path: Path) -> np.ndarray:
    audio, rate = sf.read(path, dtype="float32", always_2d=False)
    if rate != SAMPLE_RATE:
        raise ValueError(f"{path.name}: expected {SAMPLE_RATE} Hz, got {rate}")
    return audio


def normalise(text: str) -> str:
    """NFC, lower case, no punctuation, single spaces (for CER/WER and key words)."""
    text = unicodedata.normalize("NFC", text).lower()
    text = "".join(" " if unicodedata.category(ch).startswith("P") else ch for ch in text)
    return " ".join(text.split())
