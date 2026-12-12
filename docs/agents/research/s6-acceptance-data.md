# Acceptance-test data: AE, CA, MX, ZA, US, IT, PL (+ EU buyer VAT ids)

Prepared 2026-12-05 for the per-country acceptance cases (backend #256 AE, #275 CA, #276 MX,
#278 ZA, #287 US, #289 EU IT + PL). Repo: `eximflow-wt/dev-contract` at `75050be9` (origin/dev),
read only, no edits.

Proof scripts (run from the repo root with `uv run python <script>`):
- `(session scratch tools, not kept)/acceptance_ids.py`: builds every identifier with the repo's own
  check-digit helpers and validates it through `assess_tax_id`, the pack validator, and
  `get_pack(cc).registration_type(code).validate(...)` (the path the registrations API takes).
- `(session scratch tools, not kept)/acceptance_tariffs.py`: `pack.validate_tariff_code(code, EXPORT)`,
  `validate_declaration(...)` per pack schema, and `normalise_bank_values(...)` for bank accounts.
- `(session scratch tools, not kept)/acceptance_us_eei.py`: the US EEI with an ITN.

The outputs below are pasted from those runs. In the `assess_tax_id` lines, `status=verified` means
an official check digit passed, `format_checked` means the shape passed (an unofficial check digit
passed too when `check=unofficial_check_digit`, otherwise there is no check digit), and `issue=None`
means no warning.

## How the values were chosen (all of them)

- **Obviously synthetic digits.** Runs of 9s or 0s (`9999999…`, `1000000…`) with only the check
  digit computed, and a `SYN` prefix wherever letters are allowed (`SYN250101AA0`, `SYNB…` BICs,
  `SYN-900001`). The well-known published examples are avoided: `123456789`, `12-3456789`,
  `ABC010101AB1`, `IEAEOC00005827`, `AE070331234567890123456`, `011000015`, `021000021`.
- **Checked against public registries where one exists without a login:**
  - **EU VIES REST API** (`ec.europa.eu/taxation_customs/vies/rest-api/ms/<MS>/vat/<n>`, queried
    2026-12-05 01:52 UTC): `isValid: false`, `userError: INVALID` (not a registered VAT number)
    for DE999999995, IT99999990015, IT99999980156 and PL9999999901. The repo's existing
    DE987654328 also came back INVALID.
  - **Polish Ministry of Finance VAT white list** (`wl-api.mf.gov.pl/api/search/nip/9999999901?date=2026-12-05`):
    `"subject": null` (no such taxpayer).
- **Can't be checked:** AE (the FTA's TRN check has a captcha), CA (the GST/HST registry needs
  the business name), MX (SAT's RFC check needs a captcha or e.firma), ZA (no public VAT or
  customs-client lookup), US (no public EIN register, and the FedACH directory needs an
  agreement), and bank, BIC and licence codes. These are synthetic by construction only.

---

## AE: United Arab Emirates (#256)

| Item | Value | Pack type_code | Check |
|---|---|---|---|
| TRN | `100999900000003` | `TRN` (tax id, `ChecksumStatus.NONE`) | `\d{15}` only, no published check digit |
| Customs client code (Dubai) | `AE-9990001`, scope `AE-DU` | `CUSTOMS_CLIENT_CODE` (free text, `multiple`, `expires`) | free text ≤ 64 chars |
| Trade licence | `SYN-900001` | `TRADE_LICENCE` (free text, `multiple`, `expires`) | free text ≤ 64 chars |
| IBAN | `AE879990000000000000001` | bank account `iban` | ISO 13616 mod-97 + SWIFT registry BBAN shape |
| BIC (optional) | `SYNBAEA2XXX` | bank account `swift_bic` | ISO 9362 shape, country AE |

How they were chosen:
- **TRN:** the leading "100" matches what the FTA issues (the pack's TODO is unsure every TRN
  starts with 100). The middle is a 9999 0000 run, and the ending is "00003".
- **Customs client code:** follows the secondary-source "AE-" + 7 digits shape from the pack's
  TODO. The pack takes it as free text.
- **IBAN:** bank code `999`, account `0000000000000001`, check digits from `iban_check_digits`.

