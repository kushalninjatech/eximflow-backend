"""API copy in the person's language (ADR 0419): language negotiation, the lazy copy groups, the
middleware and problem+json. Hermetic: a small app with the real middleware and error handlers,
plus the real app for routes that need no database."""

from __future__ import annotations

import asyncio
import json
from types import MappingProxyType

import httpx
import pytest
from fastapi import FastAPI

from app.api.middleware.language import LanguageMiddleware
from app.core import copy, localization
from app.core.exceptions import NotFoundError, install_error_handlers
from app.core.localization import (
    LocalizedGroup,
    copy_language,
    current_language,
    negotiate,
    request_language,
    supported_language,
    use_member_language,
)
from app.core.record_constants import NotificationKind
from app.services.notification_rules import render

ES_REQUIREMENT = "No encontramos esa consulta."
EN_REQUIREMENT = "Requirement not found."


def _app(member_language: str | None = None) -> FastAPI:
    """The real middleware and error handlers around one route that fails like a missing
    requirement after authentication set the member's language."""
    app = FastAPI()
    install_error_handlers(app)
    app.add_middleware(LanguageMiddleware)

    @app.get("/requirements/missing")
    async def missing() -> None:
        use_member_language(member_language)
        raise NotFoundError(copy.ORDERS["requirement_not_found"])

    @app.get("/ok")
    async def ok() -> dict[str, str]:
        return {"lang": current_language(), "text": copy.ORDERS["requirement_not_found"]}

    return app


async def _get(app: FastAPI, path: str, headers: dict[str, str] | None = None) -> httpx.Response:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        return await c.get(path, headers=headers or {})


# ---------------------------------------------------------------- AC1 (member language)


async def test_ac1_member_language_answers_the_problem_in_spanish() -> None:
    r = await _get(_app("es"), "/requirements/missing", {"Accept-Language": "fr"})
    assert r.status_code == 404
    assert r.headers["content-language"] == "es"
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["detail"] == ES_REQUIREMENT
    assert body["lang"] == "es"
    assert body["title"] == "No encontrado"
    # The machine-readable parts never change with the language.
    assert body["type"] == "https://eximflow.online/problems/not-found"
    assert body["status"] == 404


async def test_member_language_with_a_region_and_unknown_language() -> None:
    r = await _get(_app("es-MX"), "/requirements/missing")
    assert r.json()["detail"] == ES_REQUIREMENT
    # A profile language the API doesn't speak falls back to Accept-Language.
    r = await _get(_app("de"), "/requirements/missing", {"Accept-Language": "fr-FR"})
    assert r.json()["lang"] == "fr"
    assert r.headers["content-language"] == "fr"


# ---------------------------------------------------------------- AC2 (Accept-Language)


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, "en"),
        ("", "en"),
        ("fr-CA", "fr"),
        ("fr-CA,fr;q=0.9,en;q=0.8", "fr"),
        ("de-DE,de;q=0.9", "en"),
        ("de;q=1, es;q=0.5, ar;q=0.7", "ar"),
        ("en-GB;q=0.4, es-419;q=0.9", "es"),
        ("es;q=0, fr;q=0.1", "fr"),
        ("*", "en"),
        ("es;q=abc", "en"),
        ("ES", "es"),
    ],
)
def test_ac2_negotiate_picks_the_best_accept_language_match(
    header: str | None, expected: str
) -> None:
    assert negotiate(header) == expected


async def test_ac2_without_a_profile_language_accept_language_decides() -> None:
    r = await _get(_app(None), "/requirements/missing", {"Accept-Language": "fr-CA"})
    assert r.headers["content-language"] == "fr"
    assert r.json()["detail"] == "Nous n'avons pas trouvé cette demande."
    assert r.json()["lang"] == "fr"
    r = await _get(_app(None), "/requirements/missing", {"Accept-Language": "de"})
    assert r.headers["content-language"] == "en"
    assert r.json()["detail"] == EN_REQUIREMENT
    assert "lang" not in r.json()


async def test_ac2_real_app_unauthenticated_problem_follows_accept_language(
    client: httpx.AsyncClient,
) -> None:
    r = await client.get("/api/v1/me", headers={"Accept-Language": "fr-CA"})
    assert r.status_code == 401
    assert r.headers["content-language"] == "fr"
    body = r.json()
    assert body["title"] == "Connexion requise"
    assert body["lang"] == "fr"
    assert body["type"].endswith("/unauthenticated")


def test_supported_language_takes_the_primary_subtag() -> None:
    assert supported_language("fr-CA") == "fr"
    assert supported_language("ar_EG") == "ar"
    assert supported_language("en") == "en"
    assert supported_language("hi") is None
    assert supported_language(None) is None


