# Lessons: packs

- **Never assert the exact set of a pack's facts, keys, parameters, notes, treatments or declarations**: assert yours are present (`>=`). Why: later tickets add more and exact asserts break them.
- **If `tests/packs/test_coverage.py` EXPECTED or `pack_baseline.py` ROW_FLOOR fails only because your pack got deeper, don't stop or edit them: report the new values in the PR.** Why: the orchestrator updates floors centrally.
- **Only a qualified person marks a regulatory fact verified** (ADR 0250 §9); cite source + date read. Why: a "false Deep" shipped in #21.
- **Nothing jurisdiction-specific in the core.** Why: hard rule 9; it belongs in `app/packs/<iso2>/`.
