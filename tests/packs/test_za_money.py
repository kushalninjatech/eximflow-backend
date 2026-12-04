"""South Africa pack, money (#167): exchange control on export proceeds as a realisation scheme,
and the Schedule 4 rebate and Schedule 5 drawback programmes with their claim windows. Every
datum cites its primary source and waits for an expert (ADR 0331)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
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
from app.packs.base import (
    BlockerAction,
    ClaimDates,
    ClaimWindow,
    IncentiveFacts,
    IncentiveProgram,
    ProgrammeKind,
    RealisationRequestKind,
    RequestFacts,
    RequestInvoice,
    RequestLimitMeasure,
    StageRecorder,
    add_months,
    check_request,
    request_rule,
)
from app.packs.registry import get_pack
from app.packs.za.payments import MANUAL
from app.schemas.auth import CurrentUser
from app.schemas.country_pack import request_rules_info
from app.services.country_pack_service import CountryPackService, tier_of
from scripts import verify_report as vr
from tests.packs.pack_contents import problems

ZA = get_pack("ZA")
RESBANK = "https://www.resbank.co.za/"
SARS = "https://www.sars.gov.za/"
BANKER = "Banker (ZA): "
BROKER = "Customs broker (ZA): "
REBATE, DRAWBACK = "SCHEDULE_4_REBATE", "SCHEDULE_5_DRAWBACK"
OURS = (REBATE, DRAWBACK)
REBATE_TYPES = ("ITEM_470_03_01", "ITEM_470_03_02", "ITEM_470_03_03", "ITEM_470_02")


def _programme(code: str) -> IncentiveProgram:
    found = ZA.incentive_program(code)
    assert found is not None, code
    return found


def _windows(p: IncentiveProgram) -> list[ClaimWindow]:
    return [*p.windows, *(w for t in p.claim_types for w in t.windows)]


def _facts(declaration: dict[str, object], **kw: object) -> IncentiveFacts:
    base: dict[str, object] = {
        "programme": DRAWBACK,
        "declaration_ref": "EXP-0001",
        "declaration_date": date(2026, 12, 1),
        "declaration": declaration,
        "invoice_ref": "INV-ZA-0001",
        "invoice_amount": Decimal("1000.00"),
        "invoice_currency": "USD",
        "realised": False,
        "today": date(2026, 12, 4),
    }
    base.update(kw)
    return IncentiveFacts(**base)  # type: ignore[arg-type]


def _registered() -> tuple[set[str], list[tuple[str, str]]]:
    register = vr.load_register()
    data = {a.data for item in register.items for a in item.anchors if a.data}
    texts = [(a.path, a.text) for item in register.items for a in item.anchors if a.text]
    return data, texts


# ---------------------------------------------------------------------------------------------
# AC1: the realisation scheme's periods cite the Manual section, each with what a banker checks


def test_ac1_realisation_only_sourced() -> None:
    scheme = ZA.realisation
    assert scheme is not None
    assert scheme.name == "Export proceeds (exchange control)"
    assert scheme.periods
    for period in scheme.periods:
        assert MANUAL in period.sources
        assert all(s.startswith(RESBANK) for s in period.sources)
        assert "B.18(B)(i)(b)" in period.basis
        assert period.verify is not None
        assert period.verify.startswith(BANKER)
    # Payment matched first, then a person records the authorised dealer's reference.
    first, *rest = scheme.stages
    assert first.recorded_by is StageRecorder.PAYMENT
    dealer = [s for s in rest if s.reference_label == "Authorised dealer reference"]
    assert dealer
    assert all(s.recorded_by is StageRecorder.PERSON for s in rest)
    # Nothing is filed or reported for the tenant.
    assert scheme.filing_name is None
    assert scheme.filing_draft is None
    assert not any(s.drafts_filing for s in scheme.stages)
    assert scheme.directions == (TradeDirection.EXPORT,)
    assert ZA.realisation_for(TradeDirection.EXPORT) is scheme
    assert ZA.realisation_for(TradeDirection.IMPORT) is None


def test_ac1_periods_parameters_and_notes_are_registered() -> None:
    data, texts = _registered()
    za_data = {d.key for d in vr.unverified_data() if d.country == "ZA"}
    assert "pack:ZA:period:..:all" in za_data
    params = {p.key: p for p in ZA.parameters}
    for key in ("export_credit_max_months", "export_proceeds_sale_days"):
        assert key in params
        assert all(s.startswith(RESBANK) for s in params[key].sources)
        assert (params[key].verify or "").startswith(BANKER)
    assert (params["export_credit_max_months"].value, params["export_credit_max_months"].unit) == (
        "12",
        "months",
    )
    assert (
        params["export_proceeds_sale_days"].value,
        params["export_proceeds_sale_days"].unit,
    ) == (
        "30",
        "days",
    )
    # Every ZA datum to verify, and each TODO(verify) note in this ticket's files, is registered.
    assert za_data <= data
    files = ["app/packs/za/payments.py", "app/packs/za/programmes.py"]
    notes = vr.occurrences(files)
    assert {o.path for o in notes} == set(files)
    for note in notes:
        assert any(path == note.path and text in note.text for path, text in texts), note


def test_ac1_goods_sale_parameter_is_sourced() -> None:
    goods = {p.key: p for p in ZA.parameters}["export_goods_sale_months"]
    assert (goods.value, goods.unit) == ("6", "months")
    assert MANUAL in goods.sources
    assert "B.18(B)(i)(a)" in (goods.applies_to or "")
    assert (goods.verify or "").startswith(BANKER)
    assert "B.18(B)(i)(a)" in (goods.verify or "")


def test_ac1_dealer_credit_is_a_sourced_extension_rule() -> None:
    scheme = ZA.realisation
    assert scheme is not None
    rule = request_rule(scheme, RealisationRequestKind.EXTENSION)
    assert rule is not None
    assert rule.authority == "Authorised dealer"
    assert rule.sources == (MANUAL,)
    assert rule.accessed_on == date(2026, 12, 4)
    assert not rule.verified
    assert (rule.verify or "").startswith(BANKER)
    assert "B.18(B)(i)(b)" in (rule.verify or "")
    assert rule.required_documents
    # The Manual's B.18 states no write-off or reduction: those requests are refused.
    assert request_rule(scheme, RealisationRequestKind.WRITE_OFF) is None
    assert request_rule(scheme, RealisationRequestKind.REDUCTION) is None
    (limit,) = rule.limits
    assert (limit.key, limit.measure, limit.value) == (
        "credit_up_to_12_months",
        RequestLimitMeasure.EXTENSION_MONTHS,
        Decimal(6),
    )
    assert (limit.sources, limit.accessed_on, limit.verified) == (
        (MANUAL,),
        date(2026, 12, 4),
        False,
    )
    assert (limit.verify or "").startswith(BANKER)
    # Exported 2026-12-01: due 2027-06-01; 12 months from shipment is 2027-12-01 (no warning),
    # a month later is above the limit (advisory: still recorded).
    invoice = RequestInvoice(ref="INV-ZA-0001", currency="USD", total=Decimal("1000.00"))
    deadline = add_months(date(2026, 12, 1), 6)

    def facts(requested: date) -> RequestFacts:
        return RequestFacts(
            on=date(2026, 12, 4),
            currency="USD",
            invoices=(invoice,),
            requested_date=requested,
            current_deadline=deadline,
        )

    assert check_request(rule, facts(date(2027, 12, 1))) == []
    (above,) = check_request(rule, facts(date(2028, 1, 1)))
    assert (above.code, above.limit, above.actual) == ("above_pack_limit", limit, Decimal(7))
    # The endpoint's realisation shows the rule.
    (shown,) = request_rules_info("ZA")
    assert (shown.kind, shown.authority) == ("extension", "Authorised dealer")
    assert (shown.limits[0].value, shown.limits[0].unit) == ("6", "months")


# ---------------------------------------------------------------------------------------------
# AC2: the deadline the sourced period gives (six months from the date, the invoice date standing
# in for shipment, as for India)


@pytest.mark.parametrize(
    ("exported", "currency", "due"),
    [
        (date(2026, 12, 1), "USD", date(2027, 6, 1)),
        (date(2026, 12, 1), "ZAR", date(2027, 6, 1)),
        (date(2026, 8, 31), "EUR", date(2027, 2, 28)),  # clamped to the month's end
        (date(2027, 8, 31), "USD", date(2028, 2, 29)),  # leap year
    ],
)
def test_ac2_deadline_from_period(exported: date, currency: str, due: date) -> None:
    scheme = ZA.realisation
    assert scheme is not None
    period = scheme.period_for(exported, currency)
    assert period is not None
    assert period.months == 6
    months = scheme.deadline_months_for(exported, currency)
    assert months == 6
    assert add_months(exported, months) == due


# ---------------------------------------------------------------------------------------------
# AC3: the programmes cite their sources; their windows are unverified and say what to check


@pytest.mark.parametrize("code", OURS)
def test_ac3_programmes_unverified(code: str) -> None:
    p = _programme(code)
    assert p.sources
    assert all(s.startswith(SARS) for s in p.sources)
    assert not p.verified
    assert (p.verify or "").startswith(BROKER)
    assert p.steps
    assert p.records
    windows = _windows(p)
    assert windows
    for w in windows:
        assert not w.verified
        assert (w.verify or "").startswith(BROKER)
        assert w.sources
        assert all(s.startswith(SARS) for s in w.sources)
        assert w.basis.strip()
    data, _ = _registered()
    assert f"pack:ZA:programme:{code}" in data


def test_ac3_programme_kinds_and_the_relief_that_stays() -> None:
    rebate, drawback = _programme(REBATE), _programme(DRAWBACK)
    assert (rebate.kind, rebate.direction) == (ProgrammeKind.RELIEF, TradeDirection.IMPORT)
    assert (drawback.kind, drawback.direction) == (ProgrammeKind.DRAWBACK, TradeDirection.EXPORT)
    sez = _programme("SEZ")
    assert sez.kind is ProgrammeKind.RELIEF


@pytest.mark.parametrize(
    ("claim_type", "due"),
    [
        ("ITEM_470_03_01", date(2027, 12, 1)),  # 12 months from the date of entry
        ("ITEM_470_03_02", date(2027, 12, 1)),
        ("ITEM_470_03_03", date(2029, 12, 1)),  # 3 years
        ("ITEM_470_02", date(2027, 6, 1)),  # 6 months
    ],
)
def test_ac3_rebate_export_period_counts_from_entry(claim_type: str, due: date) -> None:
    rebate = _programme(REBATE)
    found = rebate.deadline(claim_type, ClaimDates(declaration_date=date(2026, 12, 1)))
    assert found is not None
    assert (found.on, found.window.verified) == (due, False)
    assert "Note 3" in found.window.basis


def test_ac3_other_rebate_items_have_no_deadline() -> None:
    rebate = _programme(REBATE)
    assert set(REBATE_TYPES) <= {t.code for t in rebate.claim_types}
    assert rebate.deadline("OTHER_ITEM", ClaimDates(declaration_date=date(2026, 12, 1))) is None


def test_ac3_drawback_window_counts_from_export_and_never_blocks() -> None:
    drawback = _programme(DRAWBACK)
    found = drawback.deadline(None, ClaimDates(declaration_date=date(2026, 12, 1)))
    assert found is not None
    assert found.on == date(2027, 6, 1)
    assert not found.window.verified
    assert not found.window.lapses  # unverified: shown, never blocking


def test_ac3_drawback_needs_the_item_on_the_export_declaration() -> None:
    drawback = _programme(DRAWBACK)
    (blocker,) = drawback.blockers(_facts({}))
    assert blocker.code == "drawback_item_missing"
    assert blocker.action is BlockerAction.AMEND_DECLARATION
    assert blocker.correction
    assert drawback.blockers(_facts({"drawback_item_declared": True})) == ()
    (missing,) = drawback.blockers(_facts({}, declaration_ref=None, declaration_date=None))
    assert missing.code == "declaration_missing"


def test_ac3_rebate_claim_needs_its_type() -> None:
    rebate = _programme(REBATE)
    codes = [b.code for b in rebate.blockers(_facts({}, programme=REBATE))]
    assert "claim_type_missing" in codes
    chosen = rebate.blockers(_facts({}, programme=REBATE, claim_type="ITEM_470_03_01"))
    assert chosen == ()


# ---------------------------------------------------------------------------------------------
# AC4: the contents check is clean and the endpoint shows the scheme and programmes

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)


class _Enabled:
    async def codes(self) -> list[str]:
        return ["ZA"]


class _Tenants:
    async def get(self, _tenant_id: uuid.UUID) -> Any:
        return SimpleNamespace(country="ZA", timezone="Africa/Johannesburg")


@pytest.fixture
def za_service(app: FastAPI) -> Iterator[None]:
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.HUMAN, actor_id=uuid.uuid4())
    built = CountryPackService(
        ctx,
        _Enabled(),  # type: ignore[arg-type]
        _Tenants(),  # type: ignore[arg-type]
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


@pytest.mark.usefixtures("za_service")
async def test_ac4_za_contents_and_endpoint(client: httpx.AsyncClient) -> None:
    assert problems(ZA) == []
    rows = {r.row.value: r.depth.value for r in tier_of(ZA).rows}
    assert rows["proceeds"] == "deep"
    assert rows["incentives"] == "deep"

    r = await client.get("/api/v1/country-packs/ZA")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["realises_proceeds"] is True
    realisation = body["realisation"]
    assert realisation["name"] == "Export proceeds (exchange control)"
    stages = {s["code"]: s for s in realisation["stages"]}
    assert stages["proceeds_received"]["recorded_by"] == "payment"
    assert stages["proceeds_sold_or_cfc"]["reference_label"] == "Authorised dealer reference"
    params = {p["key"]: p for p in body["parameters_list"]}
    period = params["realisation_period"]
    assert (period["value"], period["unit"], period["current"]) == ("6", "months", True)
    assert period["verify"].startswith(BANKER)
    assert MANUAL in period["sources"]
    assert params["export_proceeds_sale_days"]["value"] == "30"
    programmes = {p["code"]: p for p in body["programmes"]}
    assert {*OURS, "SEZ"} <= set(programmes)
    drawback = programmes[DRAWBACK]
    assert (drawback["kind"], drawback["verified"]) == ("drawback", False)
    assert drawback["windows"][0]["months"] == 6
    assert drawback["windows"][0]["verified"] is False
    assert "drawback_item_declared" in drawback["declaration_fields"]
    rebate = programmes[REBATE]
    types = {t["code"]: t for t in rebate["claim_types"]}
    assert set(REBATE_TYPES) <= set(types)
    assert types["ITEM_470_03_03"]["windows"][0]["months"] == 36
    assert all(w["verify"] for t in types.values() for w in t["windows"])
