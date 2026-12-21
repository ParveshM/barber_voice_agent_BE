# Data Model

Relational schema for the Barber AI Receptionist SQLite database ([ADR-004](adr/004-database.md)), owned exclusively by `app/queue`.

## Conventions

- **Primary keys:** integer primary keys (`INTEGER PRIMARY KEY`).
- **Timestamps:** stored in UTC as ISO-8601 text or UTC datetime (`TIMESTAMP` in SQLite). "Today", opening hours, and lunch breaks are evaluated in `shop_settings.timezone` (default `Asia/Kolkata`).
- **Money:** integer whole rupees (`price_inr`).
- **Durations:** integer minutes (`duration_minutes`, `late_grace_minutes`).
- **Phone numbers:** E.164 format (`+91XXXXXXXXXX`), sourced from telephony caller ID or barber input—never from LLM speech extraction.
- **Append-only / soft-deactivation:** rows in `queue_entries` are never deleted (only `state` changes). Rows in `barbers` and `services` are never hard-deleted either; they use an `active` flag so historical `queue_entries` keep valid references. Only `call_logs` rows are deleted after 30 days.
- **Write transactions:** all writes run inside `BEGIN IMMEDIATE` transactions so the barber app and voice agent cannot double-book a slot.

---

## Entity Relationship Diagram

```mermaid
erDiagram
    SHOP_SETTINGS {
        int id PK
        text timezone
        text open_time
        text close_time
        text lunch_start
        text lunch_end
        int weekly_off_day
        int late_grace_minutes
        int max_booking_days_ahead
        datetime updated_at
    }

    BARBER_LEAVES {
        int id PK
        int barber_id FK
        date leave_date
        text reason
        datetime created_at
    }

    BARBERS {
        int id PK
        text name
        text status
        bool active
        datetime created_at
        datetime updated_at
    }

    SERVICES {
        int id PK
        text name
        int duration_minutes
        int price_inr
        bool active
        datetime created_at
        datetime updated_at
    }

    CUSTOMERS {
        int id PK
        text phone UK
        text name
        int usual_barber_id FK
        datetime created_at
        datetime updated_at
    }

    QUEUE_ENTRIES {
        int id PK
        int customer_id FK
        int barber_id FK
        int service_id FK
        text type
        datetime booked_time
        int duration_minutes
        int price_inr
        text state
        datetime created_at
        datetime started_at
        datetime finished_at
    }

    CALLBACKS {
        int id PK
        int customer_id FK
        text reason
        bool resolved
        datetime created_at
        datetime resolved_at
    }

    CALL_LOGS {
        int id PK
        text call_id UK
        text caller_number
        text transcript
        text tools_used
        text step_delays_json
        text outcome
        datetime created_at
    }

    BARBERS ||--o{ CUSTOMERS : "usual barber"
    BARBERS ||--o{ BARBER_LEAVES : "is away on"
    CUSTOMERS ||--o{ QUEUE_ENTRIES : "places"
    BARBERS ||--o{ QUEUE_ENTRIES : "serves"
    SERVICES ||--o{ QUEUE_ENTRIES : "requested for"
    CUSTOMERS ||--o{ CALLBACKS : "requests"
```

---

## Tables

### 1. `shop_settings` (Single-Row Dynamic Settings)

Holds mutable shop-wide configuration so opening hours, lunch breaks, weekly off day, and late grace period can be updated via the API at runtime without restarting the server.

**Who writes it:** Barber app via `PATCH /shop/settings` (and initial seed/bootstrap on first run).

