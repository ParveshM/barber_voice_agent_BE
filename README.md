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
