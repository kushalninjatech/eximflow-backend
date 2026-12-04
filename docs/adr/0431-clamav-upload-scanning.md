# 0431 · ClamAV for upload scanning

- Status: accepted
- Date: 2026-12-05
- Extends: ADR 0030 §3 (virus-scan hook), ADR 0004 (clients behind interfaces)
- Ticket: #89 (epic E12)

## Context

ADR 0030 put every upload (documents, attachments filed from email, company images, signatures)
behind a `VirusScanner` port, with `none` (no-op) as the default and `fake` for tests. Production
needs a real engine before files are stored.

## Decision

1. **Engine: the ClamAV daemon (`clamd`)**, reached over TCP with the `INSTREAM` command.
   `VIRUS_SCANNER = none | fake | clamav`; `ClamAVScanner` lives in
   `app/clients/scanning/clamav.py`. The protocol is implemented directly on
   `asyncio.open_connection`: no new dependency.
2. **Protocol** (ClamD protocol, https://docs.clamav.net/manual/Usage/ClamdProtocol.html, read
   2026-12-05):
   - `z`-framed commands (`zINSTREAM\0`, `zPING\0`): clamd ends its reply with a NUL too.
   - The file is sent from memory (no temporary files) in 64 KiB chunks: a 4-byte unsigned
     big-endian length, then the bytes; a zero-length chunk ends the stream.
   - Replies: `stream: OK` → clean; `stream: <signature> FOUND` → infected; anything ending in
     `ERROR` (including `INSTREAM size limit exceeded`) or any other reply → no verdict.
   - One connection per call; clamd closes it after the reply.
3. **Fail closed.** No verdict means no upload. Unreachable, timed out (`CLAMAV_TIMEOUT_S`, whole
   exchange), an `ERROR` reply or a reply we don't understand raise `ScannerUnavailableError`
   (`app/clients/scanning/base.py`). It is mapped once in `app/core/exceptions.py`: 503
   problem+json, type `unavailable`, `details.code` `scanner_unavailable`, a generic message;
   the scanner's own text goes to the logs only. An error is never treated as clean. Email
   attachments filed by intake see the same error: it is not an `AppError`, so the intake graph
   doesn't mark the attachment "skipped"; the intake task fails and nothing unscanned is filed.
   (Retrying that task on a scanner outage is a follow-up; the worker doesn't retry it today.)
4. **Infected files** keep ADR 0030's behaviour: 422 problem+json type `file-rejected`. The
   signature (`ScanResult.signature`) goes to the logs with the file's hash, never to users.
5. **Size.** `CLAMAV_MAX_BYTES` (default 25 MiB) is the largest file sent to clamd. The factory
   refuses to build the scanner (`ConfigError`) when it is smaller than any upload limit
   (`DOCUMENT_MAX_BYTES`, `BRAND_LOGO_MAX_BYTES`, `BRAND_LETTERHEAD_MAX_BYTES`,
   `SIGNATURE_MAX_BYTES`, `COMPOSE_LOGO_MAX_BYTES`, `IMPORT_MAX_BYTES`, `STATEMENT_MAX_BYTES`):
   a file the API accepts must always fit in one scan. A larger file reaching the scanner is
   refused (`ScannerUnavailableError`). clamd's own `StreamMaxLength` must be at least
   `CLAMAV_MAX_BYTES`; if it isn't, clamd answers `INSTREAM size limit exceeded` and the upload
   fails closed (503), which shows the misconfiguration instead of hiding it.
6. **Readiness.** With `VIRUS_SCANNER=clamav`, `/readyz` gains a `clamav` dependency: clamd must
   answer `PING` with `PONG` within `READINESS_TIMEOUT_S`. With `none` or `fake` there is nothing to
   check and no entry.
7. **Settings:** `CLAMAV_HOST` (`localhost`), `CLAMAV_PORT` (3310), `CLAMAV_TIMEOUT_S` (30),
   `CLAMAV_MAX_BYTES` (26214400).

## Deployment notes

- Image: the official `clamav/clamav:<feature version>` (for example `1.4`, the LTS line) ships
  the signature databases and runs `freshclam` to keep them current. It is published for amd64
  only; `clamav/clamav-debian` adds arm64. clamd needs about 1.2 GiB of memory for the
  signatures (3-4 GiB recommended for reloads) and takes minutes to start.
- The image turns `CLAMD_CONF_<Option>=<value>` environment variables into `clamd.conf` lines
  (its `/init` script), for example `CLAMD_CONF_StreamMaxLength=30M`.
- clamd's TCP socket has no authentication or encryption: keep it on the cell's private network,
  never exposed publicly.
- `docker-compose.yml` gets a `clamav` service from the orchestrator (proposal in the PR for #89).
- Tests: the protocol, verdicts, fail-closed paths and readiness are covered hermetically against
  an in-process fake clamd (`tests/clients/test_clamav_protocol.py`). The real-daemon module
  (`tests/integration/test_clamav_scanning.py`, image pinned to an exact patch tag) is slow and
  opt-in: it runs only with `EXIMFLOW_CLAMAV_TESTS=1`, and skips if the image can't be pulled.

## Consequences

- An outage of clamd stops uploads (503, retryable) instead of letting unscanned files in.
  `/readyz` shows it, so the load balancer and alerts see it.
- `VIRUS_SCANNER=none` stays allowed (a production warning today, ticket #18); turning it into a
  startup problem is the orchestrator's follow-up.
- Not in scope: rescanning stored files, a quarantine bucket, a cloud scanner.