| Column | Type | Nullable | Default | Notes |
| --- | --- | --- | --- | --- |
| `id` | `INTEGER` | NOT NULL | `1` | Primary key; `CHECK (id = 1)` enforces a single row |
| `timezone` | `TEXT` | NOT NULL | `'Asia/Kolkata'` | IANA timezone name used for "today" and slot calculation |
| `open_time` | `TEXT` | NOT NULL | — | Daily opening time in shop timezone (`HH:MM`, 24-hour) |
| `close_time` | `TEXT` | NOT NULL | — | Daily closing time in shop timezone (`HH:MM`, 24-hour) |
| `lunch_start` | `TEXT` | NULL | `NULL` | Optional lunch break start (`HH:MM`); null disables lunch break |
| `lunch_end` | `TEXT` | NULL | `NULL` | Optional lunch break end (`HH:MM`); must be paired with `lunch_start` |
| `weekly_off_day` | `INTEGER` | NULL | `NULL` | Optional ISO-style weekday `0` (Monday) – `6` (Sunday); null means open all week |
| `late_grace_minutes` | `INTEGER` | NOT NULL | `15` | Minutes after `booked_time` before a waiting booking may be marked `no_show` |
| `max_booking_days_ahead` | `INTEGER` | NOT NULL | `7` | Bookings may fall on today up to today + this many days (`0` = today only). Added in migration `0002` |
| `updated_at` | `DATETIME` | NOT NULL | UTC now | Updated on every `PATCH /shop/settings` |

**Constraints & Indexes:**
- `PRIMARY KEY (id)`
- `CHECK (id = 1)`
- `CHECK ((lunch_start IS NULL AND lunch_end IS NULL) OR (lunch_start IS NOT NULL AND lunch_end IS NOT NULL AND lunch_start < lunch_end))`
- `CHECK (weekly_off_day IS NULL OR (weekly_off_day BETWEEN 0 AND 6))`
- `CHECK (late_grace_minutes >= 0)`
- `CHECK (max_booking_days_ahead BETWEEN 0 AND 30)`
- `CHECK (open_time < close_time)`

**Dynamic update rule:** Changes to `shop_settings` take effect immediately for subsequent status checks, slot finding, wait-time calculations, and no-show checks. Existing `queue_entries` are not retroactively cancelled if hours or grace periods change mid-day.

---

### 2. `barbers`

Represents the shop's barbers, their live availability status, and whether they are currently active.

**Who writes it:** Barber app via `POST /barbers`, `PATCH /barbers/{id}`, and `PATCH /barbers/{id}/status`.

| Column | Type | Nullable | Default | Notes |
| --- | --- | --- | --- | --- |
| `id` | `INTEGER` | NOT NULL | auto | Primary key |
| `name` | `TEXT` | NOT NULL | — | Display name (unique among active barbers) |
| `status` | `TEXT` | NOT NULL | `'open'` | One of `'open'`, `'break'`, `'off'` |
| `active` | `BOOLEAN` | NOT NULL | `1` | `0` hides deactivated barbers from new bookings without breaking history |
| `created_at` | `DATETIME` | NOT NULL | UTC now | Creation timestamp |
| `updated_at` | `DATETIME` | NOT NULL | UTC now | Last update timestamp |

**Constraints & Indexes:**
- `PRIMARY KEY (id)`
- `CHECK (status IN ('open', 'break', 'off'))`
- `CHECK (active IN (0, 1))`
- Index: `ix_barbers_active` on `(active)`
- Partial unique index: `uq_barbers_active_name` on `(LOWER(name)) WHERE active = 1`

`status` is today's live status. It only affects today: a barber who is `off` today can
still be booked for a later day. Days away are recorded in `barber_leaves`.

---

### 2a. `barber_leaves`

One shop-local day a barber is away (added in migration `0002`). Bookings and free slots
for that barber on that day are refused (`barber_on_leave`); "anyone" bookings use the
other barbers. Leave is configuration, not queue history, so removing a leave day deletes
the row.

**Who writes it:** Barber app via `POST /barbers/{id}/leave` and
`DELETE /barbers/{id}/leave/{date}`.

