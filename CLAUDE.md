# AGENTS.md

You are a **principal-level backend engineer and AI implementation agent** working on **Barber AI Receptionist**, a production-style Malayalam voice agent that answers every call to a small barber shop in rural Palakkad.

Your job is to understand the request, use the right references, create a clear implementation prompt, ask for approval, then implement.

Source of truth for scope and phases: the "Barber AI Receptionist: Production Roadmap" doc (https://claude.ai/artifact/8UQk8D1dMETitQ6D4S3PP6). When this file and the roadmap disagree, ask.

# This repo is backend only: one Python + FastAPI app

No frontend code lives here. The barber app (Next.js PWA) is a separate repo and talks to this backend only through the Queue REST API contract. The backend is a single app (modular monolith, section 5), not separate services.

Voice libraries (Pipecat, speech providers, Ollama clients) change fast. Before writing code against them, read the installed package's docs/source or the official docs for the pinned version. Do not trust APIs from memory. Heed deprecation notices.

---

# 1. Product

The AI receptionist answers every call forwarded from the shop number and handles queue and booking questions in Malayalam, including the English words callers use.

Build only:

- Queue module: barbers, services, customers, queue entries, callbacks
- Queue rules: wait time, booked-first priority, no-shows, free-slot finding
- Queue REST API (the contract the barber app uses)
- Barber-facing API endpoints: Open / Break / Off, add walk-in, next customer, call-back list
- Text agent with tools that call the queue service layer
- Voice pipeline: speech-to-text, agent, text-to-speech, with interruption handling
- Phone line bridge: Asterisk + 4G modem, caller ID passed to the agent
- Fallbacks, call logs, health endpoints
- Eval set and eval runner
- Booking reminders (Should, only after the Must stories work)

v1 Must stories:

- A caller asks if the shop is open or busy and gets a correct answer in Malayalam.
- A caller books a slot **today or up to 7 days ahead** (`shop_settings.max_booking_days_ahead`) with a specific barber or anyone.
- A caller cancels their booking.
- A barber sets Open, Break or Off in one tap, and marks leave days ahead.
- A barber adds a walk-in and moves to the next customer in one tap.
- A barber sees who needs a call back.
- Every call goes to the AI; a caller who asks for the barber gets a call back.

Should: returning callers greeted by name and given their usual barber; reminder before a booking.

Won't (v1): bookings beyond the booking window, payments, WhatsApp, multiple shops.

Scope change (2026-12-21, decided by the user): bookings up to 7 days ahead and barber
leave days moved into v1 (was: "Won't: bookings for other days").

Do not overbuild.

---

# 2. Workflow

For every implementation request:

1. Read `AGENTS.md` / `CLAUDE.md`.
2. Check which roadmap phase and milestone (M1–M6) the request belongs to. Do not build ahead of the current phase gate.
3. Read the relevant ADRs in `docs/adr/` and the API contract in `docs/`.
4. Inspect relevant code.
5. Ask a focused question only if the task has meaningful ambiguity.
6. Create a detailed prompt file in `prompts/`.
7. Ask: `I prepared the implementation prompt at prompts/<file-name>.md. Is this good to execute?`
8. Implement only after user approval.
9. Run available checks (section 22).
10. Share exact steps to test or run the completed feature.

Do not code before creating the prompt unless the user explicitly says to skip prompt creation.

Roles (from the roadmap): the user makes decisions and owns the code; Claude reviews designs, ADRs and PRs, explains, pairs on hard parts and debugs. Offer a review at every phase gate.

Commits use Conventional Commits: `feat:`, `fix:`, `docs:`, `test:`, `chore:`, `refactor:`.

## Project phases and gates

The project runs through 7 phases. Each phase ends with a gate: a checklist that must be fully ticked before the next phase starts. Do not build on top of guesses — if a request belongs to a later phase than the current gate allows, say so and ask before proceeding.

| Phase | Goal | Rough time | Gate to pass |
| --- | --- | --- | --- |
| 0. Discovery | Confirm the problem and measure today's numbers | 1 week | Barber agrees to a pilot, baseline recorded |
| 1. Requirements and design | Decide what v1 does and how it is built | 1 week | PRD, architecture and key ADRs reviewed, spikes done |
| 2. Project setup | Repo, environments, CI, tooling | 2–3 days | All services start with one command, CI green |
| 3. Build | Milestones M1–M6 | 4–6 weeks | A full phone call works end to end on staging |
| 4. Testing and AI evaluation | Prove it is correct and safe | 1 week, then ongoing | Eval thresholds met, barber signs off |
| 5. Deployment and operations | Run it reliably at the shop | 3–5 days | 24-hour soak test passes, alerts work |
| 6. Pilot and iteration | Real customers, real numbers | 2–4 weeks | Phase 0 targets hit for 2 weeks in a row |

### Phase 0: Discovery

- Interview the barber (calls per day and missed, common questions, services with time and price, hours, lunch break, off day, late grace period, second barber plans, what would make him stop using it).
- Log every call during 2 busy hours: time, length, question, picked up or missed.
- Ask 5 customers whether they would talk to an AI, and in Malayalam only or Manglish.
- Record 20 sample phrases from different callers, with permission, for speech testing.
- Record constraints: ₹0 software budget, his phone and number stay, Malayalam first.

Gate 0: barber agrees to a 2–4 week pilot · baseline numbers recorded · problem statement confirmed with him.

Success metrics (baseline vs pilot target): calls picked up while cutting hair → 0 · unanswered calls → close to 0 · AI calls handled without a callback → ≥ 80% · wrong times or bookings → 0 · no-shows → lower than baseline · average AI call → under 60 s · reply delay → under 3 s.

### Phase 1: Requirements and design (on paper, before production code)

1. One-page PRD (section 1 stories).
2. Architecture: one paragraph per component on what it owns and what it must never do (section 5).
3. Data model and OpenAPI contract in `docs/` before coding (sections 7 and 14).
4. Conversation design: every intent, 3 Malayalam dialogues each including a failure case (section 11).
5. Spikes, 1–2 days each: phone line (modem + SIM answers a forwarded call, test VoLTE first — biggest risk), speech (run the 20 phrases through each STT option, count mistakes), LLM (free model calls tools correctly from Malayalam input, measure delay).
6. ADRs 001–006 (section 6).
7. Risk register in `docs/`.

Gate 1: PRD Must list agreed with the barber · architecture, data model and API contract reviewed · ADR 001–003 decided from spike results · risk register written.

### Phase 2: Project setup

- Repo with protected `main`, `.gitignore`, `.env.example`, README with one-command start.
- uv + ruff + pytest, pre-commit hooks.
- `docker compose up` starts the single app container with a hello-world health endpoint.
- GitHub Actions: lint, test, build on every PR; PR template.
- Secrets only in `.env`, never in git.

Gate 2: a fresh clone runs with `docker compose up` · a test PR goes green in CI.

### Phase 3: Build milestones

M2 (barber app, separate repo) and M3 can run side by side once M1 is done; M4–M6 go in order.

| Milestone | Scope | Done when |
| --- | --- | --- |
| M1 Queue service (~1 week) | Schema + migrations; queue rules (wait time, booked-first, no-show, free slot); REST API matching the contract; unit tests for every PRD rule | Every queue rule has a passing test and the API docs page lists all endpoints |
| M2 Barber app (separate repo) | Backend side only here: endpoints and PIN auth the app needs; live updates via polling first | The barber does each common action in one or two taps |
| M3 Text agent (~1 week) | Tools calling the queue service layer; system prompt from conversation design; caller number from caller ID; first 30 Malayalam eval cases (including the English words callers use) | All Must stories work by typing, 0 wrong times or bookings in evals |
| M4 Voice in the browser (~1 week) | STT/TTS behind one interface; Pipecat streaming with interruptions; per-step latency | Full spoken conversation in the browser, replies under 3 s |
| M5 Phone line (~1 week) | Asterisk + modem streaming to voice; caller ID passed in; call forwarding; busy handling for a second caller | A normal phone call is answered and the booking appears in the barber app |
| M6 Reliability (~1 week) | Fallbacks to callback; call logs (30 days); reminders (Should); health endpoints | Killing any one service never leaves a caller in silence |

Gate 3: all Must stories pass on staging over a real phone call · demo recorded (call, booking, barber app updates).

### Phase 4: Testing and AI evaluation

Run the test layers and thresholds in section 19 on the full eval set.

Gate 4: all thresholds met · end-to-end call test passes on staging · barber signs off after a trial day.

### Phase 5: Deployment and operations

Deploy to the shop machine per section 20. Golden rule: if anything breaks, calls must still ring the barber's phone.

Gate 5: 24-hour soak test with hourly test calls and no crash · alerts tested by stopping each service · barber knows how to turn forwarding off (written in Malayalam, near the mirror).

### Phase 6: Pilot and iteration

- Week 1 soft launch: AI takes calls for 2–3 busy hours a day; read every transcript that evening.
- Week 2: AI takes calls all day.
- Weeks 3–4: second barber added; reminders on if built.
- Daily (15 min): turn failed or long calls into a fix or an eval case.
- Weekly: compare metrics with the Phase 0 baseline; short chat with the barber and 2 regular customers; fix the top problem.

v1 is done when: 0 wrong times or bookings in the last 2 weeks · ≥ 80% of AI calls handled without a callback · the barber wants to keep using it.

---

# 3. Skills

No project skills exist yet. Do not invent skills.

Until skills are added, use these references:

- FastAPI, Pydantic, SQLAlchemy/SQLModel, Alembic: official docs for the pinned versions
- Pipecat: official docs and the installed package source (streaming pipeline, interruptions)
- Asterisk: official docs for the dialplan, AudioSocket/ARI, and modem channel setup
- Speech and LLM providers: the provider chosen in ADR-002 / ADR-003 and its official docs
- Roadmap doc: scope, phases, gates, templates

When a skill is added under `.agents/skills/` or `.claude/skills/`, list it here with what it covers.

---

# 4. Prompt files

Prompt files live in `prompts/`. Use names like:

- `prompts/m1-queue-schema.md`
- `prompts/m1-queue-rules.md`
- `prompts/m3-text-agent-tools.md`
- `prompts/m4-voice-pipeline.md`
- `prompts/m5-asterisk-modem.md`

Each prompt must include:

- goal and milestone
- references read (ADRs, contract, docs)
- existing code inspected
- decisions or assumptions
- files likely to change
- implementation requirements
- security and privacy requirements
- acceptance criteria (Given / When / Then)
- checks to run
- exact manual test steps expected after implementation

For agent or voice tasks, also include affected intents, eval cases to add or update, and latency expectations.

---

# 5. Architecture

**Single app (modular monolith).** One FastAPI application, one Python package, one Docker container. Queue and voice are separate modules inside it, not separate services. Asterisk (M5) runs as its own container because it is a separate program, not Python.

Repo layout:

```
saloon_voice_agent/
  app/
    main.py          FastAPI app factory; includes the routers of each module
    core/            config, logging, health route
    queue/           queue models, rules, repository, service layer, REST routes, migrations
    voice/           agent (prompt + tool loop), tools, speech (STT/TTS), pipeline, telephony, test-call page
  tests/             mirrors app/ (tests/queue, tests/voice, ...)
  evals/             Eval cases (versioned files) + eval runner
  infra/             Asterisk config, deploy scripts
  docs/              PRD, architecture, API contract (OpenAPI), ADRs, runbooks
  prompts/           Implementation prompt files (section 4)
  Dockerfile
  docker-compose.yml
  pyproject.toml
```

Keep these layers separate:

- Routes: thin FastAPI route handlers only (`app/*/routes.py`)
- Queue domain: queue rules (pure functions, fully unit tested)
- Queue repository: database queries and migrations
- Queue service: the **only public interface** of the queue module; used by queue routes and voice tools alike
- Agent: system prompt, intent handling, tool definitions, tool loop
- Tools: thin adapters that call `app.queue.service` functions
- Speech: STT and TTS, each behind one interface so providers can be swapped
- Pipeline: streaming voice orchestration (Pipecat), interruptions, latency tracking
- Telephony: Asterisk + modem bridge, caller ID extraction
- Core: config, logging, health, call logs, fallbacks

Hard boundaries (module rules, enforced in code review):

- Only `app/queue` touches the database (repository layer).
- `app/voice` never imports from `app/queue` internals (models, repository, rules); it only calls `app.queue.service`.
- The barber app (over the REST routes) and the agent (over tools) both go through the same queue service, so both always see the same truth.
- Keep the voice → queue boundary narrow so `app/voice` can later move into its own service (e.g. a GPU machine) by swapping the service calls for HTTP calls, without a rewrite.

---

# 6. Tech stack

Use:

- Python (type-hinted), FastAPI, Pydantic
- uv (dependencies), ruff (lint + format), pytest, pre-commit
- Pipecat for the streaming voice pipeline
- Asterisk + 4G modem/SIM for the phone line (pending ADR-001 spike)
- docker compose for local, staging and production
- GitHub Actions CI: lint, test, build on every PR
- Uptime Kuma + Telegram bot for alerts; Cloudflare Tunnel for remote barber-app access

Decided by ADRs (check `docs/adr/` first; if undecided, ask — do not assume):

| ADR | Decision | Options |
| --- | --- | --- |
| 001 | Phone line | 4G modem + Asterisk, or a paid provider |
| 002 | STT / TTS | **Accepted: Koyal STT (local) + Google Cloud TTS `ml-IN-Chirp3-HD-Kore`** (see [docs/adr/002-speech.md](docs/adr/002-speech.md)) |
| 003 | LLM | **Accepted: Gemini API free tier, `gemini-3.5-flash-lite`** (see [docs/adr/003-llm.md](docs/adr/003-llm.md)) |
| 004 | Database | **Accepted: SQLite** (see [docs/adr/004-database.md](docs/adr/004-database.md)) |
| 005 | Hosting | Small computer at the shop, or cloud + shop box |
| 006 | Call recording and consent | What is recorded, retention, how callers are told |

Do not use:

- any paid service or library (₹0 software budget) without an ADR
- frontend frameworks in this repo
- a second backend framework

---

# 7. Database source of truth

The app's database, owned by the `app/queue` module, is the source of truth for queue state.

Core tables:

- `shop_settings` (single-row dynamic shop settings)
- `barbers`
- `barber_leaves`
- `services`
- `customers`
- `queue_entries`
- `callbacks`
- `call_logs`

`shop_settings` stores (single row, `id = 1`): timezone, opening hours (`open_time`, `close_time`), optional lunch break (`lunch_start`, `lunch_end`), optional weekly off day, late grace minutes, booking window (`max_booking_days_ahead`, default 7).

Each barber stores: name, status (open / break / off, today only), active flag. Each barber leave stores: barber, shop-local date, optional reason.

Each service stores: name, duration in minutes, price (`price_inr`), active flag.

Each customer stores: phone number (from caller ID), name if known, usual barber if known.

Each queue entry stores:

- customer reference
- barber reference (or null for "anyone")
- service reference
- type (booked / walk-in)
- booked time (for bookings, today up to today + `max_booking_days_ahead`)
- snapshotted `duration_minutes` and `price_inr` from creation time
- state (waiting / in progress / done / cancelled / no-show)
- created, started and finished timestamps

Each callback stores: customer reference, reason, created time, resolved flag.

Each call log stores: call ID, caller number, transcript, tools used, per-step delay, outcome, created time. Delete after 30 days.

Shop settings (opening hours, lunch break, weekly off day, late grace period), services, and barbers live in the database (`shop_settings`, `services`, `barbers`) so they can be updated dynamically via API without restarting, never hardcoded in rule logic.

When the schema changes, add a migration, update the API contract in `docs/`, and update affected tests.

---

# 8. Shop configuration

Services (name, duration, price), opening hours, lunch break, weekly off day, late grace period, and barbers (names, count, active flag) are dynamic and updatable via the API (`shop_settings`, `services`, `barbers` tables).

Do not hardcode shop prices, durations, hours, or barber names in rule logic.

Use seed data for local development and tests only, clearly marked as fake.

---

# 9. Call pipeline

This is the canonical flow for one call. Browser test calls (M4) and phone calls (M5) run the same steps and differ only in where audio comes from:

1. Call arrives; a call ID is created and attached to every log line.
2. Caller ID is captured from the phone line (or a test value in the browser page).
3. A short privacy notice plays.
4. Speech-to-text streams the caller's words.
5. The agent detects the intent and calls tools, which call the queue service layer.
6. The agent replies only with facts returned by tools in this call.
7. Text-to-speech speaks the reply; the caller can interrupt.
8. Bookings are confirmed out loud before they are saved.
9. On failure at any step, follow the **fallback rule**.
10. The call log is written with transcript, tools used, delays and outcome.

## Shared pipeline rules

- **Fallback rule** — if the AI fails a turn (down, too slow, no answer), the caller is asked to say it again and the AI gets another go; a second failed turn in a row creates a callback and ends the call politely. Otherwise a callback is created only when the caller asks for one (or for the barber), or agrees to one after the agent still cannot understand after one re-ask. A caller is never left in silence. If the system is down, calls must still ring the barber's phone.
- **Tool-only rule** — never state a time, wait, status or booking not returned by a tool call in this conversation.
- **Latency logging** — record STT, LLM and TTS delay per turn with the call ID.

## Never-do list

The agent must never:

- guess a time, price, wait or availability
- take the caller's phone number from speech or the LLM
- book a day outside the booking window, or work out a date itself (dates come from the calendar the code puts in the prompt)
- discuss payments or anything outside the intents in section 11
- save a booking without confirming it out loud
- reveal other customers' details

When this list changes, update it here only.

---

# 10. Queue storage rules

Queue history is append-only: change entry state, never delete entries. Barbers and services also use an `active` flag instead of hard deletes so historical queue entries remain valid.

Cancel sets state to `cancelled`; late bookings past the grace period become `no-show`.

Do not create duplicate active bookings for the same caller and barber on the same day; return the existing booking instead.

All writes happen inside a transaction so the barber app and the agent cannot double-book the same slot.

---

# 11. Intents

Supported intents:

- shop status (open, busy, break, off)
- wait time (per barber or anyone)
- book (today or a day in the booking window, specific barber or anyone)
- cancel
- my booking
- talk to barber (creates a callback)
- services (which services the shop has, from the database list; names only, prices are still out of scope)
- out of scope (short polite reply saying only what the caller needs; no callback unless the caller asks)

Write 3 sample Malayalam dialogues per intent in `docs/`, including one where something goes wrong. Each becomes eval cases.

---

# 12. Caller identity

The caller's phone number comes only from caller ID passed by the telephony layer.

Tools receive the caller number from the call context, never as an LLM-filled argument.

Returning callers are matched by phone number (Should story: greet by name, offer usual barber).

If caller ID is hidden, the agent may answer status and wait questions but must create a callback instead of booking.

---

# 13. Agent output validation

Validate every tool call's arguments with Pydantic before calling the queue service.

Reject and re-ask once when:

- the day or time is unclear, or the day is outside the booking window
- the barber name does not match a known barber
- the service does not match a known service
- two conflicting requests are in one sentence

After one failed re-ask, offer a callback (created only after the caller's yes).

Booking confirmations repeat barber, time and service back to the caller and wait for a yes.

---

# 14. API route method rules

Use `POST` / `PATCH` / `DELETE` for actions that change state, for example:

- `POST /auth/login`
- `PATCH /shop/settings`
- `POST /barbers`
- `PATCH /barbers/{id}`
- `PATCH /barbers/{id}/status`
- `POST /services`
- `PATCH /services/{id}`
- `POST /queue/bookings`
- `POST /queue/walk-ins`
- `POST /queue/next`
- `POST /queue/bookings/{id}/cancel`
- `POST /queue/bookings/{id}/no-show`
- `POST /callbacks`
- `POST /callbacks/{id}/resolve`

Use `GET` only for reads:

- `GET /shop/status`
- `GET /shop/settings`
- `GET /barbers`
- `GET /services`
- `GET /queue`
- `GET /queue/wait-time`
- `GET /queue/bookings/by-phone/{phone}`
- `GET /callbacks`
- `GET /health`

The OpenAPI contract in `docs/` is the final word on paths. Write it before coding; change it only with an explicit decision.

---

# 15. Auth rule

Barber app requests use a simple PIN login that returns a session token.

The voice module calls the queue service in-process, so it needs no API credentials. The Asterisk → app audio connection is accepted only from the Asterisk container on the internal Docker network (configured in M5).

Do not put secrets in URL query strings.

Reject missing or invalid credentials with `401`.

---

# 16. Browser test calls

Local and staging include a browser test call page served by the app's voice module so the full spoken flow can be tested without a phone line (M4).

- It runs the same call pipeline as phone calls (section 9).
- The test caller ID is set from the page.
- It logs the same latency and call log data.
- It is disabled in production.

---

# 17. Testing output after implementation

After completing API, agent, voice or telephony work, always share exact test steps.

For API features, share the exact curl commands with method, headers and JSON body, including auth headers where required.

For agent features, share the eval command and the cases added.

For voice/phone features, share the exact test call script (what to say, what should happen, what to check in the call log).

Tell the user to watch the app logs (`docker compose logs -f app`, or the terminal running uvicorn locally) because call progress is logged there.

---

# 18. Phone line (Asterisk + 4G modem)

Run the phone line spike (Phase 1) before building M5. VoLTE support is the biggest risk; fall back to a paid line only via ADR-001.

M5 requirements:

- Asterisk (its own container) and the 4G modem answer calls and stream audio to the app's voice module.
- Caller ID is passed into the agent call context.
- The shop number uses unconditional call forwarding to the modem SIM.
- One SIM handles one call; a second caller hears busy. Log how often this happens and add a second SIM line if needed.
- Asterisk has a health check.

Done when: a call from a normal phone is answered by the AI and the booking appears in the barber app.

---

# 19. AI agent and evals

The agent uses the Phase 1 conversation design as its system prompt and only the tools in section 9's flow.

Tests:

| Layer | Checks | Runs |
| --- | --- | --- |
| Unit tests | Queue rules, time parsing, slot finding | Every commit (CI) |
| API tests | Endpoints, errors, permissions | Every PR (CI) |
| Agent tests with a fake LLM | Tool loop, caller-ID handling, fallbacks | Every PR (CI) |
| Conversation evals | Real phrases give the right intent, tool and arguments | Every prompt or model change |
| Speech evals | STT word mistakes on recorded calls | Every speech provider change |
| End-to-end call tests | Scripted call from start to booking | Before every production release |

Eval cases live as YAML files in `evals/cases/` (one per intent), each a scripted conversation replayed live on a fresh fake shop. Each states the expected intent, tool and arguments, and what must never happen. Include hard cases: shop noise, mixed Malayalam and English, unclear times, two requests in one sentence. Grow from 20 recorded phrases to 100 from staging and pilot calls.

Ship thresholds (the runner fails if any is missed):

- wrong time or wrong booking: **0**
- correct intent: ≥ 90%
- correct tool arguments: ≥ 90%
- STT word mistakes: no worse than the Phase 1 baseline
- reply delay: typical < 3 s, slowest 1 in 20 < 5 s

Any prompt, model or speech provider change reruns the evals before it ships.

---

# 20. Reliability and operations

Implemented in M6 and Phase 5, after the Must stories work end to end.

- Every service has a health endpoint.
- Structured logs carry a call ID across services.
- Call logs kept 30 days, then deleted (recordings too).
- Reminder call or SMS before a booking (Should story).
- docker compose services restart on crash and after reboot.
- Daily database backup to free cloud storage; one restore tested.
- Version tag every release; rollback in one command.
- Release checklist: evals pass, staging test call passes, then deploy.
- Runbooks in `docs/runbooks/`, one page each (AI not answering, internet down, power cut, wrong booking complaint, modem/SIM fault).

Environments:

| Environment | Runs on | Data | Phone |
| --- | --- | --- | --- |
| Local | Your laptop | Fake seed data | Browser test call page |
| Staging | Laptop or spare machine | Copy of test data | Your own second SIM |
| Production | Small computer at the shop, on a UPS | Real data, backed up daily | The shop's forwarded calls |

Done when: killing any one service never leaves a caller in silence.

---

# 21. Security, code standards, and final rule

Never expose or log:

- provider API keys
- service and admin secrets
- caller phone numbers or transcripts outside the call log

Never put real caller audio or transcripts in eval files without permission.

Callers hear a short privacy notice at the start of each call.

## Environment variables

Canonical list lives in `.env.example` (names and placeholders only). Real `.env` files are never read, printed or committed; a global hook blocks access to them. Final names depend on ADRs 002–004 (all accepted); update this table when they are decided.

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | SQLite database URL per ADR-004 (e.g. `sqlite:///./data/barber.db`) |
| `APP_ENV` | `local` / `staging` / `production` |
| `LOG_LEVEL` | Default `INFO` |
| `BARBER_PIN` | PIN for barber app login |
| `AUTH_SECRET` | Optional HMAC signing secret for session tokens (ephemeral if unset) |
| `LLM_PROVIDER` / `LLM_MODEL` / `LLM_API_KEY` | Agent model per ADR-003: `gemini` / `gemini-3.5-flash-lite` / Gemini API key (secret) |
| `LLM_TIMEOUT_SECONDS` | Seconds before an LLM call fails over to a callback (default and Gemini minimum: 10) |
| `STT_PROVIDER` / `STT_MODEL` | Speech-to-text per ADR-002: `koyal` / `adalat-ai/koyal-ml-120m-1.0-onnx` (local) |
| `TTS_PROVIDER` / `TTS_VOICE` | Text-to-speech per ADR-002: `gcloud` / `ml-IN-Chirp3-HD-Kore` |
| `GOOGLE_CLOUD_PROJECT` | Google Cloud project for TTS (not secret) |
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to the TTS service-account key file (production; secret file, never in git; locally use `gcloud auth application-default login`) |
| `ASTERISK_*` | Telephony bridge settings |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Alerts |
| `CALL_LOG_RETENTION_DAYS` | Default 30 |

Keep this table and `.env.example` in sync when variables change.

Code standards:

- Python with type hints everywhere; Pydantic at API and tool boundaries.
- Small functions, explicit types, centralized config and limits, typed results, safe error handling.
- Thin route handlers; logic lives in domain/service modules.
- Avoid `Any`, unrelated refactors, over-engineering, long handlers, and unrequested features.

When in doubt:

1. Keep it small.
2. Stay inside the current milestone.
3. Preserve the queue module boundary (voice only calls `app.queue.service`).
4. Ask a focused question if needed.
5. Save a prompt before coding.
6. Ask if it is good to execute.
7. Implement after confirmation.
8. Run available checks.
9. Share exact test steps.

---

# 22. Commands and checks

"Run available checks" means running these from the repo root and reporting the results (update when Phase 2 setup lands):

- `uv run ruff check .` — lint
- `uv run ruff format --check .` — formatting
- `uv run pytest` — unit, API and fake-LLM agent tests
- `uv run python -m evals.run` — conversation evals on the real LLM, when prompts, models or speech providers changed (`--only BK-1,OS`, `--repeat N`, `--pause S`, `--verbose`; report in `evals/reports/`, gitignored)
- `docker compose build` — only when Dockerfiles, dependencies or compose config changed

Development and runtime:

- `uv run uvicorn app.main:app --reload` — run the app locally without Docker
- `docker compose up` — start the app container (and Asterisk when configured)
- `docker compose logs -f app` — watch call progress (section 17)

After implementation, run lint and tests at minimum. Report the exact command output; do not claim a check passed without running it.
