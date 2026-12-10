"""Statements on origin (REX) in the packs and on the commercial invoice, hermetic (#685,
ADR 0713 "REX statements on origin").

Never asserts the exact set of a pack's forms: later tickets add more.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from scripts.verify_report import load_register
from structlog.testing import capture_logs

from app.core import clock
from app.core.compose_constants import ComposeDocType
from app.packs.eu import origin_forms as eu_forms
from app.packs.in_ import origin_forms as in_forms
from app.packs.in_ import registrations as in_registrations
from app.packs.origin import (
    STATEMENT_PLACEHOLDERS,
    OriginFormSpec,
    OriginKind,
    criterion_text,
    fill_statement,
    is_statement_form,
    open_form_list,
    origin_forms,
    placeholders,
)
from app.packs.registry import get_pack
from app.services.compose import rendering
from app.services.compose.context import OriginStatementSnap, build_view
from app.services.compose.loader import Loaded, SnapshotLoader
from app.services.compose.sample import sample_context

READ_DATE = re.compile(r"read \d{4}-\d{2}-\d{2}")
TODAY = datetime(2026, 12, 10, 6, tzinfo=UTC)
IN_STATEMENTS = {"REX-EU": "DE", "REX-CH": "CH", "REX-NO": "NO"}
EU_STATEMENTS = {"REX-JP": "JP"}

# The CI template as it was before the statement-on-origin block (#685): a CI without a statement
# must still render byte for byte as this.
ORIGINAL_CI_TEMPLATE = r"""{% extends "_base.html" %}
{% import "_macros.html" as m %}
{% block heading %}{{ t.ci.heading }}{% endblock %}
{% block body %}
<table class="meta">
  <tr><th>{{ t.ci.number }}</th><td>{{ m.f("doc.number", doc.number) }}</td><th>{{ t.common.date }}</th><td>{{ m.f("doc.date", doc.date) }}</td></tr>
  {% if refs.pi_number %}<tr><th>{{ t.refs.proforma_invoice }}</th><td>{{ refs.pi_number }}</td><th>{{ t.refs.pi_date }}</th><td>{{ refs.pi_date }}</td></tr>{% endif %}
  {% if refs.customer_po and layout.show_buyer_po %}<tr><th>{{ t.refs.buyers_order }}</th><td>{{ refs.customer_po }}</td><th>{{ t.refs.order_date }}</th><td>{{ refs.customer_po_date }}</td></tr>{% endif %}
  {% if lc %}<tr><th>{{ t.refs.credit_no }}</th><td>{{ m.f("lc.number", lc.number) }}</td><th>{{ t.refs.issued }}</th><td>{{ lc.issue_date }}</td></tr>{% endif %}
  {% if refs.shipment %}<tr><th>{{ t.common.our_reference }}</th><td>{{ refs.shipment }}</td><th></th><td></td></tr>{% endif %}
</table>
<div class="parties">
  <div class="party"><h3>{{ t.parties.seller_exporter }}</h3><div class="name">{{ m.f("seller.name", seller.name) }}</div>{% for l in seller.address %}<div>{{ l }}</div>{% endfor %}{% for x in seller.tax_ids %}<div class="tax">{{ x.type }}: {{ x.value }}</div>{% endfor %}</div>
  {{ m.buyer_block(buyer) }}
</div>
<div class="parties">
  <div class="party"><h3>{{ t.parties.consignee }}</h3>{{ m.block("consignee.text", consignee.lines) }}</div>
  {% if notify.text %}<div class="party"><h3>{{ t.parties.notify }}</h3>{{ m.block("notify.text", notify.lines) }}</div>{% endif %}
