# 0234 · Sanctions lists as versioned reference data, and deterministic name matching

- Status: accepted
- Date: 2026-12-02
- Implements: GLOBAL_PLAN §5.5 (lists, matching), Build Map row 181 (sanctions list provider)
- Extends: ADR 0004 (ports), 0006 and 0018 (reference data), CLAUDE.md hard rules 6, 10, 11

## Context

EximFlow screens every party against the official sanctions and denied-party lists from day 1.
The lists are free and published by governments in different formats, sizes and licences; they
change several times a week. The decision whether a name matches must be deterministic and
explainable (hard rule 6). OpenSanctions would be one feed, but its CC BY-NC licence needs an OEM
agreement for a SaaS (owner decision 6), so we read the publishers' own files.

## Decision

### 1. One port, one adapter per list

`app/clients/screening_lists/`: `ScreeningListSource` with `fetch()` (network, workers only) and a
pure `parse()` returning a `ListSnapshot` of `ListEntry`s (publisher id, type, names with kind and
strength, programmes, countries, birth dates, listing date). XML is parsed with `defusedxml` and
streamed; the Australian XLSX with openpyxl (read-only). Fixtures are synthetic files in each
publisher's verified structure (`tests/clients/screening_lists/fixtures/`); no test touches the
network and no real listed name is in the repository. A `fake` list (synthetic) serves development
and tests; the factory refuses it in production.

Verified on the publishers' sites on 2026-12-01/02 (file downloaded and inspected unless noted):

| Code | List | URL (GET, no login unless noted) | Format | Licence | Default |
|---|---|---|---|---|---|
| `us_csl` | US Consolidated Screening List (ITA; 12 lists incl. OFAC SDN, BIS Entity List) | `data.trade.gov/downloadable_consolidated_screening_list/v1/consolidated.json` (the bulk file needs no key; HEAD gives 404) | JSON `results[]` (`id`, `source`, `type`, `name`, `alt_names`, `programs`, `addresses`, `nationalities`, `dates_of_birth`, `start_date`…); edition = `search_performed_at` + `sources_used[].source_last_updated` | US public domain (ITA data catalogue) | on |
| `uk_sl` | UK Sanctions List (FCDO) — the only UK source since 28 Jan 2026 | `sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.xml` | XML `Designations/Designation` (`UniqueID`, `Names/Name/Name1..6`, `NameType` in varying case, `AliasStrength`, `NonLatinNames`, `RegimeName`, `IndividualEntityShip`); edition = `DateGenerated` | OGL v3.0 (gov.uk); **TODO(verify)** that it covers the downloads (the XSD carries a stricter notice) | on |
| `un_sc` | UN Security Council Consolidated List | `scsanctions.un.org/resources/xml/en/consolidated.xml` (302 to a one-hour signed link, followed, never stored) | XML `CONSOLIDATED_LIST@dateGenerated`, `INDIVIDUAL`/`ENTITY` (`REFERENCE_NUMBER`, `FIRST_NAME`..`FOURTH_NAME`, aliases with `QUALITY`, `NAME_ORIGINAL_SCRIPT`, `DELISTED_ON`) | UN terms of use: personal, non-commercial; **TODO(verify)** written permission | **off** |
| `eu_fsf` | EU Financial Sanctions Files 1.1 (DG FISMA) | `webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/content?token=…` — token from `SCREENING_EU_FSF_TOKEN` (the one on the data.europa.eu dataset page works without login; EU Login users get their own) | XML `export@generationDate,globalFileId` (ns `http://eu.europa.ec/fpi/fsd/export`), `sanctionEntity` with `nameAlias@wholeName,strong`, `subjectType@code`, `regulation@programme`, `citizenship`/`address@countryIso2Code` | Commission reuse notice (Decision 2011/833/EU, CC BY 4.0 per the legal notice) | on with a token |
| `ca_sema` | Consolidated Canadian Autonomous Sanctions List | `international.gc.ca/…/sanctions/sema-lmes.xml` | XML `data-set/record` with bilingual tags (`Country-Pays` = regime, `EntityOrShip-EntiteOuNavire`, `Aliases-Alias` free text…); no id and no edition inside: id = regime/schedule/item (**TODO(verify)** uniqueness; repeats get `#n`), edition = HTTP `Last-Modified` | Open Government Licence – Canada 2.0 (open.canada.ca record) | on |
| `au_dfat` | Australian Sanctions Consolidated List (DFAT) | `dfat.gov.au/sites/default/files/Australian_Sanctions_Consolidated_List.xlsx` (the old `regulation8_consolidated` names are gone or stale) | XLSX sheet `Consolidated List`, 19 columns; alias rows `1000a`, `1000aa` join their primary row; edition = the file's modified time | CC BY 4.0 (dfat.gov.au copyright page) | on |
| `ch_seco` | Swiss sanctions list (SECO) | `sesam.search.admin.ch/…/downloadXmlGesamtliste.xhtml?lang=en&action=downloadXmlGesamtlisteAction` | XML `swiss-sanctions-list@date`, `target` with `individual`/`entity`/`object`, `name@name-type,quality`, `name-part` with `spelling-variant`; de-listed targets stay in the file and are skipped | admin.ch terms: reproduction needs written consent; **TODO(verify)** SECO's permission | **off** |

