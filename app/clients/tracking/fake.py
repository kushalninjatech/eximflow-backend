"""In-memory tracking provider for tests and local runs (refused outside development/test).

`script(ref_value, snapshot)` sets what `fetch` returns for a tracked number. Webhooks are our own
JSON shape (a serialised `WebhookUpdate`) signed with hex HMAC-SHA256 in `X-Fake-Signature`, so
tests can exercise signature checks and replays end to end.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.clients.tracking.base import (
    SubscriptionAck,
    SubscriptionRef,
    TrackingError,
    TrackingRequest,
    TrackingSnapshot,
    WebhookRejectedError,
    WebhookUpdate,
)
from app.core.tracking_constants import SubscriptionStatus, TrackingProviderName

SIGNATURE_HEADER = "x-fake-signature"
DEFAULT_SECRET = "fake-tracking-secret"  # noqa: S105 - test-only fake


def fake_signature(body: bytes, secret: str = DEFAULT_SECRET) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@dataclass
class FakeTrackingProvider:
    secret: str = DEFAULT_SECRET
    snapshots: dict[str, TrackingSnapshot] = field(default_factory=dict)
    subscribed: list[TrackingRequest] = field(default_factory=list)
    fetched: list[SubscriptionRef] = field(default_factory=list)
    unsubscribed: list[SubscriptionRef] = field(default_factory=list)
    # ref_value -> error raised by the next call for it.
    failures: dict[str, TrackingError] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return TrackingProviderName.FAKE.value

    def script(self, ref_value: str, snapshot: TrackingSnapshot) -> None:
        self.snapshots[ref_value] = snapshot

    def _maybe_fail(self, ref_value: str) -> None:
        error = self.failures.pop(ref_value, None)
        if error is not None:
            raise error

    async def subscribe(self, request: TrackingRequest) -> SubscriptionAck:
        self._maybe_fail(request.ref_value)
        self.subscribed.append(request)
        return SubscriptionAck(
            external_id=f"fake-{request.client_ref}", status=SubscriptionStatus.ACTIVE
        )

    async def fetch(self, ref: SubscriptionRef) -> TrackingSnapshot:
        self._maybe_fail(ref.ref_value)
        self.fetched.append(ref)
        return self.snapshots.get(ref.ref_value, TrackingSnapshot(status=SubscriptionStatus.ACTIVE))

    async def unsubscribe(self, ref: SubscriptionRef) -> None:
        self._maybe_fail(ref.ref_value)
        self.unsubscribed.append(ref)

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> None:
        lowered = {k.lower(): v for k, v in headers.items()}
        sent = lowered.get(SIGNATURE_HEADER, "")
        if not sent or not hmac.compare_digest(
            sent.encode(), fake_signature(body, self.secret).encode()
        ):
            raise WebhookRejectedError("signature mismatch")

    def parse_webhook(self, body: bytes) -> WebhookUpdate:
        try:
            return WebhookUpdate.model_validate_json(body)
        except ValueError as exc:
            raise ValueError("not a fake tracking webhook") from exc
