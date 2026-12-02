"""The certificate of analysis we issue (QC-02, PRN-17; ADR 0135): drafted through the one
document engine from a completed inspection and its spec version, finalised, revised; refused for
open or failed checks unless a concession was given; its data can't be overridden."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.integration.conftest import Workspace
from tests.integration.quality.support import (
    API,
    INSPECTIONS,
    code,
    inspection,
    ok,
    param_id,
    passing,
    patch_inspection,
    product,
    spec,
)

pytestmark = pytest.mark.asyncio

DOCS = f"{API}/documents"


async def completed(
    client: httpx.AsyncClient, ws: Workspace, **kw: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    p = await product(client, ws)
    s = await spec(client, ws, p["id"])
    insp = await inspection(client, ws, p["id"], results=passing(s), **kw)
    return p, await patch_inspection(client, ws, insp, {"status": "completed"})


async def generate(client: httpx.AsyncClient, ws: Workspace, inspection_id: str) -> httpx.Response:
    return await client.post(
        f"{DOCS}/generate",
        json={"type": "COA", "inspection_id": inspection_id},
        headers=ws.headers(),
    )


async def test_a_coa_prints_the_results_against_the_spec_and_finalises(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p, insp = await completed(client, ws, quantity="16000", quantity_unit="KGM")
    r = await generate(client, ws, insp["id"])
    gen = ok(r, 201)
    assert (gen["document_type_code"], gen["inspection_id"]) == ("COA", insp["id"])
    assert gen["doc_number"].startswith("COA/")
    assert gen["shipment_id"] is None
    assert gen["status"] == "proposed"
    html = (
        await client.get(f"{API}/generated-documents/{gen['id']}/html", headers=ws.headers())
    ).text
    assert "CERTIFICATE OF ANALYSIS" in html
    assert insp["batch_number"] in html
    assert "&gt;= 99.5 %" in html
    assert "99.82" in html
    assert "&lt; 0.05" in html
    assert "The batch complies with the specification." in html
    # Colour is optional and untested: not printed.
    assert "Colour" not in html

    # The same data drafts the same version again (no new number, no new file).
    again = ok(await generate(client, ws, insp["id"]), 201)
    assert (again["id"], again["doc_number"]) == (gen["id"], gen["doc_number"])
    listed = ok(
        await client.get(
            f"{API}/generated-documents?inspection_id={insp['id']}", headers=ws.headers()
        )
    )
    assert [g["id"] for g in listed["items"]] == [gen["id"]]

    fin = ok(await client.post(f"{DOCS}/{gen['document_id']}/finalize", headers=ws.headers()))
    assert fin["document"]["locked_at"] is not None
    detail = ok(await client.get(f"{INSPECTIONS}/{insp['id']}", headers=ws.headers()))
    assert detail["coa"]["document_id"] == gen["document_id"]
    assert detail["coa"]["locked"] is True

    revised = await client.post(
        f"{DOCS}/{gen['document_id']}/revise",
        json={"reason": "Buyer asked for the CAS number"},
        headers=ws.headers(),
    )
    assert revised.status_code == 201, revised.text
    body = revised.json()
    assert body["generated_document"]["inspection_id"] == insp["id"]
    assert body["generated_document"]["doc_number"] == gen["doc_number"]
    assert body["document"]["version"] == 2
    assert p["id"]


async def test_results_and_the_verdict_cant_be_overridden(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    _, insp = await completed(client, ws)
    gen = ok(await generate(client, ws, insp["id"]), 201)
    data = await client.get(f"{DOCS}/{gen['document_id']}/data", headers=ws.headers())
    assert data.status_code == 200, data.text
    etag = data.headers["etag"]
    for path in ("master.analysis.rows.0.result", "master.analysis.outcome"):
        r = await client.put(
            f"{DOCS}/{gen['document_id']}/data",
            json={"overrides": {path: "100"}},
            headers={**ws.headers(), "If-Match": etag},
        )
        assert (r.status_code, code(r)) == (422, "override_path"), path
    remarks = await client.put(
        f"{DOCS}/{gen['document_id']}/data",
        json={"overrides": {"master.analysis.remarks": "Retained sample kept for 24 months."}},
        headers={**ws.headers(), "If-Match": etag},
    )
    assert remarks.status_code == 200, remarks.text


async def test_a_coa_needs_a_completed_check_that_passed_or_a_concession(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    s = await spec(client, ws, p["id"])
    open_check = await inspection(client, ws, p["id"], results=passing(s))
    r = await generate(client, ws, open_check["id"])
    assert (r.status_code, code(r)) == (409, "inspection_not_completed")

    failing = [
        *passing(s)[:2],
        {"spec_parameter_id": param_id(s, "Appearance"), "result": "Yellow liquid"},
    ]
    failed = await inspection(client, ws, p["id"], results=failing)
    failed = await patch_inspection(client, ws, failed, {"status": "completed"})
    r = await generate(client, ws, failed["id"])
    assert (r.status_code, code(r)) == (409, "inspection_failed")
    conceded = await patch_inspection(
        client,
        ws,
        failed,
        {"disposition": "accepted", "disposition_reason": "Buyer deviation D-7 for colour"},
    )
    gen = ok(await generate(client, ws, conceded["id"]), 201)
    html = (
        await client.get(f"{API}/generated-documents/{gen['id']}/html", headers=ws.headers())
    ).text
    assert "does not comply" in html
    assert "Buyer deviation D-7 for colour" in html


async def test_coa_subject_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    _, insp = await completed(client, ws)
    both = await client.post(
        f"{DOCS}/generate",
        json={"type": "CI", "inspection_id": insp["id"]},
        headers=ws.headers(),
    )
    assert (both.status_code, code(both)) == (409, "wrong_subject")
    two = await client.post(
        f"{DOCS}/generate",
        json={"type": "COA", "inspection_id": insp["id"], "sales_order_id": insp["id"]},
        headers=ws.headers(),
    )
    assert two.status_code == 422
    missing = await generate(client, ws, "00000000-0000-7000-8000-000000000000")
    assert missing.status_code == 404


async def test_the_builtin_coa_template_is_listed_and_previews(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    builtins = ok(await client.get(f"{API}/document-templates/builtin", headers=ws.headers()))
    items = builtins if isinstance(builtins, list) else builtins.get("items", builtins)
    coa = next(t for t in items if t["document_type_code"] == "COA")
    r = await client.post(
        f"{API}/document-templates/preview",
        json={"document_type_code": "COA", "source": coa["source"]},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    assert "CERTIFICATE OF ANALYSIS" in r.text
    dropped = coa["source"].replace(
        'm.f("analysis.rows." ~ loop.index0 ~ ".result", r.result)', "r.result"
    )
    r = await client.post(
        f"{API}/document-templates",
        json={"document_type_code": "COA", "name": "No result fields", "source": dropped},
        headers=ws.headers(),
    )
    assert r.status_code == 422, r.text
