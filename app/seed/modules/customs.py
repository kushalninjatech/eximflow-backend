"""Seed module `customs` (#267): broker (CHA) jobs with checklists, and customs declarations with
their events, so the customs screens (CUS-01..CUS-07) have rows on the demo.

Everything goes through the API (`ctx.api`) as the demo's ops user; the owner approves checklists.
The declaration type and the event kinds are read from the workspace's own pack
(`GET /customs-declaration-types`): nothing here names a type the pack does not return. A
workspace whose pack offers no type for a direction gets no declaration (a Deep pack later fills
that in); a type this module has no synthetic payload for is skipped and logged. All data is
synthetic.
"""

from __future__ import annotations

import zlib
from datetime import date, timedelta
from typing import Any, ClassVar

from app.core.logging import get_logger
from app.seed.modules.base import SeedContext

log = get_logger("seed.modules.customs")

OPS = "ops"
OWNER = "owner"
BROKER = "Shah & Co."  # the demo's customs broker party (core seed)

# Meridian (IN, export): the three shipments in customs get a broker job; the declarations sit
# on shipments that are not in customs, so the core's customs-phase tracks stay as they are.
JOB_SHIPMENTS = ("EXP-0401", "EXP-0402", "EXP-0403")
APPROVED_CHECKLISTS = 2  # the first two checklists are approved, the third stays pending
DRAFT_SHIPMENT = "EXP-0404"
FILED_SHIPMENT = "EXP-0399"
CLEARED_SHIPMENT = "EXP-0398"


def _pdf(*lines: str) -> bytes:
    """A one-page text PDF built by hand (reportlab is a dev-only dependency)."""
    text = "".join(f"({_escape(line)}) Tj 0 -22 Td " for line in lines)
    stream = f"BT /F1 12 Tf 72 770 Td {text}ET".encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return out


def _escape(line: str) -> str:
    return line.replace("\\", "\\\\").replace("(", "[").replace(")", "]")


def _serial(ref: str) -> int:
    """A stable number from a shipment ref, for synthetic declaration numbers."""
    return zlib.crc32(ref.encode()) % 1_000_000


def _entry_number(serial: int) -> str:
    """A synthetic US entry number: filer code 999, seven digits, and its check digit."""
    body = f"999{serial % 10_000_000:07d}"
    total = 0
    for position, char in enumerate(body, start=1):
        digit = int(char)
        if position % 2 == 0:
            digit = digit * 2 - 9 if digit * 2 > 9 else digit * 2
        total += digit
    return f"{body[:3]}-{body[3:]}-{(10 - total % 10) % 10}"


def _line(
    description: str, tariff: str, quantity: str, unit: str, value: str, **data: Any
) -> dict[str, Any]:
    line: dict[str, Any] = {
        "description": description,
        "tariff_code": tariff,
        "quantity": quantity,
        "quantity_unit": unit,
        "value": value,
    }
    if data:
        line["data"] = data
    return line


