# Architecture Decision Records

Decisions governing the Barber AI Receptionist backend.

| ADR | Topic | Status | Decision |
| --- | --- | --- | --- |
| [001](001-phone-line.md) | Phone line | Proposed, paused | Online number (Vobiz); not tested, pending cost approval and caller ID test |
| [002](002-speech.md) | STT / TTS | **Accepted** | Koyal STT (local) + Google Cloud TTS `ml-IN-Chirp3-HD-Kore` (Koyal accuracy check pending) |
| [003](003-llm.md) | LLM | **Accepted** | Gemini API free tier, `gemini-3.5-flash-lite` (latency risk tracked in M3/M4) |
| [004](004-database.md) | Database | **Accepted** | SQLite (single file, WAL mode, `BEGIN IMMEDIATE`) |
| 005 | Hosting | Not decided | Small shop computer vs cloud + shop box |
| 006 | Call recording and consent | Not decided | Recording scope, retention, and caller notice |
