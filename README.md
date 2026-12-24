# Barber AI Receptionist

A Malayalam voice agent that answers customers of a small barber shop in Kerala. It says whether the shop is open and how long the wait is, and it books, looks up and cancels appointments, all in spoken Malayalam mixed with everyday English words like "booking" and "haircut".

**Status:** working prototype, tested with live voice calls in the browser. It has not taken real phone calls or been used by a shop. See [Limits](#limits).

This repo is the backend: the voice agent, the booking system and its REST API.

## Example

| | Malayalam | English |
| --- | --- | --- |
| **Caller** | ഇന്ന് വൈകുന്നേരം നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഒരു ഹെയർകട്ട് വേണം. | I want a haircut with Suresh at four this evening. |
| **AI** | ഇന്ന് വൈകുന്നേരം നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഹെയർകട്ട്, ബുക്ക് ചെയ്യട്ടെ? | Haircut with Suresh at four this evening. Shall I book it? |
| **Caller** | ആ, ശരി. | Yes, okay. |
| **AI** | ബുക്ക് ആയി. വൈകുന്നേരം നാല് മണിക്ക് വന്നോളൂ. | It's booked. Come at four this evening. |

Taken from the evaluation suite. Names are made up.

## How it works

```mermaid
flowchart LR
    caller([Caller in browser]) <-->|audio| pipeline[Pipecat pipeline<br/>turns and interruptions]
    pipeline --> stt[Koyal<br/>speech to text, local]
    stt --> agent[Agent<br/>Gemini + tools]
    agent --> tts[Google Cloud<br/>text to speech]
    tts --> pipeline
    agent -->|tool calls| service[Queue service]
    app([Barber app]) -->|REST API| service
    service --> db[(SQLite)]
```

It is one FastAPI app with two main modules. `app/voice` runs the conversation and `app/queue` owns the bookings. The voice module can only reach bookings through the queue service, so callers and the barber always see the same data.

### Design choices

- **Facts come from the backend.** The model is instructed to state only times, waits and bookings returned by a tool, and the evals check for wrong ones.
- **No booking without a yes.** Code refuses to save a booking unless the same slot was read back in an earlier turn. If the caller talked over the read-back, a "yes" does not count and it is read again.
- **The caller's number never comes from the AI.** It comes from the call itself. No tool accepts it, and the caller ID is never sent to the model.
- **No double bookings.** Every write runs in a serialized SQLite transaction, so two people cannot take the same slot.
- **Never silence.** If the AI or a speech service fails, the caller is asked to repeat. A second failure in a row saves a callback for the barber and ends the call politely. These lines are recordings, so they play even when text-to-speech is down.
- **Long waits and quiet callers.** The agent says "one moment" when thinking takes over 2.5 seconds. After 10 seconds of silence it checks the caller is there, and after 10 more it hangs up.

The reasoning behind the main choices is in the [decision records](docs/adr/README.md).

## Results

| Check | Result |
| --- | --- |
| Automated tests | 193 passing |
| Evaluation: 40 scripted Malayalam conversations against the live model | No wrong bookings; every case that finished passed |
| Speech to text (1.5 s of audio, laptop CPU) | About 0.1 s |
| Text to speech, first sound | About 0.25 s |
| Agent reply time in the full evaluation, before speech is added | Typical 2.5 s, slowest 1 in 20: 9.5 s |

In the full evaluation run, 8 of the 40 conversations stopped early because calls to Gemini's free tier failed. All 8 passed when rerun.

## Limits

- **Slow replies:** some take 5–10 s, almost all of it waiting for Gemini's free tier. The targets are 3 s typical and 5 s for the slowest 1 in 20; the second is not met.
- **No phone line yet:** a phone trial is planned but [paused](docs/adr/001-phone-line.md). Calls run in the browser.
- **Speech accuracy is not measured** across different speakers or on phone-quality audio.
- **One call at a time.**
- **Prices are not answered** on calls, by design for now.

## Tech stack

Python 3.13, FastAPI, Pydantic, SQLAlchemy, Alembic, SQLite, Pipecat, Gemini API, Koyal speech-to-text (ONNX), Google Cloud Text-to-Speech, pytest, ruff, uv, GitHub Actions.

## Run it

You need Python 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env                      # required; edit it to add your own keys
uv run alembic upgrade head               # create the database
uv run python -m app.queue.seed           # add fake shop data
uv run uvicorn app.main:app
```

The API docs are at http://localhost:8000/docs. The bookings API works without any keys.

### Talk to the agent

This needs:

- a Gemini API key in `.env` as `LLM_API_KEY`
- a Google Cloud project with the Text-to-Speech API turned on, and the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install):

```bash
gcloud auth application-default login
gcloud auth application-default set-quota-project <your-project-id>
```

Then open http://localhost:8000/test-call in Chrome with headphones on, press **Call** and allow the microphone. The first call takes longer while the speech model (about 120 MB) downloads and loads. The page shows what was heard, the tools used and the delay of each step.

### Chat by typing

This needs only the Gemini key:

```bash
uv run python -m app.voice.chat --caller +910000000001
```

Add `--transcript chats/test.md` to save a readable copy, since many terminals draw Malayalam badly.

### Docker

The bookings API can run in a container. Voice calls are not set up there yet, because the container has no Google Cloud login.

```bash
docker compose build
docker compose run --rm app alembic upgrade head
docker compose up
```

## Tests and evaluation

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run python -m evals.run                # live model; add --only BK-1 for one case
```

Each evaluation case is a scripted conversation on a fresh fake shop. The run fails on any wrong booking, on poor tool accuracy, or when replies are too slow. Lint, tests and the Docker build run on every pull request.

After changing a fixed line in `app/voice/replies.py`, record it again with `uv run python -m app.voice.speech.cli render-fixed`. A test fails until you do.

## Project layout

```
app/
  core/     settings, login, logging, health
  queue/    bookings: rules, database, REST API
  voice/    agent, tools, speech, call pipeline
evals/      scripted conversations and the runner
tests/      mirrors app/
docs/       decision records, data model, API contract, conversation design
```

More detail: [data model](docs/data-model.md), [API contract](docs/api/openapi.yaml), [conversation design](docs/conversation-design.md).

## Credits

- Speech-to-text uses [Koyal Malayalam 120M](https://huggingface.co/adalat-ai/koyal-ml-120m-1.0-onnx) by Adalat AI, licensed [CC-BY-4.0](https://creativecommons.org/licenses/by/4.0/). Its encoder is initialised from AI4Bharat's MIT-licensed MahaDhwani pretrained Conformer. See the model card for its references.
- Text-to-speech uses Google Cloud Text-to-Speech (Chirp 3 HD), and the agent uses the Gemini API. See [ADR-002](docs/adr/002-speech.md) and [ADR-003](docs/adr/003-llm.md).
