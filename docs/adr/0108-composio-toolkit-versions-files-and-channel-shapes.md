# 0108 · Composio: pinned toolkit versions, file staging, and the shape of each channel

- Status: accepted
- Date: 2026-12-01
- Amends: ADR 0035 §1 and its TODO list, 0040 §8, 0096 §6–7
- Verified against: the installed SDK `composio==0.34.0` (`composio_client==2.1.36`) and the
  toolkit pages on docs.composio.dev read on 2026-12-01 (gmail and outlook `20261120_00`,
  whatsapp `20261116_00`). Nothing here was run against a live account yet (Composio is not
  switched on); `scripts/composio_smoke.py` settles the remaining `TODO(verify)` items.

## Context

A read of the pinned SDK showed that no live send could work: `tools.execute()` without a
`version` resolves "latest" and raises `ToolVersionRequiredError`
(`composio/core/models/tools.py`), and we built `Composio(api_key=...)` with no
`toolkit_versions`. Files were refused (Gmail/Outlook attachments, WhatsApp template variables),
Outlook got only the first recipient under a guessed argument name, and inbound file fetches
expected base64 where the tools return a file object (WhatsApp's download tool was also called
with the wrong argument).

## Decision

1. **Pinned toolkit versions.** `COMPOSIO_TOOLKIT_VERSIONS` (JSON) is merged over built-in pins
   (`DEFAULT_COMPOSIO_TOOLKIT_VERSIONS`: gmail `20261120_00`, outlook `20261120_00`, whatsapp
   `20261116_00`); a value must look like `YYYYMMDD_NN` ("latest" is refused at start-up). The
   pins go to `Composio(toolkit_versions=...)` (so schema lookups and triggers use them) **and**
   explicitly as `version=` on every `tools.execute`; a slug whose toolkit has no pin is refused
   before any request. `dangerously_skip_version_check` is never used. Upgrading a toolkit is a
   settings change plus a smoke run. SDK telemetry is off (`allow_tracking=False`): its error
   reports would leave our network.
2. **A failure before the send is never "unconfirmed".** The SDK fetches a tool's schema before
   executing it; the adapter does that lookup first, as its own step, so its failures are
   `not_sent=True`. Likewise loading our documents, staging files and uploading WhatsApp media:
   they reach nobody, so their failures are retried or failed, never `delivery_unconfirmed`
   (ADR 0040 §9–10).
3. **File staging, by hand.** A tool's file input is `{name, mimetype, s3key}` (SDK
   `FileUploadable`). `ComposioClient.stage_file` calls `client.files.create_presigned_url(
   toolkit_slug, tool_slug, filename, mimetype, md5)` and PUTs the bytes with the same
   Content-Type (plus `x-ms-blob-type: BlockBlob` when `metadata.storage_backend` is
   `azure_blob_storage`). The file is staged under the tool slug that uses it, on every attempt
   (no reliance on an `s3key` living long). The SDK's automatic upload/download
   (`dangerously_allow_auto_upload_download_files`) stays off: it reads local paths and URLs.
   Uploads and downloads go through the SDK's SSRF guard (`composio.utils.url_safety`: resolved,
   internal ranges refused, address pinned, every redirect checked), with timeouts.
4. **Email.** The outbox payload carries document ids; `DocumentAttachments` reads each under the
   tenant (RLS), refuses archived documents and bytes whose SHA-256 no longer matches, and sends the
   approved version even if a newer one was uploaded since. Gmail: `GMAIL_SEND_EMAIL` or
   `GMAIL_REPLY_TO_THREAD` with `attachment=[...]`, at most 20 MiB together (the tool's limit
   before encoding). Outlook: `OUTLOOK_SEND_EMAIL` with every To recipient in `to`
   (comma-separated), `cc_emails`, `bcc_emails`, `save_to_sent_items=true` (a person checks Sent
   Items when a send is unconfirmed) and `attachment`, at most 3 MiB together until a live send
   shows the tool handles larger files (Graph needs an upload session above 3 MB). Email addresses
   containing `,` `;` `<` `>` `"` are refused by the payload model, so a stored address can't add
   a recipient to Outlook's `to` string.
5. **Outlook gets no provider message id, on purpose.** Graph answers `sendMail` with 202 and no
   id; the sent-key record keeps a reference of our own (ADR 0040). Rejected: `OUTLOOK_CREATE_DRAFT`
   + `OUTLOOK_SEND_DRAFT` (two calls, a stranded draft when the second fails, and the draft's id
   changes when it moves to Sent Items), and `OUTLOOK_REPLY_EMAIL(message_id, comment)` for
   replies: it answers whoever the original message names, possibly a Reply-To chosen by the
   sender, which is recipients from message content (hard rule 3). An Outlook reply is a new
   message to the recipients from master data.
