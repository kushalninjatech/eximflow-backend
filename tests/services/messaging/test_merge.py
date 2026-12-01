"""Merge fields of message templates (ADR 0097): sandboxed, never invented."""

from __future__ import annotations

import pytest

from app.services.messaging import merge


def test_used_and_unknown_fields() -> None:
    src = (
        "{{ contact.name }} {{ shipment['vessel'] }} {{ today }} "
        "{% for c in [1] %}{{ c }}{% endfor %} {{ bogus.x }} {{ party.nope }} {{ y }}"
    )
    assert merge.unknown_fields(src) == ["bogus.x", "party.nope", "y"]
    assert {"contact.name", "shipment.vessel", "today"} <= merge.used_fields(src)


def test_check_template_reports_every_unknown_field() -> None:
    with pytest.raises(merge.MergeTemplateError) as exc:
        merge.check_template("{{ a.b }}", "{{ shipment.vessel }} {{ c }}")
    assert exc.value.kind == "unknown_fields"
    assert exc.value.fields == ["a.b", "c"]
    merge.check_template(None, "{{ shipment.vessel }}")


@pytest.mark.parametrize("src", ["{% if %}", "{{ ", "{% for x in %}"])
def test_syntax_errors(src: str) -> None:
    with pytest.raises(merge.MergeTemplateError) as exc:
        merge.used_fields(src)
    assert exc.value.kind == "syntax"


def test_too_long_source() -> None:
    with pytest.raises(merge.MergeTemplateError) as exc:
        merge.used_fields("x" * (merge.MAX_SOURCE_CHARS + 1))
    assert exc.value.kind == "too_long"


def test_render_marks_missing_values_and_never_invents() -> None:
    out = merge.render(
        "Dear {{ contact.name }}, {{ shipment.vessel }} / {{ invoice.ref }} on {{ today }}",
        {"contact": {"name": "Ana"}, "shipment": {"vessel": ""}, "today": "2026-12-01"},
    )
    assert out.text == (
        "Dear Ana, [missing: shipment.vessel] / [missing: invoice.ref] on 2026-12-01"
    )
    assert out.missing == ["invoice.ref", "shipment.vessel"]
    assert merge.has_missing_marker(out.text)


def test_missing_values_are_falsy_so_templates_can_leave_them_out() -> None:
    out = merge.render("A{% if shipment.vessel %} {{ shipment.vessel }}{% endif %}.", {})
    assert out.text == "A."
    assert out.missing == []
    assert merge.render("{{ today }}", {}).missing == ["today"]


def test_plain_text_is_not_html_escaped() -> None:
    out = merge.render("{{ party.name }}", {"party": {"name": "A & B <Co>"}})
    assert out.text == "A & B <Co>"


@pytest.mark.parametrize(
    "src",
    [
        "{{ shipment.__class__.__mro__ }}",
        "{{ ''.__class__ }}",
        "{{ range(10) }}",
        "{{ lipsum() }}",
    ],
)
def test_the_sandbox_refuses_unsafe_or_unknown_things(src: str) -> None:
    with pytest.raises(merge.MergeTemplateError):
        merge.render(src, {})


def test_output_is_capped() -> None:
    with pytest.raises(merge.MergeTemplateError) as exc:
        merge.render("{% for i in [1] * 30000 %}xx{% endfor %}", {})
    assert exc.value.kind in ("too_large", "error")


def test_has_missing_marker() -> None:
    assert not merge.has_missing_marker(None)
    assert not merge.has_missing_marker("all good")
    assert merge.has_missing_marker("x [missing: a.b] y")
