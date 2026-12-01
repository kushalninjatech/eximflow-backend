"""Extracted fields with evidence, and the Document review API: read grouped fields, confirm,
correct, the feedback record, audit and concurrency."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.clients.storage.fake import FakeStorage
from app.core.constants import Role
from app.core.exceptions import ValidationFailedError
from app.db.session import tenant_session
from app.repositories.document import DocumentRepositories
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import URL, ctx_for, extract, item, render, uploaded
from tests.synthetic_documents import pdf

LINES = (
    "BILL OF LADING No. MEDU1234567",
    "Shipper: Meridian Synthetic Exports Pvt. Ltd.",
    "Consignee: Rhein Chemie Synthetic GmbH",
    "Gross weight 12,450.00 KGS",
    "Remit to account DE00 1234 5678 9012",
)


@pytest.fixture
async def doc(client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage) -> dict[str, Any]:
    body = await uploaded(client, ws, pdf([LINES]), document_type_code="BL_DRAFT")
    await render(ws, storage, body["id"])
    return body


async def fields(
    client: httpx.AsyncClient, ws: Workspace, doc_id: str, headers: dict[str, str] | None = None
) -> dict[str, Any]:
    r = await client.get(f"{URL}/{doc_id}/fields", headers=headers or ws.headers())
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def by_key(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for group in body["groups"]:
        for f in group["fields"]:
            key = f["key"] if f["row_index"] is None else f"{f['key']}[{f['row_index']}]"
            out[key] = f
    return out


# ---------------------------------------------------------------- extraction writes


async def test_quotes_found_on_the_page_are_boxed_others_are_not(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    result = await extract(
        ws,
        doc["id"],
        [
            item("consignee.text", "Rhein Chemie Synthetic GmbH"),
            item("goods.gross_weight_kg", "12,450.00 KGS"),
            item("notify.text", "Same as consignee"),  # not printed anywhere
        ],
    )
    assert result.written == 3
    assert result.unboxed_evidence == 1
    got = by_key(await fields(client, ws, doc["id"]))
    consignee = got["consignee.text"]
    (evidence,) = consignee["evidence"]
    assert evidence["page_number"] == 1
    assert evidence["source"] == "text"
    box = evidence["bbox"]
    assert 0 <= box["x0"] < box["x1"] <= 1
    assert 0 <= box["y0"] < box["y1"] <= 1
    assert len(evidence["boxes"]) == 1
    assert got["notify.text"]["evidence"][0]["bbox"] is None
    assert got["notify.text"]["evidence"][0]["boxes"] == []
    assert got["goods.gross_weight_kg"]["normalized"] == {"value": "12450", "unit": "KGM"}
    assert consignee["normalized"] == "RHEIN CHEMIE SYNTHETIC GMBH"
    assert consignee["model"] == "claude-haiku-5-5"
    assert consignee["prompt_version"] == "extract.bl_draft@1"


async def test_auto_accept_needs_a_threshold_a_box_and_passing_validators(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    result = await extract(
        ws,
        doc["id"],
        [
            item("consignee.text", "Rhein Chemie Synthetic GmbH", auto_accept_threshold="0.9"),
            item("shipper.name", "Meridian Synthetic Exports Pvt. Ltd."),  # no calibration
            item("notify.text", "Someone", auto_accept_threshold="0.5"),  # not on the page
            item(
                "transport.bl_number", "MEDU1234567", confidence="0.80", auto_accept_threshold="0.9"
            ),
            item(
                "goods.gross_weight_kg",
                "12,450.00 KGS",
                auto_accept_threshold="0.5",
                validators_passed=False,
            ),
            item("invoice.date", "MEDU1234567", auto_accept_threshold="0.5"),  # not a date
        ],
    )
    assert (result.auto_accepted, result.needs_review) == (1, 5)
    got = by_key(await fields(client, ws, doc["id"]))
    assert got["consignee.text"]["status"] == "auto_accepted"
    for key in (
        "shipper.name",
        "notify.text",
        "transport.bl_number",
        "goods.gross_weight_kg",
        "invoice.date",
    ):
        assert got[key]["status"] == "needs_review", key
    assert got["invoice.date"]["normalized"] is None


async def test_review_payload_groups_fields_and_summarises(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await extract(
        ws,
        doc["id"],
        [
            item("consignee.text", "Rhein Chemie Synthetic GmbH", confidence="0.97"),
            item("shipper.name", "Meridian Synthetic Exports Pvt. Ltd.", confidence="0.91"),
            item("goods.gross_weight_kg", "12,450.00 KGS", confidence="0.62"),
            item("transport.bl_number", "MEDU1234567", confidence="0.99"),
            item("line.description", "sodium bicarbonate", "Synthetic", row_index=0),
            item("line.description", "sodium carbonate", "Synthetic", row_index=1),
        ],
    )
    body = await fields(client, ws, doc["id"])
    assert body["document_type_code"] == "BL_DRAFT"
    assert [g["group"] for g in body["groups"]] == ["parties", "references", "goods", "lines"]
    parties = body["groups"][0]
    assert parties["label"] == "Parties"
    assert [f["key"] for f in parties["fields"]] == ["shipper.name", "consignee.text"]
    assert parties["lowest_confidence"] == pytest.approx(0.91)
    lines = body["groups"][3]["fields"]
    assert [f["row_index"] for f in lines] == [0, 1]
    summary = body["summary"]
    assert summary["total"] == 6
    assert summary["needs_review"] == 6
    assert summary["lowest_confidence"] == pytest.approx(0.62)
    assert summary["lowest_confidence_field"] == "goods.gross_weight_kg"
    missing = {m["key"] for m in body["missing"]}
    assert "notify.text" in missing
    assert "consignee.text" not in missing
    assert not any(k.startswith("equipment.") for k in missing)  # row fields aren't "missing"


async def test_fields_of_an_unread_document(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    body = await fields(client, ws, doc["id"])
    assert body["groups"] == []
    assert body["summary"]["total"] == 0
    assert body["summary"]["lowest_confidence"] is None
    assert len(body["missing"]) > 10


async def test_re_extraction_updates_ai_fields_but_never_a_persons(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await extract(
        ws, doc["id"], [item("consignee.text", "Rhein Chemie"), item("shipper.name", "Meridian")]
    )
    got = by_key(await fields(client, ws, doc["id"]))
    r = await client.post(
        f"{URL}/{doc['id']}/fields/shipper.name/confirm",
        headers={**ws.headers(), "If-Match": f'W/"{got["shipper.name"]["version"]}"'},
    )
    assert r.status_code == 200
    result = await extract(
        ws,
        doc["id"],
        [
            item(
                "consignee.text", "Rhein Chemie Synthetic GmbH", prompt_version="extract.bl_draft@2"
            ),
            item("shipper.name", "Somebody Else"),
        ],
    )
    assert result.skipped == ["shipper.name"]
    after = by_key(await fields(client, ws, doc["id"]))
    assert after["consignee.text"]["value"] == "Rhein Chemie Synthetic GmbH"
    assert after["consignee.text"]["version"] == got["consignee.text"]["version"] + 1
    assert after["consignee.text"]["prompt_version"] == "extract.bl_draft@2"
    assert len(after["consignee.text"]["evidence"]) == 1  # old evidence replaced
    assert after["shipper.name"]["value"] == "Meridian"
    assert after["shipper.name"]["status"] == "confirmed"


async def test_extraction_rejects_unknown_keys_and_wrong_rows(
    ws: Workspace, doc: dict[str, Any]
) -> None:
    with pytest.raises(ValidationFailedError):
        await extract(ws, doc["id"], [item("consignee.colour", "blue")])
    with pytest.raises(ValidationFailedError):
        await extract(ws, doc["id"], [item("line.description", "x")])  # row field, no row
    with pytest.raises(ValidationFailedError):
        await extract(ws, doc["id"], [item("consignee.text", "x", row_index=0)])


async def test_extraction_is_audited_as_ai(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    run = uuid.uuid4()
    await extract(ws, doc["id"], [item("consignee.text", "Rhein Chemie", ai_run_id=str(run))])
    audit = (
        await client.get("/api/v1/audit", params={"subject_id": doc["id"]}, headers=ws.headers())
    ).json()["items"]
    ai = [a for a in audit if a["actor_type"] == "ai"]
    assert ai[0]["summary"] == "Read 1 fields from bl-draft.pdf"
    assert ai[0]["ai_run_id"] == str(run)


# ---------------------------------------------------------------- review


async def setup_field(
    ws: Workspace,
    doc: dict[str, Any],
    key: str = "goods.gross_weight_kg",
    value: str = "12,450.00 KGS",
) -> None:
    await extract(ws, doc["id"], [item(key, value)])


async def current_version(client: httpx.AsyncClient, ws: Workspace, doc_id: str, key: str) -> int:
    return int(by_key(await fields(client, ws, doc_id))[key]["version"])


async def test_correct_a_field(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await setup_field(ws, doc)
    version = await current_version(client, ws, doc["id"], "goods.gross_weight_kg")
    r = await client.patch(
        f"{URL}/{doc['id']}/fields/goods.gross_weight_kg",
        json={"value": "12,540.00 KGS", "reason": "Digits swapped"},
        headers={**ws.headers(), "If-Match": f'W/"{version}"'},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "corrected"
    assert body["value"] == "12,540.00 KGS"
    assert body["normalized"] == {"value": "12540", "unit": "KGM"}
    assert body["version"] == version + 1
    assert r.headers["etag"] == f'W/"{version + 1}"'
    assert body["reviewed_by"] == str(ws.owner_id)
    assert body["model"] == "claude-haiku-5-5"  # provenance of the original read stays

    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        (feedback,) = await DocumentRepositories.for_session(s).corrections.for_document(
            uuid.UUID(doc["id"])
        )
    assert feedback.kind == "correct"
    assert feedback.previous_status == "needs_review"
    assert feedback.previous_value == "12,450.00 KGS"
    assert feedback.previous_normalized == {"value": "12450", "unit": "KGM"}
    assert feedback.new_value == "12,540.00 KGS"
    assert feedback.reason == "Digits swapped"
    assert feedback.model == "claude-haiku-5-5"
    assert feedback.prompt_version == "extract.bl_draft@1"
    assert feedback.actor_id == ws.owner_id

    audit = (
        await client.get("/api/v1/audit", params={"subject_id": doc["id"]}, headers=ws.headers())
    ).json()["items"]
    assert audit[0]["summary"] == "Corrected Gross weight (kg)"
    assert audit[0]["actor_type"] == "human"
    assert audit[0]["changes"] == {
        "goods.gross_weight_kg": {"from": "12,450.00 KGS", "to": "12,540.00 KGS"},
        "status": {"from": "needs_review", "to": "corrected"},
    }
    feed = (
        await client.get("/api/v1/activity", params={"subject_id": doc["id"]}, headers=ws.headers())
    ).json()["items"]
    assert feed[0]["type"] == "document.field_corrected"


async def test_correction_without_if_match_is_428_and_stale_is_412(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await setup_field(ws, doc)
    path = f"{URL}/{doc['id']}/fields/goods.gross_weight_kg"
    r = await client.patch(path, json={"value": "1 t"}, headers=ws.headers())
    assert r.status_code == 428
    r = await client.patch(
        path, json={"value": "1 t"}, headers={**ws.headers(), "If-Match": 'W/"99"'}
    )
    assert r.status_code == 412
    assert r.json()["details"] == {"current_version": 1}


async def test_two_reviewers_one_wins(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await setup_field(ws, doc)
    ops = await ws.add_member(Role.OPS)
    path = f"{URL}/{doc['id']}/fields/goods.gross_weight_kg"
    first = await client.patch(
        path, json={"value": "12 t"}, headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    second = await client.patch(path, json={"value": "13 t"}, headers={**ops, "If-Match": 'W/"1"'})
    assert first.status_code == 200
    assert second.status_code == 412


async def test_invalid_value_is_422_with_a_helpful_message(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await setup_field(ws, doc, "invoice.date", "2026-11-30")
    r = await client.patch(
        f"{URL}/{doc['id']}/fields/invoice.date",
        json={"value": "03/04/2026"},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 422
    assert "2026-12-01" in r.json()["detail"]
    assert r.json()["details"] == {"field": "invoice.date"}


async def test_entering_the_same_value_confirms(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await setup_field(ws, doc)
    r = await client.patch(
        f"{URL}/{doc['id']}/fields/goods.gross_weight_kg",
        json={"value": "12450 kg"},  # same weight, written differently
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.json()["status"] == "confirmed"
    assert r.json()["value"] == "12,450.00 KGS"
    again = await client.patch(
        f"{URL}/{doc['id']}/fields/goods.gross_weight_kg",
        json={"value": "12450 kg"},
        headers={**ws.headers(), "If-Match": 'W/"2"'},
    )
    assert again.json()["version"] == 2  # nothing changed, nothing recorded


async def test_clearing_a_value(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await setup_field(ws, doc, "notify.text", "Somebody")
    r = await client.patch(
        f"{URL}/{doc['id']}/fields/notify.text",
        json={"value": "  ", "reason": "No notify party on this BL"},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.json()["value"] is None
    assert r.json()["normalized"] is None
    assert r.json()["status"] == "corrected"


async def test_adding_a_value_the_ai_missed(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    r = await client.patch(
        f"{URL}/{doc['id']}/fields/transport.pol",
        json={"value": "IN NSA"},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "corrected"
    assert body["normalized"] == "INNSA"
    assert body["version"] == 1
    assert body["confidence"] is None
    assert body["evidence"] == []
    stale = await client.patch(
        f"{URL}/{doc['id']}/fields/transport.pod",
        json={"value": "DEHAM"},
        headers={**ws.headers(), "If-Match": 'W/"3"'},
    )
    assert stale.status_code == 412


async def test_row_fields_need_a_row(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    path = f"{URL}/{doc['id']}/fields/line.quantity"
    assert (
        await client.patch(path, json={"value": "10 bags"}, headers=ws.headers())
    ).status_code == 422
    r = await client.patch(f"{path}?row_index=3", json={"value": "10 bags"}, headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["row_index"] == 3
    scalar = await client.patch(
        f"{URL}/{doc['id']}/fields/notify.text?row_index=0",
        json={"value": "x"},
        headers=ws.headers(),
    )
    assert scalar.status_code == 422


async def test_unknown_field_or_document_is_404(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    r = await client.patch(
        f"{URL}/{doc['id']}/fields/consignee.colour", json={"value": "x"}, headers=ws.headers()
    )
    assert r.status_code == 404
    r = await client.patch(
        f"{URL}/{uuid.uuid4()}/fields/notify.text", json={"value": "x"}, headers=ws.headers()
    )
    assert r.status_code == 404
    r = await client.post(
        f"{URL}/{doc['id']}/fields/notify.text/confirm",
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404  # nothing was read for it


async def test_confirm(client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]) -> None:
    await setup_field(ws, doc, "consignee.text", "Rhein Chemie Synthetic GmbH")
    path = f"{URL}/{doc['id']}/fields/consignee.text/confirm"
    r = await client.post(path, headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert r.status_code == 200
    assert r.json()["status"] == "confirmed"
    assert r.headers["etag"] == 'W/"2"'
    again = await client.post(path, headers={**ws.headers(), "If-Match": 'W/"2"'})
    assert again.json()["version"] == 2
    assert (await client.post(path, headers=ws.headers())).status_code == 428
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        records = await DocumentRepositories.for_session(s).corrections.for_document(
            uuid.UUID(doc["id"])
        )
    assert [(c.kind, c.previous_status) for c in records] == [("confirm", "needs_review")]
    audit = (
        await client.get("/api/v1/audit", params={"subject_id": doc["id"]}, headers=ws.headers())
    ).json()["items"]
    assert audit[0]["summary"] == "Confirmed Consignee"
    assert audit[0]["changes"] == {"status": {"from": "needs_review", "to": "confirmed"}}


async def test_confirming_a_corrected_field_keeps_it_corrected(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await setup_field(ws, doc)
    await client.patch(
        f"{URL}/{doc['id']}/fields/goods.gross_weight_kg",
        json={"value": "12 t"},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    r = await client.post(
        f"{URL}/{doc['id']}/fields/goods.gross_weight_kg/confirm",
        headers={**ws.headers(), "If-Match": 'W/"2"'},
    )
    assert r.json()["status"] == "corrected"
    assert r.json()["version"] == 2


async def test_viewer_cannot_review(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await setup_field(ws, doc)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await fields(client, ws, doc["id"], viewer))["summary"]["total"] == 1
    r = await client.patch(
        f"{URL}/{doc['id']}/fields/goods.gross_weight_kg",
        json={"value": "1 t"},
        headers={**viewer, "If-Match": 'W/"1"'},
    )
    assert r.status_code == 403


async def test_bank_details_are_masked_without_finance_access(
    client: httpx.AsyncClient, ws: Workspace, doc: dict[str, Any]
) -> None:
    await extract(ws, doc["id"], [item("payment.beneficiary_account", "DE00 1234 5678 9012")])
    ops = await ws.add_member(Role.OPS)
    masked = by_key(await fields(client, ws, doc["id"], ops))["payment.beneficiary_account"]
    assert masked["value"] == "•••• 9012"
    assert masked["normalized"] is None
    assert "1234" not in masked["evidence"][0]["quote"]
    assert masked["evidence"][0]["bbox"] is not None  # where it is may still be shown
    owner = by_key(await fields(client, ws, doc["id"]))["payment.beneficiary_account"]
    assert owner["value"] == "DE00 1234 5678 9012"

    r = await client.patch(
        f"{URL}/{doc['id']}/fields/payment.beneficiary_account",
        json={"value": "DE00 1234 5678 9013"},
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 200
    audit = (
        await client.get("/api/v1/audit", params={"subject_id": doc["id"]}, headers=ws.headers())
    ).json()["items"]
    assert audit[0]["changes"]["payment.beneficiary_account"] == {"changed": True}
    assert "9013" not in str(audit[0])


async def test_other_tenant_cannot_review(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, doc: dict[str, Any]
) -> None:
    await setup_field(ws, doc)
    r = await client.patch(
        f"{URL}/{doc['id']}/fields/goods.gross_weight_kg",
        json={"value": "1 t"},
        headers={**other_ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404
    assert by_key(await fields(client, ws, doc["id"]))["goods.gross_weight_kg"]["version"] == 1
