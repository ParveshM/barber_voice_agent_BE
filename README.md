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

## Configuration

Settings come from environment variables or a local `.env` file (never committed). See `.env.example` for the names.

| Variable | Values | Default |
| --- | --- | --- |
| `APP_ENV` | `local`, `staging`, `production` | `local` |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |

In `production`, `/docs` and `/openapi.json` are turned off.
