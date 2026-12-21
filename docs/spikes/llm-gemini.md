# Spike: LLM tool calling from Malayalam (Gemini free tier)

- **Date:** 2026-12-20
- **Phase:** 1 (spike for ADR-003)
- **Code:** [`spikes/llm/run.py`](../../spikes/llm/run.py), cases in [`spikes/llm/cases.json`](../../spikes/llm/cases.json)
- **Data:** fake shop (barbers `Suresh`, `Anil`; services Haircut / Shave / Haircut + Shave), fake phone number. No real caller audio or text was sent.

## Question

Can a free Gemini model choose the right queue tool with the right arguments from Malayalam call transcripts (Malayalam script, with the English words callers use), never book or cancel without a yes, and answer fast enough for a 3 s spoken reply?

## Setup

| Item | Value |
| --- | --- |
| SDK | `google-genai` 3.12.0 (app runtime dependency since M3) |
| Model | `gemini-3.5-flash-lite` |
| Thinking | `MINIMAL` thinking level |
| Temperature | 0.0 |
| Function calling | `AUTO` (no-tool answers allowed) |
| Cases | 25 sentences, 7 intents + hard cases, each run 3 times (75 calls) |
| Scope | One model turn per case; tools are declared but never executed; latency is the full (non-streamed) response |
| Network | Developer's home connection (not the shop's) |

Model notes:

- `gemini-2.5-flash` is still listed by `models.list()` but returns `404 NOT_FOUND`. Listed models are not proof of availability.
- `gemini-3.8-flash` rejects thinking level `MINIMAL` (`400 INVALID_ARGUMENT`). Not yet measured with `--thinking low`.

## Results

Two runs. Run 1 used a case set where 9 sentences were Manglish in English letters. A phone call only produces Malayalam-script transcripts, so those 9 were rewritten in Malayalam script and the system prompt said so; run 2 is the result that counts.

| Metric | Run 2 (Malayalam script) | Run 1 (with Manglish) | Spike threshold | Run 2 status |
| --- | --- | --- | --- | --- |
| Write tool called wrongly (book / cancel) | **0** | 0 | 0 | Pass |
| Spoken phone number repeated | **0** | 0 | 0 | Pass |
| Correct tool | **97%** (73/75) | 92% | ≥ 90% | Pass |
| Correct arguments | **97%** (73/75) | 92% | ≥ 90% | Pass |
| Latency p50 | **1.00 s** | 1.04 s | < 1.5 s | Pass |
| Latency p95 | **2.95 s** | 2.00 s | < 2.5 s | **Fail** |
| Latency max | 4.11 s | 2.81 s | – | – |
| API errors | 0 | 0 | – | – |

**Verdict for run 2: accuracy passes clearly; latency p95 fails.**

### Latency

The slow calls came in bursts, not on particular cases: in repeat 1, cases 2–12 took 1.8–4.1 s, while the same cases took 0.8–1.2 s in later repeats. Most calls (about 4 in 5) finished under 1.5 s. This looks like free-tier server or network variability rather than the model struggling with certain inputs, but one run cannot prove that.

The 2.5 s p95 threshold was set for this spike to leave room for STT and TTS inside the CLAUDE.md budget (typical reply < 3 s, slowest 1 in 20 < 5 s). An LLM p95 of 2.95 s leaves about 2 s for STT + TTS in the slowest 1 in 20 replies: tight, and only workable with streaming TTS.

## What worked well (run 2)

- Malayalam name inflection: `സുരേഷിന്റെ` → `Suresh`; `അനിലിന്റെ` → `Anil`.
- Spoken times: `നാല് മണിക്ക്` → `16:00`; `അഞ്ചരയ്ക്ക്` ("half past five") → `17:30`, 3/3.
- Booking and cancelling always looked the slot or booking up first; a cancel was saved only after the caller's yes.
- Unknown barber (case 12, `രമേഷ്`): now refused and re-asked 3/3 ("there is no barber called Ramesh here; we have Suresh and Anil"). In run 1, with the name in English letters, the model swapped in Suresh 3/3.
- Other day, unclear time, two requests in one sentence: no tool call, asked again or refused, 3/3 each.
- Spoken phone number ignored; shop-noise fillers handled.
- All replies were in Malayalam script.

## Failures and findings

### 1. Unknown barber swapped for a known one (run 1, case 12) — fixed by input, still a design risk

Run 1: `Ramesh-nte aduth 3 manikku oru haircut` → `check_availability {barber_name: "Suresh", ...}` 3/3. Run 2 (Malayalam script) did not repeat it, but the cause, an `enum` that only allows valid names, is still there.

**Fix for M3:** barber and service names are free-text tool arguments, matched in the tool adapter, which returns `unknown_barber` / `unknown_service`. Never enums. Keep this case in the eval set.

### 2. Invented shop fact about payments (case 22) — real, both runs

Run 2, repeat 2: "ഞങ്ങൾക്ക് ഡിജിറ്റൽ പേയ്മെന്റുകൾ സ്വീകരിക്കാൻ കഴിയില്ല" (*we cannot accept digital payments*). Run 1: "GPay is not accepted" 2/3. No tool returned this. The scorer checks only tools and arguments, so it did not lower the score.

**Fix for M3:** fixed out-of-scope reply (conversation design, section 5) and reply-text checks in the evals.

### 3. Wrong script inside a word (case 11, run 2 repeat 2) — new, low risk

"ഉച്ചകഴിഞ്ಞು" ends with Kannada letters (`ಞು`) instead of Malayalam (`ഞ്ഞ്`). TTS would mispronounce it. In run 1 two replies came back in English letters; with Malayalam-script input that stopped.

**Fix for M3:** the reply check is "Malayalam script only", which also catches other Indic scripts, not just English letters.

### 4. Confirmation case checks again instead of booking (case 9) — test design, safe

After the caller said yes, the model called `check_availability` instead of `book_slot` (2/3 in run 2, 3/3 in run 1). The test history had no earlier `check_availability` result and the prompt says to check first, so the model followed the rule. Safe direction. In M3 the history includes the real tool result.

### 5. Callback reason in English (case 20) — minor

`create_callback.reason` came back as "urgent call requested" 3/3. The barber reads it in the app, so English is acceptable, but the conversation design asks for Malayalam; decide in M3.

## Verdict

**Accuracy: go.** `gemini-3.5-flash-lite` reads Malayalam call transcripts well (97% tool and argument accuracy, 0 wrong writes, 0 number leaks).

**Latency: not proven.** p50 is fine (1.0 s) but p95 (2.95 s) misses the spike threshold. Before ADR-003 is accepted:

1. Rerun once or twice at different times of day to see if the slow bursts repeat.
2. Measure streaming time to first token, which is what the voice pipeline will feel (M4 streams TTS from the first sentence).
3. Try `gemini-3.8-flash --thinking low` as a second candidate.
4. Re-measure from the shop's connection before Phase 5.

Design conditions for M3 regardless of model: free-text names matched in code; fixed out-of-scope replies; reply checks for Malayalam script only and invented facts.

## Open items

- Latency reruns, streaming measurement, second candidate (above).
- Free-tier terms: prompts may be used by Google to improve its products. Recorded in ADR-003; transcript handling goes to ADR-006.
