"""Manual smoke test against a real Composio project (ADR 0108). Dry run by default.

Needs COMPOSIO_API_KEY (and optionally COMPOSIO_TOOLKIT_VERSIONS) in the environment or .env, and
a connected account made through the Integrations screen (its `ca_...` id). It:

1. prints the pinned toolkit versions and, for every tool slug we call, the tool's
   `input_parameters` at that version (`sdk.tools.get_raw_composio_tool_by_slug(slug)`), which
   settles the TODO(verify) argument shapes (attachment items, `components`, `file_to_upload`);
2. prints the connected account's status;
3. builds the exact payload our outbox adapter would send and prints it;
4. with --send only: sends it through our adapter (`ComposioMessagingSender`, the same code the
   outbox dispatcher runs) to the address given here, staging --attach files on the way;
5. with --inspect SLUG --args JSON: runs one read-only tool and prints the result's shape (keys,
   types, short values; URL query strings hidden), e.g. where GMAIL_GET_ATTACHMENT puts its file.

Use a test mailbox or number you own; never a customer's.

  uv run python scripts/composio_smoke.py --schemas-only
  uv run python scripts/composio_smoke.py --provider gmail --account ca_123 --to me@example.com \\
      --attach ./sample.pdf [--send]
  uv run python scripts/composio_smoke.py --provider outlook --account ca_456 --to me@example.com
  uv run python scripts/composio_smoke.py --provider whatsapp --account ca_789 \\
      --phone-number-id 1234567890 --to +4915100000000 [--template shipment_booked \\
      --language en --param EXP-0418] [--attach ./bl.pdf] [--send]
  uv run python scripts/composio_smoke.py --account ca_123 --inspect GMAIL_GET_ATTACHMENT \\
      --args '{"message_id": "...", "attachment_id": "...", "file_name": "a.pdf"}'
"""

from __future__ import annotations

import argparse
import asyncio
import json
import mimetypes
import sys
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import JsonValue

from app.clients.channels.base import (
    EMAIL_SEND,
    WHATSAPP_SEND,
    AttachmentFile,
    ConnectionTarget,
    OutboundEmail,
    OutboundWhatsApp,
)
from app.clients.channels.composio import ComposioMessagingSender
from app.clients.composio.base import Tools
from app.clients.composio.composio import ComposioSDKClient
from app.core import clock
from app.core.config import get_settings
from app.core.constants import ActorType
from app.core.integration_constants import IntegrationProvider
from app.core.tenancy import TenantContext

SLUGS: dict[IntegrationProvider, tuple[str, ...]] = {
    IntegrationProvider.GMAIL: (
        Tools.GMAIL_SEND_EMAIL,
        Tools.GMAIL_REPLY_TO_THREAD,
        Tools.GMAIL_FETCH_MESSAGE,
        Tools.GMAIL_GET_ATTACHMENT,
    ),
    IntegrationProvider.OUTLOOK: (
        Tools.OUTLOOK_SEND_EMAIL,
        Tools.OUTLOOK_GET_MESSAGE,
        Tools.OUTLOOK_LIST_ATTACHMENTS,
        Tools.OUTLOOK_DOWNLOAD_ATTACHMENT,
    ),
    IntegrationProvider.WHATSAPP: (
        Tools.WHATSAPP_SEND_MESSAGE,
        Tools.WHATSAPP_SEND_TEMPLATE,
        Tools.WHATSAPP_UPLOAD_MEDIA,
        Tools.WHATSAPP_SEND_MEDIA_BY_ID,
        Tools.WHATSAPP_GET_MEDIA_INFO,
        Tools.WHATSAPP_DOWNLOAD_MEDIA,
    ),
}
# Tools --inspect may run: they read, they never send.
READ_ONLY = frozenset(
    {
        Tools.GMAIL_FETCH_MESSAGE,
        Tools.GMAIL_GET_ATTACHMENT,
        Tools.OUTLOOK_GET_MESSAGE,
        Tools.OUTLOOK_LIST_ATTACHMENTS,
        Tools.OUTLOOK_DOWNLOAD_ATTACHMENT,
        Tools.WHATSAPP_GET_MEDIA_INFO,
        Tools.WHATSAPP_DOWNLOAD_MEDIA,
    }
)