```
[AE] assess_tax_id('AE', 'TRN', '100999900000003')
  -> type=TRN value=100999900000003 status=format_checked check=format issue=None
>>> validate_trn('100999900000003')
  ok=True value='100999900000003' issues=[]
>>> get_pack('AE').registration_type('TRN').validate('100999900000003')
  ok=True value='100999900000003' issues=[]
>>> get_pack('AE').registration_type('CUSTOMS_CLIENT_CODE').validate('AE-9990001')
  ok=True value='AE-9990001' issues=[]
>>> get_pack('AE').registration_type('TRADE_LICENCE').validate('SYN-900001')
  ok=True value='SYN-900001' issues=[]
>>> validate_iban('AE879990000000000000001')
  ok=True value='AE879990000000000000001' issues=[]
>>> validate_bic('SYNBAEA2XXX', expected_country='AE')
  ok=True value='SYNBAEA2XXX' issues=[]
normalise_bank_values({'iban': 'AE879990000000000000001', 'swift_bic': 'SYNBAEA2XXX'}, country='AE')
  -> {'iban': 'AE879990000000000000001', 'swift_bic': 'SYNBAEA2XXX'}
```

### Tariff: acetone (AE)
- **8-digit GCC code `29141100`.** Use it for an export to a non-GCC buyer.
- **12-digit Integrated Customs Tariff code `291411000000`.** Use it only when the declaration is
  marked `gcc_trade`.
