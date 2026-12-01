"""Deterministic validators (CLAUDE.md hard rule 6): pure, typed functions that run before any
model. Each returns `app.validators.result.Result` with the normalised value and issues whose
messages come from `app.core.copy`. No database, no network, no vendor SDKs."""
