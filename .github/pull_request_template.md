## What changed

<!-- One or two sentences. Link the prompt file in prompts/ if there is one. -->

## Phase / milestone

<!-- e.g. Phase 2, M1 Queue service -->

## Checks run

- [ ] `uv run ruff check .`
- [ ] `uv run ruff format --check .`
- [ ] `uv run pytest`
- [ ] `uv run python -m evals.run` (only if prompts, models or speech providers changed)
- [ ] `docker compose build` (only if Dockerfile, dependencies or compose changed)

## How to test

<!-- Exact steps: curl commands with headers and body, eval command, or test call script. -->

## Checklist

- [ ] PR title follows Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`, `refactor:`)
- [ ] No secrets, `.env` files, caller numbers or real transcripts added
- [ ] API contract in `docs/` updated if endpoints changed
- [ ] ADR added or updated if a decision changed
- [ ] Stays inside the current milestone
