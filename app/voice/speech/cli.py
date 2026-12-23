"""Try the speech layer by hand (ADR-002).

    uv run python -m app.voice.speech.cli say "<Malayalam text>" --out reply.wav
    uv run python -m app.voice.speech.cli transcribe reply.wav
    uv run python -m app.voice.speech.cli render-fixed

`say` uses Google Cloud TTS (needs `gcloud auth application-default login`).
`transcribe` uses Koyal locally; the WAV must be mono 16-bit PCM at 8, 16, 24 or 48 kHz.
`render-fixed` records the fixed lines that have no up-to-date file in app/voice/audio, and
removes recordings no line uses. Run it after changing a fixed reply or the voice.
"""

from __future__ import annotations

import argparse
import sys
import time
import wave
from pathlib import Path

from app.core.config import get_settings
from app.voice.speech.base import STT_SAMPLE_RATES, STTError, TTSError
from app.voice.speech.factory import build_stt, build_tts
from app.voice.speech.recorded import AUDIO_DIR, RECORDED_LINES, file_name


def read_wav(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise STTError("WAV must be mono 16-bit PCM")
        return wav.readframes(wav.getnframes()), wav.getframerate()


def write_wav(path: Path, pcm: bytes, sample_rate: int) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)


def say(text: str, out: Path) -> None:
    tts = build_tts(get_settings())
    warm_start = time.perf_counter()
    tts.warm_up()  # the app does this at start-up; a cold first call is about 1 s slower
    print(f"connection ready in {time.perf_counter() - warm_start:.2f}s")
    start = time.perf_counter()
    first: float | None = None
    chunks: list[bytes] = []
    for chunk in tts.stream(text):
        if first is None:
            first = time.perf_counter() - start
        chunks.append(chunk)
    total = time.perf_counter() - start
    pcm = b"".join(chunks)
    write_wav(out, pcm, tts.sample_rate)
    audio_s = len(pcm) / 2 / tts.sample_rate
    print(f"first audio {first or 0:.2f}s, total {total:.2f}s, {audio_s:.1f}s of speech -> {out}")


def transcribe(path: Path) -> None:
    pcm, rate = read_wav(path)
    if rate not in STT_SAMPLE_RATES:
        raise STTError(f"{rate} Hz is not supported; use one of {sorted(STT_SAMPLE_RATES)}")
    stt = build_stt(get_settings())
    load_start = time.perf_counter()
    stt.warm_up()
    print(f"model ready in {time.perf_counter() - load_start:.1f}s")
    result = stt.transcribe(pcm, rate)
    print(f"latency {result.latency_ms:.0f} ms for {len(pcm) / 2 / rate:.1f}s of audio")
    print(result.text)


def render_fixed(directory: Path = AUDIO_DIR) -> None:
    settings = get_settings()
    tts = build_tts(settings)
    directory.mkdir(parents=True, exist_ok=True)
    wanted = {file_name(n, t, settings.tts_voice): t for n, t in RECORDED_LINES.items()}
    for name, text in wanted.items():
        if not (directory / name).exists():
            write_wav(directory / name, b"".join(tts.stream(text)), tts.sample_rate)
            print(f"recorded {name}")
    for path in directory.glob("*.wav"):
        if path.name not in wanted:
            path.unlink()
            print(f"removed  {path.name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Try STT and TTS (ADR-002)")
    sub = parser.add_subparsers(dest="command", required=True)
    say_cmd = sub.add_parser("say", help="Text to speech (Google Cloud) into a WAV file")
    say_cmd.add_argument("text")
    say_cmd.add_argument("--out", type=Path, default=Path("reply.wav"))
    stt_cmd = sub.add_parser("transcribe", help="Speech to text (Koyal) from a WAV file")
    stt_cmd.add_argument("wav", type=Path)
    sub.add_parser("render-fixed", help="Record the fixed lines into app/voice/audio")
    opts = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # Malayalam on Windows consoles
    try:
        if opts.command == "say":
            say(opts.text, opts.out)
        elif opts.command == "render-fixed":
            render_fixed()
        else:
            transcribe(opts.wav)
    except (STTError, TTSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