</div>
<table class="meta">
  <tr><th>{{ t.terms.delivery_terms }}</th><td>{{ m.f("incoterm", terms.incoterm) }} {% if terms.incoterm_place %}{{ m.f("incoterm.place", terms.incoterm_place) }}{% endif %} (Incoterms&reg; 2020)</td></tr>
  {% if terms.payment_terms %}<tr><th>{{ t.terms.payment_terms }}</th><td>{{ terms.payment_terms }}</td></tr>{% endif %}
  {% if transport.vessel %}<tr><th>{{ t.transport.vessel_voyage }}</th><td>{{ transport.vessel }} {{ transport.voyage }}</td></tr>{% endif %}
  {% if transport.pol %}<tr><th>{{ t.transport.pol }}</th><td>{{ m.f("transport.pol", transport.pol) }} {{ transport.pol_name }}</td></tr>{% endif %}
  {% if transport.pod %}<tr><th>{{ t.transport.pod }}</th><td>{{ m.f("transport.pod", transport.pod) }} {{ transport.pod_name }}</td></tr>{% endif %}
  {% if transport.origin_country %}<tr><th>{{ t.transport.origin_country }}</th><td>{{ transport.origin_country }}</td></tr>{% endif %}
  {% if transport.destination_country %}<tr><th>{{ t.transport.final_destination }}</th><td>{{ transport.destination_country }}</td></tr>{% endif %}
  <tr><th>{{ t.terms.currency }}</th><td>{{ m.f("invoice.currency", terms.currency) }}</td></tr>
</table>
{% if lc %}<p><strong>{{ t.goods.description_label }}</strong> {{ m.f("goods.description", goods.description) }}</p>{% endif %}
<table class="grid">
  <tr><th>#</th><th>{{ t.goods.marks }}</th><th>{{ t.goods.description_of_goods }}</th>{% if layout.show_hs_codes %}<th>{{ t.goods.hs_code }}</th>{% endif %}{% if layout.show_origin_per_line %}<th>{{ t.buyer_variant.origin }}</th>{% endif %}<th class="num">{{ t.goods.quantity }}</th><th>{{ t.goods.unit }}</th><th class="num">{{ t.goods.unit_price }}</th><th class="num">{{ t.goods.amount }}</th></tr>
  {% for l in lines %}
  <tr><td>{{ l.no }}</td><td>{{ l.marks }}</td><td>{{ m.f("lines." ~ loop.index0 ~ ".description", l.description) }}</td>{% if layout.show_hs_codes %}<td>{% if l.hs_code %}{{ m.f("lines." ~ loop.index0 ~ ".hs_code", l.hs_code) }}{% endif %}</td>{% endif %}{% if layout.show_origin_per_line %}<td>{{ l.origin }}</td>{% endif %}<td class="num">{{ m.f("lines." ~ loop.index0 ~ ".quantity", l.quantity) }}</td><td>{{ m.f("lines." ~ loop.index0 ~ ".unit", l.unit) }}</td><td class="num">{% if l.unit_price %}{{ m.f("lines." ~ loop.index0 ~ ".unit_price", l.unit_price) }}{% endif %}</td><td class="num">{% if l.amount %}{{ m.f("lines." ~ loop.index0 ~ ".amount", l.amount) }}{% endif %}</td></tr>
  {% endfor %}
</table>
{% if buyer_wording.marks_note %}<p class="marks-note buyer-wording" style="white-space: pre-line">{{ buyer_wording.marks_note }}</p>
{% endif %}
<table class="totals grid">
  <tr><th>{{ t.ci.total_value | fill(incoterm=terms.incoterm, currency=terms.currency) }}</th><td class="num"><strong>{% if totals.amount %}{{ m.f("invoice.amount", totals.amount) }}{% endif %}</strong></td></tr>
  {% if layout.amount_in_words and amount_words %}<tr><th colspan="2">{{ t.buyer_variant.total_in_words }} {{ amount_words }}</th></tr>{% endif %}
  {% if totals.advance_received %}<tr><th>{{ t.ci.less_advance | fill(currency=terms.currency) }}</th><td class="num">{{ m.f("totals.advance_received", totals.advance_received) }}</td></tr>
  <tr><th>{{ t.ci.balance_due | fill(currency=terms.currency) }}</th><td class="num"><strong>{{ m.f("totals.amount_due", totals.amount_due) }}</strong></td></tr>{% endif %}
  {% if totals.net_weight_kg and layout.show_net_weight %}<tr><th>{{ t.totals.net_weight_kg }}</th><td class="num">{{ totals.net_weight_kg }}</td></tr>{% endif %}
  {% if totals.gross_weight_kg %}<tr><th>{{ t.totals.gross_weight_kg }}</th><td class="num">{{ totals.gross_weight_kg }}</td></tr>{% endif %}
  {% if totals.packages %}<tr><th>{{ t.totals.packages }}</th><td class="num">{{ totals.packages }}</td></tr>{% endif %}