# ---------------------------------------------------------------- the lazy groups


def test_copy_groups_are_localized_groups_with_english_storage() -> None:
    assert isinstance(copy.ORDERS, LocalizedGroup)
    assert isinstance(copy.NOTIFICATION_TEXT, LocalizedGroup)
    assert isinstance(copy.LANGUAGE_NAMES, LocalizedGroup)
    # Every top-level dict in copy.py is wrapped, so groups without a catalog read English.
    unwrapped = [
        name
        for name, value in vars(copy).items()
        if name.lstrip("_").isupper()
        and isinstance(value, dict)
        and not isinstance(value, LocalizedGroup)
    ]
    assert unwrapped == []


def test_every_read_path_answers_in_the_current_language() -> None:
    group = copy.ORDERS
    assert isinstance(group, LocalizedGroup)
    with copy_language("es"):
        assert group["requirement_not_found"] == ES_REQUIREMENT
        assert group.get("requirement_not_found") == ES_REQUIREMENT
        assert group.get("no_such_key", "fallback") == "fallback"
        assert dict(group)["requirement_not_found"] == ES_REQUIREMENT
        assert {**group}["requirement_not_found"] == ES_REQUIREMENT
        assert dict(group.items())["requirement_not_found"] == ES_REQUIREMENT
        assert ES_REQUIREMENT in list(group.values())
        assert group.copy()["requirement_not_found"] == ES_REQUIREMENT
        assert (group | {"x": "y"})["requirement_not_found"] == ES_REQUIREMENT
        assert ({"x": "y"} | group)["requirement_not_found"] == ES_REQUIREMENT
        assert MappingProxyType(group)["requirement_not_found"] == ES_REQUIREMENT
        assert json.loads(json.dumps(group))["requirement_not_found"] == ES_REQUIREMENT
        assert "{requirement_not_found}".format_map(group) == ES_REQUIREMENT
        assert group.english("requirement_not_found") == EN_REQUIREMENT
        with pytest.raises(KeyError):
            group["no_such_key"]
    assert group["requirement_not_found"] == EN_REQUIREMENT


def test_ac3_a_key_missing_in_a_catalog_falls_back_to_english() -> None:
    # PAYMENTS has a Spanish catalog; a key added to English later is not in it.
    copy.PAYMENTS["zz_added_after_the_catalog"] = "Added later."
    try:
        with copy_language("es"):
            assert copy.PAYMENTS["zz_added_after_the_catalog"] == "Added later."
            assert copy.PAYMENTS["invoice_not_found"] == "No encontramos esa factura."
    finally:
        del copy.PAYMENTS["zz_added_after_the_catalog"]
    # A group with no catalog at all reads English in every language.
    english = dict(dict.items(copy.HEALTH))
    with copy_language("ar"):
        assert dict(copy.HEALTH.items()) == english


def test_nested_groups_merge_over_english_sub_key_by_sub_key() -> None:
    with copy_language("es"):
        text = copy.NOTIFICATION_TEXT["task_assigned"]
        assert text["title"] == "{actor} le asignó una tarea"
        # `body` has no Spanish text: English.
        assert text["body"] == "{title} · {record}"


def test_writes_go_to_english_and_stay_visible() -> None:
    probe: LocalizedGroup[str] = LocalizedGroup("ZZ_PROBE_GROUP", {"a": "A"})
    probe["b"] = "B"
    probe.update({"c": "C"})
    with copy_language("fr"):
        assert dict(probe) == {"a": "A", "b": "B", "c": "C"}


# ---------------------------------------------------------------- scopes


def test_outside_any_scope_copy_is_english() -> None:
    assert current_language() == "en"
    use_member_language("es")  # no request: changes nothing
    assert current_language() == "en"
    assert copy.ORDERS["requirement_not_found"] == EN_REQUIREMENT


def test_copy_language_wins_over_the_request_and_member_then_restores() -> None:
    with request_language("fr") as selection:
        use_member_language("ar")
        assert current_language() == "ar"
        with copy_language("es"):
            assert current_language() == "es"
            use_member_language("fr")  # can't override a recipient's language
            assert current_language() == "es"
        with copy_language(None):
            assert current_language() == "en"
        with copy_language("xx"):
            assert current_language() == "en"
        assert current_language() == "ar"
        assert selection.language == "ar"
    assert current_language() == "en"


