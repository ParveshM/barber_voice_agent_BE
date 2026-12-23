from collections.abc import Iterator
from pathlib import Path

from app.core.config import Settings
from app.voice import replies
from app.voice.speech.cli import write_wav
from app.voice.speech.recorded import AUDIO_DIR, RECORDED_LINES, RecordedLines, file_name

VOICE = Settings.model_fields["tts_voice"].default


class Live:
    sample_rate = 24_000

    def warm_up(self) -> None: ...

    def stream(self, text: str) -> Iterator[bytes]:
        yield b"live"


def test_every_fixed_line_has_an_up_to_date_recording() -> None:
    """Fails after a line or the voice changes: run `cli render-fixed` and commit the files."""
    wanted = {file_name(name, text, VOICE) for name, text in RECORDED_LINES.items()}
    assert {p.name for p in AUDIO_DIR.glob("*.wav")} == wanted
    lines = RecordedLines(Live(), voice=VOICE)
    for name, text in RECORDED_LINES.items():
        pcm = b"".join(lines.stream(text))
        assert len(pcm) > 24_000, name  # over half a second of audio


def test_recording_plays_for_its_exact_line_and_voice_only(tmp_path: Path) -> None:
    pcm = b"\x01\x02" * 12_000
    name = file_name("closing", replies.CLOSING, "voice-a")
    write_wav(tmp_path / name, pcm, 24_000)
    lines = RecordedLines(Live(), voice="voice-a", directory=tmp_path)
    assert b"".join(lines.stream(f" {replies.CLOSING}\n")) == pcm
    assert list(lines.stream("മറ്റൊരു മറുപടി")) == [b"live"]
    other = RecordedLines(Live(), voice="voice-b", directory=tmp_path)
    assert list(other.stream(replies.CLOSING)) == [b"live"]


def test_broken_or_wrong_rate_file_falls_back_to_live(tmp_path: Path) -> None:
    (tmp_path / file_name("closing", replies.CLOSING, "v")).write_bytes(b"not a wav")
    write_wav(tmp_path / file_name("greeting", replies.GREETING, "v"), b"\0\0" * 100, 8_000)
    lines = RecordedLines(Live(), voice="v", directory=tmp_path)
    assert list(lines.stream(replies.CLOSING)) == [b"live"]
    assert list(lines.stream(replies.GREETING)) == [b"live"]
