# Architecture Decision Records

Decisions governing the Barber AI Receptionist backend.

| ADR | Topic | Status | Decision |
| --- | --- | --- | --- |
| 001 | Phone line | Not decided | Pending 4G modem + Asterisk VoLTE spike |
| 002 | STT / TTS | Not decided | Pending speech spike (AI4Bharat vs Sarvam) |
| 003 | LLM | Not decided | Pending LLM tool-calling spike (Ollama vs free API tier) |
| [004](004-database.md) | Database | **Accepted** | SQLite (single file, WAL mode, `BEGIN IMMEDIATE`) |
| 005 | Hosting | Not decided | Small shop computer vs cloud + shop box |
| 006 | Call recording and consent | Not decided | Recording scope, retention, and caller notice |
