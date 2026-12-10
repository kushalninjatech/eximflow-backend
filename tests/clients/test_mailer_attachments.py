"""Member emails with stored files attached (#890, ADR 0076 amendment 2): the port's limits, the
fake mailer's record, the `notification.email` sender loading files from storage, and the
factory wiring the storage provider."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from botocore.exceptions import ClientError
from pydantic import ValidationError

from app.clients.channels.base import SendError
from app.clients.mailer.base import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    SystemAttachment,
    SystemEmail,
)
from app.clients.mailer.fake import FakeSystemMailer
from app.clients.mailer.sender import NotificationEmailSender
from app.clients.messaging.factory import build_action_senders
from app.clients.storage.base import ObjectStorage
from app.clients.storage.fake import FakeStorage
from app.core.config import Settings
from app.core.constants import ActorType, AppEnv
from app.core.record_constants import NOTIFICATION_EMAIL_KIND
from app.core.tenancy import TenantContext

CTX = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
OTHER = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BASE = {"to": "member@example.test", "subject": "Hi", "body_text": "Body", "summary": "x"}


def _att(name: str = "a.xlsx", data: bytes = b"PK", mime: str = XLSX) -> SystemAttachment:
    return SystemAttachment(file_name=name, mime_type=mime, data=data)


def _email(*attachments: SystemAttachment) -> SystemEmail:
    return SystemEmail(to="a@example.test", subject="s", body_text="b", attachments=attachments)


def _ref(key: str, name: str = "report.xlsx", mime: str = XLSX) -> dict[str, str]:
    return {"storage_key": key, "file_name": name, "mime_type": mime}


class CountingStorage(FakeStorage):
    def __init__(self) -> None:
        super().__init__()
        self.provided = 0
        self.reads: list[str] = []
        self.sized: list[str] = []

    def provider(self) -> ObjectStorage:
        self.provided += 1
        return self

    async def get(self, ctx: TenantContext, key: str) -> bytes:
        self.reads.append(key)
        return await super().get(ctx, key)

    async def size(self, ctx: TenantContext, key: str) -> int | None:
        self.sized.append(key)
        return await super().size(ctx, key)


def test_system_email_attachment_rules() -> None:
    assert SystemEmail(to="a@example.test", subject="s", body_text="b").attachments == ()
    five = tuple(_att(f"f{i}.csv", mime="text/csv") for i in range(MAX_ATTACHMENTS))
    assert len(_email(*five).attachments) == 5
    half = MAX_ATTACHMENT_BYTES // 2
    full = _email(_att(data=b"x" * half), _att(data=b"y" * (MAX_ATTACHMENT_BYTES - half)))
    assert sum(len(a.data) for a in full.attachments) == 10 * 1024 * 1024
    with pytest.raises(ValidationError):
        _email(*five, _att())
    with pytest.raises(ValidationError):
        _email(_att(data=b"x" * half), _att(data=b"y" * (MAX_ATTACHMENT_BYTES - half + 1)))
    for bad_name in ("a/b.xlsx", "a\\b.xlsx", "a\nb.xlsx", "a\x00b", "a\x7fb", "", "n" * 201):
        with pytest.raises(ValidationError):
            _att(name=bad_name)
    for bad_mime in ("xlsx", "text/", "/csv", "text/csv; charset=utf-8", "", "a/" + "b" * 99):
        with pytest.raises(ValidationError):
            _att(mime=bad_mime)
    assert _att(name="Order book (Dec).xlsx", mime="text/plain").mime_type == "text/plain"


async def test_fake_mailer_records_attachments() -> None:
    mailer = FakeSystemMailer()
    email = _email(_att("one.xlsx", b"PK\x03\x04"), _att("two.csv", b"a,b", "text/csv"))
    await mailer.send(email, idempotency_key="k")
    assert mailer.sent["k"].attachments == email.attachments
    assert [(a.file_name, a.mime_type, a.data) for a in mailer.sent["k"].attachments] == [
        ("one.xlsx", XLSX, b"PK\x03\x04"),
        ("two.csv", "text/csv", b"a,b"),
    ]


async def test_sender_attaches_stored_files() -> None:
    storage = CountingStorage()
    run = uuid.uuid4()
    await storage.put(CTX, f"report-schedules/{run}.xlsx", b"PK\x03\x04data", XLSX)
    await storage.put(CTX, f"report-schedules/{run}.csv", b"a,b\n1,2", "text/csv")
    # The same key under another tenant holds other bytes: never read for this item.
    await storage.put(OTHER, f"report-schedules/{run}.xlsx", b"not yours", XLSX)
    mailer = FakeSystemMailer()
    payload: dict[str, Any] = {
        **BASE,
        "user_id": str(uuid.uuid4()),
        "attachments": [
            _ref(f"report-schedules/{run}.xlsx", "order-book.xlsx"),
            _ref(f"report-schedules/{run}.csv", "order-book.csv", "text/csv"),
        ],
    }
    sender = NotificationEmailSender(mailer, storage=storage.provider)
    result = await sender.send(CTX, NOTIFICATION_EMAIL_KIND, payload, idempotency_key="r1")
    assert result.provider_message_id == mailer.ids["r1"]
    sent = mailer.sent["r1"]
    assert (sent.to, sent.subject, sent.body_text) == ("member@example.test", "Hi", "Body")
    assert [(a.file_name, a.mime_type, a.data) for a in sent.attachments] == [
        ("order-book.xlsx", XLSX, b"PK\x03\x04data"),
        ("order-book.csv", "text/csv", b"a,b\n1,2"),
    ]
    assert storage.reads == [f"report-schedules/{run}.xlsx", f"report-schedules/{run}.csv"]


@pytest.mark.parametrize("payload", [BASE, {**BASE, "attachments": []}], ids=["no_key", "empty"])
async def test_sender_without_attachments_never_touches_storage(payload: dict[str, Any]) -> None:
    storage = CountingStorage()
    mailer = FakeSystemMailer()
    sender = NotificationEmailSender(mailer, storage=storage.provider)
    await sender.send(CTX, NOTIFICATION_EMAIL_KIND, payload, idempotency_key="n1")
    assert mailer.sent["n1"] == SystemEmail(
        to="member@example.test", subject="Hi", body_text="Body"
    )
    assert (storage.provided, storage.reads) == (0, [])
    # And with no provider wired at all (existing callers), exactly as before.
    plain = FakeSystemMailer()
    await NotificationEmailSender(plain).send(
        CTX, NOTIFICATION_EMAIL_KIND, payload, idempotency_key="n2"
    )
    assert plain.sent["n2"] == mailer.sent["n1"]


RUN = uuid.uuid4()
KEY = f"report-schedules/{RUN}.xlsx"
SIX_MIB = b"x" * (6 * 1024 * 1024)

FAILURES: list[tuple[str, Any, str, bool]] = [
    # (id, attachments, expected message, storage wired)
    ("not_a_list", {"storage_key": KEY}, "malformed notification email", True),
    ("entry_not_an_object", [KEY], "malformed notification email", True),
    (
        "missing_key",
        [{"file_name": "a.xlsx", "mime_type": XLSX}],
        "malformed notification email",
        True,
    ),
    ("extra_key", [{**_ref(KEY), "to": "x@example.test"}], "malformed notification email", True),
    ("non_string_value", [{**_ref(KEY), "file_name": 7}], "malformed notification email", True),
    ("six_files", [_ref(KEY)] * 6, "malformed notification email", True),
    ("key_outside_prefix", [_ref(f"documents/{RUN}.pdf")], "malformed notification email", True),
    ("key_climbs_out", [_ref("report-schedules/../x")], "malformed notification email", True),
    ("dot_dot_key", [_ref("../x")], "malformed notification email", True),
    ("no_storage_wired", [_ref(KEY)], "malformed notification email", False),
    ("bad_file_name", [_ref(KEY, name="a/b.xlsx")], "malformed notification email", True),
    ("bad_mime_type", [_ref(KEY, mime="xlsx")], "malformed notification email", True),
    ("missing_file", [_ref(f"report-schedules/{RUN}.csv")], "attachment_missing", True),
    (
        "too_large",
        [_ref(KEY), _ref(f"report-schedules/{RUN}-2.xlsx")],
        "attachments_too_large",
        True,
    ),
]


@pytest.mark.parametrize(
    ("attachments", "message", "wired"),
    [f[1:] for f in FAILURES],
    ids=[f[0] for f in FAILURES],
)
async def test_sender_attachment_failures(attachments: Any, message: str, wired: bool) -> None:
    storage = CountingStorage()
    await storage.put(CTX, KEY, SIX_MIB, XLSX)
    await storage.put(CTX, f"report-schedules/{RUN}-2.xlsx", SIX_MIB, XLSX)
    await storage.put(CTX, f"report-schedules/{RUN}-3.xlsx", b"never read", XLSX)
    mailer = FakeSystemMailer()
    sender = NotificationEmailSender(mailer, storage=storage.provider if wired else None)
    payload = {**BASE, "attachments": attachments}
    with pytest.raises(SendError) as err:
        await sender.send(CTX, NOTIFICATION_EMAIL_KIND, payload, idempotency_key="f1")
    assert str(err.value) == message
    assert err.value.retryable is False
    assert mailer.sent == {}


async def test_sender_checks_sizes_before_downloading() -> None:
    storage = CountingStorage()
    for n in range(3):
        await storage.put(CTX, f"report-schedules/{RUN}-{n}.xlsx", SIX_MIB, XLSX)
    sender = NotificationEmailSender(FakeSystemMailer(), storage=storage.provider)
    refs = [_ref(f"report-schedules/{RUN}-{n}.xlsx") for n in range(3)]
    with pytest.raises(SendError, match="attachments_too_large"):
        await sender.send(
            CTX, NOTIFICATION_EMAIL_KIND, {**BASE, "attachments": refs}, idempotency_key="f2"
        )
    # Stops at the second size (12 MiB > 10 MiB) and downloads nothing.
    assert storage.sized == [f"report-schedules/{RUN}-0.xlsx", f"report-schedules/{RUN}-1.xlsx"]
    assert storage.reads == []
    # A missing file is found the same way, before any download.
    missing = CountingStorage()
    await missing.put(CTX, KEY, b"PK", XLSX)
    sender = NotificationEmailSender(FakeSystemMailer(), storage=missing.provider)
    refs = [_ref(KEY), _ref(f"report-schedules/{RUN}-gone.xlsx")]
    with pytest.raises(SendError, match="attachment_missing"):
        await sender.send(
            CTX, NOTIFICATION_EMAIL_KIND, {**BASE, "attachments": refs}, idempotency_key="f3"
        )
    assert missing.reads == []


async def test_sender_rechecks_the_bytes_it_downloaded() -> None:
    """A file replaced by a larger one between its size check and its download is still refused."""

    class Shrinking(CountingStorage):
        async def size(self, ctx: TenantContext, key: str) -> int | None:
            return 1

    storage = Shrinking()
    await storage.put(CTX, KEY, SIX_MIB, XLSX)
    await storage.put(CTX, f"report-schedules/{RUN}-2.xlsx", SIX_MIB, XLSX)
    mailer = FakeSystemMailer()
    refs = [_ref(KEY), _ref(f"report-schedules/{RUN}-2.xlsx")]
    with pytest.raises(SendError, match="attachments_too_large"):
        await NotificationEmailSender(mailer, storage=storage.provider).send(
            CTX, NOTIFICATION_EMAIL_KIND, {**BASE, "attachments": refs}, idempotency_key="f4"
        )
    assert mailer.sent == {}


def test_file_name_refuses_c1_and_bidi_controls() -> None:
    for name in ("report\u202exlsx.exe", "a\x85b.pdf", "a\x9fb.pdf", "a\u200eb", "a\u2066b"):
        with pytest.raises(ValidationError):
            _att(name=name)
    assert _att(name="Rechnung Müller\u00a0Dez.pdf").file_name.startswith("Rechnung")


async def test_s3_size_heads_the_object_without_reading_it() -> None:
    import boto3
    from botocore.stub import Stubber

    from app.clients.storage.s3 import S3Storage

    storage = S3Storage(
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            s3_endpoint_url="http://storage.example.test",
            s3_region="eu-west-1",
            s3_bucket="b",
        )
    )
    client = boto3.client(
        "s3", region_name="eu-west-1", aws_access_key_id="x", aws_secret_access_key="x"
    )
    storage._client = client
    stub = Stubber(client)
    full = f"tenants/{CTX.tenant_id}/{KEY}"
    stub.add_response("head_object", {"ContentLength": 1234}, {"Bucket": "b", "Key": full})
    stub.add_client_error("head_object", "404", http_status_code=404)
    stub.add_client_error("head_object", "403", http_status_code=403)
    with stub:
        assert await storage.size(CTX, KEY) == 1234
        assert await storage.size(CTX, KEY) is None
        with pytest.raises(ClientError):
            await storage.size(CTX, KEY)
        stub.assert_no_pending_responses()


async def test_factory_wires_storage_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = CountingStorage()
    monkeypatch.setattr("app.clients.storage.factory.get_storage", storage.provider)
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, app_env=AppEnv.TEST, messaging_provider="fake", mailer_provider="fake"
    )
    sender = build_action_senders(settings, sessions=object())[NOTIFICATION_EMAIL_KIND]  # type: ignore[arg-type]
    assert isinstance(sender, NotificationEmailSender)
    await storage.put(CTX, KEY, b"PK\x03\x04", XLSX)
    await sender.send(
        CTX,
        NOTIFICATION_EMAIL_KIND,
        {**BASE, "attachments": [_ref(KEY)]},
        idempotency_key="w1",
    )
    assert (storage.provided, storage.reads) == (1, [KEY])
    mailer = sender._mailer
    assert isinstance(mailer, FakeSystemMailer)
    assert [a.data for a in mailer.sent["w1"].attachments] == [b"PK\x03\x04"]
