"""Per-buyer template variants (TPL-03, ADR 0358): CRUD, validation, archive, permissions and
tenant isolation, through the real API."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.services.compose import labels as catalog
from app.services.compose import rendering
from tests.integration.conftest import Workspace
from tests.integration.orders_support import party

TEMPLATES = "/api/v1/document-templates"
SPANISH = 'ci:\n  heading: "FACTURA COMERCIAL"\n'
DEFAULT_OPTIONS = {
    "show_hs_codes": True,
    "show_net_weight": True,
    "show_origin_per_line": False,
    "show_unit_prices": False,
    "show_buyer_po": True,
    "amount_in_words": False,
}


def url(doc_type: str, suffix: str = "") -> str:
    return f"/api/v1/templates/{doc_type}/variants{suffix}"


@pytest.fixture(autouse=True)
def with_spanish(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Only English ships today: a partial Spanish catalog for the duration of a test."""
    shipped = catalog._sources()
    monkeypatch.setattr(catalog, "_sources", lambda: {**shipped, "es": SPANISH})
    catalog.clear_cache()
    rendering._environment.cache_clear()
    yield
    monkeypatch.undo()
    catalog.clear_cache()
    rendering._environment.cache_clear()


async def buyer(
    client: httpx.AsyncClient, ws: Workspace, roles: list[str] | None = None, **kw: Any
) -> str:
    tag = uuid.uuid4().hex[:6]
    return await party(
        client, ws, f"Synthetic Buyer SA {tag}", roles or ["customer"], country="ES", **kw
    )


