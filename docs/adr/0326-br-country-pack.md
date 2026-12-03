# 0326 · BR country pack: CNPJ (numeric and alphanumeric), CPF, RADAR, calendar, residency

- Status: accepted
- Date: 2026-12-03
- Ticket: #49 (epic #8, E07)
- Extends: ADR 0003 (country packs), 0078 (registrations), 0119 (tax-id assessment), 0127 (VERIFY
  register), 0230 (pack framework v2), 0300 (pack tiers)
- Screens: SET-11 (country packs), ONB-02 (company setup), PTY-03 (party tax ids)

## Context

Brazil fell back to `_global`, so a Brazilian company's CNPJ was accepted unchecked and its
Siscomex habilitação had nowhere to go. The owner made Brazil a Deep pack (2026-12-02). From July
2026 Receita Federal issues **alphanumeric CNPJs** to new registrations while numeric ones stay
valid, so a validator that only accepts digits would refuse real companies.

## Decision

1. **`app/packs/br/`** (`pack.py`, `tax_ids.py`, `facts.py`) holds the identity part of the pack;
   customs (DU-E, DUIMP), tax treatments and NF-e, incentives and retention are the other BR
   tickets. Registered in `app/packs/registry.py` (a separate import line, so parallel pack
   tickets do not all edit the one sorted import line).
2. **CNPJ** (`TaxIdHolder.BUSINESS`, on trade documents): 12 characters `[0-9A-Z]` then 2 numeric
   check digits; input is stripped of `.`, `/`, `-` and spaces and upper-cased. The check digits
   follow Receita's published rule (FAQ "Novo CNPJ alfanumérico", question 14; Serpro's worked
   tables): value = ASCII − 48, weights 2–9 from the right restarting after the eighth character,
   remainder 0 or 1 gives 0, else 11 − remainder; the second digit repeats it over 13 characters.
   The rule is published, so `ChecksumStatus.VERIFIED`: a wrong digit is an error. The same code
   validates numeric CNPJs (digits keep their value).
3. **CPF** (`TaxIdHolder.INDIVIDUAL`, not on trade documents): 11 digits, two modulus-11 digits
   (weights 10..2, then 11..2). No Receita page publishing that algorithm was found, so the ticket's
   rule makes it `ChecksumStatus.UNOFFICIAL`: a mismatch warns and the id is "format checked".
   Register item BR-CPF-CHECK-DIGIT turns it VERIFIED once a Receita source is cited.
4. **Repeated digits** (all characters equal) pass modulus 11 and get a warning for CPF and CNPJ,
   not an error. The only source found is the federal SIPREV validation rules (Dataprev RV_01,
   RV_02: "Recusar todos os dígitos iguais"), a pension system's rule, not Receita Federal's; a
   weaker source than the CPF check digit (itself only a warning) must not block. The warning names
   the problem ("all 11 digits are the same"), not the format hint. Register item
   BR-REPEATED-DIGITS turns it into an error once Receita is cited.
5. **Registrations:** `IE` (Inscrição Estadual) is free text, one per state (`multiple=True`): no
   per-state rules are loaded. `RADAR` (Habilitação no Siscomex) has no number of its own, so its
   value is the modality `EXPRESSA`, `LIMITADA` or `ILIMITADA` (IN RFB 1.984/2020 art. 16) and the
   hint states the Limitada limits (USD 50,000 or 150,000 per six months, art. 17). `expires=False`:
   the IN has no fixed term, only automatic disabling after twelve months without operations
   (art. 47), stated in the pack notes.
6. **Facts (all `to_verify`, URL + access date):** calendar (Saturday–Sunday weekend, national
   holidays from python-holidays `BR`, note that state and municipal ones differ); residency
   (suggested cell `us-1`, as no `KNOWN_CELLS` cell is in Brazil, with an `LGPD_INTERNATIONAL_TRANSFER`
   rule: LGPD art. 33 mechanisms, no localisation); document language for `RECORDS` (Portuguese,
   Código Civil art. 1.183). No numbering rule: the export's fiscal document is the NF-e, whose
   numbering belongs to the NF-e ticket. Fiscal year January (Lei 9.430/1996), to verify.

## Consequences

- A Brazilian party's or company's CNPJ in either format is checked and normalised; the setup
  screen can record the RADAR modality and one IE per state.
- **Receita's check digits have a blind spot.** Character values run 0–42, so two characters whose
  values differ by a multiple of 11 (1, G, R; 0, B, M, X; ...) give the same check digits: changing
  one into the other in positions 1–12 is not detectable, by us or by Receita. Every other single
  change is caught (the weights 2–9 are prime to 11). Numeric CNPJs are unaffected (digits differ
  by less than 11). Tests pin both halves of this.
- Receita's FAQ question 23 shows `AA345678/0003-29` and `AA345678/000A-29` as illustrations; their
  check digits do not follow the rule of question 14 (it gives 86 and 74), while `12.345.678/000A-08`
  of the same question does. The tests use the computed and worked examples only.
- The pack is below Deep (no customs, tax treatments, retention yet), so it passes the identity
  checks of PR #374 only; the other BR tickets raise it.
- Open items for an expert: BR-CPF-CHECK-DIGIT, BR-REPEATED-DIGITS, BR-RADAR-MODALITIES,
  BR-FISCAL-YEAR, BR-INVOICE-NUMBERING, BR-WORKING-WEEK, BR-DATA-TRANSFERS, BR-RECORDS-LANGUAGE
  (`docs/reference/VERIFY.md`).

## Sources (read 2026-12-03)

- Receita Federal, Novo CNPJ alfanumérico, perguntas e respostas:
  https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/cnpj/cnpj-alfanumerico.pdf
- Serpro, Cálculo dos dígitos verificadores de CNPJ alfanumérico:
  https://serpro.gov.br/menu/noticias/videos/calculodvcnpjalfanaumerico.pdf
- Receita Federal, CPF leaflet: https://www.gov.br/receitafederal/pt-br/assuntos/educacao-fiscal/educacao_fiscal/folhetos-orientativos/cadastros-dig.pdf
- SIPREV validation rules (Dataprev): https://www.gov.br/previdencia/pt-br/outros/imagens/2015/07/rgrva_RegrasValidacao.pdf
- IN RFB 1.984/2020 (consolidated copy): https://www.normasbrasil.com.br/norma/instrucao-normativa-1984-2020_403421.html
- Lei 9.430/1996: https://www.planalto.gov.br/ccivil_03/leis/l9430.htm
- LGPD, Lei 13.709/2018: https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709compilado.htm
- Código Civil, Lei 10.406/2002: https://www.planalto.gov.br/ccivil_03/leis/2002/l10406compilada.htm
