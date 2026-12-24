"""Build the configured STT and TTS providers (ADR-002)."""

from __future__ import annotations

from app.core.config import Settings
from app.voice.speech.base import SpeechToText, TextToSpeech
from app.voice.speech.gcloud_tts import GoogleCloudTTS
from app.voice.speech.koyal import KoyalSTT


def build_stt(settings: Settings) -> SpeechToText:
    # Only "koyal" exists today; Settings rejects any other value.
    return KoyalSTT(model=settings.stt_model)


def build_tts(settings: Settings) -> TextToSpeech:
    # Only "gcloud" exists today; Settings rejects any other value.
    return GoogleCloudTTS(
        voice=settings.tts_voice,
        timeout_seconds=settings.tts_timeout_seconds,
        quota_project=settings.google_cloud_project,
    )