async def create(
    client: httpx.AsyncClient,
    ws: Workspace,
    doc_type: str,
    body: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(url(doc_type), json=body, headers=headers or ws.headers())


async def template(
    client: httpx.AsyncClient, ws: Workspace, doc_type: str = "VGM", variant: str = "standard"
) -> str:
    r = await client.post(
        TEMPLATES,
        json={
            "document_type_code": doc_type,
            "variant": variant,
            "name": f"Ours {doc_type}",
            "source": "<p>x</p>",
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def if_match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


async def test_ac1_create_defaults(client: httpx.AsyncClient, ws: Workspace) -> None:
    b = await buyer(client, ws)
    body = {
        "party_id": b,
        "locale": "es",
        "options": {"amount_in_words": True, "show_buyer_po": True},
        "wording": {"declaration": "Declaramos que las mercancías son de origen sintético."},
    }
    r = await create(client, ws, "CI", body)
    assert r.status_code == 201, r.text
    assert r.headers["ETag"] == 'W/"1"'
    got = r.json()
    assert got["document_type_code"] == "CI"
    assert got["party_id"] == b
    assert got["party_name"].startswith("Synthetic Buyer SA")
    assert got["party_country"] == "ES"
    assert got["locale"] == "es"
    assert got["template_id"] is None
    assert got["options"] == DEFAULT_OPTIONS | {"amount_in_words": True}
    assert got["wording"] == {
        "declaration": "Declaramos que las mercancías son de origen sintético.",
        "payment_note": None,
        "marks_note": None,
        "footer": None,
    }
    assert got["notes"] is None
    assert got["version"] == 1
    assert got["archived_at"] is None
    # A bare create fills every default; the consignee role is enough too.
    consignee = await buyer(client, ws, ["consignee"])
    bare = await create(client, ws, "PL", {"party_id": consignee})
    assert bare.status_code == 201, bare.text
    assert bare.json()["options"] == DEFAULT_OPTIONS
    assert bare.json()["locale"] == "en"


async def test_default_locale_follows_buyer_then_workspace(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    spanish = await buyer(client, ws, language="es")
    r = await create(client, ws, "CI", {"party_id": spanish})
    assert r.json()["locale"] == "es"
    # A language compose can't print (or free text) falls back to a printable one.
    other = await buyer(client, ws, language="Klingon")
    r = await create(client, ws, "CI", {"party_id": other})
    assert r.status_code == 201
    assert r.json()["locale"] == "en"


async def test_ac2_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    b = await buyer(client, ws)
    supplier = await buyer(client, ws, ["supplier"])
    archived = await buyer(client, ws)
    gone_party = await client.delete(
        f"/api/v1/parties/{archived}", headers=ws.headers() | if_match(1)
    )
    assert gone_party.status_code == 204, gone_party.text

    # Not a live customer or consignee.
    for bad in (supplier, archived, str(uuid.uuid4())):
        r = await create(client, ws, "CI", {"party_id": bad})
        assert r.status_code == 422, r.text
        assert r.json()["details"]["code"] == "variant_party_invalid"
    # Wording with template syntax, an over-long slot.
    for text_ in ("Hello {{ doc.number }}", "{% if x %}y{% endif %}"):
        r = await create(client, ws, "CI", {"party_id": b, "wording": {"footer": text_}})
        assert r.status_code == 422, r.text
        assert r.json()["details"]["code"] == "variant_wording_invalid"
        assert r.json()["details"]["slot"] == "footer"
    r = await create(client, ws, "CI", {"party_id": b, "wording": {"footer": "x" * 2001}})
    assert r.json()["details"]["code"] == "variant_wording_invalid"
    # A language compose has no labels for.
    for locale in ("fr", "english"):
        r = await create(client, ws, "CI", {"party_id": b, "locale": locale})
        assert r.status_code == 422, r.text
        assert r.json()["details"]["code"] == "language_unavailable"
    # A template of another document type, a missing one, an archived one.
    vgm = await template(client, ws, "VGM")
    r = await create(client, ws, "CI", {"party_id": b, "template_id": vgm})
    assert r.status_code == 422, r.text
    assert r.json()["details"]["code"] == "variant_template_mismatch"
    r = await create(client, ws, "CI", {"party_id": b, "template_id": str(uuid.uuid4())})
    assert r.json()["details"]["code"] == "variant_template_mismatch"
    gone = await template(client, ws, "VGM", "old")
    await client.delete(f"{TEMPLATES}/{gone}", headers=ws.headers() | if_match(1))
    r = await create(client, ws, "VGM", {"party_id": b, "template_id": gone})
    assert r.json()["details"]["code"] == "variant_template_mismatch"
    # An unknown document type, unknown body fields.
    r = await create(client, ws, "NOPE", {"party_id": b})
    assert r.status_code == 422
    r = await create(client, ws, "CI", {"party_id": b, "colour": "red"})
    assert r.status_code == 422
    # Nothing was stored by any refusal; then the first live variant, and a second one conflicts.
    assert (await client.get(url("CI"), headers=ws.headers())).json() == []
    ok = await create(client, ws, "VGM", {"party_id": b, "template_id": vgm})
    assert ok.status_code == 201, ok.text
    assert ok.json()["template_id"] == vgm
    first = await create(client, ws, "CI", {"party_id": b})
    assert first.status_code == 201
    again = await create(client, ws, "CI", {"party_id": b})
    assert again.status_code == 409, again.text
    assert again.json()["details"]["code"] == "variant_exists"


async def test_ac3_list(client: httpx.AsyncClient, ws: Workspace) -> None:
    a, b = await buyer(client, ws), await buyer(client, ws)
    va = (await create(client, ws, "CI", {"party_id": a})).json()
    vb = (await create(client, ws, "CI", {"party_id": b})).json()
    await create(client, ws, "PL", {"party_id": a})
    listed = (await client.get(url("CI"), headers=ws.headers())).json()
    assert {v["id"] for v in listed} == {va["id"], vb["id"]}
    assert all(v["document_type_code"] == "CI" for v in listed)
    only_a = (await client.get(url("CI"), params={"party_id": a}, headers=ws.headers())).json()
    assert [v["id"] for v in only_a] == [va["id"]]
    # Archived variants are hidden, and shown to admins on request.
    assert (
        await client.delete(url("CI", f"/{va['id']}"), headers=ws.headers() | if_match(1))
    ).status_code == 204
    live = (await client.get(url("CI"), headers=ws.headers())).json()
    assert [v["id"] for v in live] == [vb["id"]]
    everything = (
        await client.get(url("CI"), params={"include_archived": "true"}, headers=ws.headers())
    ).json()
    assert {v["id"] for v in everything} == {va["id"], vb["id"]}
    archived = next(v for v in everything if v["id"] == va["id"])
    assert archived["archived_at"] is not None
    # Without records:archived, the flag is refused.
    ops = await ws.add_member(Role.OPERATIONS)
    refused = await client.get(url("CI"), params={"include_archived": "true"}, headers=ops)
    assert refused.status_code == 403
    assert (await client.get(url("CI"), headers=ops)).status_code == 200


async def test_ac4_update_archive(client: httpx.AsyncClient, ws: Workspace) -> None:
    b = await buyer(client, ws)
    vgm = await template(client, ws, "VGM")
    made = (
        await create(
            client,
            ws,
            "VGM",
            {
                "party_id": b,
                "template_id": vgm,
                "wording": {"footer": "Thanks", "declaration": "D"},
            },
        )
    ).json()
    path = url("VGM", f"/{made['id']}")
    # If-Match is required, and a stale one is refused before anything changes.
    assert (await client.patch(path, json={"notes": "x"}, headers=ws.headers())).status_code == 428
    stale = await client.patch(path, json={"notes": "x"}, headers=ws.headers() | if_match(7))
    assert stale.status_code == 412
    r = await client.patch(
        path,
        json={
            "locale": "es",
            "options": {"show_unit_prices": True, "show_hs_codes": False},
            "wording": {"footer": None, "payment_note": "Net 30"},
            "template_id": None,
            "notes": "Prefers Spanish",
        },
        headers=ws.headers() | if_match(1),
    )
    assert r.status_code == 200, r.text
    assert r.headers["ETag"] == 'W/"2"'
    got = r.json()
    assert got["locale"] == "es"
    assert got["template_id"] is None
    assert got["options"] == DEFAULT_OPTIONS | {"show_unit_prices": True, "show_hs_codes": False}
    assert got["wording"] == {
        "declaration": "D",
        "payment_note": "Net 30",
        "marks_note": None,
        "footer": None,
    }
    assert got["notes"] == "Prefers Spanish"
    assert got["version"] == 2
    # Validation applies on change, and a refused change keeps the version.
    for patch, code in (
        ({"wording": {"declaration": "{{ x }}"}}, "variant_wording_invalid"),
        ({"locale": "fr"}, "language_unavailable"),
        ({"template_id": str(uuid.uuid4())}, "variant_template_mismatch"),
    ):
        bad = await client.patch(path, json=patch, headers=ws.headers() | if_match(2))
        assert bad.status_code == 422, bad.text
        assert bad.json()["details"]["code"] == code
    # A change that changes nothing keeps the version.
    same = await client.patch(
        path, json={"notes": "Prefers Spanish"}, headers=ws.headers() | if_match(2)
    )
    assert same.status_code == 200
    assert same.json()["version"] == 2
    # The wrong document type in the path is a 404.
    wrong = await client.patch(
        url("CI", f"/{made['id']}"), json={}, headers=ws.headers() | if_match(2)
    )
    assert wrong.status_code == 404
    # Archive: If-Match required; the variant is gone for writes; a new live one can be created.
    assert (await client.delete(path, headers=ws.headers())).status_code == 428
    assert (await client.delete(path, headers=ws.headers() | if_match(1))).status_code == 412
    assert (await client.delete(path, headers=ws.headers() | if_match(2))).status_code == 204
    assert (
        await client.patch(path, json={"notes": "y"}, headers=ws.headers() | if_match(3))
    ).status_code == 404
    assert (await client.delete(path, headers=ws.headers() | if_match(3))).status_code == 404
    fresh = await create(client, ws, "VGM", {"party_id": b})
    assert fresh.status_code == 201, fresh.text
    assert fresh.json()["id"] != made["id"]
    assert fresh.json()["options"] == DEFAULT_OPTIONS
    # Audit and events were written for every change.
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        events = (
            (
                await s.execute(
                    text(
                        "SELECT type FROM domain_events WHERE subject_type = 'template_buyer_variant'"
                        " AND subject_id = :id ORDER BY created_at, id"
                    ),
                    {"id": uuid.UUID(made["id"])},
                )
            )
            .scalars()
            .all()
        )
        audited = (
            (
                await s.execute(
                    text(
                        "SELECT action FROM audit_log WHERE subject_type = 'template_buyer_variant'"
                        " AND subject_id = :id ORDER BY created_at, id"
                    ),
                    {"id": uuid.UUID(made["id"])},
                )
            )
            .scalars()
            .all()
        )
    assert list(events) == [
        "template_buyer_variant.created",
        "template_buyer_variant.updated",
        "template_buyer_variant.archived",
    ]
    assert list(audited) == ["create", "update", "archive"]


async def test_ac5_tenant_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    b = await buyer(client, ws)
    made = (await create(client, ws, "CI", {"party_id": b})).json()
    path = url("CI", f"/{made['id']}")
    viewer = await ws.add_member(Role.VIEWER)
    # A viewer reads, but cannot write.
    assert (await client.get(url("CI"), headers=viewer)).status_code == 200
    assert (await create(client, ws, "CI", {"party_id": b}, headers=viewer)).status_code == 403
    assert (
        await client.patch(path, json={"notes": "x"}, headers=viewer | if_match(1))
    ).status_code == 403
    assert (await client.delete(path, headers=viewer | if_match(1))).status_code == 403
    # No sign-in: 401.
    assert (await client.get(url("CI"))).status_code == 401
    # Another workspace sees nothing and cannot touch the variant or use the buyer.
    assert (await client.get(url("CI"), headers=other_ws.headers())).json() == []
    assert (
        await client.patch(path, json={"notes": "x"}, headers=other_ws.headers() | if_match(1))
    ).status_code == 404
    assert (await client.delete(path, headers=other_ws.headers() | if_match(1))).status_code == 404
    foreign = await create(client, other_ws, "CI", {"party_id": b})
    assert foreign.status_code == 422
    assert foreign.json()["details"]["code"] == "variant_party_invalid"
    assert (await client.get(url("CI"), headers=ws.headers())).json()[0]["notes"] is None
    # RLS: the table is invisible and unwritable across tenants.
    other = TenantContext(tenant_id=other_ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(other, other_ws.sessions) as s:
        count = (await s.execute(text("SELECT count(*) FROM template_buyer_variants"))).scalar_one()
        assert count == 0
        updated = await s.execute(text("UPDATE template_buyer_variants SET notes = 'x'"))
        assert updated.rowcount == 0  # type: ignore[attr-defined]
        deleted = await s.execute(text("DELETE FROM template_buyer_variants"))
        assert deleted.rowcount == 0  # type: ignore[attr-defined]


async def test_create_is_idempotent_with_a_key(client: httpx.AsyncClient, ws: Workspace) -> None:
    b = await buyer(client, ws)
    headers = ws.headers() | {"Idempotency-Key": f"variant-{uuid.uuid4().hex}"}
    first = await create(client, ws, "CI", {"party_id": b, "locale": "es"}, headers=headers)
    assert first.status_code == 201, first.text
    again = await create(client, ws, "CI", {"party_id": b, "locale": "es"}, headers=headers)
    assert again.status_code == 201, again.text
    assert again.json()["id"] == first.json()["id"]
    assert len((await client.get(url("CI"), headers=ws.headers())).json()) == 1
    different = await create(client, ws, "CI", {"party_id": b, "locale": "en"}, headers=headers)
    assert different.status_code == 409
