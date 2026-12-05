"""The invitation preview's pure parts (#61): masking, the invitee's status, the avatar initial, the
inviter's first name, id parsing, and the per-invitation redirect link (hermetic)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.services.access_service import invitation_link
from app.services.invitation_preview_service import (
    first_name,
    mask_email,
    parse_id,
    preview_status,
    workspace_initial,
)

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(days=7)
EARLIER = NOW - timedelta(seconds=1)


@pytest.mark.parametrize(
    ("address", "masked"),
    [
        ("nina@harbourlane.example", "n***@h***.example"),
        ("Nina.Patel@Mail.Harbour.Example", "n***@m***.example"),
        ("a@b.co", "a***@b***.co"),
        ("x@localhost", "x***@l***"),
        ("not-an-address", "***"),
        ("@nobody.example", "***"),
    ],
)
def test_mask_email_keeps_two_letters_and_the_tld(address: str, masked: str) -> None:
    assert mask_email(address) == masked


def test_mask_email_never_contains_the_mailbox_or_domain() -> None:
    masked = mask_email("operations.lead@harbourlanetrading.example")
    assert "operations" not in masked
    assert "harbour" not in masked
    assert masked == "o***@h***.example"


@pytest.mark.parametrize(
    ("stored", "outbox", "expires", "shown"),
    [
        ("pending", None, LATER, "pending"),
        ("pending", "pending", LATER, "pending"),
        ("sent", "sent", LATER, "pending"),
        ("pending", None, EARLIER, "expired"),
        ("sent", "sent", NOW, "expired"),
        ("pending", "failed", LATER, "expired"),
        ("failed", "failed", LATER, "expired"),
        ("expired", None, LATER, "expired"),
        ("accepted", "sent", EARLIER, "accepted"),
        ("revoked", "cancelled", LATER, "revoked"),
        ("revoked", None, EARLIER, "revoked"),
    ],
)
def test_preview_status(stored: str, outbox: str | None, expires: datetime, shown: str) -> None:
    assert preview_status(stored, outbox, expires, NOW) == shown


@pytest.mark.parametrize(
    ("name", "initial"),
    [
        ("Harbour Lane Trading Ltd", "H"),
        ("  harbour", "H"),
        ("(3M) Exports", "3"),
        ("ßeta Trading", "S"),
        ("---", "?"),
    ],
)
def test_workspace_initial_is_one_character(name: str, initial: str) -> None:
    assert workspace_initial(name) == initial
    assert len(workspace_initial(name)) == 1


@pytest.mark.parametrize(
    ("full", "first"), [("Ana Synthetic", "Ana"), ("  Ana  ", "Ana"), ("", None), (None, None)]
)
def test_first_name(full: str | None, first: str | None) -> None:
    assert first_name(full) == first


def test_parse_id_takes_uuids_only() -> None:
    value = uuid.uuid4()
    assert parse_id(str(value)) == value
    assert parse_id(value.hex) == value
    assert parse_id("not-a-uuid") is None
    assert parse_id("") is None
    assert parse_id("1" * 200) is None
    assert parse_id(str(value) + "' OR 1=1 --") is None


def test_ac5_redirect_link_carries_the_invitation_id() -> None:
    invitation_id = uuid.uuid4()
    assert (
        invitation_link("https://app.eximflow.example/invite", invitation_id)
        == f"https://app.eximflow.example/invite/{invitation_id}"
    )
    assert (
        invitation_link("https://app.eximflow.example/invite/", invitation_id)
        == f"https://app.eximflow.example/invite/{invitation_id}"
    )
    assert invitation_link(None, invitation_id) is None
    assert invitation_link("", invitation_id) is None
