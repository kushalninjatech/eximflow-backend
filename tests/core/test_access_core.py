"""Pure helpers of access and company setup: roles, images, masking, payment terms."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.access_constants import PaymentTermKind as K
from app.core.access_constants import PaymentTermTrigger as T
from app.core.constants import Role
from app.core.images import ImageRules, check_image, image_info
from app.core.masking import last4, mask_tail
from app.core.payment_terms import (
    TermComponent,
    advance_percent,
    components_problem,
    credit_days,
    describe,
)
from app.core.permissions import (
    ROLE_ORDER,
    ROLE_PERMISSIONS,
    Permission,
    can_reveal_bank_details,
    permissions_for,
)
from tests.access_support import jpeg, png

# ---------------------------------------------------------------- roles


def test_ops_is_an_alias_of_operations_and_still_parses() -> None:
    assert Role.OPS is Role.OPERATIONS
    assert Role("ops") is Role.OPERATIONS
    assert Role("operations").value == "operations"
    assert [r.value for r in Role] == [
        "owner", "admin", "sales", "operations", "purchasing", "finance", "viewer"
    ]  # fmt: skip


def test_every_role_has_permissions_and_a_display_slot() -> None:
    assert set(ROLE_PERMISSIONS) == set(Role)
    assert tuple(ROLE_ORDER) == tuple(Role)


@pytest.mark.parametrize(
    ("role", "reveal", "write", "verify"),
    [
        (Role.OWNER, True, True, True),
        (Role.ADMIN, False, True, False),
        (Role.SALES, False, False, False),
        (Role.OPERATIONS, False, False, False),
        (Role.PURCHASING, False, True, False),
        (Role.FINANCE, True, True, True),
        (Role.VIEWER, False, False, False),
    ],
)
def test_bank_permission_matrix(role: Role, reveal: bool, write: bool, verify: bool) -> None:
    perms = permissions_for(role)
    assert can_reveal_bank_details(perms) is reveal
    assert (Permission.BANK_WRITE in perms) is write
    assert (Permission.BANK_VERIFY in perms) is verify


def test_admin_neither_moves_money_nor_exports_the_workspace() -> None:
    admin = permissions_for(Role.ADMIN)
    assert Permission.FINANCE_WRITE not in admin
    assert Permission.WORKSPACE_DATA not in admin
    assert Permission.MEMBERS_MANAGE in admin


# ---------------------------------------------------------------- images


def test_png_and_jpeg_sizes_come_from_the_header() -> None:
    p = image_info(png(321, 45))
    j = image_info(jpeg(640, 200))
    assert p is not None
    assert (p.mime_type, p.width, p.height) == ("image/png", 321, 45)
    assert j is not None
    assert (j.mime_type, j.width, j.height) == ("image/jpeg", 640, 200)


@pytest.mark.parametrize(
    "data", [b"", b"GIF89a....", b"%PDF-1.7 not an image", b"\x89PNG\r\n\x1a\n" + b"\0" * 4]
)
def test_non_images_have_no_info(data: bytes) -> None:
    assert image_info(data) is None


def test_truncated_jpeg_has_no_info() -> None:
    assert image_info(jpeg()[:20]) is None


def test_check_image_reasons() -> None:
    rules = ImageRules(max_bytes=50_000, min_side=16, max_side=1000)
    assert check_image(b"x" * 60_000, rules) == "too_large"
    assert check_image(b"plain text", rules) == "not_image"
    assert check_image(png(8, 8), rules) == "size"
    assert check_image(png(1200, 50), rules) == "size"
    ok = check_image(png(100, 40), rules)
    assert not isinstance(ok, str)
    assert ok.width == 100


# ---------------------------------------------------------------- masking


@pytest.mark.parametrize(
    ("value", "masked"),
    [
        (None, None),
        ("", ""),
        ("12 34", "••••"),
        ("123456", "••••••"),
        ("DE89 3704 0044 0532 0130 00", "••••3000"),
        ("123456789012", "••••9012"),
    ],
)
def test_mask_tail(value: str | None, masked: str | None) -> None:
    assert mask_tail(value) == masked


def test_last4_only_for_long_numbers() -> None:
    assert last4("123456789012") == "9012"
    assert last4("12345") is None
    assert last4(None) is None


# ---------------------------------------------------------------- payment terms


def c(kind: K, pct: str, days: int | None = None, **kw: object) -> TermComponent:
    return TermComponent(kind, Decimal(pct), days, **kw)  # type: ignore[arg-type]


def test_advance_and_open_account_wording() -> None:
    comps = [c(K.ADVANCE, "30"), c(K.OPEN_ACCOUNT, "70", 60, trigger=T.BL_DATE)]
    assert components_problem(comps) is None
    assert describe(comps) == "30% advance; 70% open account 60 days from BL date"
    assert advance_percent(comps) == Decimal(30)
    assert credit_days(comps) == 60


def test_lc_and_collections_wording() -> None:
    assert describe([c(K.LC_SIGHT, "100")]) == "100% LC at sight"
    assert describe([c(K.LC_USANCE, "100", 90)]) == "100% LC usance 90 days from BL date"
    assert describe([c(K.DP, "50"), c(K.DA, "50", 30, trigger=T.SIGHT)]) == (
        "50% D/P; 50% D/A 30 days from sight"
    )
    assert describe([c(K.MILESTONE, "100", label="on sample approval")]) == (
        "100% on sample approval"
    )
    assert describe([c(K.ADVANCE, "100", trigger=T.DELIVERY)]) == "100% advance before delivery"
    assert credit_days([c(K.ADVANCE, "100")]) is None


@pytest.mark.parametrize(
    ("comps", "problem"),
    [
        ([], "empty"),
        ([c(K.ADVANCE, "50")], "total"),
        ([c(K.ADVANCE, "0"), c(K.ADVANCE, "100")], "percent"),
        ([c(K.OPEN_ACCOUNT, "100")], "days_required"),
        ([c(K.DA, "100")], "days_required"),
        ([c(K.LC_SIGHT, "100", 30)], "days_not_allowed"),
        ([c(K.DP, "100", 10)], "days_not_allowed"),
        ([c(K.MILESTONE, "100", label="  ")], "label_required"),
    ],
)
def test_component_problems(comps: list[TermComponent], problem: str) -> None:
    assert components_problem(comps) == problem