- **Source:** Dubai Customs, *HS Code Master v3.3 (customers)*,
  https://www.dubaicustoms.gov.ae/en/PoliciesAndNotices/Documents/HSCodeMaster-v3.3customers.xlsx
  (linked from https://www.dubaicustoms.gov.ae/en/CustomsInformation/Pages/IntegratedCustomsTariff.aspx).
  The server reports Last-Modified 2026-11-16; read 2026-12-05. Row 3961:
  `OldHSCode 29141100 | NewHSCode 291411000000 | أسيتون. | Acetone. | Kilograms | DutyPercentage 5 | Existing Matching`.
- **Declaration type:** `EXPORT_DECLARATION`. Its schema requires `data.customs_client_code`.
  `tariff_digits` warns on a 12-digit code for a non-GCC export.

```
get_pack('AE').validate_tariff_code('29141100', EXPORT)     -> ok=True value='29141100' [GCC Common Customs Tariff, digits (8, 12)]
get_pack('AE').validate_tariff_code('291411000000', EXPORT) -> ok=True value='291411000000'
validate_declaration(AE, EXPORT_DECLARATION, tariff_code='29141100', data={'customs_client_code': 'AE-9990001', 'exit_point': 'Jebel Ali'}, line data={'net_mass_kg': '24000'})
  -> issues=[]
validate_declaration(AE, EXPORT_DECLARATION, tariff_code='291411000000', data={'customs_client_code': 'AE-9990001'})
  -> issues=[('lines.1.tariff_code', 'tariff_code_12_digits', 'warning')]
validate_declaration(AE, EXPORT_DECLARATION, tariff_code='291411000000', data={'customs_client_code': 'AE-9990001', 'gcc_trade': True})
  -> issues=[]
```

to_verify (AE):
- **Value shapes:** no official shape exists for the TRN prefix, the Dubai client code or the
  trade licence number (all are pack TODOs). The values pass because the pack accepts them as
  free text or 15 digits.

---

## CA: Canada (#275)

| Item | Value | Pack type_code | Check |
|---|---|---|---|
| Business Number (BN9) | `100000009` | `BN` (tax id, `ChecksumStatus.UNOFFICIAL`) | Luhn on 9 digits (a mismatch would only warn) |
| GST/HST program account | `100000009RT0001` | `RT` (`multiple`) | `\d{9}RT\d{4}` + BN Luhn |
| Import-export program account | `100000009RM0001` | `RM` (`on_trade_documents`, `multiple`) | `\d{9}RM\d{4}` + BN Luhn |
| CARM registration | `100000009RM0001` | `CARM` | the same RM shape |
| Bank account | `account_number` `1234567`, `routing_code` `099900001`, `routing_type` `TRANSIT`, `swift_bic` `SYNBCAT2XXX` | bank account | the API checks only `^[A-Z0-9]{4,34}$` on the account number and the BIC shape; there is no routing check except for IFSC |

How they were chosen:
- **BN:** `10000000` + Luhn digit `9` (from `luhn_check_char`).
- **Routing code:** the EFT shape `0` + institution `999` + transit `00001`. There is no repo
  validator for it.

```
[CA] assess_tax_id('CA', 'BN', '100000009')
  -> type=BN value=100000009 status=format_checked check=unofficial_check_digit issue=None
>>> validate_bn('100000009')                          ok=True value='100000009' issues=[]
>>> validate_rt_account('100000009RT0001')            ok=True value='100000009RT0001' issues=[]
>>> get_pack('CA').registration_type('RT').validate('100000009RT0001')   ok=True issues=[]
>>> validate_rm_account('100000009RM0001')            ok=True value='100000009RM0001' issues=[]
>>> get_pack('CA').registration_type('RM').validate('100000009RM0001')   ok=True issues=[]
>>> validate_carm_registration('100000009RM0001')     ok=True value='100000009RM0001' issues=[]
>>> get_pack('CA').registration_type('CARM').validate('100000009RM0001') ok=True issues=[]
normalise_bank_values({'account_number': '1234567', 'routing_code': '099900001', 'routing_type': 'TRANSIT', 'swift_bic': 'SYNBCAT2XXX'}, country='CA')
  -> {'account_number': '1234567', 'routing_code': '099900001', 'routing_type': 'TRANSIT', 'swift_bic': 'SYNBCAT2XXX'}
```

### Tariff: acetone (CA)
- **Export (Canadian Export Classification, 8 digits): `29141100`** (printed `2914.11 00`).
  - **Source:** Statistics Canada, *Canadian Export Classification 2026* (65-209-X2026001), Chapter 29 table,
    https://www150.statcan.gc.ca/n1/pub/65-209-x/2026001/t/tbl_29-eng.htm (page "Date modified:
    2025-12-04"; read 2026-12-05 in a browser because the site blocks plain HTTP clients). It shows
    `2914.11 00 --Acetone KGM`.
- **Import (Customs Tariff, 10 digits), for reference only: `2914.11.00.00`.**
  - **Source:** CBSA, *Customs Tariff 2026*, Chapter 29,
    https://www.cbsa-asfc.gc.ca/trade-commerce/tariff-tarif/2026/html/00/ch29-eng.html
    (dateModified 2026-01-01; read 2026-12-05). It shows `2914.11.00 00 … Acetone KGM Free`.
- **Pack shape:** the CA export schedule takes **8 digits only**, so a 10-digit code on an export
  line fails with `hs.length`. The `EXPORT_DECLARATION` line field `hs_code` takes 8 digits, and
  dots are dropped.

```
get_pack('CA').validate_tariff_code('29141100', EXPORT)   -> ok=True value='29141100' [Canadian Export Classification, digits (8,)]
get_pack('CA').validate_tariff_code('2914110000', EXPORT) -> ok=False errors=['hs.length']
validate_declaration(CA, EXPORT_DECLARATION, tariff_code='29141100', data={'exporter_bn': '100000009RM0001', 'destination_country': 'US'}, line data={'hs_code': '2914.11.00', 'value': '21000'})
  -> issues=[('number', 'proof_of_report_required', 'warning')]   # no proof-of-report number given in this dry run; not a tariff issue
     line data normalised: {'hs_code': '29141100', 'value': '21000'}
```

to_verify (CA):
- **RT/RM shape:** BN + RT/RM + 4 digits is a pack TODO.
- **BN check digit:** the CRA doesn't publish the algorithm, so the pack only warns on a mismatch.
- **Bank routing:** institution `999` was not checked against the Payments Canada list.

---

## MX: Mexico (#276)

| Item | Value | Pack type_code | Check |
|---|---|---|---|
| RFC (persona moral) | `SYN250101AA0` | `RFC` (tax id, `ChecksumStatus.UNOFFICIAL`) | 3 letters + YYMMDD + homoclave `AA` + check char, SAT Annex 3 mod-11 (`rfc_check_char`) |
| Padrón de importadores | `SYN250101AA0` | `PADRON_IMPORTADORES` | the RFC |
| Padrón sectorial (optional) | `SYN250101AA0 sector 1` (Productos químicos) | `PADRON_SECTORIAL` | RFC + sector 1–16 |
| Bank account | `account_number` `0000000001`, `swift_bic` `SYNBMXM2XXX` | bank account | the account-number shape only. CLABE: no repo validator, so it was left out |

How it was chosen: name letters `SYN`, date `250101` (1 Jan 2025, a public holiday, so it is
unlikely to be a real incorporation date), homoclave `AA`. The check character `0` was computed
by the repo's `rfc_check_char("SYN250101AA")`.

```
[MX] assess_tax_id('MX', 'RFC', 'SYN250101AA0')
  -> type=RFC value=SYN250101AA0 status=format_checked check=unofficial_check_digit issue=None
>>> validate_rfc('SYN250101AA0')                      ok=True value='SYN250101AA0' issues=[]
>>> get_pack('MX').registration_type('RFC').validate('SYN250101AA0')                 ok=True issues=[]
>>> get_pack('MX').registration_type('PADRON_IMPORTADORES').validate('SYN250101AA0') ok=True issues=[]
>>> get_pack('MX').registration_type('PADRON_SECTORIAL').validate('SYN250101AA0 sector 1') ok=True value='SYN250101AA0 sector 1'
normalise_bank_values({'account_number': '0000000001', 'swift_bic': 'SYNBMXM2XXX'}, country='MX') -> unchanged (valid)
```

### Tariff: acetone (MX)
- **Fracción arancelaria `2914.11.01`, NICO `00`, so the 10-digit line tariff code is `2914110100`.**
- **Fracción source:** LIGIE (Ley de los Impuestos Generales de Importación y de Exportación),
  Cámara de Diputados consolidated text, "Última reforma DOF 29-12-2025", which notes fracciones
  modified by the decree DOF 13-10-2026.
  - **Official URL:** https://www.diputados.gob.mx/LeyesBiblio/pdf/LIGIE_2022.pdf. The live site timed
    out from here.
  - **Copy read:** the Internet Archive capture
    https://web.archive.org/web/20261202200832/https://www.diputados.gob.mx/LeyesBiblio/pdf/LIGIE_2022.pdf
    (captured 2026-12-02; read 2026-12-05). It shows `2914.11 -- Acetona.` and
    `2914.11.01 Acetona. Kg Ex. Ex.`
- **NICO source:** SNICE (Secretaría de Economía), "¡Descarga los NICO!"
  https://www.snice.gob.mx/~oracle/SNICE_DOCS/NICO-ABRIL24-LIGIE_20240415-20240415.XLSX
  (linked from https://www.snice.gob.mx/cs/avi/snice/ligie.nico2022.html). Both were read live on
  2026-12-05. The workbook says it is "de carácter meramente informativo". Row 2085 reads
  `2914.11.01 | 00 | Acetona.`
- **Declaration type:** `PEDIMENTO_EXPORT`. Line data is `fraccion_arancelaria` (`\d{8}`) +
  `nico` (`\d{2}`), and the `tariff_lines` rule checks they match the line's 10-digit code.

```
get_pack('MX').validate_tariff_code('2914110100', EXPORT) -> ok=True value='2914110100' [TIGIE + NICO, digits (10,)]
validate_declaration(MX, PEDIMENTO_EXPORT, tariff_code='2914110100', data={'rfc': 'SYN250101AA0'}, line data={'fraccion_arancelaria': '29141101', 'nico': '00'})
  -> issues=[]
```

to_verify (MX):
- **NICO currency:** the NICO comes from SNICE's April 2024 informative list. The DOF NICO
  agreement (DOF 22-08-2022, https://www.dof.gob.mx/nota_detalle.php?codigo=5662042&fecha=22/08/2022)
  could not be read in full: dof.gob.mx timed out, and every Internet Archive capture is cut off
  at 1 MB, before chapter 29.
- **Later NICO changes:** amendments after April 2024 were not checked. That includes the
  SIDOF-listed amendment of 24-11-2026, which creates 11 NICO and suppresses 4; sidof.segob.gob.mx
  did not resolve from here.
- **Confidence:** high that `00` still holds, since acetone's fracción has a single NICO. It still
  needs a check against the live SNICE or DOF.

---

## ZA: South Africa (#278)

| Item | Value | Pack type_code | Check |
|---|---|---|---|
| VAT number | `4000000002` | `VAT` (tax id, `ChecksumStatus.UNOFFICIAL`) | `4\d{9}` + Luhn |
| Customs client number | `90000001` | `CUSTOMS_CLIENT` (`on_trade_documents`) | `\d{8}`, not the general code 70707070 |
| Income tax ref (optional) | `9000000001` | `INCOME_TAX` (`ChecksumStatus.VERIFIED`) | `[01239]\d{9}` + Luhn |
| Bank account | `account_number` `1000000001`, `routing_code` `999999`, `routing_type` `BRANCH`, `swift_bic` `SYNBZAJ2XXX` | bank account | account-number shape + BIC shape |

How they were chosen: `400000000` + Luhn digit `2`, and `900000000` + Luhn digit `1`. The customs
client number is `9` followed by zeros and a 1.

```
[ZA] assess_tax_id('ZA', 'VAT', '4000000002')
  -> type=VAT value=4000000002 status=format_checked check=unofficial_check_digit issue=None
>>> validate_vat('4000000002')                        ok=True value='4000000002' issues=[]
>>> get_pack('ZA').registration_type('VAT').validate('4000000002')          ok=True issues=[]
>>> validate_customs_client('90000001')               ok=True value='90000001' issues=[]
>>> get_pack('ZA').registration_type('CUSTOMS_CLIENT').validate('90000001') ok=True issues=[]
[ZA] assess_tax_id('ZA', 'INCOME_TAX', '9000000001')
  -> type=INCOME_TAX value=9000000001 status=verified check=check_digit issue=None
normalise_bank_values({'account_number': '1000000001', 'routing_code': '999999', 'routing_type': 'BRANCH', 'swift_bic': 'SYNBZAJ2XXX'}, country='ZA') -> unchanged (valid)
```

### Tariff: acetone (ZA)
- **Subheading `2914.11`, CD `1`.** The 8 digits are `29141100`, and the declared 9-digit code
  with the check digit is `291411001`.
- **Schedule source:** SARS, *Schedule No. 1 Part 1, Chapters 1 to 99* (Customs & Excise Tariff),
  page dated "Date: 2026-11-13".
  https://www.sars.gov.za/legal-lprim-ce-sch1p1chpt1-to-99-schedule-no-1-part-1-chapters-1-to-99/
  (serves the PDF; linked from
  https://www.sars.gov.za/legal-counsel/primary-legislation/schedules-to-the-customs-and-excise-act-1964/;
  read 2026-12-05). It shows `2914.11  1  --  Acetone  kg  free free free free free free`.
- **Field length source:** SARS *SC-CF-55-A01 Completion of Goods Declarations, External
  Annexure*, Revision 6 (effective 14 August 2026), §4.5 "Tariff Code: Type and length: N 9 …
  check digits must be inserted",
  https://www.sars.gov.za/sc-cf-55-a01-completion-of-goods-declarations-external-annexure/
  (read 2026-12-05).
- **Pack shape:** the ZA schedule takes 8 or 9 digits (shape only, the CD is not computed). ZA has
  no declaration schema of its own, so `EXPORT_DECLARATION` runs the generic export schema.

```
get_pack('ZA').validate_tariff_code('29141100', EXPORT)  -> ok=True value='29141100' [Customs and Excise Act Schedule 1, digits (8, 9)]
get_pack('ZA').validate_tariff_code('291411001', EXPORT) -> ok=True value='291411001'
validate_declaration(ZA, EXPORT_DECLARATION, tariff_code='291411001') -> issues=[]
validate_declaration(ZA, EXPORT_DECLARATION, tariff_code='29141100')  -> issues=[]
```

to_verify (ZA):
- **Padding:** SARS doesn't spell out that an undivided 6-digit subheading is padded with `00` to
  8 digits before the CD. N 9 implies it, and that is how the schedule's 8-digit items read.
- **CD algorithm:** unknown. Luhn and simple weighted mod-10/11 schemes reproduce at most about
  11% of the schedule's CD column (probe:
  `(session scratch tools, not kept)/za_cd_probe.py`), so the CD
  `1` is copied from the schedule, not computed.
- **Customs client number:** 8 digits is a pack TODO.

---

## US: United States (#287)

| Item | Value | Pack type_code | Check |
|---|---|---|---|
| EIN | `999000001` (99-9000001) | `EIN` (tax id, `ChecksumStatus.NONE`) | `\d{9}`, campus prefix in `VALID_EIN_PREFIXES` (99 is valid) |
| Importer number (optional) | `999000001` or `99900000100` | `IMPORTER_NUMBER` | EIN + optional 2-char suffix |
| ABA routing | `099999999` | bank account `routing_code`, `routing_type` `ABA` | 3-7-1 weighted sum mod 10 = 0 |
| Bank account | `account_number` `100000000001`, `swift_bic` `SYNBUS32XXX` | bank account | account-number shape + BIC shape |

How they were chosen:
- **EIN:** prefix 99, then a 9000001 serial. EINs have no check digit.
- **ABA:** Fed district prefix `09`, a run of 9s, and a check digit from the 3-7-1 rule (it came
  out as 9). **The repo has no ABA validator.** `normalise_bank_values` only upper-cases and
  strips the routing code, and only IFSC is checked. The check below uses the repo helper
  `app.validators.checksums.weighted_sum`.

```
[US] assess_tax_id('US', 'EIN', '999000001')
  -> type=EIN value=999000001 status=format_checked check=format issue=None
>>> validate_ein('999000001')                          ok=True value='999000001' issues=[]
>>> get_pack('US').registration_type('EIN').validate('999000001')             ok=True issues=[]
>>> validate_importer_number('99900000100')            ok=True value='99900000100' issues=[]
>>> get_pack('US').registration_type('IMPORTER_NUMBER').validate('999000001') ok=True issues=[]
ABA 099999999: weighted_sum('099999999', (3,7,1,3,7,1,3,7,1)) % 10 = 0
normalise_bank_values({'account_number': '100000000001', 'routing_code': '099999999', 'routing_type': 'ABA', 'swift_bic': 'SYNBUS32XXX'}, country='US') -> unchanged (valid)
```

### Tariff: acetone (US)
- **Schedule B `2914.11.0000`, so the line tariff code is `2914110000`.**
- **Schedule B source:** U.S. Census Bureau, *Schedule B 2026*, Chapter 29,
  https://www.census.gov/foreign-trade/schedules/b/2026/c29.pdf (linked from
  https://www.census.gov/foreign-trade/schedules/b/index.html; read 2026-12-05). It shows
  `2914.11.0000 - - - Acetone (Propanone) kg`.
- **AES concordance source:** Census *AES Export Concordance (July 1, 2026)*,
  https://www.census.gov/foreign-trade/aes/documentlibrary/concordance/expaes.txt
  (Last-Modified 2026-07-06; read 2026-12-05). It shows `2914110000  ACETONE (PROPANONE)  KG`.
- **Not read:** the Census Schedule B search tool (uscensus.prod.3ceonline.com, hosted by a
  vendor). The Census PDF and concordance were used instead.
- **Declaration type:** `EEI`. The line field `schedule_b` (`\d{10}`, required) must equal the
  line's tariff code (`eei_schedule_b_rule`). `value_usd` and `origin` are required line fields,
  and an ITN is needed above the $2,500 low-value limit.

```
get_pack('US').validate_tariff_code('2914110000', EXPORT) -> ok=True value='2914110000' [Schedule B, digits (10,)]
validate_declaration(US, EEI, number='X20261205123456', tariff_code='2914110000', data={'usppi_ein': '999000001', 'destination_country': 'MX'}, line data={'schedule_b': '2914.11.0000', 'value_usd': '21000', 'origin': 'D'})
  -> issues=[]   (line data normalised: schedule_b '2914110000')
```

to_verify (US):
- **ABA:** `099999999` was not checked against the FedACH directory, which needs an agreement.

---

## IT: Italy (EU pack, #289)

| Item | Value | Pack type_code | Check |
|---|---|---|---|
| Partita IVA / VAT | `IT99999990015` (national `99999990015`) | `VAT` (`ChecksumStatus.VERIFIED`) | 7-digit serial ≠ 0, office `001` in 001–100/120/121/888/999, Luhn |
| EORI | `IT99999990015` | `EORI` | EU country code + up to 15 letters or digits (an Italian EORI is IT + the codice fiscale or P.IVA) |
| IBAN | `IT12L9999901000000000000001` | bank account `iban` | mod-97 + IT BBAN shape (the national CIN `L` was computed with the Italian CIN rule as well) |
| BIC (optional) | `SYNBITM2XXX` | bank account `swift_bic` | shape, country IT |

How the P.IVA was chosen: serial `9999999` (far above any real progressive number), office `001`,
and Luhn digit `5` from `luhn_check_char`. VIES says INVALID (not registered).

```
[IT] assess_tax_id('IT', 'VAT', 'IT99999990015') -> type=VAT value=IT99999990015 status=verified check=check_digit issue=None
[IT] assess_tax_id('IT', 'VAT', '99999990015')   -> type=VAT value=IT99999990015 status=verified check=check_digit issue=None
>>> validate_vat('IT99999990015')                     ok=True value='IT99999990015' issues=[]
>>> get_pack('IT').registration_type('VAT').validate('IT99999990015')  ok=True issues=[]
[IT] assess_tax_id('IT', 'EORI', 'IT99999990015') -> status=format_checked check=format issue=None
>>> validate_eori('IT99999990015', member_state='IT') ok=True value='IT99999990015' issues=[]
>>> validate_iban('IT12L9999901000000000000001')      ok=True value='IT12L9999901000000000000001' issues=[]
VIES IT/vat/99999990015 -> isValid=false userError=INVALID (2026-12-05T01:52:47Z)
```

## PL: Poland (EU pack, #289)

| Item | Value | Pack type_code | Check |
|---|---|---|---|
| NIP / VAT | `PL9999999901` (NIP `9999999901`) | `VAT` (`ChecksumStatus.VERIFIED`) | weights 6,5,7,2,3,4,5,6,7, mod 11 |
| EORI | `PL999999990100000` | `EORI` | PL + NIP + `00000` (the usual Polish EORI form), pack shape ≤ 15 after CC |
| IBAN | `PL96999000120000000000000001` | bank account `iban` | mod-97 + PL BBAN shape (sort code `99900012` carries a valid national check digit, weights 3,9,7,1,3,9,7) |
| BIC (optional) | `SYNBPLP2XXX` | bank account `swift_bic` | shape, country PL |

How the NIP was chosen: the first `99999999d` whose mod-11 check isn't 10, which gives `999999990`
+ check `1`. VIES says INVALID, and the MF white list returns `subject: null`.

```
[PL] assess_tax_id('PL', 'VAT', 'PL9999999901')  -> type=VAT value=PL9999999901 status=verified check=check_digit issue=None
>>> validate_vat('PL9999999901')                      ok=True value='PL9999999901' issues=[]
>>> get_pack('PL').registration_type('VAT').validate('PL9999999901')   ok=True issues=[]
[PL] assess_tax_id('PL', 'EORI', 'PL999999990100000') -> status=format_checked check=format issue=None
>>> validate_eori('PL999999990100000', member_state='PL') ok=True value='PL999999990100000' issues=[]
>>> validate_iban('PL96999000120000000000000001')     ok=True value='PL96999000120000000000000001' issues=[]
VIES PL/vat/9999999901 -> isValid=false userError=INVALID; wl-api.mf.gov.pl nip 9999999901 -> subject null
```

Other EU pack registration type_codes: `AEO`, `REX` (pattern-checked), `BTI`, `CBAM_DECLARANT`
(free text).

### Tariff: acetone (EU: IT and PL)
- **CN `2914 11 00`, so the export line code is `29141100`.** The EU export schedule is the
  Combined Nomenclature with 8 digits, and the line field `commodity_code` is `\d{8}`.
- **TARIC `2914 11 00 00`, 10 digits, for imports.** A 10-digit code on an export line fails with
  `hs.length`.
- **CN source:** Commission Implementing Regulation (EU) 2025/1926 of 22 September 2025, amending
  Annex I to Reg. (EEC) 2658/87 (CN 2026), OJ L 2025/1926, 31.10.2025,
  https://eur-lex.europa.eu/eli/reg_impl/2025/1926/oj/eng/pdf (EUR-Lex, Publications Office;
  read 2026-12-05). It shows `2914 11 00  – – Acetone  5,5  —`. CN 2026 is the version in force
  on 2026-12-05.
- **TARIC source:** European Commission TARIC consultation,
  https://ec.europa.eu/taxation_customs/dds2/taric/measures.jsp?Lang=en&SimDate=20261205&Taric=2914110000&LangDescr=en&Domain=TARIC
  (read 2026-12-05, simulation date 2026-12-05). It shows `Goods nomenclature code: 2914110000 …
  2914 11 – – Acetone … ERGA OMNES Third country duty 5.50 %`.

```
get_pack('IT').validate_tariff_code('29141100', EXPORT)   -> ok=True value='29141100' [Combined Nomenclature, digits (8,)]
get_pack('PL').validate_tariff_code('29141100', EXPORT)   -> ok=True value='29141100'
get_pack('IT').validate_tariff_code('2914110000', EXPORT) -> ok=False errors=['hs.length']
validate_declaration(IT, EXPORT_DECLARATION, tariff_code='29141100', line data={'commodity_code': '29141100'}) -> issues=[]
validate_declaration(PL, EXPORT_DECLARATION, tariff_code='29141100', line data={'commodity_code': '29141100'}) -> issues=[]
```

to_verify (IT/PL):
- **Bank codes:** IT ABI `99999` and PL bank code `999` are synthetic and were not checked
  against the Banca d'Italia or NBP registers.

---

## EU buyer VAT ids

| Buyer | VAT id | Pack type_code | Check | VIES (2026-12-05) |
|---|---|---|---|---|
| German buyer | `DE999999995` | `VAT` (country DE) | `[1-9]\d{8}`, ISO 7064 MOD 11,10 check digit | INVALID (not registered) |
| Italian buyer | `IT99999980156` | `VAT` (country IT) | serial `9999998`, office `015`, Luhn | INVALID (not registered) |

How they were chosen: DE is `99999999` + check `5` (`iso7064_mod11_10_check`). IT is `9999998015`
+ Luhn `6`. Both differ from the IT exporter's own number. The repo's existing
`tests/access_support.DE_VAT` (`DE987654328`) also passes and is VIES-INVALID, so it can be
reused as well.

```
[DE] assess_tax_id('DE', 'VAT', 'DE999999995')   -> type=VAT value=DE999999995 status=verified check=check_digit issue=None
>>> validate_vat('DE999999995')                       ok=True value='DE999999995' issues=[]
[IT] assess_tax_id('IT', 'VAT', 'IT99999980156') -> type=VAT value=IT99999980156 status=verified check=check_digit issue=None
>>> validate_vat('IT99999980156')                     ok=True value='IT99999980156' issues=[]
```

---

## Summary of things not confirmed (to_verify)

1. **MX NICO `00` for 2914.11.01.** It is confirmed only from SNICE's informative NICO list (April
   2024). The DOF NICO agreement could not be read in full (DOF timed out, archive captures cut off
   at 1 MB), and the 24-11-2026 NICO amendment could not be read (sidof.segob.gob.mx did not
   resolve). The LIGIE fracción 2914.11.01 itself is confirmed on the archive copy of 2026-12-02.
2. **ZA tariff code.** The `00` padding for an undivided subheading (`291411001`) is implied by
   SARS's N 9 field, not stated. The CD algorithm is unknown, so the CD is copied from the
   schedule, and the pack checks shape only.
3. **US ABA `099999999`.** Not checked against the FedACH directory, and the repo has no ABA
   validator.
4. **Synthetic-only values.** AE TRN, client code and trade licence, CA BN, MX RFC, ZA VAT and
   customs client number, and the US EIN can't be checked against a public registry. They are
   synthetic by construction only.
5. **Unverified codes.** No bank institution or branch codes or `SYNB…` BICs were checked against
   SWIFT, Payments Canada, Banca d'Italia or NBP.
6. **Pack shape TODOs** that these values depend on: the CA RT/RM shape, the ZA customs client
   number (8 digits), the AE client code and licence shape, and the CA BN check-digit algorithm.
