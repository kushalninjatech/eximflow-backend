# 0018 · Licensing posture for reference data

- Status: accepted
- Date: 2026-12-01

## Context

The reference data comes from open but differently licensed sources (details in `docs/reference/DATA_SOURCES.md`). Some are clear (GeoNames CC BY 4.0, US-government-free or CC0 material). Some are unclear: UNECE's UN/LOCODE site says both "personal, non-commercial use" and "all UN/CEFACT standards are free to use under CC BY 4.0"; ISO says its codes are free to use but reproduction needs permission; SIX publishes ISO 4217 free of charge with no licence. Some descriptive texts are clearly copyrighted: the WCO owns the HS nomenclature text, the ICC owns the Incoterms rules text, ISO 6346 is a paid standard.

## Decision

When unsure, take the option that is safer for the company:

1. **Codes and bare facts are kept as published** (country and currency codes, minor units, UN/LOCODE codes, names and function classifiers, Rec 20/21 codes and names, HS code numbers and hierarchy, IMDG class numbers). These are factual identifiers that trade documents must use verbatim.
2. **Descriptive text from copyrighted sources is never copied.** HS section/chapter/heading descriptions, Incoterms risk/cost summaries, ISO 6346 type descriptions and IMDG class descriptions are short paraphrases written for EximFlow (HS headings were drafted from UN Comtrade's HS 2022 labels and checked to differ from the source wording). They are labels for search and display, not legal text; the UI links to the official source when a user needs the authoritative wording.
3. **Attribution is shipped.** GeoNames (CC BY 4.0) and UNECE are credited in `DATA_SOURCES.md`; the client apps must show the same credits on an "About / data sources" screen.
4. **Unclear terms are flagged, not ignored.** `TODO(verify)`: written confirmation from UNECE that commercial redistribution of UN/LOCODE (via our API) is allowed, and from ISO/SIX for the country and currency lists, before general availability. If either is refused, the public endpoints get auth (ADR 0017 §5) so the data is used only inside the product.
5. **Every file has provenance**: source, edition/date, licence and transformations, in `DATA_SOURCES.md`; derived coordinates carry a `coordinates_source` per row.

## Consequences

- Adding a source requires a `DATA_SOURCES.md` entry before the data is merged.
- Paraphrased descriptions may lose nuance; classification decisions are still made by people or the rule engine, never from these labels alone.
