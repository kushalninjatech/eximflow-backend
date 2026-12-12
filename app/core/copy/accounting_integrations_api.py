"""#329 accounting integrations API (ADR 0395)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.accounting_sync import ACCOUNTING_EVENTS
from app.core.copy.base import OUTBOX_KIND_LABELS

ACCOUNTING_API: Final[dict[str, str]] = {
    "unknown_provider": "Choose Zoho Books, Xero or QuickBooks Online.",
    "provider_not_connected": "{provider} isn't connected to this workspace.",
    "provider_needs_reconnect": (
        "{provider} needs you to sign in again before its accounts can be listed."
    ),
    "provider_unreachable": "{provider} could not be reached. Try again in a minute.",
    "item_not_found": "That sync entry doesn't exist.",
    "item_not_retryable": "This entry is {status}: there is nothing to send again.",
    "mapping_key_invalid": "'{key}' isn't a tax treatment or a bank account of this workspace.",
    "mappings_updated": "{provider} mapping updated",
    "retried": "{what} queued to send to {provider} again",
    "push_summary": "Send {what} to {provider}",
}
ACCOUNTING_EVENTS.update(
    {
        "accounting.mappings_updated": "Accounting mapping updated",
        "accounting.sync_retried": "Accounting entry queued again",
    }
)
OUTBOX_KIND_LABELS.update({"accounting.push": "Send a document to your accounting books"})
ACCOUNTING_NEEDS_RECONNECT_DETAIL: Final = (
    "{provider} refused EximFlow's sign-in. Entries wait until someone reconnects it under "
    "Integrations."
)
