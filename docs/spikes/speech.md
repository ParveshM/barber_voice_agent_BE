# Spike: Malayalam speech-to-text and text-to-speech

- **Date:** 2026-12-21 to 2026-12-22
- **Phase:** 1 (spike for [ADR-002](../adr/002-speech.md))
- **Code:** [`spikes/speech/`](../../spikes/speech/), a separate uv project, so heavy dependencies never enter the app's lock file. Recording guide: [`spikes/speech/README.md`](../../spikes/speech/README.md).
- **Data:** the 6 scripted agent lines in `spikes/speech/phrases.json`, plus one 11.5 s clip of the developer's own voice. No caller audio. Recordings and outputs are gitignored.

## Question

Which STT and TTS can run a Malayalam phone call within the 3 s reply budget, at ₹0 or close to it, on a small shop machine that probably has no GPU?

## Setup

| Item | Value |
| --- | --- |
| Machine | Intel i5-1135G7, 16 GB RAM, no NVIDIA GPU (CPU only) |
| Network | Developer's home connection (not the shop's 4G) |
| Python | 3.11, uv project `spikes/speech`, one dependency group per model (they pin conflicting versions) |
| Timing | Local models: one untimed warm-up, then each line once. Cloud: streamed, time to the first audio chunk and total |

## Results

### STT (speed only, accuracy pending)

| Model | Version | Load | Time for 1.5 s of audio |
| --- | --- | --- | --- |
| **Koyal Malayalam 120M ONNX int8** (`adalat-ai/koyal-ml-120m-1.0-onnx`) | onnx-asr 0.13.0, onnxruntime 1.32.0 | 2.7 s | **0.10 s** |
| IndicConformer 600M, RNNT decoder | torch 2.8.0 (CPU) | 38.7 s | 0.47 s |
| IndicConformer 600M, CTC decoder | torch 2.8.0 (CPU) | 8.9 s | 0.23 s |

Speed was measured on a 1.5 s tone; every model correctly returned empty text. On the developer's 11.5 s clip, IndicConformer (RNNT) transcribed almost every word correctly, including "shave" and "booking". The only differences looked like the speaker's own colloquial forms (സുഖല്ലേ, പിന്നൊരു).

**Accuracy on the 20 phrases (3+ speakers, 8 kHz phone quality) is still to do.** It is the open condition in ADR-002.

### TTS

Times are seconds of compute for a line; "first audio" is how long the caller waits before hearing anything.

| Voice | Version | First audio | Long line (t02) | Short line (t06) | Rating |
| --- | --- | --- | --- | --- | --- |
| Parler-TTS, Anjali | parler-tts 0.2.2, torch 2.8.0 | = total | 43.8 s | 10.1 s | 3.2 / 5 (2 on lines with names, times and English words) |
| Parler-TTS, Harish | same | = total | 59.4 s | 31.3 s | "okay, a bit slow pace" |
| IndicF5, own voice | f5-tts 0.1.0 | = total | 456.8 s | 260.2 s | not rated: t03 and t04 came out silent, t01 cut short |
| Indic-TTS male (FastPitch + HiFi-GAN) | coqui-tts 0.29.0 | = total | 2.69 s | 0.45 s | not rated |
| Indic-TTS female | same | = total | 2.53 s | 0.40 s | not rated |
| Gemini TTS, Kore (`gemini-3.8-flash-tts`) | google-genai 3.12.0 | not saved | not saved | not saved | "so crisp to hear" |
| **Google Cloud, `ml-IN-Chirp3-HD-Kore`** | google-cloud-texttospeech 2.38.0 | **0.21 s** | 0.74 s | 0.44 s | "looks great" |

Notes:

- **Gemini TTS:** the run was stopped before timings were saved. Each line was spoken 3 times, and the gaps between saved files suggest 6–22 s per call. That may be free-tier throttling, not the model, but it was never confirmed.
- **Google Cloud:** a deliberately small test (3 lines plus a warm-up, about 120 characters) to save credit. The other lines: t05 had first audio at 0.22 s and 0.49 s total.
- **Excluded without a run:** Meta MMS (CC-BY-NC, non-commercial), Sarvam (user's decision), Google Cloud STT (`chirp_3` has no free tier on v2, and runs only in the US or EU).

## What broke, and the fixes (for re-running)

| Problem | Fix |
| --- | --- |
| torch 2.16 removed `torch.jit` APIs used by Parler's codec and IndicConformer's remote code | Pin `torch<2.9` and `torchaudio<2.9` in every torch group |
| `uv run` without `--group` re-synced the environment and removed the group's packages | Always pass the same `--group` to `uv sync` and `uv run` |
| `sentencepiece` 0.2.1+ needs protobuf 5; `descript-audiotools` holds protobuf 4 | `sentencepiece<0.2.1` in the Parler group |
| Newest `pyarrow` needs NumPy 2; `f5-tts` holds NumPy 1.26 | `pyarrow<20` in the IndicF5 group |
| IndicF5 cuts reference clips over 15 s but keeps the full text, so they no longer match | Trim the clip at a pause (11.5 s) and pass only the words in it |
| PyPI `TTS` 0.22 needs a C++ compiler on Windows | Use the maintained fork `coqui-tts` (same `TTS` import) |
| Indic-TTS config points at the authors' own path for `speakers.pth` | The script writes a local copy of the config with the real path |
| Gemini TTS needs API version `v1beta` and the `interactions` API | `genai.Client(http_options={"api_version": "v1beta"})`, `client.interactions.create(..., stream=True)` |
| Google Cloud TTS: no billing account, so the API couldn't be enabled | Link the billing account, then `gcloud services enable texttospeech.googleapis.com` |

## How to re-run

From the repo root; see `spikes/speech/README.md` for every command.

```
uv sync --project spikes/speech --group stt
uv run --project spikes/speech --group stt python spikes/speech/stt_run.py --provider koyal --rate 8k

uv sync --project spikes/speech --group gcloud
uv run --project spikes/speech --group gcloud python spikes/speech/tts_run.py --provider gcloud --repeats 1 --lines t06,t02,t05
```

Google Cloud needs `gcloud auth application-default login` and `gcloud auth application-default set-quota-project <project>`. Gemini needs `LLM_API_KEY` from the spike's env file (`--env-file`).

## Recommendation

- **STT: Koyal**, local. It's the fastest, free and offline; confirm accuracy on the 20 phrases, with IndicConformer as the fallback.
- **TTS: Google Cloud Chirp 3 HD Kore**, streamed. The first audio at about 0.2 s leaves almost the whole reply budget to the LLM, it sounds right, and it stays free at pilot volume.

No local TTS that was good enough ran fast enough on this CPU.

## Open questions

- Koyal accuracy on 8 kHz phone audio with shop noise (the 20 recordings).
- Latency from the shop's 4G connection (Phase 5).
- Indic-TTS weights licence, only if it is ever needed as a fallback.
