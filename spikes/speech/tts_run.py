"""Speak the 6 agent lines with one TTS option and time each one.

    uv sync --project spikes/speech --group parler
    uv run --project spikes/speech --group parler python spikes/speech/tts_run.py --provider parler

    uv sync --project spikes/speech --group indicf5
    uv run --project spikes/speech --group indicf5 python spikes/speech/tts_run.py \
        --provider indicf5 --ref-audio spikes/speech/audio/ref_voice.wav \
        --ref-text "<what the clip says>"

    uv sync --project spikes/speech --group indictts
    uv run --project spikes/speech --group indictts python spikes/speech/tts_run.py \
        --provider indictts

    uv sync --project spikes/speech --group gemini
    uv run --project spikes/speech --group gemini --env-file <spike env file> \
        python spikes/speech/tts_run.py --provider gemini

Writes WAVs to results/tts/<provider>-<voice>_<line>.wav and timings to
results/tts_<provider>.json. Local models are not streamed, so their time to first audio
equals the full generation time. Gemini is streamed and timed 3 times per line (median),
because network time varies. Google Cloud TTS (--provider gcloud) is streamed the same way
and uses `gcloud auth application-default login`.
IndicF5 clones the reference voice: use only your own voice.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import statistics
import sys
import time
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from importlib.metadata import version
from pathlib import Path

import numpy as np
import soundfile as sf
from common import RESULTS_DIR, ROOT, load_tts_lines

PARLER_REPO = "ai4bharat/indic-parler-tts"  # gated
INDICF5_REPO = "ai4bharat/IndicF5"  # MIT, gated
# Code MIT; no licence stated for the weights (commercial use unconfirmed).
INDICTTS_URL = (
    "https://github.com/AI4Bharat/Indic-TTS/releases/download/v1-checkpoints-release/ml.zip"
)
INDICTTS_DIR = ROOT / "models" / "indictts"  # gitignored
GEMINI_MODEL = "gemini-3.8-flash-tts"
GEMINI_VOICES = ("Kore", "Charon")  # prebuilt voices: "Firm" and "Informative"
GEMINI_RATE = 24_000  # streamed audio/l16: 24 kHz, 16-bit, mono
GEMINI_REPEATS = 3
GCLOUD_VOICES = ("ml-IN-Chirp3-HD-Kore",)  # Google Cloud TTS, streamed
GCLOUD_RATE = 24_000
# Recommended Malayalam speakers on the Indic Parler-TTS model card.
PARLER_VOICES = {
    "anjali": (
        "Anjali speaks at a moderate pace with a clear, warm and friendly tone, "
        "in a very close recording with almost no background noise."
    ),
    "harish": (
        "Harish speaks at a moderate pace with a clear, calm and friendly tone, "
        "in a very close recording with almost no background noise."
    ),
}


# (audio, sample rate, seconds to the first audio chunk if streamed)
Spoken = tuple[np.ndarray, int, float | None]
Speaker = Callable[[str], Spoken]


def load_parler(description: str) -> Speaker:
    import torch
    from parler_tts import ParlerTTSForConditionalGeneration
    from transformers import AutoTokenizer

    model = ParlerTTSForConditionalGeneration.from_pretrained(PARLER_REPO)
    tokenizer = AutoTokenizer.from_pretrained(PARLER_REPO)
    description_tokenizer = AutoTokenizer.from_pretrained(model.config.text_encoder._name_or_path)
    described = description_tokenizer(description, return_tensors="pt")

    def speak(text: str) -> Spoken:
        prompt = tokenizer(text, return_tensors="pt")
        with torch.inference_mode():
            generation = model.generate(
                input_ids=described.input_ids,
                attention_mask=described.attention_mask,
                prompt_input_ids=prompt.input_ids,
                prompt_attention_mask=prompt.attention_mask,
            )
        return generation.cpu().numpy().squeeze(), model.config.sampling_rate, None

    return speak


def load_indicf5(ref_audio: Path, ref_text: str) -> Speaker:
    from transformers import AutoModel

    model = AutoModel.from_pretrained(INDICF5_REPO, trust_remote_code=True)

    def speak(text: str) -> Spoken:
        audio = model(text, ref_audio_path=str(ref_audio), ref_text=ref_text)
        audio = np.asarray(audio)
        if audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768.0
        return audio.astype(np.float32), 24_000, None

    return speak


def _indictts_files() -> dict[str, Path]:
    """Download and unzip the Malayalam checkpoints once; find the files by name."""
    if not any(INDICTTS_DIR.rglob("best_model.pth")):
        INDICTTS_DIR.mkdir(parents=True, exist_ok=True)
        archive = INDICTTS_DIR / "ml.zip"
        if not archive.exists():
            print(f"Downloading {INDICTTS_URL} (about 1.5 GB) ...")
            urllib.request.urlretrieve(INDICTTS_URL, archive)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(INDICTTS_DIR)
    fastpitch = next(p.parent for p in INDICTTS_DIR.rglob("fastpitch/best_model.pth"))
    hifigan = next(p.parent for p in INDICTTS_DIR.rglob("hifigan/best_model.pth"))
    # The shipped config points speakers_file at the authors' own path
    # (models/v1/ml/fastpitch/...); write a local copy with the real path.
    config_text = (fastpitch / "config.json").read_text(encoding="utf-8")
    speakers_path = (fastpitch / "speakers.pth").as_posix()
    local_config = fastpitch / "config_local.json"
    local_config.write_text(
        config_text.replace("models/v1/ml/fastpitch/speakers.pth", speakers_path), "utf-8"
    )
    return {
        "tts_checkpoint": fastpitch / "best_model.pth",
        "tts_config": local_config,
        "speakers": fastpitch / "speakers.pth",
        "vocoder_checkpoint": hifigan / "best_model.pth",
        "vocoder_config": hifigan / "config.json",
    }


def load_indictts(speaker: str) -> Speaker:
    from TTS.utils.synthesizer import Synthesizer

    files = _indictts_files()
    synth = Synthesizer(
        tts_checkpoint=str(files["tts_checkpoint"]),
        tts_config_path=str(files["tts_config"]),
        tts_speakers_file=str(files["speakers"]),
        vocoder_checkpoint=str(files["vocoder_checkpoint"]),
        vocoder_config=str(files["vocoder_config"]),
        use_cuda=False,
    )

    def speak(text: str) -> Spoken:
        wav = synth.tts(text, speaker_name=speaker)
        return np.asarray(wav, dtype=np.float32), synth.output_sample_rate, None

    return speak


def load_gemini(voice: str) -> Speaker:
    from google import genai

    api_key = os.environ.get("LLM_API_KEY")
    if not api_key:
        raise SystemExit("LLM_API_KEY is not set: run with uv run --env-file <spike env file>.")
    # TTS needs the v1beta API (the SDK defaults to v1).
    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

    def speak(text: str) -> Spoken:
        start = time.perf_counter()
        first: float | None = None
        chunks: list[bytes] = []
        stream = client.interactions.create(
            model=GEMINI_MODEL,
            input=text,
            response_format={"type": "audio", "mime_type": "audio/l16", "sample_rate": GEMINI_RATE},
            generation_config={"speech_config": [{"voice": voice}]},
            stream=True,
        )
        for event in stream:
            delta = getattr(event, "delta", None)
            is_audio = event.event_type == "step.delta" and getattr(delta, "type", None) == "audio"
            if is_audio and delta.data:
                if first is None:
                    first = time.perf_counter() - start
                chunks.append(base64.b64decode(delta.data))
        pcm = np.frombuffer(b"".join(chunks), dtype="<i2").astype(np.float32) / 32768.0
        return pcm, GEMINI_RATE, first

    return speak


def load_gcloud(voice: str) -> Speaker:
    """Google Cloud TTS, Chirp 3 HD, streamed. Auth: gcloud application-default login."""
    from google.cloud import texttospeech as tts

    client = tts.TextToSpeechClient()
    config = tts.StreamingSynthesizeConfig(
        voice=tts.VoiceSelectionParams(language_code="ml-IN", name=voice),
        streaming_audio_config=tts.StreamingAudioConfig(
            audio_encoding=tts.AudioEncoding.PCM, sample_rate_hertz=GCLOUD_RATE
        ),
    )

    def speak(text: str) -> Spoken:
        def requests() -> Iterator[tts.StreamingSynthesizeRequest]:
            yield tts.StreamingSynthesizeRequest(streaming_config=config)
            yield tts.StreamingSynthesizeRequest(input=tts.StreamingSynthesisInput(text=text))

        start = time.perf_counter()
        first: float | None = None
        chunks: list[bytes] = []
        for response in client.streaming_synthesize(requests()):
            if response.audio_content:
                if first is None:
                    first = time.perf_counter() - start
                chunks.append(response.audio_content)
        pcm = np.frombuffer(b"".join(chunks), dtype="<i2").astype(np.float32) / 32768.0
        return pcm, GCLOUD_RATE, first

    return speak


def _time_line(speak: Speaker, text: str, repeats: int) -> tuple[Spoken, float, float | None]:
    """Run a line `repeats` times; return the last audio, median total and median first audio."""
    totals: list[float] = []
    firsts: list[float] = []
    spoken: Spoken | None = None
    for _ in range(repeats):
        t0 = time.perf_counter()
        spoken = speak(text)
        totals.append(time.perf_counter() - t0)
        if spoken[2] is not None:
            firsts.append(spoken[2])
    assert spoken is not None
    first = statistics.median(firsts) if firsts else None
    return spoken, statistics.median(totals), first


def _run_voice(
    label: str, speak: Speaker, load_s: float, repeats: int = 1, only: set[str] | None = None
) -> dict[str, object]:
    out_dir = RESULTS_DIR / "tts"
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = [line for line in load_tts_lines() if not only or line["id"] in only]
    speak(lines[-1]["text"])  # warm-up (connection set-up is not counted)
    rows = []
    for line in lines:
        try:
            (audio, rate, _), seconds, first = _time_line(speak, line["text"], repeats)
        except Exception as exc:  # spike: record the failure and go on with the next line
            print(f"{label} {line['id']}: FAILED {type(exc).__name__}: {exc}")
            rows.append({"line": line["id"], "error": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        audio_s = len(audio) / rate
        sf.write(out_dir / f"{label}_{line['id']}.wav", audio, rate)
        rows.append(
            {
                "line": line["id"],
                "seconds": round(seconds, 2),
                "first_audio_seconds": round(first if first is not None else seconds, 2),
                "audio_seconds": round(audio_s, 2),
                "rtf": round(seconds / audio_s, 2) if audio_s else None,
            }
        )
        first_note = f", first audio {first:4.2f}s" if first is not None else ""
        print(f"{label} {line['id']}: {seconds:5.2f}s for {audio_s:4.1f}s of audio{first_note}")
    return {"voice": label, "load_seconds": round(load_s, 1), "repeats": repeats, "rows": rows}


def _timed_load(load: Callable[[], Speaker]) -> tuple[Speaker, float]:
    start = time.perf_counter()
    speak = load()
    return speak, time.perf_counter() - start


def main() -> int:
    parser = argparse.ArgumentParser(description="TTS on the agent's lines")
    parser.add_argument(
        "--provider", choices=["parler", "indicf5", "indictts", "gemini", "gcloud"], required=True
    )
    parser.add_argument("--ref-audio", type=Path, help="IndicF5: your own voice clip (WAV)")
    parser.add_argument("--ref-text", help="IndicF5: exactly what the reference clip says")
    parser.add_argument(
        "--repeats", type=int, default=GEMINI_REPEATS, help="Cloud: runs per line (median)"
    )
    parser.add_argument("--voices", help="Cloud: comma-separated voices, e.g. Kore")
    parser.add_argument("--lines", help="Only these lines, e.g. t06,t02,t05")
    opts = parser.parse_args()
    only = set(opts.lines.split(",")) if opts.lines else None
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)  # show progress live

    voices: list[dict[str, object]] = []
    if opts.provider == "parler":
        for name, description in PARLER_VOICES.items():
            speak, load_s = _timed_load(lambda d=description: load_parler(d))
            voices.append(_run_voice(f"parler-{name}", speak, load_s))
        versions = {n: version(n) for n in ("torch", "transformers", "parler_tts")}
    elif opts.provider == "indicf5":
        if not opts.ref_audio or not opts.ref_text:
            print("IndicF5 needs --ref-audio and --ref-text (your own voice, with consent).")
            return 2
        speak, load_s = _timed_load(lambda: load_indicf5(opts.ref_audio, opts.ref_text))
        voices.append(_run_voice("indicf5-own", speak, load_s))
        versions = {n: version(n) for n in ("torch", "transformers", "f5-tts")}
    elif opts.provider == "indictts":
        for speaker in ("male", "female"):
            speak, load_s = _timed_load(lambda s=speaker: load_indictts(s))
            voices.append(_run_voice(f"indictts-{speaker}", speak, load_s))
        versions = {n: version(n) for n in ("torch", "coqui-tts")}
    elif opts.provider == "gcloud":
        for voice in opts.voices.split(",") if opts.voices else GCLOUD_VOICES:
            speak, load_s = _timed_load(lambda v=voice: load_gcloud(v))
            label = f"gcloud-{voice.removeprefix('ml-IN-').lower()}"
            voices.append(_run_voice(label, speak, load_s, repeats=opts.repeats, only=only))
        versions = {"google-cloud-texttospeech": version("google-cloud-texttospeech")}
    else:
        for voice in opts.voices.split(",") if opts.voices else GEMINI_VOICES:
            speak, load_s = _timed_load(lambda v=voice: load_gemini(v))
            label = f"gemini-{voice.lower()}"
            voices.append(_run_voice(label, speak, load_s, repeats=opts.repeats, only=only))
        versions = {"google-genai": version("google-genai"), "model": GEMINI_MODEL}

    out = RESULTS_DIR / f"tts_{opts.provider}.json"
    out.write_text(json.dumps({"versions": versions, "voices": voices}, indent=1), "utf-8")
    print(f"\nWrote {out} and WAVs in {RESULTS_DIR / 'tts'}. Listen and rate each 1-5.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
