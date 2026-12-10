"""India's letter of authority to the customs broker and AD bank letters (#680, ADR 0710):
pack data, purposes, form values and the view. Hermetic; synthetic data."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from app.core.compose_constants import ComposeDocType
from app.core.exceptions import UnprocessableError
from app.core.numbering import DEFAULT_SERIES
from app.packs.compose_forms import (
    FORM_VALUE_KEYS,
    offered_countries,
    offered_in,
    pack_document,
    pack_only_types,
    purposes,
)
from app.schemas.compose import GenerateRequest
from app.services.compose import labels as catalog
from app.services.compose.context import (
    BankSnap,
    ComposeContext,
    PackFormItemSnap,
    PackFormRowSnap,
    PackFormSnap,
    PartySnap,
    build_view,
)
from app.services.compose.loader import (
    _pack_letter_form,
    form_values,
    stored_purpose,
)
from app.services.compose.rendering import _NAMES, builtin, render
from app.services.compose.sample import sample_context
from app.services.compose_service import SERIES, _ensure_purpose

AD_PURPOSES = ("bill_submission", "irm_realisation", "edpms_closure")
_SOURCE = re.compile(r"^\S.* \(https://\S+, read \d{4}-\d{2}-\d{2}\)$")


def _letters() -> list[tuple[str, str | None]]:
    return [("CB_AUTH", None), *(("AD_LETTER", p) for p in AD_PURPOSES)]


# ------------------------------------------------------------------ AC1 sourced pack data


def test_india_letters_are_sourced_and_unverified() -> None:
    for doc_type, purpose in _letters():
        doc = pack_document("IN", doc_type, purpose)
        assert doc is not None, (doc_type, purpose)
        assert doc.purpose == purpose
        assert doc.title.strip()
        assert doc.rows
        assert doc.declaration
        assert doc.verified is False
        assert doc.verify
        assert doc.sources
        assert all(_SOURCE.match(s) for s in doc.sources)  # a URL and a read date
        assert all(row.key is None or row.key in FORM_VALUE_KEYS for row in doc.rows)
    cb = pack_document("IN", "CB_AUTH")
    assert cb is not None
    keys = {row.key for row in cb.rows}
    assert {
        "exporter.name_address",
        "exporter.iec",
        "exporter.gstin",
        "broker.name_address",
        "broker.licence",
        "shipment.ref",
        "invoice.number_and_date",
    } <= keys
    assert "this shipment" in (cb.declaration or "")
    for purpose in AD_PURPOSES:
        ad = pack_document("IN", "AD_LETTER", purpose)
        assert ad is not None
        assert {
            "bank.name_address",
            "bank.ad_code",
            "shipping_bill.number",
            "shipping_bill.date",
            "shipping_bill.port",
            "invoice.number",
        } <= {row.key for row in ad.rows}
    titles = {pack_document("IN", "AD_LETTER", p).title for p in AD_PURPOSES}  # type: ignore[union-attr]
    assert len(titles) == 3  # each purpose prints its own title


def test_letters_are_offered_in_india_only() -> None:
    assert {"CB_AUTH", "AD_LETTER"} <= pack_only_types()
    assert offered_countries("CB_AUTH") == ("IN",)
    assert offered_countries("AD_LETTER") == ("IN",)
    for doc_type in ("CB_AUTH", "AD_LETTER"):
        assert offered_in("IN", doc_type)
        assert offered_in("in", doc_type)
        for other in ("DE", "AE", "US", None, ""):
            assert not offered_in(other, doc_type)
    assert purposes("IN", "AD_LETTER") == AD_PURPOSES
    assert purposes("IN", "CB_AUTH") == ()
    assert purposes("IN", "EVD") == ()
    assert purposes("DE", "AD_LETTER") == ()
    assert pack_document("IN", "AD_LETTER") is None  # only with a purpose


def test_types_series_names_and_catalog() -> None:
    assert SERIES[ComposeDocType.CB_AUTH] == "customs_broker_authority"
    assert SERIES[ComposeDocType.AD_LETTER] == "ad_bank_letter"
    assert DEFAULT_SERIES["customs_broker_authority"][0] == "CBA/{fy}/{seq:4}"
    assert DEFAULT_SERIES["ad_bank_letter"][0] == "ADL/{fy}/{seq:4}"
    assert _NAMES[ComposeDocType.CB_AUTH] == "Letter of authority to the customs broker"
    assert _NAMES[ComposeDocType.AD_LETTER] == "Letter to the AD bank"
    types = catalog.labels("en")["document_types"]
    assert types["CB_AUTH"] == "Letter of authority to the customs broker"
    assert types["AD_LETTER"] == "Letter to the AD bank"


# ------------------------------------------------------------------ AC3 purposes


def _code(exc: pytest.ExceptionInfo[UnprocessableError]) -> dict[str, object]:
    details = exc.value.details
    assert isinstance(details, dict)
    return details


def test_purpose_rules() -> None:
    for purpose in AD_PURPOSES:
        form = _pack_letter_form("IN", "AD_LETTER", purpose)
        assert form is not None
        assert form.purpose == purpose
    with pytest.raises(UnprocessableError) as missing:
        _pack_letter_form("IN", "AD_LETTER", None)
    assert _code(missing) == {
        "code": "purpose_required",
        "type": "AD_LETTER",
        "purposes": list(AD_PURPOSES),
    }
    with pytest.raises(UnprocessableError) as unknown:
        _pack_letter_form("IN", "AD_LETTER", "write_off")
    assert _code(unknown) == {
        "code": "purpose_unknown",
        "type": "AD_LETTER",
        "purpose": "write_off",
        "purposes": list(AD_PURPOSES),
    }
    for doc_type in ("CB_AUTH", "EVD"):
        with pytest.raises(UnprocessableError) as unsupported:
            _pack_letter_form("IN", doc_type, "bill_submission")
        assert _code(unsupported)["code"] == "purpose_not_supported"
        assert _pack_letter_form("IN", doc_type, None) is not None
    # Not offered first: the caller answers doc_type_not_offered, whatever the purpose.
    assert _pack_letter_form("DE", "AD_LETTER", None) is None
    assert _pack_letter_form("DE", "AD_LETTER", "nonsense") is None


def test_other_types_refuse_a_purpose_before_loading() -> None:
    req = GenerateRequest.model_validate(
        {
            "type": "CI",
            "shipment_id": "00000000-0000-0000-0000-000000000001",
            "purpose": "bill_submission",
        }
    )
    with pytest.raises(UnprocessableError) as refused:
        _ensure_purpose(req)
    assert _code(refused)["code"] == "purpose_not_supported"
    for doc_type in ("AD_LETTER", "CB_AUTH", "EVD"):  # the loader decides for pack documents
        _ensure_purpose(req.model_copy(update={"type": ComposeDocType(doc_type)}))
    _ensure_purpose(req.model_copy(update={"purpose": None}))


@pytest.mark.parametrize("bad", ["Bill", "1x", "a b", "x" * 41, ""])
def test_purpose_format(bad: str) -> None:
    with pytest.raises(ValueError, match="purpose"):
        GenerateRequest.model_validate(
            {
                "type": "AD_LETTER",
                "shipment_id": "00000000-0000-0000-0000-000000000001",
                "purpose": bad,
            }
        )


def test_stored_purpose() -> None:
    assert stored_purpose({"master": {"pack_form": {"purpose": "irm_realisation"}}}) == (
        "irm_realisation"
    )
    assert stored_purpose({"master": {"pack_form": None}}) is None
    assert stored_purpose({"master": {}}) is None
    assert stored_purpose({}) is None


# ------------------------------------------------------------------ values and view


def test_broker_and_bank_values() -> None:
    master = sample_context(ComposeDocType.CI).master.model_copy(
        update={
            "bank": BankSnap(
                currency="USD",
                account_holder="Synthetic Exports",
                bank_name="Synthetic Bank Ltd",
                bank_address="Fort Branch\nMumbai 400001",
                account_number="001234567890",
                ad_code="12345678901234",
            )
        }
    )
    broker = PartySnap(name="Synthetic Customs Brokers Pvt Ltd", country="IN")
    kw: dict[str, object] = {
        "invoice_number": None,
        "invoice_date": None,
        "bill_number": None,
        "bill_date": None,
        "bill_port": None,
    }
    values = form_values(master, broker=broker, **kw)  # type: ignore[arg-type]
    assert set(values) == set(FORM_VALUE_KEYS)
    assert values["broker.name_address"] == "Synthetic Customs Brokers Pvt Ltd"
    assert values["broker.licence"] is None  # no home in party data: a blank row
    assert values["bank.name_address"] == "Synthetic Bank Ltd\nFort Branch\nMumbai 400001"
    assert values["bank.ad_code"] == "12345678901234"
    assert values["bank.account_number"] == "001234567890"  # as the invoice prints it
    bare = form_values(master.model_copy(update={"bank": None}), **kw)  # type: ignore[arg-type]
    for key in ("broker.name_address", "bank.name_address", "bank.ad_code", "bank.account_number"):
        assert bare[key] is None


def test_remittances_print_in_their_own_currency() -> None:
    form = PackFormSnap(
        doc_type="AD_LETTER",
        purpose="irm_realisation",
        title="T",
        rows=[],
        addressee=["Synthetic Bank Ltd"],
        items=[
            PackFormItemSnap(
                reference="IRM0012345678",
                date=date(2026, 11, 30),
                currency="USD",
                amount=Decimal("12500"),
                declaration_ref="1234567",
                port_code="INNSA1",
            ),
            PackFormItemSnap(reference="IRM2", currency="JPY", amount=Decimal("150000.4")),
        ],
    )
    view = build_view(_with_form(ComposeDocType.AD_LETTER, form))
    printed = view["pack_form"]
    assert printed["addressee"] == ["Synthetic Bank Ltd"]
    assert printed["items"] == [
        {
            "reference": "IRM0012345678",
            "date": "2026-11-30",
            "currency": "USD",
            "amount": "12,500.00",
            "declaration_ref": "1234567",
            "port_code": "INNSA1",
        },
        {
            "reference": "IRM2",
            "date": "",
            "currency": "JPY",
            "amount": "150,000",
            "declaration_ref": "",
            "port_code": "",
        },
    ]


def _with_form(doc_type: ComposeDocType, form: PackFormSnap) -> ComposeContext:
    ctx = sample_context(doc_type)
    return ctx.model_copy(update={"master": ctx.master.model_copy(update={"pack_form": form})})


def _synthetic_letter(doc_type: ComposeDocType) -> ComposeContext:
    """A synthetic letter (not India's wording): the built-in samples carry no pack form."""
    letter = doc_type is ComposeDocType.AD_LETTER
    return _with_form(
        doc_type,
        PackFormSnap(
            doc_type=doc_type.value,
            purpose="irm_realisation" if letter else None,
            title="SAMPLE PACK LETTER",
            addressee=["Synthetic Addressee Ltd", "1 Sample Road", "Mumbai 400001"],
            rows=[
                PackFormRowSnap(
                    key="invoice.number_and_date",
                    label="Invoice number and date",
                    value="INV/26-27/0001, 2026-12-01",
                ),
                PackFormRowSnap(key=None, label="A particular the person fills in"),
            ],
            declaration="A sample request.\nA second sample line.",
            items=(
                [
                    PackFormItemSnap(
                        reference="IRM-SAMPLE-0001",
                        date=date(2026, 11, 30),
                        currency="USD",
                        amount=Decimal("12500.00"),
                        declaration_ref="1234567",
                        port_code="INNSA1",
                    )
                ]
                if letter
                else []
            ),
        ),
    )


def test_builtins_print_the_letter() -> None:
    for doc_type in (ComposeDocType.CB_AUTH, ComposeDocType.AD_LETTER):
        html = render(
            builtin(doc_type).source, build_view(_synthetic_letter(doc_type)), language="en"
        )
        assert "<h1>SAMPLE PACK LETTER</h1>" in html
        assert "<h3>To</h3><div>Synthetic Addressee Ltd</div>" in html
        assert "A sample request." in html
        assert "INV/26-27/0001, 2026-12-01" in html
        has_table = "IRM-SAMPLE-0001" in html
        assert has_table is (doc_type is ComposeDocType.AD_LETTER)
    ad = render(
        builtin(ComposeDocType.AD_LETTER).source,
        build_view(_synthetic_letter(ComposeDocType.AD_LETTER)),
        language="en",
    )
    assert '<td class="num">12,500.00</td>' in ad
    # The built-in samples carry a synthetic letter (template preview, snapshot hashes).
    for doc_type in (ComposeDocType.CB_AUTH, ComposeDocType.AD_LETTER):
        form = sample_context(doc_type).master.pack_form
        assert form is not None
        assert form.title == "SAMPLE PACK LETTER"
        assert bool(form.items) is (doc_type is ComposeDocType.AD_LETTER)
        sample = render(
            builtin(doc_type).source, build_view(sample_context(doc_type)), language="en"
        )
        assert "Synthetic Addressee Ltd" in sample
