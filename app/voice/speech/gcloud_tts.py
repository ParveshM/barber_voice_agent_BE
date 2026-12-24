"""Google Cloud Text-to-Speech (ADR-002): Chirp 3 HD voice, streamed PCM.

Auth is Application Default Credentials: `gcloud auth application-default login` locally,
or `GOOGLE_APPLICATION_CREDENTIALS` (a key file outside git) on the shop machine.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Protocol

from google.api_core import exceptions as api_exceptions
from google.auth import exceptions as auth_exceptions
from google.cloud import texttospeech as tts

from app.voice.speech.base import TTSError

log = logging.getLogger(__name__)

SAMPLE_RATE = 24_000
_WARM_UP_TEXT = "ശരി"  # 3 characters per app start
_GOOGLE_ERRORS = (api_exceptions.GoogleAPIError, auth_exceptions.GoogleAuthError)


class _StreamingClient(Protocol):
    def streaming_synthesize(
        self, requests: Iterator[tts.StreamingSynthesizeRequest], *, timeout: float
    ) -> Iterable[tts.StreamingSynthesizeResponse]: ...


def _make_client(quota_project: str) -> _StreamingClient:
    options = {"quota_project_id": quota_project} if quota_project else None
    return tts.TextToSpeechClient(client_options=options)


class GoogleCloudTTS:
    """`TextToSpeech` backed by Google Cloud `StreamingSynthesize`."""

    sample_rate = SAMPLE_RATE

    def __init__(
        self,
        *,
        voice: str,
        timeout_seconds: float,
        quota_project: str = "",
        client_factory: Callable[[str], _StreamingClient] = _make_client,
    ) -> None:
        self._voice = voice
        self._timeout = timeout_seconds
        self._quota_project = quota_project
        self._client_factory = client_factory
        self._client: _StreamingClient | None = None
        self._config = tts.StreamingSynthesizeConfig(
            voice=tts.VoiceSelectionParams(language_code=voice[:5], name=voice),
            streaming_audio_config=tts.StreamingAudioConfig(
                audio_encoding=tts.AudioEncoding.PCM, sample_rate_hertz=SAMPLE_RATE
            ),
        )

    def warm_up(self) -> None:
        """Open the connection with one tiny request: a cold first call takes about 1.3 s,
        a warm one about 0.2 s (measured 2026-12-22)."""
        for _ in self.stream(_WARM_UP_TEXT):
            pass

    def stream(self, text: str) -> Iterator[bytes]:
        if not text.strip():
            return
        start = time.perf_counter()
        first_ms: float | None = None
        total_bytes = 0
        try:
            responses = self._get_client().streaming_synthesize(
                self._requests(text), timeout=self._timeout
            )
            for response in responses:
                if not response.audio_content:
                    continue
                if first_ms is None:
                    first_ms = (time.perf_counter() - start) * 1000
                total_bytes += len(response.audio_content)
                yield response.audio_content
        except _GOOGLE_ERRORS as exc:
            raise TTSError(f"Google TTS failed: {type(exc).__name__}") from exc
        if first_ms is None:
            raise TTSError("Google TTS returned no audio")
        log.info(
            "tts done provider=gcloud chars=%d first_ms=%.0f total_ms=%.0f audio_s=%.2f",
            len(text),
            first_ms,
            (time.perf_counter() - start) * 1000,
            total_bytes / 2 / SAMPLE_RATE,
        )

    def _requests(self, text: str) -> Iterator[tts.StreamingSynthesizeRequest]:
        yield tts.StreamingSynthesizeRequest(streaming_config=self._config)
        yield tts.StreamingSynthesizeRequest(input=tts.StreamingSynthesisInput(text=text))

    def _get_client(self) -> _StreamingClient:
        if self._client is None:
            try:
                self._client = self._client_factory(self._quota_project)
            except _GOOGLE_ERRORS as exc:
                raise TTSError(f"Google TTS client failed: {type(exc).__name__}") from exc
        return self._client
