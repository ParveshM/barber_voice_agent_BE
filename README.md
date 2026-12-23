# Barber AI Receptionist (backend)

One FastAPI app (modular monolith) for a Malayalam voice receptionist that answers calls for a small barber shop. See `CLAUDE.md` for architecture, scope and rules.

```
app/
  main.py     app factory
  core/       config, logging, health
  queue/      queue module (only part that touches the database)
  voice/      voice agent module (calls app.queue.service only)
tests/        mirrors app/
```

## Prerequisites

- Python 3.13
- [uv](https://docs.astral.sh/uv/) (installs dependencies and runs commands)
- Docker Desktop (only for running in a container)

## Run locally (no Docker)

```
uv sync                                   # create .venv and install everything
cp .env.example .env                      # optional: local settings
uv run uvicorn app.main:app --reload      # start the app, reloads on code changes
```

Check it: `curl http://localhost:8000/health` or open http://localhost:8000/docs

## Talk to the agent by typing (M3)

Needs `LLM_API_KEY` in your env file (Gemini free tier, see `docs/adr/003-llm.md`) and a local database with fake data:

```
uv run alembic upgrade head                               # create/upgrade the local database
uv run python -m app.queue.seed                           # add fake shop data (never in production)
uv run python -m app.voice.chat --caller +910000000001    # chat as a fake caller
uv run python -m app.voice.chat --hidden                  # chat with a hidden caller ID
```

Type in Malayalam; each turn prints the tool calls and the delay. Type `exit` to hang up. The chat is disabled when `APP_ENV=production`.

Terminals draw Malayalam badly (letters overlap). Add `--transcript chats/test1.md` to also write each turn to a UTF-8 markdown file, and open it in VS Code (Markdown preview: Ctrl+Shift+V) next to the terminal. `chats/` is gitignored.

## Conversation evals (M3)

```bash
uv run python -m evals.run                        # all cases in evals/cases (real Gemini; ~120 model calls)
uv run python -m evals.run --only BK-1 --verbose  # one case, every turn printed
uv run python -m evals.run --only BK,OS --repeat 2
```

Each case is a scripted Malayalam conversation run on its own fresh fake shop. The run fails on any wrong booking or safety failure, right tools or arguments under 90%, or reply delay over p50 3 s / p95 5 s. The full report (Malayalam) is written to `evals/reports/` (gitignored); open it in VS Code preview. Rerun after every prompt or model change.

## Speech: STT and TTS (M4)

Per [ADR-002](docs/adr/002-speech.md): **Koyal** turns caller speech into text locally (the model downloads once, about 120 MB), and **Google Cloud Text-to-Speech** (`ml-IN-Chirp3-HD-Kore`) speaks the replies.

Google Cloud setup, once per machine (needs the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install)):

```bash
gcloud auth application-default login
gcloud auth application-default set-quota-project <your-project-id>
```

Try each half by hand:

```bash
uv run python -m app.voice.speech.cli say "ശരി, നന്ദി" --out reply.wav   # prints time to first audio
uv run python -m app.voice.speech.cli transcribe reply.wav                # prints the Malayalam text
```

`transcribe` takes a mono 16-bit WAV at 8, 16, 24 or 48 kHz. In Docker, the model is cached in the `barber_models` volume. Google TTS inside the container needs a service-account key file mounted and `GOOGLE_APPLICATION_CREDENTIALS` set to it; that is set up in Phase 5. Until then, run voice calls with uvicorn on your machine.

The fixed lines (notice, greeting, "say again" and so on) play from recordings in `app/voice/audio/`. After changing one of them in `app/voice/replies.py`, or changing the voice, record them again and commit the files; a test fails until you do:

```bash
uv run python -m app.voice.speech.cli render-fixed
```

## Browser test call (M4)

Talk to the agent out loud, with the same pipeline phone calls will use. Needs `LLM_API_KEY`, the Google login above, and a seeded database.

```bash
uv run uvicorn app.main:app        # then open http://localhost:8000/test-call in Chrome
```

Use headphones, set a fake caller ID (or **Hidden**), press **Call** and allow the microphone. The first call takes several seconds to connect while the speech model loads. The page shows what was heard, the tools used and the delay of each step. `reply` is what the caller feels: from the moment they stop talking to the first sound of the answer. The app log has the same numbers per turn and a p50/p95 line when the call ends, without any transcript.

One call at a time. The page does not exist when `APP_ENV=production`.

## Run with Docker

Docker packages the app with its Python and libraries into an **image**, and runs it as a **container**. `docker-compose.yml` describes the containers to run (just `app` for now).

```
docker compose up --build      # build the image and start the container (Ctrl+C to stop)
docker compose up -d --build   # same, but in the background
docker compose ps              # list containers; "healthy" means /health answers
docker compose logs -f app     # follow the app's logs
docker compose down            # stop and remove the container
```

The app is then at http://localhost:8000.

## Checks

```
uv run ruff check .            # lint
uv run ruff format .           # format (use --check to only verify)
uv run pytest                  # tests
```

## Contributing

### Pre-commit hooks (once per clone)

```
uv run pre-commit install           # run checks automatically on every `git commit`
uv run pre-commit run --all-files   # run them by hand on the whole repo
```

On each commit, the hooks run ruff (lint + format) and basic file checks (whitespace, YAML/TOML, merge markers, large files, private keys). If a hook fixes a file, the commit stops: `git add` the fixed files and commit again.

### CI (GitHub Actions)

`.github/workflows/ci.yml` runs on every pull request to `main` and every push to `main`. Nothing to set up on GitHub: pushing the file turns it on.

| Job | What it does |
| --- | --- |
| `checks` | `uv sync --locked`, ruff lint, ruff format check, pytest |
| `docker-build` | Builds the Docker image (does not push it anywhere) |

### Protect `main` (one time, on github.com)

1. Repo → **Settings** → **Branches** → **Add branch ruleset** (or **Add classic branch protection rule**), branch `main`.
2. Turn on **Require a pull request before merging**.
3. Turn on **Require status checks to pass**, then add `checks` and `docker-build` (they appear in the list after CI has run once).
4. Keep **Block force pushes** on. Save.

Commits use Conventional Commits: `feat:`, `fix:`, `docs:`, `test:`, `chore:`, `refactor:`.

## Configuration

Settings come from environment variables or a local `.env` file (never committed). See `.env.example` for the names.

| Variable | Values | Default |
| --- | --- | --- |
| `APP_ENV` | `local`, `staging`, `production` | `local` |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |

In `production`, `/docs` and `/openapi.json` are turned off.

## Credits

- Speech-to-text uses [Koyal Malayalam 120M](https://huggingface.co/adalat-ai/koyal-ml-120m-1.0-onnx) by Adalat AI, licensed [CC-BY-4.0](https://creativecommons.org/licenses/by/4.0/). Its encoder is initialised from AI4Bharat's MIT-licensed MahaDhwani pretrained Conformer. See the model card for its references.
- Text-to-speech uses Google Cloud Text-to-Speech (Chirp 3 HD), and the agent uses the Gemini API. See [ADR-002](docs/adr/002-speech.md) and [ADR-003](docs/adr/003-llm.md).
