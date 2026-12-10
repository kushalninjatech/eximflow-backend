# EximFlow Tally bridge

A small Windows service that keeps Tally Prime in step with EximFlow. It runs on the computer where
Tally Prime runs, asks EximFlow for sync jobs over HTTPS, turns each job into Tally's XML, posts it
to Tally's own XML/HTTP server on that computer and tells EximFlow what Tally answered.

Tally's XML server listens on the local network only (port 9000 by default), never on the internet,
so EximFlow can't reach Tally itself: the bridge pulls work, EximFlow never pushes.

## What it does and doesn't do

- Creates or updates **party ledgers** (customers) and posts **sales, receipt, credit note and debit
  note vouchers** exactly as EximFlow built them (amounts in the company's base currency, bill-wise
  references to invoice numbers). It cancels a voucher when its invoice, note or receipt was
  cancelled in EximFlow after it reached Tally.
- Reads the **names** of ledgers, groups, voucher types and stock items from Tally, so the Tally
  page in EximFlow can offer them when you map ledgers.
- Talks to two places only: EximFlow (`api_url`, HTTPS) and Tally (`tally_url`, this computer).
- Stores one thing locally: a **job log** (`joblog.sqlite3`): which job items it sent, when, and
  what Tally said (outcome, Tally's voucher id, counters, at most the first error line, which may
  name a ledger). No amounts, addresses or narrations. Entries are kept 30 days by default; items
  that were being sent when the bridge stopped are kept until they are resolved.
- Logs ids, counts and outcomes, never the key or what it sends. Any `Bearer …` or `eftb_…` text
  that reaches a log line is replaced by `***`.
- It never deletes anything in Tally and never sends a job twice: before posting an item it writes
  a "sending" mark to the job log; if it stops before Tally answers, the item is reported
  **in doubt** and is sent again only after a person has checked Tally and pressed Retry in
  EximFlow.

## How it works

```
EximFlow ──HTTPS──▶ GET  /api/v1/bridge/tally/jobs           lease work
                   POST /api/v1/bridge/tally/jobs/{id}/result report per item
                   POST /api/v1/bridge/tally/register          machine, versions, companies
bridge   ──HTTP───▶ http://127.0.0.1:9000                     Tally Prime XML server
```

Every request to EximFlow carries `Authorization: Bearer eftb_…`, the workspace's bridge key. The
protocol (job items `ledger.upsert`, `voucher.create`, `voucher.cancel`, `masters.export`, and the
outcomes `created | altered | cancelled | exported | rejected | unreachable | in_doubt`) is
described in EximFlow's `docs/plans/C7-tally.md`; `tests/fixtures/contract/` holds examples both
sides test against.

| Tally said / what happened | Outcome | What EximFlow does |
|---|---|---|
| CREATED / ALTERED / CANCELLED | created, altered, cancelled | marks it synced, keeps Tally's id |
| LINEERROR, ERRORS > 0, EXCEPTION, STATUS 0 | rejected | shows the error text; a person fixes and retries |
| Tally not running, port closed | unreachable | tries again later |
| sent, but no answer | in_doubt | asks a person to check Tally first |