async def test_language_is_per_task_under_concurrency() -> None:
    async def one(lang: str) -> list[str]:
        seen: list[str] = []
        with request_language(lang):
            for _ in range(5):
                await asyncio.sleep(0)
                seen.append(copy.ORDERS["requirement_not_found"])
        return seen

    es, fr, en = await asyncio.gather(one("es"), one("fr"), one("en"))
    assert set(es) == {ES_REQUIREMENT}
    assert set(fr) == {"Nous n'avons pas trouvé cette demande."}
    assert set(en) == {EN_REQUIREMENT}


async def test_content_language_on_a_successful_response() -> None:
    r = await _get(_app(), "/ok", {"Accept-Language": "es"})
    assert r.headers["content-language"] == "es"
    assert r.json() == {"lang": "es", "text": ES_REQUIREMENT}


async def test_a_route_that_sets_content_language_keeps_it() -> None:
    from fastapi import Response

    app = FastAPI()
    app.add_middleware(LanguageMiddleware)

    @app.get("/pdf")
    async def pdf() -> Response:
        return Response(b"x", headers={"Content-Language": "ar"})

    r = await _get(app, "/pdf", {"Accept-Language": "es"})
    assert r.headers.get_list("content-language") == ["ar"]


async def test_every_response_varies_on_accept_language_once() -> None:
    from fastapi import Response

    app = _app()

    @app.get("/cors-like")
    async def cors_like() -> Response:
        return Response(b"x", headers={"Vary": "Origin"})

    @app.get("/already")
    async def already() -> Response:
        return Response(b"x", headers={"Vary": "accept-language"})

    assert (await _get(app, "/ok")).headers.get_list("vary") == ["Accept-Language"]
    missing = await _get(app, "/requirements/missing", {"Accept-Language": "es"})
    assert missing.headers.get_list("vary") == ["Accept-Language"]
    assert (await _get(app, "/cors-like")).headers.get_list("vary") == ["Origin, Accept-Language"]
    assert (await _get(app, "/already")).headers.get_list("vary") == ["accept-language"]


def test_english_reads_english_whatever_the_language() -> None:
    """For stored, shared text (audit summaries): `english(group, key)`."""
    with copy_language("es"):
        assert copy.NOTIFICATIONS["preferences_updated"] != "Notification preferences updated"
        assert (
            localization.english(copy.NOTIFICATIONS, "preferences_updated")
            == "Notification preferences updated"
        )
        assert localization.english({"k": "plain"}, "k") == "plain"


@pytest.mark.parametrize(
    ("text", "forbidden"),
    [
        ("وكيل", True),
        ("الوكيل", True),
        ("والوكيل", True),
        ("للوكيل", True),
        ("الوكلاء", True),
        ("توكيل رسمي", False),  # a power of attorney: a legitimate trade term
        ("التوكيل", False),
    ],
)
def test_the_arabic_wording_check_matches_whole_words_only(text: str, forbidden: bool) -> None:
    assert bool(localization.FORBIDDEN_WORDS.search(text)) is forbidden


# ---------------------------------------------------------------- AC4 (renderer)


def test_ac4_notification_render_uses_the_scope_language() -> None:
    params = {"actor": "Asha", "title": "Confirm terms", "record": "Busan Synthetic Co"}
    with copy_language("fr"):
        title, body = render(NotificationKind.TASK_ASSIGNED, params)
    assert title == "Asha vous a attribué une tâche"
    assert body == "Confirm terms · Busan Synthetic Co"
    assert render(NotificationKind.TASK_ASSIGNED, params)[0] == "Asha assigned you a task"


# ---------------------------------------------------------------- AC6 (English unchanged)


async def test_ac6_english_problem_bodies_are_byte_identical() -> None:
    """The same 404 with no header, `en`, `en-US` and an unsupported language: one body, exactly
    the problem the API answered before #338 (no `lang`, English title and detail)."""
    bodies = set()
    for headers in (
        {},
        {"Accept-Language": "en"},
        {"Accept-Language": "en-US"},
        {"Accept-Language": "de"},
    ):
        r = await _get(_app(None), "/requirements/missing", headers)
        bodies.add(r.content)
    assert len(bodies) == 1
    assert json.loads(bodies.pop()) == {
        "type": "https://eximflow.online/problems/not-found",
        "title": "Not found",
        "status": 404,
        "instance": "/requirements/missing",
        "detail": EN_REQUIREMENT,
    }


def test_ac6_english_reads_are_the_stored_english_text() -> None:
    """Every key of every group reads exactly its stored English text outside a scope and in an
    English one."""
    for group in localization.registered_groups().values():
        for key in group:
            assert group[key] is dict.__getitem__(group, key)
        with copy_language("en"):
            assert dict(group.items()) == {k: dict.__getitem__(group, k) for k in group}
