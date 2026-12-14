# ADR-004: Database — SQLite

- **Status:** Accepted
- **Date:** 2026-12-10

## Context

The Barber AI Receptionist backend is a single-process FastAPI modular monolith (`app/queue` + `app/voice`) serving one barber shop with a ₹0 software budget. Both the barber PWA (via REST API) and the in-process voice agent (via `app.queue.service`) read and write queue state concurrently, and bookings must never double-book a time slot.

We need a durable relational database that runs cleanly on a single shop machine (or small Docker host) with minimal operational overhead, reliable backups, and strict write serialization.

## Options Considered

### Option 1: SQLite (single file)

- **Pros:**
  - Zero extra container, daemon, or memory overhead; fits in the existing `app` container with a mounted volume.
  - Built into Python's standard library (`sqlite3`) and supported natively by SQLAlchemy/Alembic.
  - WAL mode allows concurrent reads while a write transaction runs.
  - `BEGIN IMMEDIATE` acquires the write lock up front, serializing competing writers so two requests cannot double-book the same slot.
  - Simple atomic file backups via `VACUUM INTO`.
- **Cons:**
  - Single writer at a time (negligible for one shop's call and barber-app traffic).
  - Tied to one host machine; cannot scale horizontally across multiple app nodes without migrating to a client-server database.

### Option 2: PostgreSQL

- **Pros:**
  - Multi-writer concurrency, row-level locking, and network-accessible for multi-node deployments.
  - Richer native types (e.g., `TIMESTAMPTZ`, `ENUM`) and mature replication.
- **Cons:**
  - Requires running and monitoring a separate database container/service, consuming RAM and ops effort on a small shop box.
  - More complex backup/restore setup than a single-file database for a single-shop v1.

## Decision

Use **SQLite** stored as a single database file on a persistent Docker volume (`/srv/data/barber.db` in containers; `./data/barber.db` locally, with `data/` gitignored).

Operational rules:

1. **WAL mode enabled** (`PRAGMA journal_mode = WAL;`) and foreign keys enforced (`PRAGMA foreign_keys = ON;`) on every connection so the barber app can read while the voice agent writes.
2. **Serialized writes via `BEGIN IMMEDIATE`:** every write transaction starts with `BEGIN IMMEDIATE` (and an appropriate `busy_timeout`) so concurrent booking/walk-in requests from the agent and the barber app are strictly serialized and cannot double-book the same slot.
3. **Daily backups (Phase 5):** create an online consistent snapshot using SQLite's `VACUUM INTO` (or online backup API) and upload daily to free cloud storage. Restoring means stopping the app and copying the backup file back into place.

## Consequences

- **One machine only for v1:** both `app/queue` and `app/voice` must run on the machine hosting the SQLite volume (matching `CLAUDE.md` section 5, where `app/voice` calls `app.queue.service` in-process).
- **Future migration cost:** supporting multiple shops or moving `app/voice` to a separate host with direct DB access later will require migrating to PostgreSQL (exporting data and updating the SQLAlchemy/Alembic connection and locking strategy). This is acceptable because v1 explicitly excludes multiple shops.
- **ORM and migrations deferred:** the choice of ORM/query layer (e.g., SQLAlchemy/SQLModel) and migration tool (Alembic) is left to the M1 schema prompt.