| Column | Type | Nullable | Default | Notes |
| --- | --- | --- | --- | --- |
| `id` | `INTEGER` | NOT NULL | auto | Primary key |
| `barber_id` | `INTEGER` | NOT NULL | — | FK → `barbers.id` (`ON DELETE RESTRICT`) |
| `leave_date` | `DATE` | NOT NULL | — | Shop-local date (`YYYY-MM-DD`) |
| `reason` | `TEXT` | NULL | `NULL` | Optional, at most 80 characters; never shown to callers |
| `created_at` | `DATETIME` | NOT NULL | UTC now | Creation timestamp |

**Constraints & Indexes:**
- `PRIMARY KEY (id)`
- `UNIQUE (barber_id, leave_date)` (`uq_barber_leaves_barber_date`)
- Index: `ix_barber_leaves_date` on `(leave_date)`

Adding a leave day does not cancel existing bookings; the API returns them as
`affected_bookings` so the barber can call those customers.

---

### 3. `services`

Catalog of services offered by the shop with duration and price.

**Who writes it:** Barber app via `POST /services` and `PATCH /services/{id}`.

| Column | Type | Nullable | Default | Notes |
| --- | --- | --- | --- | --- |
| `id` | `INTEGER` | NOT NULL | auto | Primary key |
| `name` | `TEXT` | NOT NULL | — | Service name (e.g. `'Haircut'`, `'Beard Trim'`) |
| `duration_minutes` | `INTEGER` | NOT NULL | — | Expected service duration in minutes (`> 0`) |
| `price_inr` | `INTEGER` | NOT NULL | — | Price in whole Indian Rupees (`>= 0`) |
| `active` | `BOOLEAN` | NOT NULL | `1` | `0` disables the service for new bookings while keeping historical integrity |
| `created_at` | `DATETIME` | NOT NULL | UTC now | Creation timestamp |
| `updated_at` | `DATETIME` | NOT NULL | UTC now | Last update timestamp |

**Constraints & Indexes:**
- `PRIMARY KEY (id)`
- `CHECK (duration_minutes > 0)`
- `CHECK (price_inr >= 0)`
- `CHECK (active IN (0, 1))`
- Index: `ix_services_active` on `(active)`
- Partial unique index: `uq_services_active_name` on `(LOWER(name)) WHERE active = 1`

---

### 4. `customers`

Known callers and walk-in customers keyed by phone number when available.

**Who writes it:** `app.queue.service` (triggered by the voice agent on incoming calls with caller ID, or by the barber app when adding a walk-in with a phone number).

| Column | Type | Nullable | Default | Notes |
| --- | --- | --- | --- | --- |
| `id` | `INTEGER` | NOT NULL | auto | Primary key |
| `phone` | `TEXT` | NULL | `NULL` | E.164 phone number (`+91XXXXXXXXXX`); nullable only for anonymous walk-ins |
| `name` | `TEXT` | NULL | `NULL` | Customer name if known |
| `usual_barber_id` | `INTEGER` | NULL | `NULL` | FK → `barbers.id`; preferred barber for returning callers |
| `created_at` | `DATETIME` | NOT NULL | UTC now | Creation timestamp |
| `updated_at` | `DATETIME` | NOT NULL | UTC now | Last update timestamp |

**Constraints & Indexes:**
- `PRIMARY KEY (id)`
- `FOREIGN KEY (usual_barber_id) REFERENCES barbers(id) ON DELETE SET NULL`
- Unique index: `uq_customers_phone` on `(phone) WHERE phone IS NOT NULL`

---

### 5. `queue_entries`

Every booking (today or up to `max_booking_days_ahead` days ahead) and walk-in in the shop queue. Today's queue, wait times, shop status and next-customer only use entries for today; later bookings wait for their day. Append-only: rows are never deleted; lifecycle changes update `state` and timestamps.

**Who writes it:** `app.queue.service` (invoked by both the voice agent tools and the barber app REST routes).

