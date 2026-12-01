# 0107 · Contacts import kind: linking rows to existing parties

- Status: accepted
- Date: 2026-12-01
- Extends: ADR 0037 (imports), 0106 (wizard), 0074 (archived records are read-only)

## Context

IMX-02 lists contacts among the master-data kinds of C0. A contact belongs to a party, and a
spreadsheet names the party by company name or tax ID, never by our id. A wrong link sends a
person's messages to the wrong company, so the link must be exact or refused.

## Decision

1. **Kind `contacts`.** Fields: company name (`legal_name`), tax ID (`tax_id`), country
   (`country`, only to tell parties apart), contact person (`contact_name`, required), job title
   (`title`), email, phone, WhatsApp, primary contact (`is_primary`, yes/no) and notes. The mapping
   needs the contact person and at least one of company name or tax ID.
2. **Link resolution is deterministic, never fuzzy**, over the workspace's parties (one read per
   validation or confirm):
   - a tax ID matches a party holding that id (normalised as the packs do); it wins over the name;
   - else the company name matches a party's legal or short name exactly (case and spacing
     ignored), then the legal name with legal forms and punctuation removed ("Rhein Chemie GmbH"
     = "Rhein Chemie");
   - a country narrows the candidates.
   No candidate is `party_not_found`, several are `party_ambiguous` (add the tax ID or the
   country), a match only among archived parties is `party_archived` (restore it first). Each is
   a row error on the field that named the party.
3. **Values.** Phones and WhatsApp numbers are parsed to E.164 with the party's country as the
   default region; at least one of email, phone or WhatsApp is required (`contact_unreachable`).
   `is_primary` yes makes the contact the party's primary one (`PartyService.add_contact` clears
   the previous primary, so the last such row wins); blank means no.
4. **Duplicates** (reported, never merged, like ADR 0037): a live contact of the same party with
   the same email (case-insensitive) or the same phone/WhatsApp number, or an earlier row of the
   file that would create one.
5. **Created through `PartyService.add_contact`**, so audit and events match manual entry, and a
   party archived between validation and confirm makes the row `invalid` (`not_created`).
6. **AI mapping covers parties and products only.** The `import_column_mapping` prompt (v1)
   lists those fields; contacts are mapped by synonyms (multilingual, plus "Name", "Designation",
   "Primary contact"...) and by hand. A prompt version that covers contacts comes with the other
   kinds (price lists, open balances; Build 3), with its evals.

## Consequences

- A sheet whose company names differ from ours only by spelling links nothing; the person fixes
  the name (or adds the tax ID) in the row, which is the intended safety margin.
- The same email under two different parties is not flagged here (it is not a duplicate of a
  contact of that party); intake keeps matching senders to the first party it finds.
