# Phase 2: CI, pre-commit and PR template

## Goal

Finish Phase 2 tooling so every change is checked the same way, on the laptop and on GitHub:

- pre-commit hooks run lint and format before each commit
- GitHub Actions runs lint, test and Docker build on every PR (and on pushes to `main`)
- a PR template asks for the checks and the test steps
- `main` is protected so changes land only through green PRs

Milestone: Phase 2 (Project setup). Closes the "CI green" and "test PR goes green" parts of Gate 2.

## References read

- `CLAUDE.md` sections 2 (Phase 2 + Gate 2), 6 (tech stack: uv, ruff, pytest, pre-commit, GitHub Actions), 21 (secrets), 22 (checks)
- `prompts/phase2-basic-server-setup.md` (listed CI and pre-commit as the next Phase 2 tasks)
- To check while implementing, against current versions: astral-sh/setup-uv README, pre-commit docs, GitHub Actions docs for `actions/checkout` and `docker/setup-buildx-action` / `docker/build-push-action`

## Existing code inspected

- `pyproject.toml`: ruff (line 100, `E,F,I,B,UP,SIM`, py313), pytest (`testpaths = ["tests"]`), dev group `ruff`, `pytest`, `httpx2` (the Pydantic-maintained httpx successor that Starlette 1.10's TestClient imports, so it stays as is)
- `Dockerfile`, `docker-compose.yml`: one `app` service, builds from the repo root
- `tests/core/test_health.py`: the only test so far
- No `.github/` folder, no `.pre-commit-config.yaml`
- Remote: `github.com/ParveshM/barber_voice_agent_BE`. The `gh` CLI is not installed, so branch protection is a manual step on github.com.
- On `main` with a clean tree. Work goes on a new branch, `chore/ci-precommit`.

## Decisions and assumptions

1. **pre-commit hooks run ruff through uv** (`repo: local`, `entry: uv run ruff ...`) instead of the separate `ruff-pre-commit` repo. The ruff version then comes from `uv.lock`, so the laptop, the hooks and CI all use the same ruff.
2. **Also add the standard pre-commit-hooks**: trailing whitespace, end-of-file newline, YAML/TOML check, merge-conflict markers, large files (500 KB), and `detect-private-key`.
3. **`pre-commit` goes into the dev dependency group** so `uv sync` installs it. You run `uv run pre-commit install` once per clone.
4. **pytest is not a pre-commit hook.** Tests run in CI. Running them before every commit gets slow once the voice tests arrive.
5. **CI is one workflow, `.github/workflows/ci.yml`, with two jobs:**
   - `checks`: checkout → setup-uv (with cache, Python from `.python-version`) → `uv sync --locked` → `ruff check` → `ruff format --check` → `pytest`
   - `docker-build`: build the image with Buildx and GitHub Actions cache, **no push** (there's no registry yet, and production deploy is Phase 5)
   - Triggers: `pull_request` to `main`, `push` to `main`. `concurrency` cancels older runs on the same branch. `permissions: contents: read`.
6. **Action versions are pinned to the current major tag** (for example `@v4`), checked against each action's README while implementing. No made-up versions.
7. **PR template**: `.github/pull_request_template.md` with sections for what changed, the milestone or phase, the checks that were run, how to test, and a checklist (no secrets, contract and ADR updated if needed, Conventional Commit title).
8. **Branch protection is manual** (no `gh` CLI). The README gets the exact clicks: require a PR, require the `checks` and `docker-build` status checks, no force-push.
9. **No secrets in CI.** Nothing in the app needs one yet. If the app ever needs an env var to start, it goes in the workflow as a non-secret `env:` value.

## Files likely to change

```
.pre-commit-config.yaml               # new
.github/workflows/ci.yml              # new
.github/pull_request_template.md      # new
pyproject.toml                        # add pre-commit to the dev group
uv.lock                               # regenerated
README.md                             # pre-commit setup, CI, branch protection steps
```

## Implementation requirements

- `.pre-commit-config.yaml`:
  - `pre-commit/pre-commit-hooks` at its current tag: `trailing-whitespace`, `end-of-file-fixer`, `check-yaml`, `check-toml`, `check-merge-conflict`, `check-added-large-files` (`--maxkb=500`), `detect-private-key`
  - local hooks: `ruff check --fix` and `ruff format`, both `language: system`, `types: [python]`, entry through `uv run`
- Run `uv run pre-commit run --all-files` once and commit whatever it fixes (whitespace and line endings only, no logic changes).
- `ci.yml`: as in decision 5. Job names must stay stable (`checks`, `docker-build`) because branch protection refers to them.
- README: a "Contributing" section covering `uv run pre-commit install`, what CI runs, and the branch protection steps. Keep it plain for someone new to Docker and CI.
- Conventional Commit: `chore: add CI workflow, pre-commit hooks and PR template`.

## Security requirements

- `permissions: contents: read` on the workflow. No `pull_request_target`.
- No secrets, tokens or `.env` in the workflow or the repo. `detect-private-key` hook enabled.
- The Docker build in CI does not push anywhere.

## Acceptance criteria

- Given a fresh clone, when I run `uv sync` and `uv run pre-commit install`, then `git commit` runs ruff and the file hooks, and a badly formatted Python file gets fixed or blocked.
- Given `uv run pre-commit run --all-files`, then all hooks pass on the current tree.
- Given a PR to `main`, when it is opened, then the `checks` and `docker-build` jobs run and both pass.
- Given a PR with a lint error, then the `checks` job fails.
- Given branch protection is on, then a direct push to `main` is rejected and a PR can merge only when both jobs are green.

## Checks to run

```
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv run pre-commit run --all-files
docker compose build
```

## Manual test steps (after implementation)

1. `uv sync` then `uv run pre-commit install`
2. `uv run pre-commit run --all-files` shows every hook as Passed
3. Push the branch: `git push -u origin chore/ci-precommit`
4. On GitHub, open a PR to `main`. The description is pre-filled from the template.
5. In the PR's Checks tab, `checks` and `docker-build` both turn green. This PR is Gate 2's "test PR goes green".
6. Set up branch protection on `main` (steps in the README), then merge the PR.
7. Optional negative test: on a throwaway branch, add `import os` unused to `app/main.py`, open a PR, and watch `checks` fail. Close the PR.

## Out of scope

Database, ADR-004, queue code, image publishing and deploy (Phase 5), Dependabot, coverage thresholds.

## After this task: Gate 2 status

- Fresh clone runs with `docker compose up`: already done
- Test PR goes green in CI: this task
- Before M1 can start, ADR-004 (database) needs a decision and the shop facts from Phase 0 need confirming.