| Column | Type | Nullable | Default | Notes |
| --- | --- | --- | --- | --- |
| `id` | `INTEGER` | NOT NULL | auto | Primary key |
| `customer_id` | `INTEGER` | NOT NULL | — | FK → `customers.id` |
| `barber_id` | `INTEGER` | NULL | `NULL` | FK → `barbers.id`; `NULL` means `"anyone"` until a barber starts the entry |
| `service_id` | `INTEGER` | NOT NULL | — | FK → `services.id` |
| `type` | `TEXT` | NOT NULL | — | `'booked'` or `'walk_in'` |
| `booked_time` | `DATETIME` | NULL | `NULL` | UTC timestamp of booked slot (required when `type = 'booked'`, its shop-local date must be between today and today + `max_booking_days_ahead`; `NULL` for `walk_in`) |
| `duration_minutes` | `INTEGER` | NOT NULL | — | Snapshotted from `services.duration_minutes` at creation time so later service edits don't alter existing entries |
| `price_inr` | `INTEGER` | NOT NULL | — | Snapshotted from `services.price_inr` at creation time |
| `state` | `TEXT` | NOT NULL | `'waiting'` | `'waiting'`, `'in_progress'`, `'done'`, `'cancelled'`, `'no_show'` |
| `created_at` | `DATETIME` | NOT NULL | UTC now | When the booking or walk-in was created |
| `started_at` | `DATETIME` | NULL | `NULL` | UTC timestamp when state moved to `in_progress` |
| `finished_at` | `DATETIME` | NULL | `NULL` | UTC timestamp when state moved to `done`, `cancelled`, or `no_show` |

**Constraints & Indexes:**
- `PRIMARY KEY (id)`
- `FOREIGN KEY (customer_id) REFERENCES customers(id) ON DELETE RESTRICT`
- `FOREIGN KEY (barber_id) REFERENCES barbers(id) ON DELETE RESTRICT`
- `FOREIGN KEY (service_id) REFERENCES services(id) ON DELETE RESTRICT`
- `CHECK (type IN ('booked', 'walk_in'))`
- `CHECK (state IN ('waiting', 'in_progress', 'done', 'cancelled', 'no_show'))`
- `CHECK ((type = 'booked' AND booked_time IS NOT NULL) OR (type = 'walk_in' AND booked_time IS NULL))`
- `CHECK (duration_minutes > 0)`
- `CHECK (price_inr >= 0)`
- Index: `ix_queue_entries_state_created` on `(state, created_at)`
- Index: `ix_queue_entries_barber_state` on `(barber_id, state, booked_time)`
- Index: `ix_queue_entries_customer_state` on `(customer_id, state)`

**Duplicate-booking rule:** Before inserting a `booked` entry, `app.queue.service` checks inside `BEGIN IMMEDIATE` for an existing active (`state IN ('waiting', 'in_progress')`) booking for the same `customer_id` and `barber_id` (including `barber_id IS NULL`) on the same shop-local day as the new booking, and returns the existing record instead of creating a duplicate.

---

### 6. `callbacks`

Callers who requested to speak with the barber, or calls where the AI fell back to a human callback.

**Who writes it:** Voice agent tools / fallback handler (creates callbacks) and the barber app (`POST /callbacks`, `POST /callbacks/{id}/resolve`).

| Column | Type | Nullable | Default | Notes |
| --- | --- | --- | --- | --- |
| `id` | `INTEGER` | NOT NULL | auto | Primary key |
| `customer_id` | `INTEGER` | NOT NULL | — | FK → `customers.id` |
| `reason` | `TEXT` | NOT NULL | — | Short reason (e.g. `'asked_for_barber'`, `'ai_fallback'`, `'hidden_caller_id'`) |
| `resolved` | `BOOLEAN` | NOT NULL | `0` | `0` = needs callback, `1` = barber called back / resolved |
| `created_at` | `DATETIME` | NOT NULL | UTC now | Creation timestamp |
| `resolved_at` | `DATETIME` | NULL | `NULL` | UTC timestamp when marked resolved |

