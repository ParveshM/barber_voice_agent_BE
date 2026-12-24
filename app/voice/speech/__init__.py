"""Speech layer (ADR-002): STT and TTS behind one interface each."""

from app.voice.speech.base import (
    SpeechToText,
    STTError,
    TextToSpeech,
    Transcript,
    TTSError,
)

__all__ = ["STTError", "SpeechToText", "TTSError", "TextToSpeech", "Transcript"]
