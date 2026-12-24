# Documentation

Project design, architecture decisions, data model, and API contract for the Barber AI Receptionist backend.

## Contents

- **Architecture Decision Records**: [adr/README.md](adr/README.md)
  - [ADR-001: Phone line (proposed, paused)](adr/001-phone-line.md)
  - [ADR-002: Speech (Koyal, Google Cloud TTS)](adr/002-speech.md)
  - [ADR-003: LLM (Gemini free tier)](adr/003-llm.md)
  - [ADR-004: Database (SQLite)](adr/004-database.md)
- **Data Model**: [data-model.md](data-model.md) — tables, columns, constraints, indexes, queue state machine, ER diagram, and personal data retention.
- **API Contract**: [api/openapi.yaml](api/openapi.yaml) — OpenAPI 3.1 specification for all Queue, Barber, Shop Settings, and Health endpoints.
- **Conversation design**: [conversation-design.md](conversation-design.md) — tone, rules, tool contract, fixed replies, and 21 Malayalam sample dialogues (the M3 eval source).
- **Spikes**:
  - [LLM tool calling from Malayalam (Gemini free tier)](spikes/llm-gemini.md): evidence for ADR-003.
  - [Speech](spikes/speech.md): evidence for ADR-002.

> **Note:** Phase 1 documents not yet written (PRD, component architecture, risk register, and ADRs 005, 006) depend on discovery and spike results.