**Constraints & Indexes:**
- `PRIMARY KEY (id)`
- `FOREIGN KEY (customer_id) REFERENCES customers(id) ON DELETE RESTRICT`
- `CHECK (resolved IN (0, 1))`
- Index: `ix_callbacks_resolved_created` on `(resolved, created_at)`

---

### 7. `call_logs` *(Created in M6)*

Audit and latency log for voice calls. Retained for 30 days (`CALL_LOG_RETENTION_DAYS`) and then purged.

**Who writes it:** Call pipeline / `app.queue.service` call-log writer at the end of each call (M6).

| Column | Type | Nullable | Default | Notes |
| --- | --- | --- | --- | --- |
| `id` | `INTEGER` | NOT NULL | auto | Primary key |
| `call_id` | `TEXT` | NOT NULL | — | Unique UUID/ID attached to every structured log line for the call |
| `caller_number` | `TEXT` | NULL | `NULL` | Caller ID in E.164 (or `NULL` if hidden) |
| `transcript` | `TEXT` | NOT NULL | `''` | Redacted/stored call transcript |
| `tools_used` | `TEXT` | NOT NULL | `'[]'` | JSON array of tool names invoked |
| `step_delays_json` | `TEXT` | NOT NULL | `'{}'` | JSON object of per-turn STT / LLM / TTS latency in ms |
| `outcome` | `TEXT` | NOT NULL | — | Terminal outcome (`'booked'`, `'cancelled'`, `'answered'`, `'callback'`, `'error'`) |
| `created_at` | `DATETIME` | NOT NULL | UTC now | Call start/log timestamp |

**Constraints & Indexes:**
- `PRIMARY KEY (id)`
- Unique index: `uq_call_logs_call_id` on `(call_id)`
- Index: `ix_call_logs_created_at` on `(created_at)` (supports 30-day retention cleanup)

---

## Queue Entry State Diagram

```mermaid
stateDiagram-v2
    [*] --> waiting : POST /queue/bookings or POST /queue/walk-ins
    waiting --> in_progress : POST /queue/next (barber starts customer)
    waiting --> cancelled : POST /queue/bookings/{id}/cancel
    waiting --> no_show : Grace period elapsed or POST /queue/bookings/{id}/no-show
    in_progress --> no_show : POST /queue/bookings/{id}/no-show
    in_progress --> done : POST /queue/next (completes current) or mark done
```

- `waiting` → `in_progress`: Barber triggers `POST /queue/next` (sets `started_at`; assigns `barber_id` if the entry was `"anyone"`).
- `waiting` → `cancelled`: Caller (via voice tool) or barber calls `POST /queue/bookings/{id}/cancel` (sets `finished_at`).
- `waiting` / `in_progress` → `no_show`: Queue rules mark a `booked` entry as `no_show` once `now > booked_time + shop_settings.late_grace_minutes` while its chair isn't busy, or the barber explicitly marks it via `POST /queue/bookings/{id}/no-show` (sets `finished_at`).
- `in_progress` → `done`: Barber moves to the next customer via `POST /queue/next` or finishes the active entry (sets `finished_at`).

---

## Personal Data & Retention

| Table & Column | Classification | Purpose | Retention & Protection |
| --- | --- | --- | --- |
| `customers.phone` | Personal data | Caller identification and duplicate-booking prevention | Kept while customer record is referenced; never logged outside `call_logs` and masked in HTTP access logs |
| `customers.name` | Personal data | Personalized greeting (`Should` story) and barber queue display | Kept while customer record is referenced |
| `call_logs.caller_number` | Personal data | Call audit and debugging | Deleted automatically after **30 days** (`CALL_LOG_RETENTION_DAYS`) |
| `call_logs.transcript` | Personal data | Quality review and eval creation (only with permission) | Deleted automatically after **30 days** (`CALL_LOG_RETENTION_DAYS`) |
