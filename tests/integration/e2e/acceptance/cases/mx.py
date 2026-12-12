"""MX: a Mexican exporter selling to the US (the MX pack): the RFC and the padrones keyed to it;
an export pedimento (clave A1, régimen EXD) cleared by the automated selection mechanism and
exited; the invoice issued at IVA 0% (export of goods) with the pedimento as proof of export; no
export-proceeds regime and no incentive claimed, so step 11 runs its not-required form. All
synthetic.

Test data: the orchestrator's s6 research (issue #276), each value checked against the repo's
own validators. The RFC `SYN250101AA0` is synthetic (name letters SYN, 1 January 2025, homoclave
AA, check character from `rfc_check_char`). The tariff line `2914110100` is fracción 2914.11.01
(LIGIE, Acetona) + NICO 00; the NICO is to_verify (SNICE's April 2024 informative list, later
amendments not checked).

Registrations: the RFC, the Padrón de importadores and the Padrón sectorial, the values the s6
test data gives. The ticket's contract also names the e.firma (`EFIRMA`, the pack's one expiring
registration); it is left out because the s6 data gives no value for it ("use these values; don't
invent others") and the pack states no format for its serial, so step 1 doesn't exercise an
expiring registration here.

The CFDI: ticket AC3's "needs the CFDI UUID to finalise" is superseded by ADR 0281's amendment
§2 (orchestrator decision on #60): a missing e-invoice reference never refuses finalise or an
issued create. The case puts the entity in no e-invoice scope and `CiChecks` has no e-invoice
field, so nothing here asserts the CFDI requirement.
"""

from __future__ import annotations

import uuid

from app.core import clock
from tests.access_support import AD_CODE, IEC
from tests.integration.e2e.acceptance.case import (
    CiChecks,
    Costing,
    CustomsEvent,
    Declaration,
    Filing,
    OpenBuyer,
    PackCase,
    PackFacts,
    ReceivedDocument,
    ReceivedReference,
    Registration,
)
from tests.integration.e2e.acceptance.marks import not_required

RFC = "SYN250101AA0"
# Aduana-sección 160 (Manzanillo) and a 4-digit patente: the pack's own examples
# (app/packs/mx/customs.py, Anexo 22 field 1 and appendix 1).
ADUANA_SECCION = "160"
PATENTE = "3001"
# The validation year, taken once at import as the acceptance steps take their TODAY (the
# declaration_date), so a run crossing midnight UTC on 31 December can't split them.
YEAR = clock.now().year


def pedimento_number() -> str:
    """A pedimento number as Anexo 22 field 1 lays it out (15 digits, no spaces): the validation
    year (2), the office (2), the patente (4), the year's last digit and a sequence from 000001.
    The parts are built to agree with the pack's checks on them (`pedimento_number_parts`:
    sequence, year, year digit, office, patente); step 8 asserts only that the pedimento is
    filed, not that it raised no warnings."""
    year = YEAR
    sequence = uuid.uuid4().int % 999_999 + 1
    return f"{year % 100:02d}{ADUANA_SECCION[:2]}{PATENTE}{year % 10}{sequence:06d}"


MX_CASE = PackCase(
    code="MX",
    country="MX",
    country_name="Mexico",
    base_currency="MXN",
    pack="MX",
    fiscal_year_start_month=1,
    timezone="America/Mexico_City",
    legal_name="Química Sintética Exportadora S.A. de C.V.",
    address={"line1": "Calle Sintética 12, Parque Industrial", "city": "Manzanillo",
             "postal_code": "28219", "country": "MX"},
    # The RFC and the padrones listed by it: the general padrón records the RFC, the sector
    # padrón the RFC with its sector (1: Productos químicos, RGCE Anexo 10 part I). The sector
    # padrón is an illustrative import-padrón registration taken from the s6 test data, not a
    # requirement for this export of acetone. No EFIRMA: see the module docstring.
    registrations=(
        Registration("RFC", RFC),
        Registration("PADRON_IMPORTADORES", RFC),
        Registration("PADRON_SECTORIAL", f"{RFC} sector 1"),
    ),
    foreign_registrations=(Registration("IEC", IEC), Registration("AD_CODE", AD_CODE)),
    bank_account={
        "label": "USD account", "currency": "USD", "country": "MX",
        "account_holder": "Química Sintética Exportadora S.A. de C.V.",
        "bank_name": "Banco Sintético S.A.", "bank_address": "Av. Sintética 100, Manzanillo",
        "account_number": "0000000001", "swift_bic": "SYNBMXM2XXX", "is_default": True,
    },
    port="MXZLO",
    buyer_country="US",
    buyer_country_name="USA",
    buyer_tax_id="12-3456789",
    buyer_port="USLAX",
    buyer_city="Los Angeles",
    fx_rate="17.20",
    open_buyer=OpenBuyer("Juniper Ceramics Synthetic MX", "GBFXT", "United Kingdom"),
    costing=Costing(unit_cost="15.90", inland_origin="5600", export_clearance="2800",
                    origin_terminal="4700"),
    declaration_type="PEDIMENTO_EXPORT",
    declaration=Declaration(
        number=pedimento_number,
        customs_office=ADUANA_SECCION,
        exchange_rate="17.20",
        tariff_code="2914110100",
        copy_title="PEDIMENTO DE EXPORTACION",
        data={"clave_pedimento": "A1", "regimen": "EXD", "aduana_seccion": ADUANA_SECCION,
              "patente": PATENTE, "rfc": RFC, "tipo_cambio": "17.20"},
        line_data={"fraccion_arancelaria": "29141101", "nico": "00", "metodo_valoracion": "0"},
    ),
    # Desaduanamiento by the automated selection mechanism (the semáforo, Ley Aduanera art. 43)
    # clears it; the goods leaving through the aduana de salida (Anexo 22, field 8) complete it.
    customs_events=(CustomsEvent("modulado", "cleared"), CustomsEvent("exited", "completed")),
    # The invoice is issued at IVA 0% (LIVA art. 29 fr. I); the pedimento proves the export.
    # No CFDI check: a missing reference never refuses finalise (ADR 0281 amendment §2).
    ci_checks=CiChecks(tax_treatment="EXPORT_ZERO_RATE", evidence_task=True),
    pack_facts=PackFacts(tax_treatment="EXPORT_ZERO_RATE", treatment_evidence=True,
                         ci_languages=()),
    supplier_documents=(ReceivedDocument("SDS", "SAFETY DATA SHEET"),),
    advance_filings=(
        Filing("ISF", "Importer Security Filing: filed by the importer of record (10+2)"),
    ),
    # The buyer files the ISF and passes on the transaction number it returns (#132).
    received_references=(ReceivedReference("REF_ISF_TRANSACTION_NUMBER", "SYNISFMX000001"),),
    realisation=False,
    incentives=(),
    step_marks={
        "step_11": not_required(
            "the MX pack has no export-proceeds regime, and this trade claims no incentive"
        ),
    },
)  # fmt: skip
