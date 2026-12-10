"""Seed module `lc_bank` (#263): documentary credits and bank bills in every state.

Four export LCs and three bank submissions per exporter workspace, all through the API as the
demo's ops, finance and owner users; synthetic banks and parties; looked up by natural keys (LC
number, submission by LC or shipment) so a half-finished run resumes.

| LC | Terms | Story |
| a | 30-day acceptance credit, confirmed (MT700) | bill accepted and settled: fully utilised |
| b | usance 90 days (MT700) | bill with one open discrepancy, partly utilised, scrutiny |
| c | at sight (MT700) | two amendments (one accepted, one rejected), scrutiny |
| d | entered by hand | received, expires in 10 days |

Shipments: a, b and the D/P collection each sit on their own open shipment (with a sales order);
no shipment carries two LCs or both an LC bill and a D/P bill. LCs c and d are not linked to a
shipment (c to a sales order only), so a workspace with just three shipments still gets all four
LCs and three bills. With fewer than three qualifying shipments the module seeds what fits and logs
a warning. A rerun first recognises its own LCs (kind and shipment from what is stored) and picks
new shipments only for stories that are missing.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from app.core.logging import get_logger
from app.seed.modules.base import SeedContext

log = get_logger("seed.modules.lc_bank")

OPS, FINANCE, OWNER = "ops", "finance", "owner"
# Workspaces with their own exporter data (the importer workspaces get no LCs).
WORKSPACES = ("meridian", "gulfgate", "harbourline")
PAGE = 200
COUNTRIES = {"IN": "INDIA", "AE": "UNITED ARAB EMIRATES", "HK": "HONG KONG", "DE": "GERMANY"}
# Board phases a story prefers: documents out and paid, or not yet shipped.
LATE = ("post_shipment", "ready_to_close", "in_transit")
EARLY = ("planning", "pre_shipment")


def _swift_amount(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f").replace(".", ",")


def _yymmdd(day: date) -> str:
    return day.strftime("%y%m%d")


def _kind(lc: dict[str, Any]) -> str:
    """The story of one of this module's LCs, from what it stores."""
    if lc.get("source") == "manual":
        return "d"
    if lc.get("confirmation") == "CONFIRM":
        return "a"
    if "90 DAYS" in str(lc.get("draft_terms") or "").upper():
        return "b"
    return "c"


def _version(row: dict[str, Any]) -> dict[str, str]:
    return {"If-Match": f'W/"{row["version"]}"'}


class Story:
    """One LC's plan: its shipment, its money and its number."""

    def __init__(
        self,
        key: str,
        number: str,
        ship: dict[str, Any],
        amount: Decimal,
        *,
        link_ship: bool = True,
    ) -> None:
        self.key = key
        self.link_ship = link_ship  # False: the shipment only supplies the money and the route
        self.number = number
        self.ship = ship
        self.amount = amount
        self.currency = str(ship["value_currency"])
        self.value = Decimal(str(ship["value_amount"]))


