# 0032 · Rule-pack engine, versioned rule packs and starter packs

- Status: accepted
- Date: 2026-12-01
- Relates to: BUILD_PROMPT §1.4 (Rule packs), §4 principle 4, §11.3, §16 M4; ADR 0003, ADR 0012

## Context

Required documents must come from rules, never from a model (CLAUDE.md rule 6), and changing a
shipment fact (destination, payment terms, Incoterm) must recompute them deterministically.
ADR 0003 says destination-side requirements come from the destination's pack. The country packs
merged in ADR 0012 (`app/packs/`) carry tax ids, tariff schedules and declarations, but no document
requirement rules.

## Decision

1. **Pure engine in `app/rules/`.** `required_documents(facts, packs)` takes `ShipmentFacts` and
   `PackSnapshot`s and returns `RequiredDocument`s with the rules that fired (pack, version, rule
   key, matched conditions in words), provider, stage, level, lead time, notes, citations and
   prerequisites. No DB, clock or network; import-linter forbids app layers and SDKs in `app.rules`.
   Ordering: topological (prerequisites first), ties by stage then code.
2. **Applicability.** A pack has a `jurisdiction`: `_global`, a country or a region (`EU` from the
   EU pack's member list, `GCC`, `ASEAN`, `USMCA`). `_global` rules always apply; a jurisdictional
   pack's `destination` rules apply when the destination is in it, `origin` rules when the origin is.
3. **Conditions** are a JSON object validated by `RuleConditions` (directions, origin/destination
   countries or regions, HS prefixes and inclusive prefix ranges such as `0904-0910`, product
   categories, flags any/none, packing materials, payment methods, Incoterms, modes, LC present,
   FTA preference claimed). Empty means "any". JSON instead of one column per condition so new
   conditions don't need migrations; the service validates before every write.
4. **Merging.** Several rules for one document merge: mandatory wins over conditional, the
   earliest stage and longest lead time win, notes and citations are unioned, and the provider
   comes from the best rule by (priority, destination pack, origin pack, global). Rules say
   `seller`/`buyer`; the engine resolves them by trade direction (`seller` = us on an export, the
   supplier on an import).
5. **Versioning.** `rule_packs` → `rule_pack_versions` (one draft at most; published versions are
   immutable, enforced by triggers on the versions, their rules and dependencies) →
   `doc_requirement_rules` + `document_dependencies`. `PUT` replaces the draft's content; publish
   freezes it and moves `published_version_no`. The engine only reads published versions.
6. **Starter packs as data** (`app/rules/starter/packs/*.yaml`: `_global`, `EU`, `GCC`, `KR`, `US`)
   with a source citation on every rule and a "verify with your broker" note. A workspace without
   rule packs of its own is previewed against the starters as shipped; `install-starter` copies
   them (published v1) so the workspace can edit them. No implicit writes on read paths.
7. **Suggestions** (`rule_suggestions`) carry the proposed `RuleSpec` and evidence. Accepting one
   adds the rule to the pack's draft (created from the published version if needed); publishing
   stays a separate human step. Proposed rules are never used.

## Consequences

- Starter content is reviewable data, not code; jurisdictional content can move into the country
  packs (`app/packs/<iso2>/`) later by having each `CountryPack` expose its rules as a `PackSnapshot`.
- The shipment module (M2) materialises `shipment_doc_requirements` by calling the same service.