</table>
{% for d in declarations %}<p class="declaration">{{ d.text }}</p>
{% endfor %}
{# --- #128 destination requirements: statements the rules ask this document to print #}
{% for s in doc.statements %}<p class="statement">{{ s }}</p>
{% endfor %}
{% if doc.tax %}
{# --- #66 invoice legends: the tax treatment's legend and the e-invoice reference #}
{{ m.tax_blocks(doc.tax) }}
{% endif %}
{% if doc.export_control %}
{# --- #116 export control: the regime's legend (the US DCS) and each controlled line's code #}
<div class="export-control">{% if doc.export_control.legend %}<p class="declaration legend">{{ doc.export_control.legend }}</p>{% endif %}{% for l in doc.export_control.lines %}<p class="export-control-code">#{{ l.line_no }} {{ l.regime }} {{ l.code }}</p>{% endfor %}</div>
{% endif %}
{% if buyer_wording.declaration %}<p class="declaration buyer-wording" style="white-space: pre-line">{{ buyer_wording.declaration }}</p>
{% endif %}
{% if buyer_wording.payment_note %}<p class="payment-note buyer-wording" style="white-space: pre-line">{{ buyer_wording.payment_note }}</p>
{% endif %}
{{ m.bank_block(bank) }}
{% if buyer_wording.footer %}<p class="footer-note buyer-wording" style="white-space: pre-line">{{ buyer_wording.footer }}</p>
{% endif %}
{{ m.signature(seller, signatory) }}
{% endblock %}
"""


def _codes(exporting: str, importing: str) -> list[str]:
    with clock.frozen_at(TODAY):
        return [f.code for f in origin_forms(exporting, importing)]


def _check_statement_form(
    spec: OriginFormSpec, register: set[str], module: str, entry: str
) -> None:
    assert spec.self_certified, spec.code
    assert spec.kind is OriginKind.PREFERENTIAL, spec.code
    assert spec.agreement_code, spec.code
    assert spec.verified is False, spec.code
    assert spec.declaration is not None, spec.code
    assert "{REX}" in spec.declaration, spec.code
    assert placeholders(spec.declaration) <= STATEMENT_PLACEHOLDERS, spec.code
    assert spec.criteria, spec.code
    assert spec.verify, spec.code
    assert spec.sources, spec.code
    for s in spec.sources:
        assert s.startswith("https://"), s
        assert READ_DATE.search(s), s
    assert entry in register, entry
    assert f"TODO(verify): {entry} " in module, entry


def test_statement_forms_are_sourced() -> None:
    register = {item.id for item in load_register().items}
    with open(in_forms.__file__, encoding="utf-8") as f:
        in_module = f.read()
    with open(eu_forms.__file__, encoding="utf-8") as f:
        eu_module = f.read()
    # India: each statement listed for a destination it covers, after the certificate forms.
    assert set(IN_STATEMENTS) <= set(in_forms.REX_STATEMENT_FORMS)
    for code, destination in IN_STATEMENTS.items():
        listed = _codes("IN", destination)
        assert code in listed, (code, listed)
        assert listed[0] == "IN-NONPREF"
        assert all(
            not f.self_certified for f in origin_forms("IN", destination)[: listed.index(code)]
        )
        spec = in_forms.REX_STATEMENT_FORMS[code]
        assert "{CRITERION}" in (spec.declaration or "")
        assert "Indian preferential origin" in (spec.declaration or "")
        assert {"P", "W"} <= set(spec.criteria)
        _check_statement_form(spec, register, in_module, f"IN-{code}")
    # Every member state takes the EU GSP statement; a non-member doesn't.
    for state in ("FR", "IT", "PL", "IE", "AT"):
        assert "REX-EU" in _codes("IN", state)
    assert "REX-EU" not in _codes("IN", "US")
    assert "REX-CH" in _codes("IN", "LI")
    # EU: statements for the partners loaded; a member state resolves to the EU pack.
    assert get_pack("DE").code == "EU"
    for code, partner in EU_STATEMENTS.items():
        assert code in _codes("DE", partner)
        assert code in _codes("FR", partner)
        spec = eu_forms.ORIGIN_FORMS[code]
        _check_statement_form(spec, register, eu_module, f"EU-{code}")
    # A partner the EU pack lists nothing for: the core keeps accepting any named form.
    assert _codes("DE", "US") == []
    # Not offered before the agreement started.
    with clock.frozen_at(datetime(2019, 1, 31, 12, tzinfo=UTC)):
        assert "REX-JP" not in [f.code for f in origin_forms("DE", "JP")]
    with clock.frozen_at(datetime(2016, 12, 30, 12, tzinfo=UTC)):
        assert "REX-EU" not in [f.code for f in origin_forms("IN", "DE")]


def _spec(**kw: object) -> OriginFormSpec:
    base: dict[str, object] = {
        "code": "SYN-REX",
        "name": "Synthetic statement",
        "kind": OriginKind.PREFERENTIAL,
        "agreement_code": "SYN-GSP",
        "issuing_body_kind": "the exporter",
        "verified": False,
        "criteria": ("P",),
        "declaration": "The exporter {REX} declares origin criterion {CRITERION}.",
        "self_certified": True,
        "sources": ("https://example.test (read 2026-12-10)",),
    }
    base.update(kw)
    return OriginFormSpec(**base)  # type: ignore[arg-type]


def test_statement_validation() -> None:
    assert _spec().self_certified
    with pytest.raises(ValueError, match="placeholders"):
        _spec(declaration="The exporter {REX} of {NAME} declares {CRITERION}.")
    with pytest.raises(ValueError, match="placeholders"):
        _spec(declaration="The exporter {} declares.")
    with pytest.raises(ValueError, match="has a declaration"):
        _spec(declaration=None)
    with pytest.raises(ValueError, match="lists its criteria"):
        _spec(criteria=())
    # A declaration without placeholders (#645's self-issued forms) needs no criteria.
    assert _spec(criteria=(), declaration="The exporter declares ...", sources=()).self_certified
    # A form that isn't self-certified keeps #645's rules only.
    assert _spec(self_certified=False, declaration="Box 12 {country}").declaration
    # Filling: one criterion, or each line's in line order.
    assert criterion_text([(1, "P"), (2, "P")]) == "P"
    assert criterion_text([(2, "W 6109"), (1, "P")]) == "item 1: P; item 2: W 6109"
    assert fill_statement("A {REX} B {CRITERION}", rex="INREX1", criterion="P") == "A INREX1 B P"


def test_india_has_a_rex_registration() -> None:
    rtype = get_pack("IN").registration_type("REX")
    assert rtype is not None
    assert rtype.expires is False
    ok = rtype.validate(" inrex0345679308ec001 ")
    assert ok.ok
    assert ok.value == "INREX0345679308EC001"
    assert not rtype.validate("DEREX0123456789").ok  # another country's number
    assert not rtype.validate("INREX").ok
    assert "REX" in {t.code for t in in_registrations.REGISTRATIONS}


def _ci(statement: OriginStatementSnap | None) -> tuple[str, dict[str, object]]:
    ctx = sample_context(ComposeDocType.CI)
    if statement is not None:
        ctx = ctx.model_copy(
            update={"master": ctx.master.model_copy(update={"origin_statement": statement})}
        )
    view = build_view(ctx)
    return rendering.render(rendering.builtin(ComposeDocType.CI).source, view), view


def test_invoice_without_statement_is_unchanged() -> None:
    html, view = _ci(None)
    assert view["origin_statement"] is None
    assert html == rendering.render(ORIGINAL_CI_TEMPLATE, view)
    assert "Statement on origin" not in html
    # With a statement, the CI prints it under its heading.
    text = "The exporter (Number of Registered Exporter INREX0345679308EC001) declares P."
    html, view = _ci(
        OriginStatementSnap(
            form_code="REX-EU",
            agreement_code="EU-GSP",
            rex_number="INREX0345679308EC001",
            text=text,
        )
    )
    assert view["origin_statement"] == {
        "form_code": "REX-EU",
        "agreement_code": "EU-GSP",
        "text": text,
    }
    assert "<h3>Statement on origin</h3>" in html
    assert f'<p class="declaration">{text}</p>' in html


class _NoRepos:
    """Repositories that fail when touched: the loader's guard must return before any read."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"repository {name} read")


def _loaded() -> Loaded:
    return Loaded(
        master=sample_context(ComposeDocType.CI).master,
        shipment=SimpleNamespace(id=uuid.uuid4(), entity_id=None),  # type: ignore[arg-type]
        sales_order=None,
        buyer=None,
        locale_hint=None,
    )


async def test_other_documents_get_no_statement() -> None:
    loader = SnapshotLoader(_NoRepos(), uuid.uuid4())  # type: ignore[arg-type]
    loaded = _loaded()
    for doc_type in (ComposeDocType.PL, ComposeDocType.PI, ComposeDocType.COO):
        out = await loader.origin_statement(doc_type, loaded)
        assert out is loaded, doc_type
        assert out.master.origin_statement is None
    # Nor a CI without a shipment.
    no_shipment = replace(loaded, shipment=None)
    assert await loader.origin_statement(ComposeDocType.CI, no_shipment) is no_shipment


async def test_a_statement_no_longer_offered_is_logged_and_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.repositories.origin_certificate import OriginCertificateRepository

    cert = SimpleNamespace(
        id=uuid.uuid4(),
        form_code="REX-EU",
        kind="preferential",
        agreement_code="EU-GSP",
        exporting_country="IN",
        importing_country="DE",
    )

    async def latest(self: object, shipment_id: uuid.UUID) -> object:
        return cert

    monkeypatch.setattr(OriginCertificateRepository, "latest_not_cancelled", latest)
    repos = SimpleNamespace(templates=SimpleNamespace(db=None))
    loader = SnapshotLoader(repos, uuid.uuid4())  # type: ignore[arg-type]
    loaded = _loaded()
    # The statement's window hadn't opened (or has closed): not offered on this date.
    with clock.frozen_at(datetime(2016, 6, 1, 6, tzinfo=UTC)), capture_logs() as logs:
        out = await loader.origin_statement(ComposeDocType.CI, loaded)
    assert out is loaded
    events = [e for e in logs if e["event"] == "origin_statement_not_offered"]
    assert len(events) == 1
    assert events[0]["certificate_id"] == str(cert.id)
    assert events[0]["form_code"] == "REX-EU"
    # Ids and codes only: nothing of the statement's text or the REX number.
    assert set(events[0]) <= {"event", "log_level", "tenant_id", "certificate_id", "form_code"}


def test_eu_statements_add_to_the_list_and_skip_northern_ireland() -> None:
    with clock.frozen_at(TODAY):
        assert "REX-JP" in [f.code for f in origin_forms("DE", "JP")]
        # Northern Ireland resolves to the EU pack but its goods aren't EU origin under the EPA.
        assert get_pack("XI").code == "EU"
        assert origin_forms("XI", "JP") == ()
        assert eu_forms.eu_origin_forms("JP", exporting_iso2="XI") == ()
        assert eu_forms.eu_origin_forms("JP", exporting_iso2="de") != ()
        listed = origin_forms("DE", "JP")
    # A list of statements only stays open: a chamber certificate is still accepted as named...
    assert open_form_list(listed, "chamber_coo", OriginKind.NON_PREFERENTIAL, None)
    assert open_form_list(listed, "SYN-FTA-CERT", OriginKind.PREFERENTIAL, "OTHER-FTA")
    # ...but a listed statement is matched as the pack lists it, never taken as typed.
    assert not open_form_list(listed, "rex-jp", OriginKind.PREFERENTIAL, "EU-JP-EPA")
    assert not open_form_list(listed, "REX-JP", OriginKind.NON_PREFERENTIAL, None)
    # A list with a certificate form (India's) stays closed, as #645 made it.
    with clock.frozen_at(TODAY):
        india = origin_forms("IN", "DE")
    assert not open_form_list(india, "chamber_coo", OriginKind.NON_PREFERENTIAL, None)
    assert not open_form_list((), "chamber_coo", OriginKind.NON_PREFERENTIAL, None)
    assert is_statement_form("rex-eu")
    assert is_statement_form("REX-JP")
    assert not is_statement_form("IN-NONPREF")
