# ADR-002: Speech — Koyal STT (local) and Google Cloud Chirp 3 HD TTS

- **Status:** Accepted, with one open condition (Koyal accuracy on recorded phrases)
- **Date:** 2026-12-22

## Context

Every call turn runs speech-to-text (STT), the agent (ADR-003, Gemini) and text-to-speech (TTS). The voice module (M4) needs:

- STT that hears everyday Palakkad Malayalam correctly, including the English words callers use (booking, cancel, haircut) and the words that make or break a booking: times, days, barber names, services;
- TTS that sounds clear and natural, and says names, times and English words properly;
- a reply in under 3 s for the whole turn (typical), so STT and TTS together should leave most of that budget to the LLM: STT final text within about 0.7 s of the caller stopping, and TTS first audio within about 0.5–1 s;
- ₹0 software cost where possible (project constraint); anything paid needs an ADR;
- a shop machine (ADR-005, not decided) that is probably a small computer without a GPU.

## Options considered

STT:

| Option | Runs | Cost | Result |
| --- | --- | --- | --- |
| **Koyal Malayalam 120M (ONNX int8)** | Local, CPU | Free (CC-BY-4.0) | 0.10 s for 1.5 s of audio; loads in 3 s |
| AI4Bharat IndicConformer 600M | Local, CPU | Free (MIT) | 0.23–0.47 s for 1.5 s of audio; transcribed the user's own clip almost word for word |
| Google Cloud Speech-to-Text `chirp_3` | Cloud (US or EU only) | No free tier on v2: $0.016 a minute, about ₹2,000 a month at pilot volume | Not tested |
| Sarvam | Cloud | Paid | Dropped by the user (2026-12-21) |

TTS:

| Option | Runs | Cost | Result |
| --- | --- | --- | --- |
| AI4Bharat Indic Parler-TTS | Local, CPU | Free | About 10 s of compute per 1 s of speech. Rated 3.2 / 5; weak on lines with names, times and English words |
| AI4Bharat IndicF5 | Local, CPU | Free | 260–460 s per line; 2 of 6 lines came out silent |
| AI4Bharat Indic-TTS (FastPitch + HiFi-GAN) | Local, CPU | Free, but **no licence stated for the weights** | 0.4 s for a short line, 2.2–4.2 s for long lines; not streamed |
| Meta MMS `mms-tts-mal` | Local | CC-BY-NC 4.0 | Excluded: non-commercial |
| Gemini API TTS (`gemini-3.8-flash-tts`, voice Kore) | Cloud | Free tier, shared with the LLM | Sounded "so crisp". Run stopped before timings were saved; file times suggest 6–22 s per call |
| **Google Cloud TTS, `ml-IN-Chirp3-HD-Kore`** | Cloud | Free up to 1M characters a month, then $30 per 1M | **First audio 0.21–0.25 s**, streamed; "looks great" |

## Decision

**STT: Koyal**, `adalat-ai/koyal-ml-120m-1.0-onnx` (int8), run locally with `onnx-asr`.

- Caller audio never leaves the shop machine.
- Credit required by the licence (CC-BY-4.0): see the credits section of the README.

**TTS: Google Cloud Text-to-Speech**, voice `ml-IN-Chirp3-HD-Kore`, using `StreamingSynthesize` (PCM, 24 kHz), via `google-cloud-texttospeech`.

- Google Cloud project `barber-voice-agent-517516`, billing linked, Text-to-Speech API enabled.
- Auth: Application Default Credentials. Locally that's `gcloud auth application-default login`; on the shop machine, a service-account key file kept outside git.

**Both behind interfaces** (built in M4): `SpeechToText` and `TextToSpeech` in `app/voice/speech/`, chosen by config, so a provider can be swapped without touching the pipeline.

**Fixed lines** (privacy notice, closing, callback created, still unclear) are generated once and played from audio files. They're instant, use no quota, and still play when Google Cloud or the internet is down.

**Config** (names only; see `.env.example`):

| Variable | Value |
| --- | --- |
| `STT_PROVIDER` | `koyal` |
| `STT_MODEL` | `adalat-ai/koyal-ml-120m-1.0-onnx` |
| `TTS_PROVIDER` | `gcloud` |
| `TTS_VOICE` | `ml-IN-Chirp3-HD-Kore` |
| `GOOGLE_CLOUD_PROJECT` | project ID (not a secret) |
| `GOOGLE_APPLICATION_CREDENTIALS` | path to the service-account key file (production only; secret file, never in git) |

**Condition (open):** on the 20 recorded phrases (3+ speakers, phone quality at 8 kHz), Koyal's key-word accuracy (times, days, barber names, services) must be at least 90%. If it misses, switch to IndicConformer, which is local, free and uses the same interface. The result becomes the STT baseline for speech evals (CLAUDE.md section 19).

**Fallbacks, if Google Cloud TTS becomes unusable:** Gemini TTS (same key as the LLM, latency unproven), then Indic-TTS (local, after confirming its weights licence).

## Evidence

[Speech spike](../spikes/speech.md), 2026-12-21 to 2026-12-22, on this laptop (i5-1135G7, 16 GB RAM, CPU only) and a home connection. Only scripted agent lines and the user's own voice were used; no caller audio.

Google Cloud Chirp 3 HD Kore, streamed, one run per line:

| Line | First audio | Total | Speech length |
| --- | --- | --- | --- |
| t02, booking confirmation (names, day, time, service) | 0.21 s | 0.74 s | 5.1 s |
| t05, wait time | 0.22 s | 0.49 s | 2.6 s |
| t06, "ശരി, നന്ദി" | 0.25 s | 0.44 s | 1.8 s |

Koyal: 0.10 s for 1.5 s of audio, load 2.7 s. Accuracy is not measured yet (see the condition).

## Consequences

- **Internet:** TTS now needs internet on every reply, as the LLM already does (ADR-003). If the network or Google Cloud fails, fixed lines still play and the fallback rule applies (callback, end politely). If the app is down, calls still ring the barber's phone.
- **Cost:** about 300 characters a call × 50 calls a day ≈ 450k characters a month, inside the 1M free Chirp 3 HD allowance. A billing account is required: **keep a budget alert on it.** Going over the allowance or switching to paid STT needs a new ADR.
- **Latency:** TTS leaves almost all of the 3 s budget to STT and the LLM. Re-measure from the shop's 4G connection before Phase 5.
- **Privacy:** the agent's reply text goes to Google. It may include the caller's first name (Should story), but never a phone number. Caller audio stays local. Add this to ADR-006's scope.
- **Licence:** Koyal is CC-BY-4.0, so keep the credit in the README. Indic-TTS stays a fallback only until its weights licence is confirmed.
- **Two Google accounts in use:** the Gemini API key (LLM) and Google Cloud ADC (TTS). Rotate and store both as secrets; never commit or log either.
