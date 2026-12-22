"""Decode phone recordings into mono 16 kHz WAVs, plus a phone-line copy.

    uv run --project spikes/speech python spikes/speech/audio_prep.py

Reads spikes/speech/audio/spk<N>_p<NN>[_note].<m4a|mp3|wav|ogg|opus|aac>. Writes:
- audio/prepared/16k/<name>.wav: the recording, mono 16 kHz;
- audio/prepared/8k/<name>.wav: down to 8 kHz and back up to 16 kHz, so it keeps only
  telephone-band audio (what a 4G modem call will sound like) while models still get 16 kHz.
PyAV bundles ffmpeg, so no system install is needed.
"""

from __future__ import annotations

import sys

import av
import numpy as np
import soundfile as sf
from common import AUDIO_DIR, CLIP_NAME, PREPARED_DIR, SAMPLE_RATE

EXTENSIONS = {".m4a", ".mp3", ".wav", ".ogg", ".opus", ".aac", ".amr", ".3gp"}


def decode(path: str, rate: int) -> np.ndarray:
    """Whole file as mono float32 at `rate`."""
    resampler = av.AudioResampler(format="flt", layout="mono", rate=rate)
    chunks: list[np.ndarray] = []
    with av.open(path) as container:
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):  # flush
            chunks.append(out.to_ndarray().reshape(-1))
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)


def resample(audio: np.ndarray, src: int, dst: int) -> np.ndarray:
    """Resample a mono float32 array with ffmpeg's resampler (via PyAV)."""
    frame = av.AudioFrame.from_ndarray(audio.reshape(1, -1), format="flt", layout="mono")
    frame.sample_rate = src
    resampler = av.AudioResampler(format="flt", layout="mono", rate=dst)
    out = [f.to_ndarray().reshape(-1) for f in resampler.resample(frame)]
    out += [f.to_ndarray().reshape(-1) for f in resampler.resample(None)]
    return np.concatenate(out)


def main() -> int:
    sources = [
        p for p in sorted(AUDIO_DIR.glob("*")) if p.is_file() and p.suffix.lower() in EXTENSIONS
    ]
    if not sources:
        print(f"No recordings in {AUDIO_DIR}. See spikes/speech/README.md.")
        return 2
    for rate in ("16k", "8k"):
        (PREPARED_DIR / rate).mkdir(parents=True, exist_ok=True)
    skipped = 0
    for path in sources:
        if not CLIP_NAME.match(path.stem):
            print(f"skip {path.name}: name must look like spk1_p01.m4a")
            skipped += 1
            continue
        wide = decode(str(path), SAMPLE_RATE)
        phone = resample(resample(wide, SAMPLE_RATE, 8_000), 8_000, SAMPLE_RATE)
        sf.write(PREPARED_DIR / "16k" / f"{path.stem}.wav", wide, SAMPLE_RATE)
        sf.write(PREPARED_DIR / "8k" / f"{path.stem}.wav", phone, SAMPLE_RATE)
        print(f"ok   {path.name}: {len(wide) / SAMPLE_RATE:.1f} s")
    print(f"\nPrepared {len(sources) - skipped} clips into {PREPARED_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