Items run one at a time in the order EximFlow sends them (a party's ledger before its vouchers).

## Install on Windows

1. **Turn on Tally's XML server.** In Tally Prime: F1 (Help) → Settings → Advanced Configuration
   (Connectivity in some releases): set TallyPrime to act as *Server* (or *Both*), enable the HTTP
   server, port `9000`. Restart Tally. Keep the company you sync into open.
2. **Create a bridge key in EximFlow**: Integrations → Tally → Bridge keys → New key. It is shown
   once. Save it in a file, e.g. `C:\ProgramData\EximFlow\TallyBridge\bridge.key`, containing only
   the key, and restrict the file to the service account and administrators
   (`icacls bridge.key /inheritance:r /grant:r "eximflow-bridge:R" "Administrators:F"`).
3. **Settings**: copy `packaging/bridge.conf.example` to
   `C:\ProgramData\EximFlow\TallyBridge\bridge.conf` and set `api_url`.
4. **Check**: `eximflow-tally-bridge.exe --config C:\ProgramData\EximFlow\TallyBridge\bridge.conf check`
   prints whether Tally and EximFlow answer (never the key).
5. **Run as a service** with WinSW (below), or by hand: `eximflow-tally-bridge.exe --config … run`.
   `once` runs a single cycle and prints the counts.

### Settings

| Setting | Default | Notes |
|---|---|---|
| `api_url` | — | `https://` only (plain `http://` only for `localhost` during development) |
| `api_key_file` | — | file with the key; or the `EXIMFLOW_BRIDGE_KEY` environment variable. A key written in `bridge.conf` itself is refused |
| `tally_url` | `http://127.0.0.1:9000` | |
| `tally_encoding` | `utf-16` | `utf-8` if names with accents or ₹ arrive garbled |
| `companies` | asked from Tally | `;`-separated, reported to EximFlow |
| `machine_name` | computer name | shown in EximFlow |
| `tally_version` | — | shown in EximFlow |
| `poll_interval_s` | 30 | EximFlow may ask for another interval |
| `max_backoff_s` | 900 | longest wait after errors |
| `http_timeout_s` / `tally_timeout_s` | 30 / 60 | |
| `data_dir` | `%ProgramData%\EximFlow\TallyBridge` | job log and `logs\bridge.log` (rotated, 5 × 5 MB) |
| `job_log_retention_days` | 30 | |
| `lease_limit` | 10 | jobs per poll |
| `log_level` | INFO | |

Every setting can also be given as `EXIMFLOW_BRIDGE_<NAME>`; `EXIMFLOW_BRIDGE_CONFIG` names the
settings file.

### Keys: rotation and revocation

Rotate a key in EximFlow (Integrations → Tally → Bridge keys → Rotate): you get a new key and the
old one keeps working for the overlap EximFlow shows, so replace the key file and restart the
service within it. Revoking a key stops it at once: the bridge logs
`api_key_rejected … revoked, rotated or mistyped` and pauses for 15 minutes between attempts.

## Building and running as a service

**Executable** (on Windows, Python 3.12):

```
py -3.12 -m venv .venv
.venv\Scripts\pip install pyinstaller httpx==0.29.0
.venv\Scripts\pyinstaller packaging\pyinstaller\eximflow-tally-bridge.spec
```

gives `dist\eximflow-tally-bridge.exe`.

**Service**: [WinSW](https://github.com/winsw/winsw) (MIT licence) wraps the executable.
`packaging/winsw/eximflow-tally-bridge.xml` is a sample configuration (automatic delayed start,
restart on failure, stop by Ctrl+C with a 30 s timeout). Run it as a dedicated low-privilege local
account that can read the settings and key files and write the data folder; it needs nothing
else. Tally Prime itself runs in the user's session; while it is closed, items are reported
`unreachable` and retried.

On stop, the bridge finishes the item it is sending, reports what it finished and exits; items it
had not started are leased again later.

**Code signing (owner step).** Sign `eximflow-tally-bridge.exe` (and the WinSW wrapper you ship)
with the company's code-signing certificate before distributing it, e.g.
`signtool sign /fd SHA256 /tr <your CA's RFC 3161 timestamp URL> /td SHA256 /a eximflow-tally-bridge.exe`,
then `signtool verify /pa eximflow-tally-bridge.exe`. Buying the certificate (OV or EV) is the
owner's decision; nothing here depends on a particular vendor.

## Development

The package has no dependency besides `httpx`. From the EximFlow repository root, with its
environment (`uv sync`):

```
cd connectors/tally-bridge
PYTHONPATH=src uv run --project ../.. --no-sync ruff check src tests
PYTHONPATH=src uv run --project ../.. --no-sync ruff format --check src tests
PYTHONPATH=src uv run --project ../.. --no-sync mypy
PYTHONPATH=src uv run --project ../.. --no-sync python -m pytest -q
```

Tests are hermetic: a fake Tally (`eximflow_tally_bridge.testing.FakeTallyServer`, a real HTTP
server on 127.0.0.1) and a mock EximFlow API. All data in tests is synthetic.

- `tests/fixtures/expected/` — the exact XML the bridge sends for each contract example.
- `tests/fixtures/*.xml` — Tally answers: the documented shapes (created, the "Voucher totals do
  not match!" LINEERROR, STATUS 0) and synthetic ones marked `TODO(verify)`.
- `tests/fixtures/contract/` — lease and result examples shared with EximFlow's tests.

## Changes

- 0.2.0: ledger and stock item exports also carry Tally's GUID, so EximFlow can follow renames.

## What still needs a real Tally Prime (`TODO(verify)`)

- Request encoding: UTF-16LE (`charset=utf-16`, what a working integration sends) vs UTF-8.
- `ISBILLWISEON` on ledger import (from Tally's own exports and a working integration, not the
  official ledger sample).
- The cancellation tag name: the documentation shows both `TAGNAME="Voucher Number"` and
  `"VoucherNumber"`; the bridge sends the first. And which counter a cancel moves (CANCELLED is
  expected, ALTERED is also accepted).
- The exact LINEERROR wording for a missing ledger and other common errors (EximFlow maps them to
  readable messages); the texts of `<EXCEPTION>` answers.
- The response shape of collection exports (ledgers, groups, voucher types, stock items,
  companies) and the TDL object type names `VoucherType` / `StockItem` (from a working
  integration).
- Whether an imported `VOUCHERNUMBER` is kept when the voucher type numbers automatically (use
  "Manual" or "Automatic (Manual Override)" numbering on the voucher types EximFlow posts to).
- How to read the running Tally Prime release over XML (set `tally_version` meanwhile).
- Foreign-currency vouchers (amounts with currency and rate) are not sent: EximFlow posts in the
  base currency and states the foreign amount and rate in the narration.

## Sources

- TallyPrime developer reference (help.tallysolutions.com), pages updated August 2025:
  [Sample XML](https://help.tallysolutions.com/sample-xml/) (master and voucher imports, voucher
  alteration and cancellation, the import response counters, the LINEERROR example, exports),
  [Understanding Tally XML Tags](https://help.tallysolutions.com/understanding-tally-xml-tags/)
  (header and body tags, STATUS, STATICVARIABLES, inline TDL collections),
  [Integration using XML](https://help.tallysolutions.com/xml-integration/) (envelope, enabling
  the HTTP server, port 9000),
  [TallyPrime as server](https://help.tallysolutions.com/tallyprime-as-server/).
- [dhananjay1405/tally-mcp-server](https://github.com/dhananjay1405/tally-mcp-server) (MIT) was
  read as a reference for request shapes, transport encoding and TDL type names only; no code was
  copied. No AGPL code was used.
