"""C2 exit check (SCOPE_OF_WORK §8): an FCL shipment booked, stuffed and sailed with every step
recorded by hand, AI switched off, over HTTP on the real stack (Postgres with RLS, RustFS).

Sales order -> shipment from the order -> parties block -> a buyer document rule on the checklist
-> booking + cut-offs, confirmed -> rolled over once -> two containers with their contents ->
packing list built and finalized (PL document) -> VGM for each container (VGM documents) -> BL draft
recorded -> approved -> issued -> customs cleared -> sailed. The summary and the status tracks are
checked after every step (ADRs 0071, 0090-0093). Nothing calls a model.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import httpx

from app.clients.messaging.fake import FakeMessagingSender
from app.core import clock
from tests.integration.conftest import Workspace
from tests.integration.e2e.support import dispatch, rows
from tests.integration.payments.support import customer, sales_order

API = "/api/v1"
SHIP = f"{API}/shipments"
NUM_A, NUM_B = "CSQU3054383", "MSKU1234565"
T0 = clock.now().replace(microsecond=0)


def at(days: float) -> str:
    return (T0 + timedelta(days=days)).isoformat()


class Http:
    def __init__(self, client: httpx.AsyncClient, ws: Workspace) -> None:
        self.client = client
        self.ws = ws

    async def __call__(
        self,
        method: str,
        url: str,
        body: Any = None,
        *,
        code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> Any:
        r = await self.client.request(
            method, url, json=body, headers={**self.ws.headers(), **(headers or {})}
        )
        assert r.status_code == code, f"{method} {url}: {r.status_code} {r.text}"
        return r.json() if r.content else None


async def summary(http: Http, sid: str) -> dict[str, Any]:
    data: dict[str, Any] = await http("GET", f"{SHIP}/{sid}/summary")
    return data


def tracks(s: dict[str, Any]) -> dict[str, str]:
    return {k: v["state"] for k, v in s["tracks"].items()}


def requirement(checklist: dict[str, Any], code: str) -> dict[str, Any]:
    return next(d for d in checklist["documents"] if d["document_type_code"] == code)


async def party(http: Http, name: str, roles: list[str], country: str) -> str:
    created = await http(
        "POST", f"{API}/parties", {"legal_name": name, "roles": roles, "country": country}, code=201
    )
    return str(created["id"])


async def test_fcl_shipment_booked_stuffed_and_sailed_by_hand(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    http = Http(client, ws)

    # ---- AI off for the workspace (ADR 0080): every step below is a manual path.
    off = await http("PUT", f"{API}/ai/features/all", {"enabled": False})
    assert off["enabled"] is False
    assert all(f["enabled"] is False for f in off["features"])

    # ---- master data and the confirmed sales order
    buyer = await customer(client, ws)
    carrier = await party(http, "Synthetic Ocean Line A/S", ["shipping_line"], "DK")
    forwarder = await party(http, "Synthetic Forwarding Pvt Ltd", ["freight_forwarder"], "IN")
    cha = await party(http, "Synthetic Customs Brokers", ["customs_broker"], "IN")
    so = await sales_order(
        client, ws, buyer, qty="20000", price="2.2500", payment_method="open_account"
    )

    # ---- a buyer document rule (PTY-08)
    rule = await http(
        "POST",
        f"{API}/parties/{buyer}/document-requirements",
        {
            "document_type_code": "COO",
            "needed_by_stage": "docs",
            "originals": 3,
            "copies": 2,
            "legalisation": "chamber_of_commerce",
            "wording": "Goods of Indian origin",
        },
        code=201,
    )
    assert rule["shipments_refreshed"] == 0  # no shipment yet

    # ---- shipment from the sales order (SHP-02), parties block (SHP-04)
    s = await http(
        "POST",
        f"{API}/orders/sales-orders/{so['id']}/shipments",
        {"pol": "INNSA", "pod": "DEHAM", "packing_material": "non_wood"},
        code=201,
    )
    sid = s["id"]
    assert s["freight_terms"] == "collect"  # FOB
    assert s["insurance_responsibility"] == "buyer"
    r = await client.patch(
        f"{SHIP}/{sid}",
        json={"forwarder_id": forwarder, "cha_id": cha},
        headers={**ws.headers(), "If-Match": f'W/"{s["version"]}"'},
    )
    assert r.status_code == 200, r.text
    assert (r.json()["forwarder_id"], r.json()["cha_id"]) == (forwarder, cha)
    lines = await http("GET", f"{SHIP}/{sid}/lines")
    assert len(lines) == 1
    line = await http(
        "PATCH",
        f"{SHIP}/{sid}/lines/{lines[0]['id']}",
        {
            "packages_count": 800,
            "package_type": "BG",
            "net_weight": "20000",
            "gross_weight": "20400",
            "weight_unit": "KGM",
        },
    )
    assert (await http("GET", f"{SHIP}/{sid}/lines/{line['id']}"))["packages_count"] == 800
    checklist = await http("GET", f"{SHIP}/{sid}/requirements")
    coo = requirement(checklist, "COO")
    assert coo["buyer_instructions"]["originals"] == 3
    assert coo["buyer_instructions"]["legalisation"] == "chamber_of_commerce"
    assert coo["reasons"][0]["pack_code"] == "buyer"
    s0 = await summary(http, sid)
    assert tracks(s0) == {
        "ops": "planning",
        "documents": "not_started",
        "money": "not_invoiced",
        "regulatory": "not_started",
    }
    assert s0["phase"] == "planning"

    # ---- booking with cut-offs, confirmed (SHP-06, SHP-07)
    booking = await http(
        "POST",
        f"{SHIP}/{sid}/bookings",
        {
            "carrier_id": carrier,
            "forwarder_id": forwarder,
            "booking_request_ref": "REQ-C2-1",
            "vessel_name": "SYNTHETIC STAR",
            "voyage_no": "612W",
            "etd": at(10),
            "eta": at(31),
            "si_cutoff": at(7),
            "vgm_cutoff": at(8),
            "cy_cutoff": at(9),
        },
        code=201,
    )
    booking = await http(
        "POST", f"{SHIP}/{sid}/bookings/{booking['id']}/confirm", {"booking_number": "SYNBK-C2"}
    )
    s1 = await summary(http, sid)
    assert tracks(s1)["ops"] == "booked"
    assert s1["phase"] == "pre_shipment"
    assert s1["booking_number"] == "SYNBK-C2"
    cutoffs = {d["ref"] for d in s1["next_deadlines"] if d["kind"] == "cutoff"}
    assert cutoffs == {"si", "vgm", "cy"}

    # ---- rolled over once (SHP-08)
    rolled = await http(
        "POST",
        f"{SHIP}/{sid}/bookings/{booking['id']}/rollover",
        {
            "vessel_name": "SYNTHETIC BLUE",
            "voyage_no": "613W",
            "etd": at(17),
            "reason": "Carrier rolled the cargo: vessel overbooked",
        },
    )
    assert rolled["booking_number"] == "SYNBK-C2"
    assert len(rolled["rollovers"]) == 1
    s2 = await summary(http, sid)
    assert s2["rollovers"] == 1
    assert s2["vessel_name"] == "SYNTHETIC BLUE"
    si = next(d for d in s2["next_deadlines"] if d["ref"] == "si")
    assert datetime.fromisoformat(si["at"]) == T0 + timedelta(days=14)
    assert tracks(s2)["ops"] == "booked"

    # ---- two containers with their contents (SHP-09, SHP-10), stuffed
    containers = []
    for number in (NUM_A, NUM_B):
        c = await http(
            "POST",
            f"{SHIP}/{sid}/containers",
            {
                "booking_id": booking["id"],
                "container_number": number,
                "size_type": "22G1",
                "seal_numbers": [f"SEAL-{number[-4:]}"],
                "tare_weight": "2200",
                "weight_unit": "KGM",
            },
            code=201,
        )
        await http(
            "POST",
            f"{SHIP}/{sid}/containers/{c['id']}/contents",
            {
                "shipment_line_id": line["id"],
                "packages_count": 400,
                "net_weight": "10000",
                "gross_weight": "10200",
                "weight_unit": "KGM",
            },
            code=201,
        )
        containers.append(c)
    await http("POST", f"{SHIP}/{sid}/milestones", {"code": "STUFFED", "actual_at": T0.isoformat()})
    s3 = await summary(http, sid)
    assert tracks(s3)["ops"] == "cargo_ready"
    assert s3["documents"]["containers"] == 2

    # ---- packing list built and finalized: the PL document (SHP-11)
    common = {
        "shipment_line_id": line["id"],
        "package_type": "BG",
        "quantity_per_package": "25",
        "quantity_unit": "KGM",
        "net_weight_per_package": "25",
        "gross_weight_per_package": "25.5",
        "weight_unit": "KGM",
        "length": "60",
        "width": "40",
        "height": "12",
        "dimension_unit": "CMT",
    }
    pl = await http(
        "PUT",
        f"{SHIP}/{sid}/packing-list",
        {
            "shipping_marks": "SYN/HAM",
            "packages": [
                {**common, "container_id": containers[0]["id"], "package_from": 1,
                 "package_to": 400, "batch": "B7"},
                {**common, "container_id": containers[1]["id"], "package_from": 401,
                 "package_to": 800, "batch": "B8"},
            ],
        },
    )  # fmt: skip
    assert pl["checks"] == []
    assert pl["computed"]["gross_weight_kg"] == "20400.0000"
    finalized = await http("POST", f"{SHIP}/{sid}/packing-list/finalize")
    assert finalized["packing_list"]["status"] == "final"
    s4 = await summary(http, sid)
    assert s4["documents"]["packing_list_status"] == "final"
    assert tracks(s4)["documents"] == "in_progress"
    checklist = await http("GET", f"{SHIP}/{sid}/requirements")
    assert requirement(checklist, "PL")["status"] == "in_review"

    # ---- VGM for each container: the VGM documents (SHP-12)
    vgm_a = await http(
        "POST",
        f"{SHIP}/{sid}/containers/{containers[0]['id']}/vgm",
        {
            "method": "method_2",
            "packing_mass": "150",
            "method_approval_reference": "SYN-AUTH-42",
            "signatory": {"name": "Asha Rao", "position": "Logistics manager"},
            "submitted_at": T0.isoformat(),
        },
        code=201,
    )
    vgm_b = await http(
        "POST",
        f"{SHIP}/{sid}/containers/{containers[1]['id']}/vgm",
        {
            "method": "method_1",
            "verified_gross_mass": "12560",
            "weighing_reference": "WB-778",
            "signatory": {"name": "Asha Rao", "position": "Logistics manager"},
            "submitted_at": T0.isoformat(),
        },
        code=201,
    )
    assert vgm_a["declaration"]["verified_gross_mass"] == "12550.0000"
    assert vgm_a["document_id"] != vgm_b["document_id"]
    assert vgm_a["declaration"]["doc_number"] != vgm_b["declaration"]["doc_number"]
    s5 = await summary(http, sid)
    assert s5["documents"]["containers_with_vgm"] == 2
    # Every container's VGM was sent: the VGM cut-off is done.
    assert "vgm" not in {d["ref"] for d in s5["next_deadlines"] if d["kind"] == "cutoff"}
    vgm_docs = await rows(
        ws,
        "SELECT count(DISTINCT lineage_id) FROM documents WHERE shipment_id = :sid"
        " AND document_type_code = 'VGM'",
        sid=sid,
    )
    assert vgm_docs[0][0] == 2

    # ---- the drafted documents are approved by a person; the outbox finalizes them
    for approval_id in (finalized["approval_id"], vgm_a["approval_id"], vgm_b["approval_id"]):
        await http("POST", f"{API}/approvals/{approval_id}/approve", {})
    await dispatch(ws, FakeMessagingSender())
    checklist = await http("GET", f"{SHIP}/{sid}/requirements")
    assert requirement(checklist, "PL")["status"] == "approved"
    assert requirement(checklist, "VGM")["status"] == "approved"

    # ---- BL draft recorded -> approved -> issued (SHP-14)
    bl = await http(
        "POST",
        f"{SHIP}/{sid}/transport-documents",
        {"number": "SYNL-C2-0001", "issuer_id": carrier, "bl_form": "order", "originals_count": 3},
        code=201,
    )
    assert requirement(await http("GET", f"{SHIP}/{sid}/requirements"), "BL")["status"] == (
        "in_review"
    )
    await http("POST", f"{SHIP}/{sid}/transport-documents/{bl['id']}/approve-draft")
    issued = await http(
        "POST",
        f"{SHIP}/{sid}/transport-documents/{bl['id']}/issue",
        {"issue_date": T0.date().isoformat(), "on_board_date": T0.date().isoformat()},
    )
    assert issued["status"] == "issued"
    s6 = await summary(http, sid)
    assert s6["documents"]["transport_document_status"] == "issued"
    assert requirement(await http("GET", f"{SHIP}/{sid}/requirements"), "BL")["status"] == (
        "approved"
    )

    # ---- customs: the rest of the pre-shipment documents settled by hand, declaration filed,
    # clearance recorded (the customs module, C4, records these facts later)
    for code in s6["regulatory"]["outstanding_for_customs"]:
        await http(
            "POST",
            f"{SHIP}/{sid}/requirements/{code}/waive",
            {"reason": "Synthetic: handled outside the C2 scope"},
        )
    await http("POST", f"{SHIP}/{sid}/transitions", {"track": "regulatory", "to": "filed"})
    await http(
        "POST",
        f"{SHIP}/{sid}/milestones",
        {"code": "CUSTOMS_CLEARED", "actual_at": T0.isoformat()},
    )
    s7 = await summary(http, sid)
    assert tracks(s7)["regulatory"] == "cleared"
    assert s7["regulatory"]["clearance_recorded"] is True

    # ---- sailed (SHP-15)
    await http("POST", f"{SHIP}/{sid}/milestones", {"code": "SAILED", "actual_at": T0.isoformat()})
    s8 = await summary(http, sid)
    assert tracks(s8)["ops"] == "sailed"
    assert s8["phase"] == "in_transit"
    assert not any(d["kind"] in ("cutoff", "sailing") for d in s8["next_deadlines"])
    assert any(d["kind"] == "arrival" for d in s8["next_deadlines"])
    assert tracks(s8)["regulatory"] in ("post_shipment", "complete")
    history = await http("GET", f"{SHIP}/{sid}/track-changes")
    moved = {(c["track"], c["to_state"]) for c in history["items"]}
    assert {("ops", "booked"), ("ops", "cargo_ready"), ("ops", "sailed")} <= moved

    # ---- every step left its event; AI was off: no model was asked anything
    timeline = await http("GET", f"{SHIP}/{sid}/timeline")
    types = {i["type"] for i in timeline["items"]}
    assert {
        "shipment.booking_rolled_over",
        "shipment.packing_list_finalized",
        "shipment.vgm_declared",
        "shipment.transport_document_issued",
    } <= types
    runs = await rows(ws, "SELECT count(*) FROM ai_runs")
    assert runs[0][0] == 0
