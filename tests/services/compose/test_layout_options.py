"""A buyer's layout switches and wording in the built-in CI, PL and PI (ticket #311, ADR 0358).

Hermetic: the templates are rendered on the synthetic sample data. The selection of a variant at
generate time is in tests/integration/compose/test_buyer_variant_applied.py."""

from __future__ import annotations

import hashlib
import re
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.compose_constants import ComposeDocType
from app.core.exceptions import NotFoundError
from app.services import compose_service
from app.services.compose.agreement import check_agreement
from app.services.compose.context import BuyerVariantRef, ComposeContext, build_view, shared_fields
from app.services.compose.layout import LayoutOptions
from app.services.compose.rendering import builtin, render
from app.services.compose.sample import sample_context
from app.services.compose_service import ComposeService, ResolvedTemplate
from tests.services.compose.test_rtl_view import ENGLISH_SNAPSHOT

TYPES = [ComposeDocType.CI, ComposeDocType.PI, ComposeDocType.PL]
EVIL = '<script>alert("x")</script> & "quotes"'


def html_of(ctx: ComposeContext, language: str = "en") -> str:
    view = build_view(ctx, language=language)
    return render(builtin(ctx.doc_type).source, view, language=language)


def with_variant(
    doc_type: ComposeDocType, wording: dict[str, str] | None = None, **options: bool
) -> ComposeContext:
    return sample_context(doc_type).model_copy(
        update={"layout": LayoutOptions(**options), "buyer_wording": wording or {}}
    )


@pytest.mark.parametrize("doc_type", TYPES)
def test_ac1_no_variant_byte_identical(doc_type: ComposeDocType) -> None:
    plain = html_of(sample_context(doc_type))
    assert hashlib.sha256(plain.encode()).hexdigest() == ENGLISH_SNAPSHOT[doc_type.value]
    # An explicit default layout and an empty wording change nothing either.
    assert html_of(with_variant(doc_type)) == plain


def test_ac2_options_and_words() -> None:
    ctx = with_variant(ComposeDocType.CI, show_hs_codes=False, amount_in_words=True)
    html = html_of(ctx)
    assert "HS code" not in html
    assert "291411" not in html
    assert 'data-field="lines.0.hs_code"' not in html
    assert "TOTAL: US DOLLARS TWENTY-TWO THOUSAND FOUR HUNDRED FIFTY AND CENTS ZERO ONLY" in html
    # Not asked for: no words and the HS column stays.
    default = html_of(sample_context(ComposeDocType.CI))
    assert "TOTAL: US DOLLARS" not in default
    assert "HS code" in default


def test_ac2_other_switches() -> None:
    ci = html_of(with_variant(ComposeDocType.CI, show_buyer_po=False, show_origin_per_line=True))
    assert "PO-778" not in ci
    base_ci = html_of(sample_context(ComposeDocType.CI))
    assert ci.count("<td>India</td>") == base_ci.count("<td>India</td>") + 2
    assert "Country of origin" in ci
    assert "PO-778" in html_of(sample_context(ComposeDocType.CI))
    pl = html_of(with_variant(ComposeDocType.PL, show_net_weight=False))
    base = html_of(sample_context(ComposeDocType.PL))
    assert 'data-field="lines.0.net_weight"' in base
    assert "net_weight" not in pl
    assert "Total net weight" not in pl


def test_ac3_language_labels_follow_the_requested_language() -> None:
    """A variant's locale reaches the renderer as the document language (selection itself is an
    integration test); wording and layout survive a language change."""
    ctx = with_variant(ComposeDocType.CI, {"footer": "Gracias"}, amount_in_words=True)
    html = html_of(ctx, "ar")
    assert "Gracias" in html
    # No words outside English: the line is left out (the note is recorded on the document).
    assert "TOTAL:" not in html
    assert "DOLLARS" not in html


def test_ac4_unit_prices_on_the_packing_list() -> None:
    off = html_of(sample_context(ComposeDocType.PL))
    on = html_of(with_variant(ComposeDocType.PL, show_unit_prices=True))
    assert "Unit price" not in off
    assert "Unit price" in on
    view = build_view(sample_context(ComposeDocType.PL))
    assert all(f'<td class="num">{line["unit_price"]}</td>' in on for line in view["lines"])


