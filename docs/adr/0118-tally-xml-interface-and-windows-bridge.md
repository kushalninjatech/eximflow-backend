# 0118 · Tally Prime's XML interface (verified facts, sources, open items) and the Windows bridge

- Status: accepted
- Date: 2026-12-02
- Implements: BUILD_PROMPT §13 (Tally); CLAUDE.md hard rules 4, 10, 11
- Builds on: ADR 0004 (ports and fakes), 0115-0117

## Sources (read 2026-12-02)

- TallyHelp, Developer Reference → Integrate with TallyPrime → XML:
  - "Sample XML", https://help.tallysolutions.com/sample-xml/ (updated 22 Aug 2025)
  - "Understanding Tally XML Tags", https://help.tallysolutions.com/understanding-tally-xml-tags/
    (22 Aug 2025)
  - "Integration using XML", https://help.tallysolutions.com/xml-integration/ (25 Aug 2025)
  - "TallyPrime as Server", https://help.tallysolutions.com/tallyprime-as-server/
- `dhananjay1405/tally-mcp-server` (MIT, checked on GitHub 2026-12-02): its request templates
  (`templates/push/master-ledger.njk`, `voucher-receipt-payment-contra.njk`) and transport
  (`src/tally.mts`) were read as a reference for request shapes only. No code was copied; no AGPL
  code was read.

## Verified (documented by Tally)

- Tally listens for XML over HTTP on the customer's machine, port 9000 by default, enabled under
  F1 Help → Settings → Advanced Configuration; nothing is exposed to the internet.
- **Import masters**: `<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY>
  <IMPORTDATA><REQUESTDESC><REPORTNAME>All Masters</REPORTNAME></REQUESTDESC><REQUESTDATA>
  <TALLYMESSAGE><LEDGER Action="Create">…` with `NAME`, `PARENT` (a group), and optional
  `MAILINGNAME.LIST`, `ADDRESS.LIST`, `PINCODE`, `COUNTRYNAME`, `LEDSTATENAME`, `EMAIL`;
  alteration by `<LEDGER NAME="…" Action="Alter">`. Groups and stock items the same way.
- **Import vouchers**: `REPORTNAME` `Vouchers` (or the `VERSION 1 / Import / Data / Vouchers`
  header form); `<VOUCHER VCHTYPE=".." ACTION="Create" OBJVIEW="Accounting Voucher View">` with
  `DATE` (YYYYMMDD), `VOUCHERTYPENAME`, `VOUCHERNUMBER`, `NARRATION`, ledger entries with
  `LEDGERNAME`, `ISDEEMEDPOSITIVE` (Yes for a debit), `ISPARTYLEDGER`, `AMOUNT` (debits negative)
  and `BILLALLOCATIONS.LIST` (`NAME`, `BILLTYPE` New Ref / Agst Ref / Advance / On Account,
  `AMOUNT`). Debit and credit totals must be equal; masters and currencies must exist first.
- **Cancel / alter a voucher**: `<VOUCHER DATE="01-Apr-2016" TAGNAME="Voucher Number"
  TAGVALUE="1" ACTION="Cancel" VCHTYPE="Sales">` (identification by master id, number, type and
  date).
- **Company**: `STATICVARIABLES/SVCURRENTCOMPANY` (in `DESC`; the MIT reference puts it in
  `REQUESTDESC` for imports).
- **Export**: `TALLYREQUEST Export`, `TYPE` Data / Collection / Object, `ID` the report or
  collection, `SVEXPORTFORMAT $$SysName:XML`, inline TDL (`<COLLECTION NAME=".." ISMODIFY="Yes">`,
  `NATIVEMETHOD`, `TYPE`).
- **Responses**: `<RESPONSE>` with `CREATED`, `ALTERED`, `DELETED`, `LASTVCHID` (master id of the
  last voucher), `LASTMID`, `COMBINED`, `IGNORED`, `ERRORS`, `CANCELLED`; failures as
  `<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>0</STATUS></HEADER><BODY><DATA><LINEERROR>…` with
  the same counters ("Voucher totals do not match! Dr: … Cr: … Diff: …" verbatim), and
  `<EXCEPTION>`.

## Not verifiable from the documentation — TODO(verify) on a real Tally Prime

Each sits behind the bridge's interface with recorded fixtures (`connectors/tally-bridge/tests/
fixtures`) and a note in the code:

1. Request/response **encoding**: the bridge sends UTF-16LE with `charset=utf-16` (what the MIT
   reference does), configurable to UTF-8; responses are decoded by BOM/NUL pattern.
2. `ISBILLWISEON` on a ledger (bill-by-bill balances) — from the MIT reference, not the official
   sample.
3. The cancel `TAGNAME` spelling (`Voucher Number` vs `VoucherNumber`, both appear in the docs)
   and which counter a cancellation moves (`CANCELLED` assumed).
4. Exact `LINEERROR` wording beyond the totals message ("Ledger '…' does not exist!", "… already
   exists", company not open): unrecognised lines are shown as Tally wrote them.
5. The response shape of a **collection export** (`<COLLECTION><LEDGER NAME="…"><PARENT>…`) and
   the type names `VoucherType` / `StockItem` / `Company`.
6. Whether `VOUCHERNUMBER` is kept when the voucher type numbers automatically (README advises
   dedicated voucher types with manual numbering).
7. Reading Tally's release over XML (configured by hand meanwhile).
8. **Foreign-currency vouchers** (forex amounts and rates in `AMOUNT`): not documented; we post in
   base currency (ADR 0117).
9. GST registration details on ledgers (`LEDGSTREGDETAILS.LIST` in the MIT reference): not sent.

## The bridge (`connectors/tally-bridge/`)

- A separate package (own `pyproject.toml`, tests, README); `app/` never imports it and it never
  imports `app/`. Dependencies: `httpx` only (stdlib for XML, SQLite, logging). The two sides
  share only the JSON protocol and the contract fixtures both test suites read.
- It pulls (`GET /bridge/tally/jobs`), builds the XML from a fixed set of templates (it refuses
  unknown operations and unbalanced vouchers, so a compromised server can't make it delete or
  export arbitrary data), posts to Tally, parses the answer, reports per item, backs off with
  jitter, respects `Retry-After`, stops on a refused key, and never logs the key or payloads.
- It stores only a small job log (item id, state, outcome, Tally id, counters, first error line;
  30 days) written before each post, which is what keeps a voucher from being posted twice.
- Windows service: a PyInstaller one-file build wrapped by WinSW (MIT); samples in `packaging/`.
  **Code signing is an owner step** (the company's Authenticode certificate and `signtool`);
  nothing was bought.

## Consequences

- The first install at a customer should run through the TODO(verify) list with a test company
  before switching sync on for live books (bridge README, "What still needs a real Tally Prime").
- XML changes ship with a bridge release; the protocol versioning is the `op` set (an unknown op
  is reported back as "update the bridge").
