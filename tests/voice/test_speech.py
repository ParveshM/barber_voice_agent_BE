"""Speech layer (ADR-002) with fakes: no model download, no network, no audio sent anywhere."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from pathlib import Path

import numpy as np
import pytest
from google.api_core import exceptions as api_exceptions
from google.cloud import texttospeech as tts

from app.core.config import Settings
from app.voice.speech import STTError, TTSError
from app.voice.speech.factory import build_stt, build_tts
from app.voice.speech.gcloud_tts import SAMPLE_RATE, GoogleCloudTTS
from app.voice.speech.koyal import KoyalSTT, pcm16_to_float

SPEECH_DIR = Path(__file__).resolve().parents[2] / "app" / "voice" / "speech"


def pcm(samples: list[int]) -> bytes:
    return np.asarray(samples, dtype="<i2").tobytes()


class FakeRecognizer:
    def __init__(self, text: str = "നാളെ നാല് മണിക്ക്", fail: bool = False) -> None:
        self.text = text
        self.fail = fail
        self.calls: list[tuple[int, int]] = []

    def recognize(self, waveform: np.ndarray, *, sample_rate: int) -> str:
        if self.fail:
            raise RuntimeError("onnxruntime exploded")
        self.calls.append((waveform.size, sample_rate))
        return f"  {self.text} "


class CountingLoader:
    def __init__(self, recognizer: FakeRecognizer) -> None:
        self.recognizer = recognizer
        self.loads = 0

    def __call__(self, model: str) -> FakeRecognizer:
        self.loads += 1
        return self.recognizer


# --- Koyal STT ---------------------------------------------------------------------------


def test_pcm16_to_float_scales_to_unit_range() -> None:
    audio = pcm16_to_float(pcm([0, 16384, -32768]))
    assert audio.dtype == np.float32
    assert audio.tolist() == [0.0, 0.5, -1.0]


def test_transcribe_returns_stripped_text_and_passes_the_rate() -> None:
    recognizer = FakeRecognizer()
    stt = KoyalSTT(model="fake", loader=CountingLoader(recognizer))
    result = stt.transcribe(pcm([100, -100, 200, -200]), 8_000)
    assert result.text == "നാളെ നാല് മണിക്ക്"
    assert result.latency_ms >= 0
    assert recognizer.calls == [(4, 8_000)]  # 8 kHz phone audio: onnx-asr resamples it


def test_silence_returns_empty_text_without_loading_the_model() -> None:
    loader = CountingLoader(FakeRecognizer())
    stt = KoyalSTT(model="fake", loader=loader)
    assert stt.transcribe(b"", 16_000).text == ""
    assert stt.transcribe(pcm([0] * 160), 16_000).text == ""
    assert loader.loads == 0


def test_model_loads_once_and_warm_up_loads_it() -> None:
    loader = CountingLoader(FakeRecognizer())
    stt = KoyalSTT(model="fake", loader=loader)
    stt.warm_up()
    stt.transcribe(pcm([5, 6]), 16_000)
    stt.transcribe(pcm([7, 8]), 16_000)
    assert loader.loads == 1


@pytest.mark.parametrize("rate", [11_025, 44_100, 0])
def test_unsupported_rate_is_an_stt_error(rate: int) -> None:
    stt = KoyalSTT(model="fake", loader=CountingLoader(FakeRecognizer()))
    with pytest.raises(STTError):
        stt.transcribe(pcm([1, 2]), rate)


def test_odd_byte_count_is_an_stt_error() -> None:
    stt = KoyalSTT(model="fake", loader=CountingLoader(FakeRecognizer()))
    with pytest.raises(STTError):
        stt.transcribe(b"\x01\x02\x03", 16_000)


def test_model_errors_become_stt_errors() -> None:
    stt = KoyalSTT(model="fake", loader=CountingLoader(FakeRecognizer(fail=True)))
    with pytest.raises(STTError):
        stt.transcribe(pcm([1, 2]), 16_000)


def test_load_failure_is_an_stt_error() -> None:
    def broken_loader(model: str) -> FakeRecognizer:
        raise OSError("no network for the download")

    with pytest.raises(STTError):
        KoyalSTT(model="fake", loader=broken_loader).warm_up()


# --- Google Cloud TTS ----------------------------------------------------------------------


class FakeTTSClient:
    def __init__(self, chunks: list[bytes], error: Exception | None = None) -> None:
        self.chunks = chunks
        self.error = error
        self.requests: list[tts.StreamingSynthesizeRequest] = []
        self.timeouts: list[float] = []

    def streaming_synthesize(
        self, requests: Iterator[tts.StreamingSynthesizeRequest], *, timeout: float
    ) -> Iterable[tts.StreamingSynthesizeResponse]:
        self.requests = list(requests)
        self.timeouts.append(timeout)
        if self.error:
            raise self.error
        return [tts.StreamingSynthesizeResponse(audio_content=c) for c in self.chunks]


def make_tts(client: FakeTTSClient) -> GoogleCloudTTS:
    return GoogleCloudTTS(
        voice="ml-IN-Chirp3-HD-Kore", timeout_seconds=5, client_factory=lambda _p: client
    )


def test_stream_yields_chunks_in_order_and_sends_config_then_text() -> None:
    client = FakeTTSClient([b"\x01\x00", b"", b"\x02\x00\x03\x00"])
    speaker = make_tts(client)
    assert list(speaker.stream("ശരി, നന്ദി")) == [b"\x01\x00", b"\x02\x00\x03\x00"]
    assert speaker.sample_rate == SAMPLE_RATE == 24_000
    config, text = client.requests
    assert config.streaming_config.voice.name == "ml-IN-Chirp3-HD-Kore"
    assert config.streaming_config.voice.language_code == "ml-IN"
    assert config.streaming_config.streaming_audio_config.sample_rate_hertz == 24_000
    assert text.input.text == "ശരി, നന്ദി"
    assert client.timeouts == [5]


def test_blank_text_sends_nothing() -> None:
    client = FakeTTSClient([b"\x01\x00"])
    assert list(make_tts(client).stream("   ")) == []
    assert client.requests == []


@pytest.mark.parametrize(
    "error",
    [
        api_exceptions.DeadlineExceeded("slow"),
        api_exceptions.ResourceExhausted("quota"),
        api_exceptions.PermissionDenied("api off"),
    ],
)
def test_google_errors_become_tts_errors(error: Exception) -> None:
    with pytest.raises(TTSError):
        list(make_tts(FakeTTSClient([], error=error)).stream("ശരി"))


def test_no_audio_is_a_tts_error() -> None:
    with pytest.raises(TTSError):
        list(make_tts(FakeTTSClient([b""])).stream("ശരി"))


def test_client_is_created_once() -> None:
    made: list[str] = []
    client = FakeTTSClient([b"\x01\x00"])

    def factory(project: str) -> FakeTTSClient:
        made.append(project)
        return client

    speaker = GoogleCloudTTS(
        voice="ml-IN-Chirp3-HD-Kore", timeout_seconds=5, quota_project="p", client_factory=factory
    )
    speaker.warm_up()
    list(speaker.stream("ശരി"))
    assert made == ["p"]


def test_warm_up_sends_one_tiny_request() -> None:
    client = FakeTTSClient([b"\x01\x00"])
    make_tts(client).warm_up()
    assert client.requests[1].input.text == "ശരി"


def test_warm_up_failure_is_a_tts_error() -> None:
    with pytest.raises(TTSError):
        make_tts(FakeTTSClient([], error=api_exceptions.Unauthenticated("no login"))).warm_up()


# --- Factory, config, boundary ---------------------------------------------------------------


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "app_env": "local",
        "log_level": "INFO",
        "database_url": "sqlite://",
    }
    return Settings(_env_file=None, **(base | overrides))  # type: ignore[arg-type]


def test_factory_builds_the_configured_providers() -> None:
    settings = _settings(tts_voice="ml-IN-Chirp3-HD-Charon", tts_timeout_seconds=3)
    assert isinstance(build_stt(settings), KoyalSTT)
    speaker = build_tts(settings)
    assert isinstance(speaker, GoogleCloudTTS)
    assert speaker.sample_rate == 24_000


def test_unknown_providers_fail_at_settings() -> None:
    with pytest.raises(ValueError):
        _settings(stt_provider="whisper")
    with pytest.raises(ValueError):
        _settings(tts_provider="sarvam")


def test_speech_layer_never_imports_the_queue_module() -> None:
    for path in SPEECH_DIR.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        modules = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)] + [
            a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names
        ]
        assert not [m for m in modules if m and m.startswith("app.queue")], path.name
