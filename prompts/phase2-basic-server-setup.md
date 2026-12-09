# Phase 2: Basic server setup

## Goal

Create the empty, working skeleton of the single backend app (modular monolith): one FastAPI application that starts with one command (locally and with `docker compose up`), exposes a health endpoint, loads config from environment variables, and passes lint and tests.

Milestone: Phase 2 (Project setup). This is the base that M1 (queue module) builds on.

## References read

- `CLAUDE.md` sections 2 (Phase 2), 5 (single-app architecture), 6 (tech stack), 21 (env vars, code standards), 22 (commands)
- Roadmap Phase 2: environments, tooling list
- FastAPI and pydantic-settings official docs (checked against the installed versions while implementing)

## Existing code inspected

- Repo contains only `CLAUDE.md`, `.gitignore`, `prompts/` and an empty, untracked env file. No Python code yet.
- Local tooling: Python 3.13 (already installed, used as-is) and 3.14 via the `py` launcher; Docker 28.4 + Compose v2.39 installed; **uv is not installed**.

## Decisions and assumptions

1. **Install uv** (free, Astral) with the official Windows installer: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`. Needs your approval as part of this prompt.
2. **Python 3.13**, pinned in `.python-version` so uv uses the existing 3.13 install, not 3.14.
3. **Single app, single package**: one root `pyproject.toml`, one `app/` package, one Dockerfile, one compose service named `app`. No uv workspace.
4. **Module folders created now, empty**: `app/queue/` and `app/voice/` exist with only `__init__.py` and a one-line docstring describing the boundary, so the structure in `CLAUDE.md` section 5 is visible from day one. No queue or voice code in this task.
5. **No database yet.** ADR-004 (SQLite vs PostgreSQL) is undecided, so no DB driver, ORM or migrations. `DATABASE_URL` is listed in `.env.example` as a placeholder only.
6. **Run as an installed package**: `app` is installed into the uv environment so `uv run uvicorn app.main:app` works from the repo root.

## Files likely to change

```
.python-version
pyproject.toml                  # project metadata, deps, ruff + pytest config, dev deps
uv.lock                         # generated
.env.example                    # placeholder names only
.dockerignore
Dockerfile
docker-compose.yml              # one service: app
README.md                       # one-command start, checks
app/__init__.py                 # __version__
app/main.py                     # create_app() factory, includes routers
app/core/__init__.py
app/core/config.py              # Settings (pydantic-settings)
app/core/logging.py             # logging setup
app/core/health.py              # GET /health router
app/queue/__init__.py           # docstring: owns DB; public interface = app.queue.service
app/voice/__init__.py           # docstring: calls only app.queue.service
tests/__init__.py
tests/core/test_health.py
```

## Implementation requirements

- Dependencies: `fastapi`, `uvicorn[standard]`, `pydantic-settings`. Dev: `ruff`, `pytest`, `httpx`.
- `create_app()` factory in `app/main.py`; module-level `app = create_app()` for uvicorn.
- `Settings` via `pydantic-settings`: `app_env` (`local` | `staging` | `production`, default `local`), `log_level` (default `INFO`). Read from environment / env file; nothing secret is required to start.
- `GET /health` → `200 {"status": "ok", "env": "<app_env>", "version": "<app version>"}`.
- OpenAPI docs at `/docs` enabled in local and staging, disabled (with `/openapi.json`) in production.
- Logging: one setup function, level from settings, one line per record with timestamp, level, logger, message. (A call-ID field is added in M4.)
- Route handlers stay thin; no business logic in this task.
- Type hints everywhere. Ruff: line length 100, rules `E, F, I, B, UP, SIM`, target `py313`. Pytest config in `pyproject.toml`, `testpaths = ["tests"]`.
- Dockerfile: `python:3.13-slim`, install with uv (`uv sync --frozen --no-dev`), run as a non-root user, command `uvicorn app.main:app --host 0.0.0.0 --port 8000`, `HEALTHCHECK` hitting `/health`.
- `docker-compose.yml`: one service `app`, build from repo root, port `8000:8000`, optional env file, `restart: unless-stopped`.
- README: prerequisites, `uv sync`, run locally, run with Docker, run checks — written for someone new to Docker.

## Security requirements

- No secrets in code, compose file, README or `.env.example` (names and placeholders only).
- Do not read or print the real env file (a global hook blocks it anyway).
- Container runs as a non-root user.
- Production disables `/docs` and `/openapi.json`.

## Acceptance criteria

- Given a fresh clone with uv installed, when I run `uv sync` and `uv run uvicorn app.main:app --reload`, then `GET http://localhost:8000/health` returns 200 with `status: ok`.
- Given Docker Desktop is running, when I run `docker compose up --build`, then the `app` container becomes healthy and `/health` returns 200.
- Given `APP_ENV=production`, when the app starts, then `/docs` returns 404.
- `uv run ruff check .`, `uv run ruff format --check .` and `uv run pytest` all pass.

## Checks to run

```
uv run ruff check .
uv run ruff format --check .
uv run pytest
docker compose build
```

## Manual test steps (after implementation)

1. `uv sync`
2. `uv run uvicorn app.main:app --reload`
3. `curl http://localhost:8000/health` → `{"status":"ok","env":"local","version":"0.1.0"}`
4. Open `http://localhost:8000/docs` → Swagger page lists `/health`.
5. Stop it (Ctrl+C). Start Docker Desktop, then `docker compose up --build`.
6. In another terminal, `docker compose ps` → `app` shows `healthy` (may take ~30 s).
7. `curl http://localhost:8000/health` → same response.
8. `docker compose down`.

## Out of scope

Database, migrations, queue models and rules, auth, voice code, Asterisk, CI workflow and pre-commit (separate Phase 2 tasks).
