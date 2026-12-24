# Speech spike (Phase 1): local Malayalam STT and TTS on CPU

Throwaway code for ADR-002. It is its own uv project, so its heavy libraries never reach the app. The plan is in `prompts/phase1-spike-speech.md`, and the results will go in `docs/spikes/speech.md`.

## 1. Record the phrases (you, plus at least 2 people who agree)

Only record people who have said yes to this. Read them this line first:

> "This recording is only to test speech software for the barber shop project. It stays on this laptop and is deleted after the test."

- Open `phrases.json`. There are 20 phrases, `p01` to `p20`.
- Each person reads every phrase **once**, in their normal everyday voice, into a phone's voice recorder. Any format works (m4a, mp3, wav, ogg, amr).
- Hold the phone the way you would on a call. Don't read slowly or extra clearly. Callers won't.
- Record **about 5 of the 20** somewhere noisy: a fan, the TV on, or by a road. Add `_noisy` to those names.
- Name each file `spk<person>_p<phrase>`, e.g. `spk1_p01.m4a`, `spk2_p14_noisy.m4a`.
- Copy all the files into `spikes/speech/audio/`. That folder is gitignored and is never committed.

Optional, for IndicF5 (it copies a voice): record **your own** voice for 6–10 s saying one clear sentence, save it as `spikes/speech/audio/ref_voice.wav`, and note exactly what you said. Clone only your own voice.

## 2. Accept the model terms on Hugging Face (once)

These models ask you to agree to their terms: `ai4bharat/indic-conformer-600m-multilingual`, `ai4bharat/indic-parler-tts` and `ai4bharat/IndicF5`. Log in to huggingface.co, open each model page, and accept. Then run:

```powershell
uv run --project spikes/speech hf auth login
```

The token is saved in the Hugging Face cache on this laptop, not in the repo.

## 3. Run (from the repo root)

```powershell
uv sync --project spikes/speech --group stt
uv run --project spikes/speech python spikes/speech/audio_prep.py
uv run --project spikes/speech --group stt python spikes/speech/stt_run.py --provider koyal --rate 16k
uv run --project spikes/speech --group stt python spikes/speech/stt_run.py --provider koyal --rate 8k
uv run --project spikes/speech --group stt python spikes/speech/stt_run.py --provider indicconformer --decoder rnnt --rate 16k
uv run --project spikes/speech --group stt python spikes/speech/stt_run.py --provider indicconformer --decoder rnnt --rate 8k
uv run --project spikes/speech --group stt python spikes/speech/stt_run.py --provider indicconformer --decoder ctc --rate 8k
uv run --project spikes/speech python spikes/speech/score.py

uv sync --project spikes/speech --group parler
uv run --project spikes/speech --group parler python spikes/speech/tts_run.py --provider parler

uv sync --project spikes/speech --group indicf5
uv run --project spikes/speech --group indicf5 python spikes/speech/tts_run.py --provider indicf5 --ref-audio spikes/speech/audio/ref_voice.wav --ref-text "<exactly what you said>"

uv sync --project spikes/speech --group indictts
uv run --project spikes/speech --group indictts python spikes/speech/tts_run.py --provider indictts

uv sync --project spikes/speech --group gemini
uv run --project spikes/speech --group gemini --env-file spikes/.env python spikes/speech/tts_run.py --provider gemini
```

Indic-TTS downloads its Malayalam checkpoints (about 1.5 GB) into `spikes/speech/models/` on the first run. Gemini uses `LLM_API_KEY` from the LLM spike's env file and sends only the 6 scripted lines.

The groups pin conflicting library versions, so each `uv sync --group` replaces the one before it. Always pass the same `--group` to `uv run`, or it re-syncs without the group and breaks the imports.

## 4. Listen and rate

Play every file in `spikes/speech/results/tts/` and give each voice a score from 1 to 5: is it clear, natural, everyday Palakkad Malayalam that a caller would be fine hearing? Write the scores in `spikes/speech/results/tts_ratings.json`, for example `{"parler-anjali": 3, "parler-harish": 4, "indicf5-own": 4}`.

## Models (CPU only)

| | Model | Licence |
| --- | --- | --- |
| STT | [AI4Bharat IndicConformer 600M multilingual](https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual), language `ml` | MIT (gated) |
| STT | [Koyal Malayalam 120M ONNX int8](https://huggingface.co/adalat-ai/koyal-ml-120m-1.0-onnx), from Adalat AI, built on AI4Bharat's Conformer | CC-BY-4.0 (credit the authors) |
| TTS | [AI4Bharat Indic Parler-TTS](https://huggingface.co/ai4bharat/indic-parler-tts), voices Anjali and Harish | Apache-2.0 on the model card (gated) |
| TTS | [AI4Bharat IndicF5](https://huggingface.co/ai4bharat/IndicF5), copies a reference voice | MIT (gated) |
| TTS | [AI4Bharat Indic-TTS](https://github.com/AI4Bharat/Indic-TTS) FastPitch + HiFi-GAN, voices male and female | Code MIT; no licence stated for the weights |
| TTS | Gemini API `gemini-3.8-flash-tts` (cloud), voices Kore and Charon | Gemini API free tier (same key as the LLM) |
