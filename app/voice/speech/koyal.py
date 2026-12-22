"""Koyal Malayalam STT (ADR-002): local, CPU, `onnx-asr`.

Model: adalat-ai/koyal-ml-120m-1.0-onnx (CC-BY-4.0, credited in the README). It downloads
once (about 120 MB) to the Hugging Face cache and loads in about 3 s, so it is loaded
lazily and kept for the life of the process.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Protocol

import numpy as np

from app.voice.speech.base import STT_SAMPLE_RATES, STTError, Transcript

log = logging.getLogger(__name__)


class _Recognizer(Protocol):
    def recognize(self, waveform: np.ndarray, *, sample_rate: int) -> str: ...


def _load_onnx_asr(model: str) -> _Recognizer:
    import onnx_asr  # heavy import (onnxruntime): only when STT is used

    return onnx_asr.load_model(model, quantization="int8")


def pcm16_to_float(pcm: bytes) -> np.ndarray:
    """PCM16 little-endian bytes to float32 samples in [-1, 1)."""
    if len(pcm) % 2:
        raise STTError("PCM16 audio must have an even number of bytes")
    return np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0


class KoyalSTT:
    """`SpeechToText` backed by Koyal through `onnx-asr`."""

    def __init__(
        self, *, model: str, loader: Callable[[str], _Recognizer] = _load_onnx_asr
    ) -> None:
        self._model_name = model
        self._loader = loader
        self._model: _Recognizer | None = None
        self._lock = threading.Lock()

    def warm_up(self) -> None:
        """Load the model now (at app start-up) instead of on the first call."""
        self._get_model()

    def transcribe(self, pcm: bytes, sample_rate: int) -> Transcript:
        if sample_rate not in STT_SAMPLE_RATES:
            raise STTError(f"Unsupported sample rate {sample_rate} Hz")
        start = time.perf_counter()
        audio = pcm16_to_float(pcm)
        if audio.size == 0 or not np.any(audio):
            return Transcript(text="", latency_ms=(time.perf_counter() - start) * 1000)
        model = self._get_model()
        try:
            text = str(model.recognize(audio, sample_rate=sample_rate)).strip()
        except Exception as exc:  # onnx-asr/onnxruntime errors become one type for callers
            raise STTError(f"Koyal could not transcribe: {type(exc).__name__}") from exc
        latency_ms = (time.perf_counter() - start) * 1000
        log.info(
            "stt done provider=koyal audio_s=%.2f latency_ms=%.0f",
            audio.size / sample_rate,
            latency_ms,
        )
        return Transcript(text=text, latency_ms=latency_ms)

    def _get_model(self) -> _Recognizer:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    self._model = self._load()
        return self._model

    def _load(self) -> _Recognizer:
        start = time.perf_counter()
        try:
            model = self._loader(self._model_name)
        except Exception as exc:  # download, file or onnxruntime errors
            raise STTError(f"Koyal model failed to load: {type(exc).__name__}") from exc
        log.info("stt model loaded provider=koyal load_s=%.1f", time.perf_counter() - start)
        return model
