"""Intake of inbound email and WhatsApp messages (BUILD_PROMPT §8.1 steps 1-2).

Pure, deterministic building blocks (no I/O): `normalize` (provider payload to one shape),
`html_text` (HTML to plain text), `screening` (the security screen) and `references` (trade
references by regex). `app.services.intake_service` wires them to storage and the database.
"""