@pytest.mark.parametrize("doc_type", TYPES)
def test_ac5_wording_escaped_after_pack_text(doc_type: ComposeDocType) -> None:
    wording = {slot: f"{slot} {EVIL}" for slot in ("declaration", "payment_note", "footer")}
    wording["marks_note"] = f"marks {EVIL}"
    ctx = with_variant(doc_type, wording)
    html = html_of(ctx)
    assert "<script>" not in html
    for slot, text in wording.items():
        escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        escaped = escaped.replace('"', "&#34;")
        if doc_type is ComposeDocType.PL and slot in ("declaration", "payment_note"):
            assert escaped not in html  # a packing list has no such slot
        else:
            assert escaped in html, (doc_type, slot)
    view = build_view(ctx)
    if view["declarations"] and doc_type is not ComposeDocType.PL:
        pack = max(html.index(d["text"]) for d in view["declarations"])
        assert pack < html.index("declaration &lt;script&gt;")


def test_ac5_wording_cannot_be_template_source() -> None:
    ctx = with_variant(ComposeDocType.CI, {"footer": "{{ 7 * 7 }} {% if 1 %}x{% endif %}"})
    html = html_of(ctx)
    assert "{{ 7 * 7 }}" in html
    assert "49" not in html


@pytest.mark.parametrize("doc_type", TYPES)
@pytest.mark.parametrize(
    "options",
    [
        {"show_hs_codes": False},
        {"show_net_weight": False},
        {"show_hs_codes": False, "show_net_weight": False, "show_buyer_po": False},
        {"show_origin_per_line": True, "show_unit_prices": True, "amount_in_words": True},
    ],
)
def test_ac7_agreement_unchanged(doc_type: ComposeDocType, options: dict[str, bool]) -> None:
    ctx = with_variant(doc_type, **options)
    view = build_view(ctx)
    assert check_agreement(shared_fields(ctx, view), html_of(ctx)) == []


def test_ac7_a_visible_column_is_still_expected() -> None:
    """The switches only relax what is hidden: a template that drops a shown HS code disagrees."""
    ctx = sample_context(ComposeDocType.CI)
    html = html_of(ctx)
    broken = re.sub(r'<span class="f" data-field="lines\.0\.hs_code">[^<]*</span>', "", html)
    keys = {m.key for m in check_agreement(shared_fields(ctx), broken)}
    assert keys == {"lines.0.hs_code"}


def test_the_variant_reference_is_part_of_the_context() -> None:
    import uuid

    ref = BuyerVariantRef(id=uuid.uuid4(), version=3, notes=["amount_in_words_unavailable"])
    ctx = sample_context(ComposeDocType.CI).model_copy(update={"buyer_variant": ref})
    dumped = ctx.model_dump(mode="json")
    assert ComposeContext.model_validate(dumped).buyer_variant == ref
    assert sample_context(ComposeDocType.CI).model_dump(mode="json")["buyer_variant"] is None


# ----------------------------------------------------------------- choosing the variant


def _resolved(name: str) -> ResolvedTemplate:
    return ResolvedTemplate(
        source="x",
        ref=name,
        variant="standard",
        locale="en",
        template_id=uuid.uuid4(),
        letterhead_lines=(),
        logo_document_id=None,
    )


def _variant(**kw: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": uuid.uuid4(),
        "version": 4,
        "locale": "ar",
        "template_id": None,
        "options": {"show_hs_codes": False, "show_unit_prices": True, "amount_in_words": True},
        "wording": {"footer": "  Thank you  ", "payment_note": "", "declaration": None},
    }
    return SimpleNamespace(**(base | kw))


class _Service:
    """Just enough of a ComposeService to choose a variant: no database."""

    def __init__(self, found: Any, *, costs_visible: bool = True) -> None:
        self.found = found
        self.looked_up: list[tuple[str, uuid.UUID]] = []
        self._settings = SimpleNamespace(costs_visible=costs_visible)
        self._r = SimpleNamespace(generated=SimpleNamespace(db=None))
        self.templates: dict[uuid.UUID, ResolvedTemplate | Exception] = {}

    async def _explicit_template(self, template_id: uuid.UUID, doc_type: Any) -> ResolvedTemplate:
        got = self.templates[template_id]
        if isinstance(got, Exception):
            raise got
        return got

    _variant_buyer_id = ComposeService._variant_buyer_id

    async def apply(self, req: Any, loaded: Any, explicit: Any = None) -> Any:
        return await ComposeService._buyer_variant(  # type: ignore[arg-type]
            self,  # type: ignore[arg-type]
            req,
            ComposeDocType.CI,
            loaded,
            explicit,
        )


class Lookups(list[tuple[str, uuid.UUID]]):
    """The (type, buyer) pairs looked up, and the variant the lookup finds."""

    found: dict[str, Any]