`SCREENING_LISTS` names the lists a deployment refreshes. UN and SECO are built and tested but off
by default until their publishers confirm reuse in a commercial product (ADR 0018: when unsure,
the safer option). UN designations also reach us through the UK, EU, Canadian and Australian
lists, which implement them. Japan's METI End User List belongs to export controls (G2).

### 2. Global tables, versioned, maintained by the ingestion job

`screening_list_versions` (one row per edition whose content changed: label, published time,
content hash, entry and name counts, `current`/`superseded`), `screening_list_entries` and
`screening_list_names` (each name normalised, its index keys, GIN on the keys and a trigram index).
No `tenant_id`: they hold only the publishers' lists. Unlike other reference tables they are not
loaded by migrations or the seed but by the beat job (`eximflow.screening.refresh_lists`, every six
hours). Privileges (lead review, 2026-12-02):

- The app role only reads them (`reference_table_sql`, as every global table).
- A NOLOGIN role, `eximflow_screening_lists`, holds SELECT, INSERT, UPDATE and DELETE on these
  three tables and nothing else (no tenant table, no BYPASSRLS). It is cluster-wide and
  provisioned with the other roles (`infra/postgres/init.sql`, `deploy/README.md`), like
  `eximflow_scheduler`; migration 0143 only grants it table privileges and fails with a clear
  message when the role is missing. The downgrade drops the tables and leaves the role, so other
  databases on the cluster are unaffected.
- The app role is a member `WITH INHERIT FALSE, SET TRUE` (PostgreSQL 16): it has none of these
  privileges until it runs `SET LOCAL ROLE eximflow_screening_lists`, which only the ingestion
  transaction does (`ScreeningListRepository.assume_writer`). The role ends with the transaction.
- Neither the owner credentials nor a writable global table reach request handlers.

Ingestion is idempotent and versioned: the content hash covers the parsed entries only, so a file
regenerated with the same entries and a new timestamp is the same version (only `last_checked_at`
moves). New content supersedes the current version, becomes current and the superseded entries are
purged in the same transaction (one ingestion per list at a time, advisory lock). Results keep a
copy of what matched (ADR 0235), so purging never loses evidence. One list failing (network,
format) is logged and never stops the others; a `ListFormatError` means the publisher changed the
format and a person must look.

### 3. Normalisation (`app/services/screening/names.py`)