class _Bodies:
    """Synthetic filing payloads by (pack family, type code). A draft is the same body without
    its number and date."""

    def __init__(self, ctx: SeedContext) -> None:
        self.today = ctx.today

    @staticmethod
    def family(country: str) -> str:
        if country in {"IN", "US", "AE"}:
            return country.lower()
        return "eu" if country in _EU else "generic"

    def build(self, country: str, code: str, ref: str, filed: bool) -> dict[str, Any] | None:
        maker = getattr(self, f"_{self.family(country)}_{code.lower()}", None)
        if maker is None:
            return None
        body: dict[str, Any] = maker(ref)
        if filed:
            body["declaration_date"] = (self.today - timedelta(days=4)).isoformat()
        else:
            body.pop("number", None)
        return body

    def _in_shipping_bill(self, ref: str) -> dict[str, Any]:
        value = f"{38_000 + _serial(ref) % 9_000}.50"
        return {
            "type_code": "SHIPPING_BILL",
            "number": f"{7_000_000 + _serial(ref):07d}",
            "customs_office": "INNSA1",
            "currency": "USD",
            "value": value,
            "exchange_rate": "84.10",
            "data": {"sb_type": "drawback", "igst_status": "lut", "lut_arn": "AD2704260012345"},
            "lines": [
                _line(
                    "Synthetic resin, 25 kg bags",
                    "39073000",
                    "20000",
                    "KGM",
                    value,
                    scheme_code="19",
                    rodtep=True,
                    drawback_serial_no="390701",
                )
            ],
        }

    def _eu_import_declaration(self, ref: str) -> dict[str, Any]:
        year = self.today.year % 100
        return {
            "type_code": "IMPORT_DECLARATION",
            "number": f"{year:02d}DE{_serial(ref):012d}R3",
            "customs_office": "DE004503",
            "value_basis": "CIF",
            "currency": "EUR",
            "value": "16800.00",
            "exchange_rate": "1",
            "data": {
                "importer_eori": "DE123456789012345",
                "procedure_code": "4000",
                "office_of_import": "DE004503",
                "representative_status": "2",
                "postponed_vat": True,
            },
            "lines": [
                _line(
                    "Acetone 99.5% technical grade, 160 kg drums",
                    "2914110000",
                    "16000",
                    "KGM",
                    "16800.00",
                    commodity_code="2914110000",
                    customs_value="16800.00",
                    preference_code="100",
                )
            ],
        }

    def _us_cbp_3461(self, ref: str) -> dict[str, Any]:
        return {
            "type_code": "CBP_3461",
            "number": _entry_number(_serial(ref)),
            "customs_office": "1001",
            "currency": "USD",
            "value": "21400.00",
            "data": {"importer_number": "12-3456789", "entry_type": "01"},
        }

    def _ae_export_declaration(self, ref: str) -> dict[str, Any]:
        return {
            "type_code": "EXPORT_DECLARATION",
            "number": f"101{_serial(ref):010d}",
            "currency": "USD",
            "value": "45000.50",
            "exchange_rate": "3.6725",
            "data": {"customs_client_code": "AE-1234567", "exit_point": "Jebel Ali"},
            "lines": [
                _line("Synthetic resin, 25 kg bags", "39073000", "20000", "KGM", "45000.50",
                      net_mass_kg="20000")
            ],
        }  # fmt: skip

    def _generic_export_declaration(self, ref: str) -> dict[str, Any]:
        return {
            "type_code": "EXPORT_DECLARATION",
            "number": f"SYN-EXP-{_serial(ref):06d}",
            "customs_office": "SYN-OFFICE-1",
            "currency": "USD",
            "value": "45000.50",
            "exchange_rate": "7.80",
            "lines": [_line("Synthetic resin, 25 kg bags", "39073000", "20000", "KGM", "45000.50")],
        }

    def _generic_import_declaration(self, ref: str) -> dict[str, Any]:
        return {
            "type_code": "IMPORT_DECLARATION",
            "number": f"SYN-IMP-{_serial(ref):06d}",
            "customs_office": "SYN-OFFICE-1",
            "currency": "USD",
            "value": "21400.00",
            "exchange_rate": "1",
            "lines": [_line("Synthetic goods", "39073000", "2000", "KGM", "21400.00")],
        }


_EU = frozenset(
    [
        "AT",
        "BE",
        "BG",
        "HR",
        "CY",
        "CZ",
        "DK",
        "EE",
        "FI",
        "FR",
        "DE",
        "GR",
        "HU",
        "IE",
        "IT",
        "LV",
        "LT",
        "LU",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SK",
        "SI",
        "ES",
        "SE",
        "EU",
    ]
)