class LCBankModule:
    key: ClassVar[str] = "lc_bank"
    workspaces: ClassVar[tuple[str, ...]] = WORKSPACES

    async def run(self, ctx: SeedContext) -> int:
        self.ctx = ctx
        self.api = ctx.api
        self.created = 0
        stories = await self._plan()
        if stories is None:
            log.warning("seed_lc_bank_cannot_plan", workspace=ctx.ws.key)
            return 0
        bank_id = await self._bank()
        existing = {lc["lc_number"]: lc for lc in await self._pages("letters-of-credit")}
        if "a" in stories:
            await self._lc_a(stories["a"], existing, bank_id)
        if "b" in stories:
            await self._lc_b(stories["b"], existing, bank_id)
        await self._lc_c(stories["c"], existing)
        await self._lc_d(stories["d"], existing)
        if "collection" in stories:
            await self._collection(stories["collection"], bank_id)
        return self.created

    # ------------------------------------------------------------------ helpers

    async def _pages(self, url: str, **params: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(100):
            extra = {"cursor": cursor} if cursor else {}
            page = await self.api.get(url, limit=PAGE, **params, **extra)
            items.extend(page["items"])
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return items

    def _bump(self, n: int = 1) -> None:
        self.created += n

    async def _plan(self) -> dict[str, Story] | None:
        """The stories to run, by key. Its own LCs (by number prefix) come first: their kind is read
        from what is stored and their shipment from their links, so a rerun never re-plans them
        whatever the open shipments are now. Shipments are picked only for the stories still
        missing (a, b, collection); c and d take no shipment. None when nothing can be planned."""
        tag = self.ctx.ws.key[:3].upper()
        prefix = f"SYN/{tag}/LC/"
        known: dict[str, tuple[str, str | None]] = {}  # story key -> (LC number, shipment id)
        for row in await self._pages("letters-of-credit"):
            if not str(row["lc_number"]).startswith(prefix):
                continue
            lc = await self.api.get(f"letters-of-credit/{row['id']}", user=OPS)
            ship_ids = [
                str(x["subject_id"]) for x in lc.get("links", []) if x["subject_type"] == "shipment"
            ]
            known.setdefault(_kind(lc), (str(lc["lc_number"]), ship_ids[0] if ship_ids else None))
        collection_ship: str | None = None
        for sub in await self._submissions():
            if sub["route"] == "dp" and sub["lc_id"] is None and sub.get("shipments"):
                collection_ship = str(sub["shipments"][0]["shipment_id"])
                break
        used = {sid for _, sid in known.values() if sid}
        if collection_ship:
            used.add(collection_ship)
        free = [
            s for _, s in sorted((await self.ctx.refs.shipments()).items()) if s["status"] == "open"
        ]

        async def full(shipment_id: str) -> dict[str, Any]:
            ship: dict[str, Any] = await self.api.get(f"shipments/{shipment_id}")
            if not (ship.get("value_amount") and ship.get("value_currency")):
                lines = await self.api.get(f"shipments/{shipment_id}/lines")
                ship["value_currency"] = lines[0]["value_currency"]
                ship["value_amount"] = str(sum(Decimal(str(ln["value_amount"])) for ln in lines))
            return ship

        async def pick() -> dict[str, Any] | None:
            for wanted in (LATE, None):
                for row in free:
                    if row["id"] in used or (wanted and row["phase"] not in wanted):
                        continue
                    used.add(row["id"])
                    ship = await full(row["id"])
                    if ship.get("lc_id") is None and ship.get("sales_order_id"):
                        return ship
            return None

        ships: dict[str, dict[str, Any] | None] = {}
        for key in ("a", "b", "collection"):
            have = collection_ship if key == "collection" else (known.get(key) or ("", None))[1]
            ships[key] = await full(have) if have else await pick()
        anchors = [s for s in ships.values() if s is not None]
        if not anchors:
            return None
        if len(anchors) < 3:
            log.warning(
                "seed_lc_bank_few_shipments", workspace=self.ctx.ws.key, shipments=len(anchors)
            )
        multipliers = {"a": "1", "b": "1.5", "c": "1.1", "d": "1.2", "collection": "1"}
        spare = await pick()  # only its reference is used, to number a new c or d
        stories: dict[str, Story] = {}
        for key in ("a", "b", "c", "d", "collection"):
            if key in ("a", "b", "collection"):
                ship = ships[key]
                if ship is None:
                    continue
            else:  # c: the collection's order, d: the first story's; neither is linked to a shipment
                ship = (ships["collection"] or anchors[-1]) if key == "c" else anchors[0]
            value = Decimal(str(ship["value_amount"]))
            amount = (value * Decimal(multipliers[key])).quantize(Decimal("0.01"))
            number = ""
            if key != "collection":
                number = known[key][0] if key in known else f"{prefix}{ship['ref']}"
                if key in ("c", "d") and key not in known and spare is not None:
                    number = f"{prefix}{spare['ref']}"
                    spare = await pick()
                elif (
                    key in ("c", "d")
                    and key not in known
                    and number
                    in {n for n, _ in known.values()} | {s.number for s in stories.values()}
                ):
                    number = f"{number}-{key.upper()}"  # no spare shipment to take a number from
            stories[key] = Story(key, number, ship, amount, link_ship=key not in ("c", "d"))
        return stories

    async def _bank(self) -> str:
        for party in (await self.ctx.refs.parties()).values():
            if "bank" in (party.get("roles") or []):
                return str(party["id"])
        made = await self.api.post(
            "parties",
            {
                "legal_name": "Synthetic Trade Bank Ltd.",
                "roles": ["bank"],
                "country": self.ctx.ws.country,
            },
        )
        self.ctx.refs.forget()
        self._bump()
        return str(made["id"])

    def _mt700(
        self, story: Story, *, tenor: str, confirm: bool, partial: bool, shipment_days: int
    ) -> str:
        today = self.ctx.today
        ship = story.ship
        country = COUNTRIES.get(self.ctx.ws.country, self.ctx.ws.country)
        return (
            ":27:1/1\n:40A:IRREVOCABLE\n"
            f":20:{story.number}\n:31C:{_yymmdd(today - timedelta(days=60))}\n"
            ":40E:UCP LATEST VERSION\n"
            f":31D:{_yymmdd(today + timedelta(days=90))}SYNTHETIC CITY\n"
            ":51D:SYNTHETIC ISSUING BANK AG\nFINANZSTRASSE 1\nSYNTHETIC CITY\n"
            ":50:SYNTHETIC IMPORTER GMBH\nHANDELSWEG 5\nSYNTHETIC CITY\n"
            f":59:SYNTHETIC EXPORTER {self.ctx.ws.key.upper()}\nTRADE PARK 7\n{country}\n"
            f":32B:{story.currency}{_swift_amount(story.amount)}\n:39A:5/5\n"
            ":41D:ANY BANK\nBY NEGOTIATION\n"
            f":42C:{tenor}\n"
            f":43P:{'ALLOWED' if partial else 'NOT ALLOWED'}\n:43T:ALLOWED\n"
            f":44E:{ship.get('pol') or 'INDIAN PORT'}\n:44F:{ship.get('pod') or 'DESTINATION PORT'}\n"
            f":44C:{_yymmdd(today + timedelta(days=shipment_days))}\n"
            ":45A:+GOODS AS PER PROFORMA INVOICE, PACKED FOR EXPORT\n"
            ":46A:+SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS\n+PACKING LIST IN 3 COPIES\n"
            "+FULL SET CLEAN ON BOARD OCEAN BILLS OF LADING MADE OUT TO ORDER\n"
            "+CERTIFICATE OF ORIGIN ISSUED BY CHAMBER OF COMMERCE\n"
            "+INSPECTION CERTIFICATE ISSUED BY APPLICANT\n"
            ":47A:+ALL DOCUMENTS MUST SHOW THE CREDIT NUMBER.\n"
            "+A DISCREPANCY FEE OF USD 75.00 WILL BE DEDUCTED FROM PROCEEDS\n"
            ":48:21/DAYS AFTER DATE OF SHIPMENT\n"
            f":49:{'CONFIRM' if confirm else 'WITHOUT'}\n"
        )

    async def _create_lc(self, story: Story, existing: dict[str, Any], **kw: Any) -> dict[str, Any]:
        """The LC by its number, created as ops when it is not there yet."""
        if story.number in existing:
            return dict(existing[story.number])
        body = kw.pop("body")
        lc = await self.api.post("letters-of-credit", body, user=OPS)
        existing[story.number] = lc
        self._bump()
        return dict(lc)

    async def _fresh(self, lc: dict[str, Any]) -> dict[str, Any]:
        got: dict[str, Any] = await self.api.get(f"letters-of-credit/{lc['id']}", user=OPS)
        return got

    async def _move_lc(self, lc: dict[str, Any], to: str) -> dict[str, Any]:
        lc = await self._fresh(lc)
        if lc["status"] == to:
            return lc
        moved: dict[str, Any] = await self.api.post(
            f"letters-of-credit/{lc['id']}/transitions",
            {"to": to},
            user=OPS,
            headers=_version(lc),
        )
        self._bump()
        return moved

    async def _link(self, lc: dict[str, Any], story: Story) -> None:
        have = {(link["subject_type"], link["subject_id"]) for link in lc.get("links", [])}
        for kind, target in (
            ("sales_order", story.ship["sales_order_id"]),
            ("shipment", story.ship["id"] if story.link_ship else None),
        ):
            if target is not None and (kind, str(target)) not in have:
                await self.api.post(
                    f"letters-of-credit/{lc['id']}/links",
                    {"subject_type": kind, "subject_id": str(target)},
                    user=OPS,
                )
                self._bump()

    async def _scrutinise(self, lc: dict[str, Any], *, amend_first: bool = False) -> None:
        scrutiny = await self.api.get(f"letters-of-credit/{lc['id']}/scrutiny", user=OPS)
        if scrutiny["version"] > 0 or not scrutiny["items"]:
            return
        items: list[dict[str, Any]] = []
        for n, clause in enumerate(scrutiny["items"]):
            item: dict[str, Any] = {"clause_key": clause["clause_key"], "decision": "ok"}
            if amend_first and n == 0:
                item["decision"] = "amend"
                item["proposed_text"] = (
                    f"{clause['text']} (ask the applicant to confirm this wording in writing)"
                )
            elif clause["flags"]:
                item["decision"] = "accept_risk"
                item["comment"] = "Reviewed with the owner; acceptable for this buyer."
            items.append(item)
        await self.api.call(
            "PUT",
            f"letters-of-credit/{lc['id']}/scrutiny",
            {"items": items},
            user=OPS,
            headers={"If-Match": 'W/"0"'},
        )
        self._bump()

    async def _submissions(self, **params: Any) -> list[dict[str, Any]]:
        return await self._pages("bank-submissions", **params)

    async def _bill(
        self,
        story: Story,
        bank_id: str,
        *,
        route: str,
        lc: dict[str, Any] | None,
        amount: Decimal,
        tenor_days: int,
        tenor_text: str | None,
    ) -> dict[str, Any]:
        params = {"lc_id": lc["id"]} if lc else {"shipment_id": story.ship["id"]}
        found = [s for s in await self._submissions(**params) if s["route"] == route]
        if found:
            return dict(found[0])
        body: dict[str, Any] = {
            "route": route,
            "bank_id": bank_id,
            "currency": story.currency,
            "amount": format(amount, "f"),
            "tenor_days": tenor_days,
            "shipment_ids": [story.ship["id"]],
        }
        if tenor_text:
            body["tenor_text"] = tenor_text
        if lc:
            body["lc_id"] = lc["id"]
        else:
            body["drawee_id"] = story.ship["customer_id"]
        sub = await self.api.post("bank-submissions", body, user=OPS)
        self._bump()
        return dict(sub)

    async def _sub_move(
        self, sub: dict[str, Any], to: str, *, user: str = OPS, **body: Any
    ) -> dict[str, Any]:
        moved: dict[str, Any] = await self.api.post(
            f"bank-submissions/{sub['id']}/transitions",
            {"to": to, **body},
            user=user,
            headers=_version(sub),
        )
        self._bump()
        return moved

    # ------------------------------------------------------------------ the stories

    async def _lc_a(self, story: Story, existing: dict[str, Any], bank_id: str) -> dict[str, Any]:
        """Acceptance credit (30 days), confirmed; the bill was lodged, accepted and paid."""
        today = self.ctx.today
        lc = await self._create_lc(
            story,
            existing,
            body={
                "mt700": self._mt700(
                    story,
                    tenor="DRAFTS AT 30 DAYS AFTER SIGHT",
                    confirm=True,
                    partial=False,
                    shipment_days=30,
                ),
                "shipment_id": story.ship["id"],
                "sales_order_id": story.ship.get("sales_order_id"),
            },
        )
        sub = await self._bill(
            story,
            bank_id,
            route="lc",
            lc=lc,
            amount=story.amount,
            tenor_days=30,
            tenor_text="Bank acceptance, 30 days from the bank's receipt",
        )
        if sub["status"] == "draft":
            sub = await self._sub_move(
                sub,
                "submitted",
                date=(today - timedelta(days=45)).isoformat(),
                reference=f"FBN-{story.ship['ref'][-4:]}",
            )
        if sub["status"] == "submitted" and not sub["acceptance_date"]:
            sub = await self.api.post(
                f"bank-submissions/{sub['id']}/acceptance",
                {
                    "date": (today - timedelta(days=43)).isoformat(),
                    "maturity": (today - timedelta(days=13)).isoformat(),
                    "ref": f"ACC-{story.ship['ref'][-4:]}",
                },
                user=FINANCE,
                headers=_version(sub),
            )
            self._bump()
        if sub["status"] == "accepted":
            sub = await self._sub_move(
                sub, "settled", user=FINANCE, date=(today - timedelta(days=12)).isoformat()
            )
        return await self._move_lc(lc, "utilized")

    async def _lc_b(self, story: Story, existing: dict[str, Any], bank_id: str) -> dict[str, Any]:
        """Usance 90 days; documents presented, the bank found one discrepancy."""
        today = self.ctx.today
        lc = await self._create_lc(
            story,
            existing,
            body={
                "mt700": self._mt700(
                    story,
                    tenor="DRAFTS AT 90 DAYS AFTER BILL OF LADING DATE",
                    confirm=False,
                    partial=True,
                    shipment_days=20,
                )
            },
        )
        await self._link(lc, story)
        await self._scrutinise(lc)
        sub = await self._bill(
            story,
            bank_id,
            route="lc",
            lc=lc,
            amount=story.value,
            tenor_days=90,
            tenor_text="90 days after bill of lading date",
        )
        if sub["status"] == "draft":
            sub = await self._sub_move(
                sub,
                "submitted",
                date=(today - timedelta(days=9)).isoformat(),
                reference=f"FBN-{story.ship['ref'][-4:]}",
            )
        if sub["status"] == "submitted":
            sub = await self._sub_move(
                sub, "forwarded", date=(today - timedelta(days=8)).isoformat()
            )
        disc: dict[str, Any] | None = sub["discrepancies"][0] if sub["discrepancies"] else None
        if disc is None:
            disc = await self.api.post(
                f"bank-submissions/{sub['id']}/discrepancies",
                {
                    "raised_on": (today - timedelta(days=6)).isoformat(),
                    "description": "Bill of lading shows a shipment date after the latest date "
                    "allowed in field 44C.",
                    "document_type_code": "BL",
                    "fee_amount": "75.00",
                    "fee_currency": "USD",
                },
                user=OPS,
            )
            self._bump()
        if disc["status"] == "open":  # a run that stopped before the owner's step resumes here
            await self.api.call(
                "PATCH",
                f"bank-submissions/{sub['id']}/discrepancies/{disc['id']}",
                {
                    "status": "waiver_sought",
                    "resolution_note": "The bank asked the applicant for a waiver.",
                },
                user=OWNER,
                headers=_version(disc),
            )
            self._bump()
        return await self._move_lc(lc, "accepted")

    async def _lc_c(self, story: Story, existing: dict[str, Any]) -> dict[str, Any]:
        """At sight; two amendments: the later shipment date accepted, the bigger amount refused."""
        today = self.ctx.today
        lc = await self._create_lc(
            story,
            existing,
            body={
                "mt700": self._mt700(
                    story, tenor="AT SIGHT", confirm=False, partial=False, shipment_days=20
                )
            },
        )
        await self._link(lc, story)
        listed = {a["amendment_no"]: a for a in await self._amendments(lc)}
        head = f":20:{story.number}\n:21:NONREF\n"
        texts = {
            1: f"{head}:26E:1\n:30:{_yymmdd(today - timedelta(days=5))}\n"
            f":44C:{_yymmdd(today + timedelta(days=45))}\n",
            2: f"{head}:26E:2\n:30:{_yymmdd(today - timedelta(days=2))}\n"
            f":32B:{story.currency}{_swift_amount(story.value / 5)}\n",
        }
        decisions = {
            1: ("accept", "Buyer agreed to the later shipment date; ops confirmed the cut-off."),
            2: ("reject", "Not needed: the order value did not change."),
        }
        for number in (1, 2):
            amendment = listed.get(number)
            if amendment is None:
                amendment = await self.api.post(
                    f"letters-of-credit/{lc['id']}/amendments",
                    {"mt707": texts[number]},
                    user=OPS,
                )
                self._bump()
            verb, note = decisions[number]
            if amendment["status"] == "pending":
                await self.api.post(
                    f"letters-of-credit/{lc['id']}/amendments/{amendment['id']}/{verb}",
                    {"note": note},
                    user=OPS,
                )
                self._bump()
        # After the amendments: accepting one re-splits clauses and would leave decisions stale.
        await self._scrutinise(lc, amend_first=True)
        return await self._move_lc(lc, "accepted")

    async def _amendments(self, lc: dict[str, Any]) -> list[dict[str, Any]]:
        listed: list[dict[str, Any]] = await self.api.get(
            f"letters-of-credit/{lc['id']}/amendments", user=OPS
        )
        return listed

    async def _lc_d(self, story: Story, existing: dict[str, Any]) -> dict[str, Any]:
        """Entered by hand; not drawn yet and expiring in 10 days (deadline alerts)."""
        today = self.ctx.today
        ship = story.ship
        return await self._create_lc(
            story,
            existing,
            body={
                "lc_number": story.number,
                "currency": story.currency,
                "amount": format(story.amount, "f"),
                "issue_date": (today - timedelta(days=50)).isoformat(),
                "expiry_date": (today + timedelta(days=10)).isoformat(),
                "expiry_place": "SYNTHETIC CITY",
                "latest_shipment_date": (today + timedelta(days=4)).isoformat(),
                "issuing_bank": "SYNTHETIC ISSUING BANK AG, SYNTHETIC CITY",
                "applicant": "SYNTHETIC IMPORTER GMBH, HANDELSWEG 5",
                "beneficiary": f"SYNTHETIC EXPORTER {self.ctx.ws.key.upper()}, TRADE PARK 7",
                "form": "IRREVOCABLE",
                "tolerance_plus_pct": "5",
                "tolerance_minus_pct": "5",
                "available_with_by": "ANY BANK BY NEGOTIATION",
                "draft_terms": "AT SIGHT",
                "partial_shipments": "not_allowed",
                "transhipment": "allowed",
                "port_of_loading": ship.get("pol") or "INDIAN PORT",
                "port_of_discharge": ship.get("pod") or "DESTINATION PORT",
                "goods_description": "GOODS AS PER PROFORMA INVOICE, PACKED FOR EXPORT",
                "documents_required_text": "+SIGNED COMMERCIAL INVOICE IN 3 ORIGINALS\n"
                "+PACKING LIST IN 3 COPIES\n"
                "+FULL SET CLEAN ON BOARD OCEAN BILLS OF LADING MADE OUT TO ORDER",
                "presentation_days": 21,
                "shipment_id": None,
                "sales_order_id": ship.get("sales_order_id"),
            },
        )

    async def _collection(self, story: Story, bank_id: str) -> None:
        """Documents against payment, no LC: lodged with the bank and forwarded."""
        today = self.ctx.today
        sub = await self._bill(
            story,
            bank_id,
            route="dp",
            lc=None,
            amount=story.value,
            tenor_days=0,
            tenor_text=None,
        )
        if sub["status"] == "draft":
            sub = await self._sub_move(
                sub,
                "submitted",
                date=(today - timedelta(days=4)).isoformat(),
                reference=f"FBC-{story.ship['ref'][-4:]}",
            )
        if sub["status"] == "submitted":
            await self._sub_move(sub, "forwarded", date=(today - timedelta(days=3)).isoformat())
