"""Transcribe the prepared clips with one local STT model on CPU and time each clip.

    uv run --project spikes/speech --group stt python spikes/speech/stt_run.py \
        --provider koyal --rate 8k
    uv run --project spikes/speech --group stt python spikes/speech/stt_run.py \
        --provider indicconformer --decoder rnnt --rate 16k

Writes results/stt_<provider>[-<decoder>]_<rate>.json. The first clip is run once untimed
(warm-up) so model loading is not counted as speech delay; load time is recorded separately.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from collections.abc import Callable
from importlib.metadata import version

import numpy as np
from common import RATES, RESULTS_DIR, SAMPLE_RATE, prepared_clips, read_wav

KOYAL_REPO = "adalat-ai/koyal-ml-120m-1.0-onnx"  # CC-BY-4.0; builds on AI4Bharat (MIT)
INDICCONFORMER_REPO = "ai4bharat/indic-conformer-600m-multilingual"  # MIT, gated

Transcriber = Callable[[np.ndarray], str]


def load_koyal() -> Transcriber:
    import onnx_asr

    model = onnx_asr.load_model(KOYAL_REPO, quantization="int8")

    def run(audio: np.ndarray) -> str:
        return str(model.recognize(audio, sample_rate=SAMPLE_RATE))

    return run


def load_indicconformer(decoder: str) -> Transcriber:
    import torch
    from transformers import AutoModel

    model = AutoModel.from_pretrained(INDICCONFORMER_REPO, trust_remote_code=True)

    def run(audio: np.ndarray) -> str:
        wav = torch.from_numpy(audio).unsqueeze(0)  # (1, samples), mono 16 kHz
        with torch.inference_mode():
            return str(model(wav, "ml", decoder))

    return run


def _versions(provider: str) -> dict[str, str]:
    names = ["onnx-asr", "onnxruntime"] if provider == "koyal" else ["torch", "transformers"]
    return {n: version(n) for n in names}


def main() -> int:
    parser = argparse.ArgumentParser(description="Local STT on the prepared clips")
    parser.add_argument("--provider", choices=["koyal", "indicconformer"], required=True)
    parser.add_argument("--rate", choices=RATES, default="16k")
    parser.add_argument("--decoder", choices=["ctc", "rnnt"], default="rnnt")
    opts = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    clips = prepared_clips(opts.rate)
    if not clips:
        print("No prepared clips. Run audio_prep.py first.")
        return 2

    start = time.perf_counter()
    if opts.provider == "koyal":
        transcribe = load_koyal()
        label = "koyal"
    else:
        transcribe = load_indicconformer(opts.decoder)
        label = f"indicconformer-{opts.decoder}"
    load_s = time.perf_counter() - start
    transcribe(read_wav(clips[0].path))  # warm-up

    rows = []
    for clip in clips:
        audio = read_wav(clip.path)
        t0 = time.perf_counter()
        text = transcribe(audio)
        seconds = time.perf_counter() - t0
        audio_s = len(audio) / SAMPLE_RATE
        rows.append(
            {
                "clip": clip.path.stem,
                "speaker": clip.speaker,
                "phrase_id": clip.phrase_id,
                "text": text,
                "seconds": round(seconds, 3),
                "audio_seconds": round(audio_s, 3),
            }
        )
        print(f"{clip.path.stem:<16} {seconds:5.2f}s / {audio_s:4.1f}s  {text}")

    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"stt_{label}_{opts.rate}.json"
    meta = {
        "provider": label,
        "rate": opts.rate,
        "load_seconds": round(load_s, 1),
        "cpu": platform.processor(),
        "versions": _versions(opts.provider),
    }
    out.write_text(json.dumps({"meta": meta, "rows": rows}, ensure_ascii=False, indent=1), "utf-8")
    print(f"\nLoad {load_s:.1f}s. Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