class CustomsSeed:
    key: ClassVar[str] = "customs"
    workspaces: ClassVar[tuple[str, ...]] = (
        "meridian",
        "nordhafen",
        "lakeshore",
        "harbourline",
        "gulfgate",
    )

    async def run(self, ctx: SeedContext) -> int:
        self.created = 0
        self.bodies = _Bodies(ctx)
        shipments = await ctx.refs.shipments()
        if ctx.ws.key == "meridian":
            await self._meridian(ctx, shipments)
        elif ctx.ws.key in {"nordhafen", "lakeshore"}:
            await self._imports(ctx, shipments)
        else:
            await self._one_export(ctx, shipments)
        return self.created

    # ------------------------------------------------------------------ workspaces

    async def _meridian(self, ctx: SeedContext, shipments: dict[str, dict[str, Any]]) -> None:
        broker = (await ctx.refs.parties()).get(BROKER)
        for index, ref in enumerate(JOB_SHIPMENTS):
            if ref in shipments:
                await self._job(ctx, shipments[ref], broker, approve=index < APPROVED_CHECKLISTS)
        types = await self._types(ctx, "export")
        if not types:
            return
        plan = (
            (DRAFT_SHIPMENT, "draft", 0),
            (FILED_SHIPMENT, "filed", 2),  # two amendments: filed, still waiting for the order
            (CLEARED_SHIPMENT, "cleared", 0),
        )
        for ref, state, amendments in plan:
            if ref in shipments:
                await self._declaration(ctx, shipments[ref], types[0], state, amendments)

    async def _imports(self, ctx: SeedContext, shipments: dict[str, dict[str, Any]]) -> None:
        types = await self._types(ctx, "import")
        imports = sorted(
            (s for s in shipments.values() if s.get("trade_direction") == "import"),
            key=lambda s: (str(s.get("etd") or ""), str(s["ref"])),
        )[:2]
        if not types:
            return
        # The earlier sailing is released; the later one is still in progress.
        for shipment, state in zip(imports, ("cleared", "filed"), strict=False):
            await self._declaration(ctx, shipment, types[0], state, 0)

    async def _one_export(self, ctx: SeedContext, shipments: dict[str, dict[str, Any]]) -> None:
        types = await self._types(ctx, "export")
        exports = sorted(
            (s for s in shipments.values() if s.get("trade_direction") == "export"),
            key=lambda s: str(s["ref"]),
        )
        if types and exports:
            await self._declaration(ctx, exports[0], types[0], "filed", 0)

    # ------------------------------------------------------------------ broker job

    async def _job(
        self,
        ctx: SeedContext,
        shipment: dict[str, Any],
        broker: dict[str, Any] | None,
        *,
        approve: bool,
    ) -> None:
        url = f"shipments/{shipment['id']}/customs-job"
        job = await ctx.api.get(url)
        if not job["exists"]:
            body: dict[str, Any] = {
                "broker_job_ref": f"CHA-{shipment['ref']}",
                "notes": "Synthetic broker job: checklist under review",
            }
            if broker is not None:
                body["broker_id"] = broker["id"]
            await ctx.api.call(
                "PUT", url, body, user=OPS, headers={"If-Match": f'W/"{job["version"]}"'}
            )
            self.created += 1
            job = await ctx.api.get(url)
        if not job["checklists"]:
            await ctx.api.call(
                "POST",
                f"{url}/checklists",
                None,
                user=OPS,
                files={
                    "file": (
                        "checklist.pdf",
                        _pdf("Customs checklist (synthetic)", f"Shipment {shipment['ref']}"),
                        "application/pdf",
                    )
                },
                data={"note": "Broker draft declaration, version 1"},
            )
            self.created += 1
            job = await ctx.api.get(url)
        latest = job["checklists"][-1]
        if approve and latest["status"] == "pending":
            await ctx.api.call(
                "POST",
                f"{url}/checklists/{latest['version_no']}/decision",
                {"decision": "approve", "note": "Matches the commercial invoice"},
                user=OWNER,
            )
            self.created += 1

    # ------------------------------------------------------------------ declarations

    @staticmethod
    async def _types(ctx: SeedContext, direction: str) -> list[dict[str, Any]]:
        """The pack's own types for this workspace and direction (`[]` when it offers none)."""
        types: list[dict[str, Any]] = await ctx.api.get(
            "customs-declaration-types", direction=direction
        )
        return types

    async def _declaration(
        self,
        ctx: SeedContext,
        shipment: dict[str, Any],
        dtype: dict[str, Any],
        state: str,
        amendments: int,
    ) -> None:
        existing = (await ctx.api.get("customs-declarations", shipment_id=shipment["id"]))["items"]
        declaration = next((d for d in existing if d["type_code"] == dtype["code"]), None)
        if declaration is None:
            body = self.bodies.build(
                ctx.ws.country, dtype["code"], shipment["ref"], state != "draft"
            )
            if body is None:
                log.warning(
                    "seed_customs_no_payload", country=ctx.ws.country, type_code=dtype["code"]
                )
                return
            # The type came from the workspace's own pack, so file it under the workspace's
            # country: a merchant trader's shipment can start in another country (#242).
            declaration = await ctx.api.post(
                "customs-declarations",
                {**body, "shipment_id": shipment["id"], "country": ctx.ws.country},
                user=OPS,
            )
            self.created += 1
        if state == "cleared":
            await self._events(ctx, declaration, dtype, "cleared", 1, ref="SYN-REL-0001")
        if amendments:
            await self._events(ctx, declaration, dtype, "amended", amendments)

    async def _events(
        self,
        ctx: SeedContext,
        declaration: dict[str, Any],
        dtype: dict[str, Any],
        effect: str,
        count: int,
        ref: str | None = None,
    ) -> None:
        """Record `count` events of the pack's kind with this effect, those missing only."""
        kind = next((e for e in dtype["events"] if e["effect"] == effect), None)
        if kind is None:
            return  # the pack has no such event: record nothing rather than invent one
        have = sum(1 for e in declaration["events"] if e["kind"] == kind["code"])
        base = date.fromisoformat(declaration["declaration_date"])
        for n in range(have, count):
            on = min(base + timedelta(days=n + 1), ctx.today)
            body: dict[str, Any] = {"kind": kind["code"], "date": on.isoformat()}
            if ref or kind["ref_required"]:
                body["ref"] = f"{ref or 'SYN-REF'}-{n + 1}"
            await ctx.api.post(f"customs-declarations/{declaration['id']}/events", body, user=OPS)
            self.created += 1
