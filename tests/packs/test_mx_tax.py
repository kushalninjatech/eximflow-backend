"""Mexico tax (#151): export IVA at 0%, the CFDI with its folio fiscal, PROSEC and the note that
no export-proceeds repatriation rule was found for Mexico.

Expected values are read from the sources, not from the pack's code: Ley del IVA art. 29 fr. I,
CFF arts. 29 and 29 Bis, RMF 2026 rule 2.7.1.19, RGCE 2026 rule 3.1.38, the Timbre Fiscal Digital
1.1 XSD (UUID: 36 characters, [a-f0-9A-F]{8}-{4}-{4}-{4}-{12}), the Decreto PROSEC (DOF
02-08-2002, amended DOF 23-04-2026). The codes and windows IMMEX and drawback must keep are those
on the branch's base (e226cb92). UUIDs are synthetic.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role, TradeDirection
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.packs.base import DeadlineAnchor, ProgrammeKind
from app.packs.facts import Destination, FactStatus, TaxEffect, TreatmentKind
from app.packs.mx import immex
from app.packs.mx.programmes import PROSEC
from app.packs.registry import get_pack
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

MX = get_pack("MX")
READ_ON = "read 2026-12-04"
ARCHIVE = "https://web.archive.org/web/"
LIVA = "https://www.diputados.gob.mx/LeyesBiblio/pdf/LIVA.pdf"
CFF = "https://www.diputados.gob.mx/LeyesBiblio/pdf/CFF.pdf"
RMF = "https://www.sat.gob.mx/minisitio/NormatividadRMFyRGCE/documentos2026/rmf/rmf/"
TFD = "https://www.sat.gob.mx/sitio_internet/cfd/TimbreFiscalDigital/TimbreFiscalDigitalv11.xsd"
PACKS_URL = "/api/v1/country-packs"
NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
# The ticket's example (synthetic).
EXAMPLE_UUID = "6F9619FF-8B86-D011-B42D-00C04FC964FF"
NO_PROCEEDS = "No export-proceeds repatriation rule"


def _scheme_pattern() -> re.Pattern[str]:
    scheme = MX.e_invoice_scheme("CFDI")
    assert scheme is not None
    assert scheme.reference_pattern is not None
    return scheme.reference_pattern


def _accepts(value: str) -> bool:
    pattern = _scheme_pattern()
    return pattern.fullmatch(value) is not None and pattern.match(value) is not None


# ---------------------------------------------------------------------------------------------
# AC1: the export treatment


def test_ac1_export_zero_rate_requires_cfdi() -> None:
    treatment = MX.tax_treatment("EXPORT_ZERO_RATE")
    assert treatment is not None
    assert MX.tax_treatment("export_zero_rate") is treatment
    assert treatment.e_invoice == "CFDI"
    assert MX.e_invoice_scheme(treatment.e_invoice) is not None
    assert "Ley del IVA art. 29" in treatment.legal_basis
    assert (treatment.kind, treatment.effect, treatment.direction) == (
        TreatmentKind.TAX,
        TaxEffect.ZERO_RATED,
        TradeDirection.EXPORT,
    )
    assert treatment.destinations == (Destination.ABROAD,)
    assert "cfdi_comercio_exterior" in treatment.invoice_fields
    # No legend is sourced for Mexican export invoices.
    assert (treatment.legend, treatment.legend_required) == (None, False)
    p = treatment.provenance
    assert p.status is FactStatus.TO_VERIFY
    assert LIVA in p.sources
    assert READ_ON in p.sources
    assert any(s.startswith(ARCHIVE) for s in p.sources)
    assert any(s.startswith(RMF) for s in p.sources)
    assert p.verify is not None
    assert p.verify.startswith("Tax adviser, Mexico:")
    # LIVA art. 29 fr. I zero-rates a definitive export; the pedimento proves it and states the
    # CFDI's folio fiscal (RGCE 2026 rule 3.1.38). No source gives a deadline.
    evidence = treatment.evidence
    assert evidence is not None
    assert evidence.documents == ("CUSTOMS_DEC",)
    assert evidence.deadline is None
    e = evidence.provenance
    assert e.status is FactStatus.TO_VERIFY
    assert {LIVA, READ_ON} <= set(e.sources)
    assert any("ReglasGeneralesComercioExteriorpara2026" in s for s in e.sources)
    assert e.verify is not None
    assert e.verify.startswith("Tax adviser, Mexico:")
    assert "3.1.38" in e.verify


def test_ac1_rule_2_7_1_19_and_3_1_38_are_cited() -> None:
    treatment = MX.tax_treatment("EXPORT_ZERO_RATE")
    assert treatment is not None
    joined = " ".join(treatment.notes)
    assert "2.7.1.19" in joined
    assert "3.1.38" in joined
    assert "clave A1" in joined


def test_ac1_cfdi_scheme_is_sourced_and_covers_exports() -> None:
    scheme = MX.e_invoice_scheme("CFDI")
    assert scheme is not None
    assert scheme.name == "CFDI 4.0 (with Complemento de Comercio Exterior for exports)"
    assert scheme.issued_through == "Authorised certification provider (PAC) stamping for SAT"
    assert scheme.reference_label == "Folio fiscal (UUID)"
    assert set(scheme.destinations) == {Destination.ABROAD, Destination.DOMESTIC}
    p = scheme.provenance
    assert p.status is FactStatus.TO_VERIFY
    assert {CFF, TFD, READ_ON} <= set(p.sources)
    assert any(s.startswith(ARCHIVE) for s in p.sources)
    assert p.verify is not None
    assert p.verify.startswith("Tax adviser, Mexico:")


# ---------------------------------------------------------------------------------------------
# AC2: the folio fiscal


def test_ac2_cfdi_uuid_pattern() -> None:
    assert _accepts(EXAMPLE_UUID)
    assert _accepts(EXAMPLE_UUID.lower())
    assert _accepts(str(uuid.UUID(int=0x0123456789ABCDEF0123456789ABCDEF)))
    assert not _accepts(EXAMPLE_UUID[:-1])  # 35 characters
    assert not _accepts(EXAMPLE_UUID + "F")  # 37 characters
    assert _scheme_pattern().match(EXAMPLE_UUID + "F") is None
    assert _scheme_pattern().search("X" + EXAMPLE_UUID) is None
    # `$` matches before a trailing newline, so a value is checked with `fullmatch`.
    assert _scheme_pattern().fullmatch(EXAMPLE_UUID + "\n") is None


@pytest.mark.parametrize(
    "value",
    [
        "",
        "6F9619FF8B86D011B42D00C04FC964FF",  # 32 hex digits without hyphens
        "6F9619FF-8B86-D011-B42D-00C04FC964FG",  # G is not hexadecimal
        "6F9619F-F8B86-D011-B42D-00C04FC964FF",  # groups in the wrong place
        "{6F9619FF-8B86-D011-B42D-00C04FC964FF}",
        " 6F9619FF-8B86-D011-B42D-00C04FC964FF",
    ],
)
def test_ac2_cfdi_uuid_bad_shapes(value: str) -> None:
    assert not _accepts(value)


# ---------------------------------------------------------------------------------------------
# AC3: PROSEC, with IMMEX and drawback unchanged


def test_ac3_prosec_and_existing_programmes_unchanged() -> None:
    programmes = {p.code: p for p in MX.incentive_programs}
    assert {"IMMEX", "PROSEC", "DRAWBACK", "IVA_IEPS_CERT", "RFE"} <= set(programmes)
    assert len(programmes) == len(MX.incentive_programs)  # PROSEC listed once

    prosec = MX.incentive_program("PROSEC")
    assert prosec is PROSEC
    assert (prosec.direction, prosec.kind) == (TradeDirection.IMPORT, ProgrammeKind.RELIEF)
    assert prosec.verified is False
    assert prosec.verify is not None
    assert prosec.verify.startswith("Customs broker, Mexico:")
    assert "https://www.economia.gob.mx/files/transparencia/D33.pdf" in prosec.sources
    assert "https://dof.gob.mx/nota_detalle_popup.php?codigo=5785818" in prosec.sources
    assert any(s.startswith(ARCHIVE) for s in prosec.sources)
    # Decreto PROSEC art. 8: the annual report by the last working day of April.
    assert any("last working day of April" in n for n in prosec.notes)
    # Unverified: no deadline is computed from it.
    assert (prosec.windows, prosec.claim_types) == ((), ())

    # IMMEX: the same object as before, with the codes and windows of the base (e226cb92).
    assert programmes["IMMEX"] is immex.IMMEX
    assert programmes["IVA_IEPS_CERT"] is immex.IVA_IEPS_CERT
    imx = programmes["IMMEX"]
    assert (imx.direction, imx.kind, imx.windows) == (
        TradeDirection.IMPORT,
        ProgrammeKind.RELIEF,
        (),
    )
    assert [
        (t.code, [(w.anchor, w.months, w.days) for w in t.windows]) for t in imx.claim_types
    ] == [
        ("INPUTS", [(DeadlineAnchor.IMPORT_DATE, 18, 0)]),
        ("CONTAINERS", [(DeadlineAnchor.IMPORT_DATE, 24, 0)]),
        ("MACHINERY", []),
    ]
    # Drawback: the code and windows of the base, an export drawback without windows.
    drawback = programmes["DRAWBACK"]
    assert (drawback.code, drawback.direction, drawback.kind) == (
        "DRAWBACK",
        TradeDirection.EXPORT,
        ProgrammeKind.DRAWBACK,
    )
    assert (drawback.windows, drawback.claim_types) == ((), ())


# ---------------------------------------------------------------------------------------------
# AC4: no export-proceeds rule


def test_ac4_no_proceeds_note() -> None:
    notes = [n for n in MX.notes if n.startswith(NO_PROCEEDS)]
    assert notes == ["No export-proceeds repatriation rule found (to verify)."]
    # The notes already there stay (append only).
    assert "Importers must be in the Padrón de Importadores." in MX.notes
    register = vr.load_register()
    (item,) = [i for i in register.items if i.id == "MX-NO-PROCEEDS-RULE"]
    assert item.country == "MX"
    _, result, _ = vr.build()
    assert result.marked_in.get("MX-NO-PROCEEDS-RULE")


def test_ac4_new_facts_have_register_entries() -> None:
    register = vr.load_register()
    anchored = {a.data for item in register.items for a in item.anchors if a.data}
    for key in (
        "pack:MX:tax_treatment:EXPORT_ZERO_RATE",
        "pack:MX:tax_treatment:EXPORT_ZERO_RATE:evidence",
        "pack:MX:e_invoice:CFDI",
        "pack:MX:programme:PROSEC",
    ):
        assert key in anchored


# ---------------------------------------------------------------------------------------------
# AC5: contents clean, and the endpoint shows the facts


class _Enabled:
    async def codes(self) -> list[str]:
        return []


class _Tenants:
    def __init__(self, country: str) -> None:
        self._tenant = SimpleNamespace(country=country, timezone="America/Mexico_City")

    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return self._tenant


@pytest.fixture
def mx_home(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        _Enabled(),  # type: ignore[arg-type]
        _Tenants("MX"),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    viewer = CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=Role.VIEWER,
        email="someone@example.test",
        permissions=permissions_for(Role.VIEWER),
    )
    app.dependency_overrides[get_country_pack_service] = lambda: built
    app.dependency_overrides[get_current_user] = lambda: viewer
    with clock.frozen_at(NOW):
        yield


async def test_ac5_mx_contents_and_endpoint(client: httpx.AsyncClient, mx_home: None) -> None:
    assert problems(MX) == []
    _, result, _ = vr.build()
    assert not [o for o in result.unregistered if o.path.startswith("app/packs/mx/")]
    assert not [d for d in result.unregistered_data if d.key.startswith("pack:MX:")]
    assert not [s for s in result.stale if s[0].startswith("MX-")]

    r = await client.get(f"{PACKS_URL}/MX")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["code"], body["home"]) == ("MX", True)

    zero = next(t for t in body["tax_treatments"] if t["code"] == "EXPORT_ZERO_RATE")
    assert (zero["effect"], zero["e_invoice"], zero["status"], zero["current"]) == (
        "zero_rated",
        "CFDI",
        "to_verify",
        True,
    )
    assert "cfdi_comercio_exterior" in zero["invoice_fields"]
    assert zero["evidence"]["documents"] == ["CUSTOMS_DEC"]
    assert zero["legal_basis"].startswith("Ley del IVA art. 29")
    assert zero["verify"]

    cfdi = next(s for s in body["e_invoice"] if s["code"] == "CFDI")
    assert (cfdi["reference_label"], cfdi["covers_exports"], cfdi["status"]) == (
        "Folio fiscal (UUID)",
        True,
        "to_verify",
    )
    assert re.fullmatch(cfdi["reference_pattern"], EXAMPLE_UUID)
    assert not re.fullmatch(cfdi["reference_pattern"], EXAMPLE_UUID[:-1])

    prosec = next(p for p in body["programmes"] if p["code"] == "PROSEC")
    assert (prosec["kind"], prosec["direction"], prosec["verified"]) == ("relief", "import", False)
    assert prosec["verify"]
    assert prosec["sources"]
    assert {"IMMEX", "DRAWBACK"} <= {p["code"] for p in body["programmes"]}

    assert any(n.startswith(NO_PROCEEDS) for n in body["notes"])