def shape(value: Any, depth: int = 0) -> Any:
    """Keys and types with short values, so a result's structure can be read without its data."""
    if depth > 6:
        return "..."
    if isinstance(value, dict):
        return {k: shape(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(v, depth + 1) for v in value[:3]] + (["..."] if len(value) > 3 else [])
    if isinstance(value, str):
        if value.startswith(("https://", "http://")):
            parts = urlsplit(value)
            return f"<url {parts.scheme}://{parts.netloc}{parts.path[:40]}>"
        return f"<str {len(value)}> {value[:40]!r}"
    return value


def print_schemas(sdk: Any, providers: list[IntegrationProvider]) -> None:
    for provider in providers:
        for slug in SLUGS[provider]:
            print(f"\n=== {slug}")
            try:
                tool = sdk.tools.get_raw_composio_tool_by_slug(slug)
            except Exception as exc:  # noqa: BLE001 - report and carry on with the next tool
                print(f"  could not read the schema: {type(exc).__name__}: {exc}")
                continue
            print(f"  version: {getattr(tool, 'version', None)}")
            print(json.dumps(getattr(tool, "input_parameters", None), indent=2, default=str))


def local_files(paths: list[str]) -> tuple[list[AttachmentFile], dict[uuid.UUID, AttachmentFile]]:
    files: list[AttachmentFile] = []
    for raw in paths:
        path = Path(raw)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        files.append(AttachmentFile(uuid.uuid4(), path.name, mime, path.read_bytes()))
    return files, {f.document_id: f for f in files}


def payload(
    args: argparse.Namespace, files: list[AttachmentFile]
) -> tuple[str, dict[str, JsonValue]]:
    connection_id = str(uuid.uuid4())
    stamp = clock.now().isoformat(timespec="seconds")
    text = args.body or f"EximFlow Composio smoke test {stamp}"
    if args.provider is IntegrationProvider.WHATSAPP:
        body: dict[str, JsonValue] = {"connection_id": connection_id, "to_number": args.to}
        if args.template:
            body |= {
                "template_name": args.template,
                "language_code": args.language,
                "template_parameters": list(args.param),
            }
        else:
            body["text"] = text
            if files:
                body["document_id"] = str(files[0].document_id)
        OutboundWhatsApp.model_validate(body)
        return WHATSAPP_SEND, body
    email: dict[str, JsonValue] = {
        "connection_id": connection_id,
        "to": [args.to],
        "subject": f"EximFlow smoke test {stamp}",
        "body_text": text,
        "attachments": [str(f.document_id) for f in files],
    }
    if args.thread:
        email["reply_to_thread_id"] = args.thread
    OutboundEmail.model_validate(email)
    return EMAIL_SEND, email


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    if settings.composio_api_key is None:
        print("COMPOSIO_API_KEY is not set.", file=sys.stderr)
        return 2
    from composio import Composio

    pins = settings.composio_toolkit_versions
    print("toolkit versions:", json.dumps(pins))
    api_key = settings.composio_api_key.get_secret_value()
    sdk = Composio(api_key=api_key, toolkit_versions=dict(pins), allow_tracking=False)
    client = ComposioSDKClient(api_key, toolkit_versions=pins, sdk=sdk)

    providers = [args.provider] if args.provider else list(IntegrationProvider)
    print_schemas(sdk, providers)
    if args.schemas_only:
        return 0
    if not args.account:
        print("\n--account is needed beyond --schemas-only.", file=sys.stderr)
        return 2
    account = await client.get_account(args.account)
    print(f"\naccount {account.account_id}: {account.status} ({account.toolkit})")

    if args.inspect:
        if args.inspect not in READ_ONLY:
            print(f"--inspect runs read-only tools only: {sorted(READ_ONLY)}", file=sys.stderr)
            return 2
        result = await client.execute(
            args.inspect, account_id=args.account, arguments=json.loads(args.args or "{}")
        )
        print(f"\n{args.inspect}: successful={result.successful} error={result.error}")
        print(json.dumps(shape(result.data), indent=2, default=str))
        return 0

    if not args.provider or not args.to:
        print("--provider and --to are needed to build a message.", file=sys.stderr)
        return 2
    files, by_id = local_files(args.attach)
    kind, body = payload(args, files)
    print(f"\n{kind} payload (our outbox adapter's input):")
    print(json.dumps(body, indent=2))
    if not args.send:
        print("\ndry run: nothing staged or sent. Add --send to send it.")
        return 0

    async def resolve(ctx: TenantContext, connection_id: uuid.UUID) -> ConnectionTarget:
        return ConnectionTarget(args.provider, args.account, True, args.phone_number_id)

    async def load(ctx: TenantContext, document_id: uuid.UUID) -> AttachmentFile | None:
        return by_id.get(document_id)

    sender = ComposioMessagingSender(client, resolve, load)
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    result = await sender.send(ctx, kind, body, idempotency_key=f"smoke:{uuid.uuid4()}")
    print(f"\nsent: provider={result.provider} message id={result.provider_message_id}")
    return 0


def parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--provider", type=IntegrationProvider, choices=list(IntegrationProvider))
    p.add_argument("--account", help="the connected account id (ca_...)")
    p.add_argument("--to", help="your own test address: email, or +E.164 for WhatsApp")
    p.add_argument("--body", help="message text (default: a dated smoke-test line)")
    p.add_argument("--thread", help="Gmail thread id to reply in")
    p.add_argument("--attach", action="append", default=[], help="a local file (repeatable)")
    p.add_argument("--phone-number-id", help="WhatsApp: Meta's phone number id")
    p.add_argument("--template", help="WhatsApp: an approved template name")
    p.add_argument("--language", default="en", help="WhatsApp: the template's language code")
    p.add_argument("--param", action="append", default=[], help="WhatsApp: a body variable")
    p.add_argument("--schemas-only", action="store_true", help="only print the tool schemas")
    p.add_argument("--inspect", help="run one read-only tool and print its result's shape")
    p.add_argument("--args", help="--inspect: the tool's arguments as JSON")
    p.add_argument("--send", action="store_true", help="really send (default: dry run)")
    return p.parse_args(argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(run(parse(sys.argv[1:]))))
