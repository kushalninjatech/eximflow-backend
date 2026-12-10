# 0713 · India's certificates of origin: forms as pack data, with their layouts

- Status: accepted
- Date: 2026-12-10
- Extends: ADR 0359 (origin certificates), 0127 (verification register), 0287 (FTA origin
  worksheets); hard rule 9; TICKET_STANDARD §10
- Screens: DOC-14 (certificate of origin drawer) · Build Map: BM-104 · Tickets: #645 (this),
  #685 (statements on origin), #686 (draft print and criteria per line)

## Context

ADR 0359 lets a pack list the certificate-of-origin forms its exporters may apply for, but no
pack listed any: for India `GET /shipments/{id}/origin-forms` was empty and any typed form name
was accepted. Indian exporters compare us with Expodite, which offers the preferential
certificates per destination. Printing a form's draft (#686) needs more than a code and a name:
the form's numbered boxes, the origin criteria it accepts and the exporter's declaration.

## Decision

1. **The core gains a generic layout** (`app/packs/origin.py`, no country's content):
   `FormBox(no, label, key)` with `key` one of the fixed `ORIGIN_BOX_KEYS` (or `None`: printed
   empty, filled by hand or by the issuer), and `OriginFormSpec` gains `boxes`, `criteria`
   (codes of at most 10 characters, the width of a certificate line's criterion),
   `criterion_for_rule` (origin engine rule -> criterion code, only where the agreement says so),
   `declaration` (verbatim), `self_certified`, `sources` and `verify`. All default to empty, so
   older specs and providers are unchanged. Validation: unique box numbers, known keys, mapped
   criteria among the form's criteria, and a source behind any boxes or criteria. The read model
   adds `criteria` and `self_certified`; nothing else in the API changes.
2. **India registers its forms** (`app/packs/in_/origin_forms.py`): `IN-NONPREF` for every
   destination, then the preferential forms in force on today's date in India (Asia/Kolkata:
   the agreements' dates are Indian dates) for that destination,
   in this order: bilateral agreements (`IN-AE-CEPA`, `IN-AU-ECTA`, `IN-GB-CETA`,
   `IN-EFTA-TEPA`, `IN-JP-CEPA`, `IN-KR-CEPA`), regional agreements (`FORM-AI` under
   `ASEAN-IN-TIG`, then `SAFTA`), `APTA`, and GSP `FORM-A` last. So Korea lists India-Korea CEPA
   before APTA, Bangladesh SAFTA before APTA, Japan the CEPA before GSP.
3. **Codes.** Agreement codes `IN-AE-CEPA`, `IN-AU-ECTA`, `IN-GB-CETA`, `IN-EFTA-TEPA`,
   `ASEAN-IN-TIG`, `SAFTA`, `APTA`, `IN-JP-CEPA`, `IN-KR-CEPA`, `GSP`; form codes equal the
   agreement code except `FORM-AI` and `FORM-A`. #153 names its rules-of-origin files with the
   same codes so a worksheet finds the form's `criterion_for_rule`.
4. **In force only.** Each destination has an entry-into-force date (and an end where the source
   gives one: Form A for the UK ends 14 July 2028, when India leaves the DCTS). India-UK CETA is
   offered from 15 July 2026.
5. **Sourced, unverified.** Every form cites official URLs with the read date, is
   `verified=False`, and has a register entry `IN-COO-<agreement>` (non-preferential:
   `IN-COO-NONPREF`) anchored to the form's constant. A customs broker verifies; nobody else
   flips `verified`.

## Choices where the sources didn't fit the contract

- **One key per box.** Boxes that combine item number, marks, packages, description and HS code
  carry `packages_description`; #686 prints the lines' columns in that box.
- **Boxes with no key** print empty: the India-UK certificate's signatory (1), IEC reference
  (5), non-alteration (8), roll-up (9) and single/multiple shipment (10). Keys that would cover
  them, and the Form AI "Exhibition" tick: `signatory`, `exporter_reference`, `non_alteration`,
  `shipment_period`, `exhibition`. Not added: the key list is fixed by #645.
- **Criteria longer than 10 characters aren't listed**: Form AI's "RVC [ ]% + CTSH", India-Korea
  "CTSH + RVC 35%", India-Australia "CTSH + QVC 35 Build-up" / "CTSH + QVC 45 Build-down". Their
  `verify` notes say so. Codes followed by a percentage (SAFTA and APTA "B", "C"; Form A "W"
  with an HS heading) are listed by their letter.
- **Rule mappings** only where the form's notes say so: every non-WO rule is "PSR" on the UAE,
  UK and EFTA forms and "B" on the India-Japan form; India-Korea maps WO, CC, CTH, CTSH to
  themselves; elsewhere only wholly obtained maps.
- **EFTA**: the first four fields of Appendix 2.A.3 print without numbers; they're numbered 1-4
  by position (the overleaf notes call the exporter field "box 1").
- **Pakistan under SAFTA** stays listed: no official suspension of SAFTA was found; India's
  import prohibition (DGFT Notification 06/2025-26) is noted in the form's `verify`.

## Not loaded

- Self-declared certificates and origin declarations (India-UK Annex 3B, EFTA Attachment 2) and
  REX statements on origin: #685.
- GSP Form A for donors that don't accept it from India (EU, Switzerland, Norway use REX; the US
  ended India's GSP in 2019; the EAEU and Canada don't list India) or whose acceptance couldn't
  be read on an official source (Australia accepts it but doesn't require it; Turkey; New
  Zealand).
- The non-preferential certificate's box layout: the DGFT platform (coo.dgft.gov.in) didn't
  answer automated reads.
- India's other agreements (Malaysia CECA, Singapore CECA, India-Sri Lanka FTA, India-Mauritius
  CECPA, India-Oman CEPA, India-New Zealand FTA, GSTP, Chile and Mercosur PTAs): out of scope.

## Consequences

- With India's forms listed, a certificate in an Indian workspace whose form isn't listed for the
  pair is 422 `form_unknown` (ADR 0359's rule, now active for India).
- #686 prints each form's draft from `boxes`, and prefills a line's criterion through
  `criterion_for_rule` from a confirmed worksheet; #685 adds self-certified forms
  (`self_certified=True`) and REX placeholders in `declaration`.