NFKC, transliteration to ASCII with `anyascii` (0.3.3, ISC; Cyrillic, Greek, Arabic, Han…), case
folding; `&` reads as "and", apostrophes join, other punctuation separates; runs of single letters
join (A.B.C. → abc, S.A. → sa); legal forms are removed anywhere (single tokens and phrases such as
"public joint stock company", "S.A. de C.V.", "Sp. z o.o.") and particles (the, of, al, de, van…),
never leaving a name empty. Generic business words (trading, international, group, bank…) stay but
weigh 0.25. Index keys are the distinctive tokens and their consonant skeletons (`~mhmd`).

### 4. Matching (`app/services/screening/matcher.py`)

- **Exact (1.0)**: the same tokens in any order, or the same once spaces are removed.
- Two adjacent tokens that the other name writes as one word are joined first ("Petro Trade"
  inside "Petrotrade Kolvex Holdings").
- Otherwise tokens pair one to one with their best partner: equal; Jaro-Winkler ≥ 0.90 for tokens
  of 4+ letters; or the same consonant skeleton with Jaro-Winkler ≥ 0.80 (0.92). Shorter tokens
  and numbers pair only when equal.
- **Dice** over weights, and **containment** (0.90 × coverage) when at least two distinctive
  tokens pair and one name lies inside the other. Score = the larger.
- Strong ≥ 0.92, possible ≥ 0.85; below, no match. Weak ("low quality") aliases count only when
  exact — publishers say they are too broad to screen on their own.
- Country and date of birth are shown, never used to suppress a match: sanctioned parties trade
  through third countries.

Candidates come from the index (key overlap, equal joined form, or trigram similarity ≥ 0.5), at
most `SCREENING_CANDIDATE_LIMIT` per name; the matcher scores each. Tests cover transliteration,
word order, punctuation, company suffixes and false-positive guards (shared generic words, same
surname with another given name, different businesses sharing a first word).

### 5. Decisions on a match: the safe default

GLOBAL_PLAN §5.5 said a hit holds the record "until an owner or finance person clears or confirms
the hit with a reason". "Confirms" was ambiguous: read literally, confirming that a party *is* a
listed party would release the hold. The lead resolved it on the safe side (2026-12-02), in line
with owner decisions 5 (whom we refuse) and 6 (screening data): screening never decides a trade
by itself, and a confirmed match never releases one by itself. There are three decisions:

| Decision | Meaning | Who | Needs | Hold |
|---|---|---|---|---|
| `cleared` | A false positive: not the listed party | owner or finance (`screening:decide`) | a reason (10+ characters) | released |
| `confirmed` | A true match | owner or finance (`screening:decide`) | a reason | **stays**: order confirmation and document and invoice finalisation keep answering 409 `screening_unresolved`, and the problem says the match is confirmed |
| `authorised` | A true match, but this trade is permitted: a licence, a general licence, goods outside the measures' scope | owners only (`screening:authorise`; finance and admins 403 `authorise_owner_only`) | a reason and a non-empty `authorisation_reference` (else 422 `authorisation_reference_required`) | released for that party |

Nothing is cancelled, rejected or reported to an authority automatically; a confirmed match
simply keeps the records held until an owner authorises or a person changes the decision. Every
decision is audited on the party with its field changes and emits `screening_match.decided`.
Decisions are carried to the next screening while the party's names and the listed entry are
unchanged (ADR 0235 §4), the authorisation reference included. A CHECK keeps an authorised match
from having no reference.

### 6. Public interface for sign-up screening

`NameScreener.on(session).screen_names(names)` (`app/services/screening/engine.py`) needs no
tenant and stores nothing; it returns the list versions checked and every hit. `result.screened`
is False when no list is loaded (not the same as clear). Sign-up screening (Build Map row 207,
B3B) uses it next to its sanctioned-jurisdiction data.

## Consequences

- Adding a list is an adapter, a fixture, a code in the CHECK lists and a row above.
- No model is called anywhere in screening. An AI explanation of a match may come later behind
  its own switch; it would never decide.
- CJK names match when the list carries the same romanisation (anyascii joins syllables); lists
  carry Latin names for nearly every entry.
- The UK, UN, Canadian and Swiss licence items stay open for the owner (UNVERIFIED in the plan).
