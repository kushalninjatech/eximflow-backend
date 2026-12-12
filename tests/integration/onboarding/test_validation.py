"""Checks of onboarding proposals (#689, ADR 0724): the importers' errors, home-schedule HS
warnings, registration rules, bank required fields, and duplicates of existing records. Values are
never altered. Synthetic data only."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from app.core.constants import ActorType
from app.core.onboarding_constants import ProposalKind, ProposalSource, ProposalStatus
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.company import CompanyBankAccount, CompanyRegistration
from app.models.onboarding_import import OnboardingProposal
from app.models.party import Party
from app.models.product import Product
from app.services.onboarding.validation import Validation, validate_proposals
from tests.integration.conftest import Workspace

GSTIN = "27AAPFU0939F1ZV"
GSTIN_BAD_CHECK = "27AAPFU0939F1ZW"
IBAN = "DE89 3704 0044 0532 0130 00"
ACCOUNT = "0012345678"


def ctx_for(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def _proposal(
    ws: Workspace,
    kind: ProposalKind,
    values: dict[str, str],
    *,
    edits: dict[str, str] | None = None,
    warnings: list[dict[str, Any]] | None = None,
) -> OnboardingProposal:
    return OnboardingProposal(
        id=uuid.uuid4(),
        tenant_id=ws.tenant_id,
        onboarding_import_id=uuid.uuid4(),
        kind=kind,
        status=ProposalStatus.PROPOSED,
        source=ProposalSource.AI,
        values=values,
        edits=edits or {},
        warnings=warnings or [],
    )


async def _validate(
    ws: Workspace, *proposals: OnboardingProposal, home: str = "IN"
) -> list[Validation]:
    async with tenant_session(ctx_for(ws), ws.sessions) as session:
        found = await validate_proposals(
            ctx_for(ws), session, home_country=home, proposals=list(proposals)
        )
    return [found[p.id] for p in proposals]


def _codes(issues: tuple[Any, ...]) -> set[str]:
    return {i.code for i in issues}


async def test_party_tax_id_error(ws: Workspace) -> None:
    base = {"legal_name": "Synthetic Buyer Pvt Ltd", "roles": "customer", "country": "IN"}
    bad = _proposal(ws, ProposalKind.PARTY, {**base, "tax_id": GSTIN_BAD_CHECK})
    good = _proposal(ws, ProposalKind.PARTY, {**base, "legal_name": "Other Buyer", "tax_id": GSTIN})
    # A person's edit fixes the number: the checks run on values with edits applied.
    fixed = _proposal(
        ws,
        ProposalKind.PARTY,
        {**base, "legal_name": "Third Buyer", "tax_id": GSTIN_BAD_CHECK},
        edits={"tax_id": GSTIN},
    )
    no_country = _proposal(ws, ProposalKind.PARTY, {"legal_name": "No Country Ltd"})

    r_bad, r_good, r_fixed, r_no_country = await _validate(ws, bad, good, fixed, no_country)

    # The importer accepts such an id as unverified, so it is a warning, not an error.
    assert not r_bad.errors
    assert _codes(r_bad.warnings) == {"tax_id_checksum"}
    assert "check character" in r_bad.warnings[0].message
    assert r_bad.warnings[0].field == "tax_id"
    assert not r_good.errors
    assert not r_good.warnings
    assert not r_fixed.errors
    assert not r_fixed.warnings
    assert any(e.field == "country" for e in r_no_country.errors)
    # Validation never changes a value.
    assert bad.values["tax_id"] == GSTIN_BAD_CHECK


async def test_hs_warning_not_fixed(ws: Workspace) -> None:
    short = _proposal(
        ws, ProposalKind.PRODUCT, {"sku": "CUM-1", "name": "Cumin", "hs_code": "090931"}
    )
    full = _proposal(
        ws, ProposalKind.PRODUCT, {"sku": "CUM-2", "name": "Cumin whole", "hs_code": "09093129"}
    )
    none = _proposal(ws, ProposalKind.PRODUCT, {"sku": "CUM-3", "name": "Cumin none"})
    broken = _proposal(
        ws, ProposalKind.PRODUCT, {"sku": "CUM-4", "name": "Cumin x", "hs_code": "ab"}
    )

    r_short, r_full, r_none, r_broken = await _validate(ws, short, full, none, broken)

    assert _codes(r_short.warnings) == {"hs_not_in_home_schedule"}
    assert "ITC-HS" in r_short.warnings[0].message
    assert "8" in r_short.warnings[0].message
    assert not r_short.errors
    assert short.values["hs_code"] == "090931"
    assert not r_full.warnings
    assert not r_none.warnings
    # A code the importer already refuses is an error, not also a schedule warning.
    assert r_broken.errors
    assert not r_broken.warnings
    # Another home country has another schedule: the same code is fine for a 6-digit one.
    (r_de,) = await _validate(ws, short, home="DE")
    assert not r_de.errors


async def test_registration_rules(ws: Workspace) -> None:
    reg = ProposalKind.COMPANY_REGISTRATION
    single = _proposal(ws, reg, {"number": GSTIN, "country": "IN"})
    unclear = _proposal(ws, reg, {"number": "AAPFU0939F", "country": "IN"})
    invalid = _proposal(ws, reg, {"number": "NOT A NUMBER", "country": "IN"})
    lapses = _proposal(ws, reg, {"type_code": "RCMC", "number": "RCMC/123/2025", "country": "IN"})
    dated = _proposal(
        ws,
        reg,
        {"type_code": "RCMC", "number": "RCMC/123/2025", "country": "IN", "valid_to": "2030-03-31"},
    )
    bad_date = _proposal(
        ws, reg, {"type_code": "RCMC", "number": "RCMC/1", "valid_to": "31/03/2030"}
    )
    wrong_type = _proposal(ws, reg, {"type_code": "GSTIN", "number": "12345", "country": "IN"})
    fixed_type = _proposal(
        ws, reg, {"number": "AAPFU0939F", "country": "IN"}, edits={"type_code": "PAN"}
    )

    results = await _validate(
        ws, single, unclear, invalid, lapses, dated, bad_date, wrong_type, fixed_type
    )
    r_single, r_unclear, r_invalid, r_lapses, r_dated, r_bad_date, r_wrong, r_fixed = results

    assert not r_single.errors
    assert not r_single.warnings
    assert not r_unclear.errors
    assert _codes(r_unclear.warnings) == {"registration_type_unclear"}
    assert "IEC" in r_unclear.warnings[0].message
    assert "PAN" in r_unclear.warnings[0].message
    assert _codes(r_invalid.errors) == {"registration_invalid"}
    assert _codes(r_lapses.errors) == {"registration_valid_to_required"}
    assert not r_dated.errors
    assert _codes(r_bad_date.errors) == {"date_invalid"}
    assert _codes(r_wrong.errors) == {"registration_invalid"}
    assert not r_fixed.errors
    assert not r_fixed.warnings
    assert unclear.values == {"number": "AAPFU0939F", "country": "IN"}


async def test_bank_required_fields(ws: Workspace) -> None:
    bank = ProposalKind.COMPANY_BANK_ACCOUNT
    full = {
        "label": "Main",
        "currency": "EUR",
        "country": "DE",
        "account_holder": "Synthetic Exports",
        "bank_name": "Example Bank",
        "iban": IBAN,
    }
    no_currency = _proposal(ws, bank, {k: v for k, v in full.items() if k != "currency"})
    complete = _proposal(ws, bank, full)
    edited = _proposal(
        ws, bank, {k: v for k, v in full.items() if k != "label"}, edits={"label": "X"}
    )

    r_missing, r_complete, r_edited = await _validate(ws, no_currency, complete, edited)

    assert [(e.field, e.code) for e in r_missing.errors] == [("currency", "required")]
    assert not r_complete.errors
    assert not r_edited.errors
    for result in (r_missing, r_complete, r_edited):
        for issue in (*result.errors, *result.warnings):
            assert IBAN not in issue.message
            assert "3704" not in issue.message


async def test_numbering_series_rules(ws: Workspace) -> None:
    series = ProposalKind.NUMBERING_SERIES
    ok = _proposal(
        ws,
        series,
        {
            "key": "invoice",
            "template": "EXP/{fy}/{seq:3}",
            "reset": "fiscal_year",
            "next_value": "5",
        },
    )
    bad = _proposal(
        ws,
        series,
        {"key": "invoice", "template": "EXP/{nope}", "reset": "weekly", "next_value": "0"},
    )
    r_ok, r_bad = await _validate(ws, ok, bad)
    assert not r_ok.errors
    assert {e.field for e in r_bad.errors} == {"template", "reset", "next_value"}


async def test_inference_warnings_stay_until_edited(ws: Workspace) -> None:
    warning = {"field": "sku", "code": "sku_generated", "message": "x"}
    kept = _proposal(
        ws, ProposalKind.PRODUCT, {"sku": "CUM-9", "name": "Cumin"}, warnings=[warning]
    )
    edited = _proposal(
        ws,
        ProposalKind.PRODUCT,
        {"sku": "CUM-9", "name": "Cumin"},
        edits={"sku": "MINE-1"},
        warnings=[warning],
    )
    r_kept, r_edited = await _validate(ws, kept, edited)
    assert _codes(r_kept.warnings) == {"sku_generated"}
    assert not r_edited.warnings


async def _fingerprint(ws: Workspace) -> list[tuple[Any, ...]]:
    out: list[tuple[Any, ...]] = []
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        for model in (Party, Product, CompanyRegistration, CompanyBankAccount):
            for row in (await s.execute(select(model))).scalars():
                out.append((model.__name__, row.id, row.version, row.updated_at))
    return sorted(out, key=lambda t: (t[0], str(t[1])))


async def test_existing_records_flagged_not_changed(ws: Workspace) -> None:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        party = Party(
            tenant_id=ws.tenant_id,
            legal_name="Synthetic Buyer Pvt Ltd",
            roles=["customer"],
            country="IN",
            tax_ids=[{"type": "GSTIN", "value": GSTIN}],
        )
        product = Product(tenant_id=ws.tenant_id, sku="CUM-1", name="Cumin", unit="KGM")
        registration = CompanyRegistration(
            tenant_id=ws.tenant_id, country="IN", type_code="GSTIN", number=GSTIN
        )
        account = CompanyBankAccount(
            tenant_id=ws.tenant_id,
            label="Main",
            currency="EUR",
            country="DE",
            account_holder="Synthetic Exports",
            bank_name="Example Bank",
            iban=IBAN,
            account_number=ACCOUNT,
        )
        s.add_all([party, product, registration, account])
        await s.flush()
        ids = (party.id, product.id, registration.id, account.id)
    before = await _fingerprint(ws)

    p_party = _proposal(
        ws,
        ProposalKind.PARTY,
        {"legal_name": "SYNTHETIC BUYER", "roles": "customer", "country": "IN", "tax_id": GSTIN},
    )
    p_product = _proposal(ws, ProposalKind.PRODUCT, {"sku": "cum-1", "name": "Cumin seeds"})
    p_reg = _proposal(
        ws, ProposalKind.COMPANY_REGISTRATION, {"number": GSTIN.lower(), "country": "IN"}
    )
    full = {
        "label": "Copy",
        "currency": "EUR",
        "country": "DE",
        "account_holder": "Synthetic Exports",
        "bank_name": "Example Bank",
    }
    p_iban = _proposal(
        ws, ProposalKind.COMPANY_BANK_ACCOUNT, {**full, "iban": "de89370400440532013000"}
    )
    p_acct = _proposal(
        ws, ProposalKind.COMPANY_BANK_ACCOUNT, {**full, "account_number": "00-1234 5678"}
    )
    p_new = _proposal(ws, ProposalKind.COMPANY_BANK_ACCOUNT, {**full, "account_number": "99999"})

    results = await _validate(ws, p_party, p_product, p_reg, p_iban, p_acct, p_new)
    r_party, r_product, r_reg, r_iban, r_acct, r_new = results

    assert r_party.duplicate_of == ("party", ids[0])
    assert r_party.duplicate_reason
    assert r_product.duplicate_of == ("product", ids[1])
    assert r_product.duplicate_reason
    assert r_reg.duplicate_of == ("company_registration", ids[2])
    assert r_iban.duplicate_of == ("company_bank_account", ids[3])
    assert r_acct.duplicate_of == ("company_bank_account", ids[3])
    assert r_new.duplicate_of is None
    for result in (r_iban, r_acct):
        assert result.duplicate_reason
        assert "3704" not in result.duplicate_reason
        assert "5678" not in result.duplicate_reason
    # Nothing was written to the existing records.
    assert await _fingerprint(ws) == before


async def test_two_new_proposals_do_not_duplicate_each_other(ws: Workspace) -> None:
    one = _proposal(ws, ProposalKind.PRODUCT, {"sku": "NEW-1", "name": "Brand new"})
    two = _proposal(ws, ProposalKind.PRODUCT, {"sku": "NEW-1", "name": "Brand new"})
    r_one, r_two = await _validate(ws, one, two)
    assert r_one.duplicate_of is None
    assert r_two.duplicate_of is None


async def test_other_tenant_records_do_not_count(ws: Workspace, other_ws: Workspace) -> None:
    async with tenant_session(ctx_for(other_ws), other_ws.sessions) as s:
        s.add(Product(tenant_id=other_ws.tenant_id, sku="CUM-1", name="Cumin", unit="KGM"))
        s.add(
            CompanyRegistration(
                tenant_id=other_ws.tenant_id, country="IN", type_code="GSTIN", number=GSTIN
            )
        )
    product = _proposal(ws, ProposalKind.PRODUCT, {"sku": "CUM-1", "name": "Cumin"})
    reg = _proposal(ws, ProposalKind.COMPANY_REGISTRATION, {"number": GSTIN, "country": "IN"})
    r_product, r_reg = await _validate(ws, product, reg)
    assert r_product.duplicate_of is None
    assert r_reg.duplicate_of is None