6. **WhatsApp templates** send their body variables as Meta's components:
   `components=[{"type": "body", "parameters": [{"type": "text", "text": v}, ...]}]`, in the
   template's order (positional `{{1}}`, `{{2}}`). Named-parameter templates (`parameter_name`)
   aren't supported yet: our templates store an ordered list of merge fields.
7. **WhatsApp files**: one per message, a PDF or Office document (20 MiB) or a JPEG/PNG image
   (5 MB), only inside the 24-hour window (a media message is free-form; a template can't carry
   our file), with the body as caption (≤ 1,024 characters). Chosen path:
   `stage_file` → `WHATSAPP_UPLOAD_MEDIA(file_to_upload)` → media id →
   `WHATSAPP_SEND_MEDIA_BY_ID(media_id, media_type, filename, caption)`. Rejected:
   `WHATSAPP_SEND_MEDIA(link=...)`, which needs a public HTTPS URL to our storage that WhatsApp's
   servers fetch; even a short-lived presigned link is a bearer URL to a customer document. The
   composer checks the same rules (422 `whatsapp_one_file` / `whatsapp_file_type` /
   `whatsapp_file_too_large` / `whatsapp_caption_too_long`, 409 `whatsapp_window_closed`); the
   outbox adapter checks them again before claiming the send.
8. **Inbound files** are file objects `{name, mimetype, s3url}` (SDK `FileDownloadable`), downloaded
   through the port (`download_file`, 25 MiB cap enforced on the streamed bytes, https only).
   Gmail: `GMAIL_GET_ATTACHMENT`. WhatsApp: `WHATSAPP_GET_MEDIA_INFO(media_id)` → `url` (valid
   five minutes) → `WHATSAPP_DOWNLOAD_MEDIA(media_url)`. Outlook: `OUTLOOK_GET_MESSAGE` leaves
   attachments out, so they are listed with `OUTLOOK_LIST_OUTLOOK_ATTACHMENTS` (metadata under
   `response_data.value`) and fetched with `OUTLOOK_DOWNLOAD_OUTLOOK_ATTACHMENT`. The file object's
   name and type are ignored: bytes are stored under their hash and screened as before
   (ADR 0036). A refused download leaves the attachment listed, not downloaded; an unavailable
   one fails the ingest task, which is retried.
9. **Attachments respect cost visibility** (ADR 0025, ADR 0089 amendment 1). The composer and
   `ApprovalService.approve` read every attachment through `SubjectAccess.require(DOCUMENT, id)`,
   the record framework's check: record access, and 403 `costs_hidden` for a supplier-cost
   document when the person's role may not see costs (an approver's edits can't add one either).
   The channel adapter reads documents as the system, so the dispatcher re-checks before
   anything is staged: when an item attaches a cost-bearing document and the person who decided
   it can no longer see costs (role changed, or left, before a delayed or scheduled send), it
   fails `costs_hidden`. A policy-decided send has no person to check. With today's roles only
   viewers lack cost visibility, and they can't send; the dispatcher case is the reachable one.
10. **New outbox error codes** a person can act on: `attachment_unavailable`,
   `attachments_too_large`, `attachment_type_unsupported`, `one_attachment_only`,
   `whatsapp_file_outside_window`, `caption_too_long`, `costs_hidden`. `attachments_unsupported` and
   `template_parameters_unsupported` are no longer produced (their copy stays for older items).

## Consequences

- `make check` covers this without a network: the real SDK runs over a recorded `httpx`
  transport (every tool slug executes with its pin; the raw SDK without pins raises), and the
  outbox dispatcher sends documents end to end with the fake Composio.
- No migration: payloads are JSON and the outbox already carried document ids.
- `TODO(verify)` with a live account (`scripts/composio_smoke.py` prints each tool's
  `input_parameters` and, with `--inspect`, a read tool's result shape):
  - the exact item schema of `attachment` / `file_to_upload`, and that a list is accepted;
  - the `components` item schema of `WHATSAPP_SEND_TEMPLATE_MESSAGE`;
  - how long a staged `s3key` stays valid and whether one can be reused (we never reuse it);
  - which storage backend presigned uploads use (S3 vs Azure);
  - whether `OUTLOOK_SEND_EMAIL` sends attachments above 3 MB;
  - where `GMAIL_GET_ATTACHMENT` / `WHATSAPP_DOWNLOAD_MEDIA` / `OUTLOOK_DOWNLOAD_OUTLOOK_ATTACHMENT`
    put the file object in their result (we take the first `s3url` within three levels).
- A scheduled WhatsApp file or free-text message whose window closes before it is sent is
  refused by WhatsApp (asynchronously, in a status webhook we don't receive yet), not by us.