@pytest.fixture
def lookups(monkeypatch: pytest.MonkeyPatch) -> Lookups:
    seen = Lookups()
    seen.found = {}

    class FakeRepo:
        def __init__(self, db: Any) -> None:
            pass

        async def find_live(self, doc_type: str, party_id: uuid.UUID) -> Any:
            seen.append((doc_type, party_id))
            return seen.found.get("variant")

    monkeypatch.setattr(compose_service, "TemplateBuyerVariantRepository", FakeRepo)
    return seen


def _loaded(archived: bool = False) -> Any:
    buyer = SimpleNamespace(id=uuid.uuid4(), archived_at="then" if archived else None)
    return SimpleNamespace(buyer=buyer, shipment=None)


def _req(**kw: Any) -> Any:
    return SimpleNamespace(**({"template_id": None, "language": None} | kw))


async def test_ac3_locale_precedence(lookups: Lookups) -> None:
    lookups.found["variant"] = _variant(locale="ar")
    svc = _Service(None)
    loaded = _loaded()
    # The variant's locale drives the pick as if requested.
    applied = await svc.apply(_req(), loaded)
    assert applied.language == "ar"
    assert applied.variant_version == 4
    assert lookups == [("CI", loaded.buyer.id)]
    # A requested language wins over the variant's.
    assert (await svc.apply(_req(language="en"), loaded)).language == "en"
    # A language compose can't print is ignored (the buyer's hint decides, as before).
    lookups.found["variant"] = _variant(locale="xx")
    assert (await svc.apply(_req(), loaded)).language is None


async def test_the_variants_template_is_the_explicit_one_unless_requested(lookups: Lookups) -> None:
    template = _resolved("ours")
    mine = uuid.uuid4()
    lookups.found["variant"] = _variant(template_id=mine)
    svc = _Service(None)
    svc.templates[mine] = template
    applied = await svc.apply(_req(), _loaded())
    assert applied.explicit is template
    assert applied.language is None  # the template's own language prints
    # A request's own template wins; the variant's switches still apply.
    own = _resolved("requested")
    applied = await svc.apply(_req(template_id=uuid.uuid4()), _loaded(), own)
    assert applied.explicit is own
    assert applied.layout.show_hs_codes is False
    # A template since archived or switched off: the locale decides instead of an error.
    svc.templates[mine] = NotFoundError("gone")
    applied = await svc.apply(_req(), _loaded())
    assert applied.explicit is None
    assert applied.language == "ar"


async def test_ac4_unit_prices_respect_cost_visibility(lookups: Lookups) -> None:
    lookups.found["variant"] = _variant()
    seen = await _Service(None, costs_visible=True).apply(_req(), _loaded())
    assert seen.layout.show_unit_prices is True
    hidden = await _Service(None, costs_visible=False).apply(_req(), _loaded())
    assert hidden.layout.show_unit_prices is False  # the cost rule wins
    assert hidden.layout.show_hs_codes is False  # the other switches still apply


async def test_wording_keeps_known_non_empty_slots_only(lookups: Lookups) -> None:
    lookups.found["variant"] = _variant(
        wording={"footer": "  Thank you  ", "bogus": "x", "payment_note": " "}
    )
    applied = await _Service(None).apply(_req(), _loaded())
    assert dict(applied.wording) == {"footer": "Thank you"}


async def test_no_variant_or_an_archived_buyer_changes_nothing(lookups: Lookups) -> None:
    svc = _Service(None)
    explicit = _resolved("x")
    applied = await svc.apply(_req(language="de"), _loaded(), explicit)
    assert (applied.explicit, applied.language, applied.variant_id) == (explicit, "de", None)
    assert applied.context_fields("en") == {}
    lookups.found["variant"] = _variant()
    applied = await svc.apply(_req(), _loaded(archived=True))
    assert applied.variant_id is None
    assert len(lookups) == 1  # the archived buyer was not even looked up


def test_the_document_records_the_variant_and_why_words_are_missing() -> None:
    applied = compose_service.AppliedVariant(
        explicit=None,
        language="ar",
        layout=LayoutOptions(amount_in_words=True),
        variant_id=uuid.uuid4(),
        variant_version=2,
    )
    arabic = applied.context_fields("ar")["buyer_variant"]
    english = applied.context_fields("en-GB")["buyer_variant"]
    assert arabic.notes == ["amount_in_words_unavailable"]
    assert english.notes == []
    assert (arabic.id, arabic.version) == (applied.variant_id, 2)
