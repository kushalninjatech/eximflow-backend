"""Excel/CSV imports (BUILD_PROMPT §13). Pure building blocks: `tabular` (read the file),
`mapping` (deterministic header matching + merging the AI proposal), `values` (cell parsing),
`dedupe` (fuzzy name + tax id + email domain). `app.services.import_service` wires them up."""
