"""US pack (#183): registrations (importer number, customs bond, FDA food facility), the Section
321 de minimis suspension as an effective-dated parameter, the no-federal-VAT and no-proceeds
notes, document languages and destination notes. Hermetic: the country-pack endpoint runs over
in-memory repositories with auth overridden, as in `tests/api/test_country_packs_endpoints.py`."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_country_pack_service, get_current_user
from app.core import clock
from app.core.constants import ActorType, Role
from app.core.permissions import permissions_for
from app.core.tenancy import TenantContext
from app.packs.facts import FactStatus
from app.packs.registry import get_pack
from app.packs.us import drawback, facts
from app.packs.us.pack import validate_ein
from app.packs.us.registrations import (
    CUSTOMS_BOND,
    FDA_FACILITY,
    IMPORTER_NUMBER,
    validate_importer_number,
)
from app.schemas.auth import CurrentUser
from app.services.country_pack_service import CountryPackService
from app.validators.codes import ValidationCode
from scripts import verify_report as vr
from tests.packs import pack_contents

PACKS = "/api/v1/country-packs"
REGISTER = vr.ROOT / vr.REGISTER


# ------------------------------------------------------------------------------------- AC1


def test_ac1_importer_number_with_suffix() -> None:
    pack = get_pack("US")
    with_suffix = pack.validate_registration("IMPORTER_NUMBER", "12-3456789-01")
    assert with_suffix.ok, with_suffix.message
    assert with_suffix.value == "12345678901"  # suffix kept
    plain = pack.validate_registration("importer_number", " 12-3456789 ")
    assert plain.ok, plain.message
    assert plain.value == "123456789"  # no suffix invented (CBP assigns 00 itself)
    # The EIN part goes through the EIN validator: an unissued campus prefix is refused.
    bad = pack.validate_registration("IMPORTER_NUMBER", "00-3456789-01")
    assert not bad.ok
    assert bad.code == ValidationCode.TAX_ID_PREFIX
    assert not validate_ein("003456789").ok
    assert bad.message


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("123456789AB", "123456789AB"),  # letters allowed (19 CFR 24.5(d))
        ("12 3456789 a1", "123456789A1"),
        ("98-7654321-00", "98765432100"),
    ],
)
def test_importer_number_suffixes_may_be_letters_or_digits(raw: str, value: str) -> None:
    result = validate_importer_number(raw)
    assert result.ok, result.message
    assert result.value == value


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("", ValidationCode.REQUIRED),
        ("12-3456789-0I", ValidationCode.TAX_ID_FORMAT),  # I, O and Z are never suffixes
        ("12-3456789-O1", ValidationCode.TAX_ID_FORMAT),
        ("12-3456789-Z9", ValidationCode.TAX_ID_FORMAT),
        ("12-3456789-1", ValidationCode.TAX_ID_FORMAT),
        ("12-3456789-123", ValidationCode.TAX_ID_FORMAT),
        ("12-345678", ValidationCode.TAX_ID_FORMAT),
        ("07-3456789", ValidationCode.TAX_ID_PREFIX),
        ("89-3456789-01", ValidationCode.TAX_ID_PREFIX),
    ],
)
def test_importer_number_refuses_bad_shapes_and_prefixes(raw: str, code: str) -> None:
    result = validate_importer_number(raw)
    assert not result.ok
    assert result.code == code
    assert result.message


def test_importer_number_is_listed_first_and_allows_one_per_branch() -> None:
    codes = [t.code for t in get_pack("US").registration_types()]
    assert codes == ["IMPORTER_NUMBER", "CUSTOMS_BOND", "FDA_FACILITY", "EIN", "OTHER"]
    assert IMPORTER_NUMBER.name == "Importer number (CBP Form 5106)"
    assert IMPORTER_NUMBER.multiple
    assert not IMPORTER_NUMBER.expires


# ------------------------------------------------------------------------------------- AC2


def test_ac2_bond_and_fda_registrations() -> None:
    pack = get_pack("US")
    bond = pack.registration_type("customs_bond")
    fda = pack.registration_type("FDA_FACILITY")
    assert bond is CUSTOMS_BOND
    assert fda is FDA_FACILITY
    assert (bond.name, bond.expires) == ("Customs bond", True)
    assert "single transaction or continuous" in bond.hint
    assert (fda.name, fda.expires) == ("FDA food facility registration", True)
    assert "even-numbered year" in fda.hint
    # Neither number has a sourced shape: free text, with a TODO(verify) and a register entry.
    assert bond.validator is None
    assert fda.validator is None
    ok = pack.validate_registration("FDA_FACILITY", "  1234 5678 901 ")
    assert (ok.ok, ok.value) == (True, "1234 5678 901")
    blank = pack.validate_registration("CUSTOMS_BOND", "   ")
    assert (blank.ok, blank.code) == (False, ValidationCode.REQUIRED)
    register = vr.load_register(REGISTER)
    ids = {item.id for item in register.items}
    assert {"US-CUSTOMS-BOND-NUMBER", "US-FDA-FACILITY-NUMBER", "US-IMPORTER-NUMBER-SSN-CBP"} <= ids


# ------------------------------------------------------------------------------------- AC3


def _user() -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        role=Role.VIEWER,
        email="someone@example.test",
        permissions=permissions_for(Role.VIEWER),
    )


class _Enabled:
    async def codes(self) -> list[str]:
        return ["US"]


class _Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="US", timezone="America/New_York")


@pytest.fixture
def us_pack_api(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    service = CountryPackService(
        ctx,
        _Enabled(),  # type: ignore[arg-type]
        _Tenants(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]  # reads write no audit
        None,  # type: ignore[arg-type]
    )
    app.dependency_overrides[get_country_pack_service] = lambda: service
    app.dependency_overrides[get_current_user] = _user
    yield
    app.dependency_overrides.clear()


async def _read_us(client: httpx.AsyncClient, on: datetime) -> dict[str, Any]:
    with clock.frozen_at(on):
        r = await client.get(f"{PACKS}/US")
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _de_minimis(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["key"]: p for p in body["parameters_list"] if p["key"].startswith("section_321")}


@pytest.mark.usefixtures("us_pack_api")
async def test_ac3_de_minimis_suspension_dated(client: httpx.AsyncClient) -> None:
    body = await _read_us(client, datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    params = _de_minimis(body)
    suspended = params["section_321_de_minimis_suspended"]
    assert suspended["value"] == "suspended"
    assert suspended["effective_from"] == "2025-08-29"  # E.O. 14324, 90 FR 37775
    assert suspended["effective_to"] == "2027-06-30"
    assert suspended["current"] is True  # an import dated 2026-12-15: de minimis suspended
    assert suspended["verify"]
    assert facts.FR_DE_MINIMIS_ALL_MODES in suspended["sources"]
    assert facts.FR_DE_MINIMIS_POSTAL in suspended["sources"]
    assert "10.151(b)" in suspended["applies_to"]
    assert "145.31(b)" in suspended["applies_to"]
    repealed = params["section_321_de_minimis_repealed"]
    assert (repealed["value"], repealed["effective_from"], repealed["effective_to"]) == (
        "repealed",
        "2027-07-01",
        None,
    )
    assert repealed["current"] is False
    assert repealed["verify"]


@pytest.mark.usefixtures("us_pack_api")
async def test_de_minimis_windows_follow_the_date(client: httpx.AsyncClient) -> None:
    before = _de_minimis(await _read_us(client, datetime(2025, 8, 28, 12, 0, tzinfo=UTC)))
    assert [p["current"] for p in before.values()] == [False, False]
    after = _de_minimis(await _read_us(client, datetime(2027, 7, 1, 12, 0, tzinfo=UTC)))
    assert after["section_321_de_minimis_suspended"]["current"] is False
    assert after["section_321_de_minimis_repealed"]["current"] is True


@pytest.mark.usefixtures("us_pack_api")
async def test_us_detail_shows_registrations_languages_and_notes(
    client: httpx.AsyncClient,
) -> None:
    body = await _read_us(client, datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    assert [r["code"] for r in body["registrations"]][:3] == [
        "IMPORTER_NUMBER",
        "CUSTOMS_BOND",
        "FDA_FACILITY",
    ]
    languages = {d["document"]: d for d in body["document_languages"]}
    assert set(languages) == {"CI", "CUSTOMS_DEC"}
    assert languages["CI"]["languages"] == ["en"]
    assert languages["CI"]["status"] == "to_verify"
    assert facts.NO_FEDERAL_VAT_NOTE in body["notes"]
    assert facts.NO_PROCEEDS_REGIME_NOTE in body["notes"]


# ------------------------------------------------------------------------------------- AC4


def _anchored(item_id: str, path: str, text: str) -> bool:
    register = vr.load_register(REGISTER)
    item = next(i for i in register.items if i.id == item_id)
    return any(a.path == path and a.text == text for a in item.anchors)


def test_ac4_no_vat_no_proceeds_notes() -> None:
    notes = get_pack("US").notes
    assert facts.NO_FEDERAL_VAT_NOTE in notes
    assert facts.NO_PROCEEDS_REGIME_NOTE in notes
    assert "no federal VAT" in facts.NO_FEDERAL_VAT_NOTE
    assert "no export-proceeds regime" in facts.NO_PROCEEDS_REGIME_NOTE
    # Each is a TODO(verify) in the facts module, with its own register entry.
    source = (vr.ROOT / "app/packs/us/facts.py").read_text(encoding="utf-8")
    vat_text = "no federal VAT or GST on exports or imports"
    proceeds_text = "no export-proceeds regime (repatriation"
    assert f"TODO(verify): {vat_text}" in source
    assert f"TODO(verify): {proceeds_text}" in source
    assert _anchored("US-NO-FEDERAL-VAT", "app/packs/us/facts.py", vat_text)
    assert _anchored("US-NO-PROCEEDS-REGIME", "app/packs/us/facts.py", proceeds_text)


def test_destination_notes_cite_their_rules() -> None:
    notes = get_pack("US").notes
    assert any("Importer Security Filing" in n and "prior notice" in n for n in notes)
    assert any("16 USC 3372(f)" in n for n in notes)
    assert any("Uyghur Forced Labor Prevention Act" in n for n in notes)
    # Each destination note is a TODO(verify) with its own register entry.
    register = vr.load_register(REGISTER)
    ids = {item.id for item in register.items}
    assert {"US-ISF-FDA-PRIOR-NOTICE-NOTE", "US-LACEY-ACT-SCOPE", "US-UFLPA-PRESUMPTION"} <= ids
    assert not any(pack_contents.AGENT_WORD.search(n) for n in notes)


# ------------------------------------------------------------------------------------- AC5


# The US constants that existed before #183, and the SHA-256 of their repr on `dev` at the time
# (the repr is stable across hash seeds: no sets, no addresses). Editing any of them, or a type
# they are built from, changes it; refresh the digest only with a reviewed change to those facts.
_EXISTING_US_CONSTANTS = (
    "ECFR", "TRADE_RECORDS", "DCS_LEGEND", "TAX_TREATMENTS", "RETENTION", "CUSTOMS_VALUE_RULES",
    "ADVANCE_FILINGS", "CALENDAR", "RESIDENCY",
)  # fmt: skip
_EXISTING_US_DIGEST = "c81235571215d31b73332bf20b8aab07bb4c10ac0f1dea14b9a398640a6e343c"


def test_ac5_existing_facts_unchanged() -> None:
    existing = repr(tuple(getattr(facts, name) for name in _EXISTING_US_CONSTANTS))
    assert hashlib.sha256(existing.encode()).hexdigest() == _EXISTING_US_DIGEST
    pack = get_pack("US")
    # The verified constants are the pack's, untouched and in place.
    assert pack.tax_treatments is facts.TAX_TREATMENTS
    assert pack.retention is facts.RETENTION
    assert pack.customs_value is facts.CUSTOMS_VALUE_RULES
    assert pack.advance_filings is facts.ADVANCE_FILINGS
    assert pack.calendar is facts.CALENDAR
    assert pack.residency is facts.RESIDENCY
    assert all(f.status is FactStatus.VERIFIED for f in facts.TAX_TREATMENTS)
    assert [t.code for t in pack.tax_ids] == ["EIN"]
    # New rows are appended after the existing ones.
    assert pack.parameters[: len(drawback.PARAMETERS)] == drawback.PARAMETERS
    assert pack.notes[0].startswith("Corporations may choose their tax year")
    assert pack.notes[1:] == facts.NOTES
    # Every added fact is to verify, and the pack contents check is clean.
    assert all(d.status is FactStatus.TO_VERIFY for d in pack.document_languages)
    assert all(p.verify for p in facts.DE_MINIMIS_PARAMETERS)
    assert pack_contents.problems(pack) == []
    # The register covers everything added (`make verify-report-check`).
    _, result, report = vr.build(vr.ROOT)
    assert result.ok, vr.explain(result)
    assert (vr.ROOT / vr.REPORT).read_text(encoding="utf-8") == report


def test_de_minimis_dates_are_the_sourced_ones() -> None:
    suspended, repealed = facts.DE_MINIMIS_PARAMETERS
    assert suspended.effective_from == date(2025, 8, 29)
    assert repealed.effective_from == date(2027, 7, 1)
    assert suspended.effective_to is not None
    assert (repealed.effective_from - suspended.effective_to).days == 1
