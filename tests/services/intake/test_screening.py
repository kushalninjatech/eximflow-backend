"""Deterministic security screen: lookalike domains, bank-detail changes, urgency, attachments."""

from __future__ import annotations

import pytest

from app.core.integration_constants import RiskFlag
from app.services.intake.screening import (
    AttachmentInfo,
    ScreenInput,
    classify_attachment,
    detect_bank_change,
    detect_urgency,
    domain_of,
    edit_distance,
    find_iban,
    find_lookalike,
    registrable,
    screen,
    skeleton,
)

KNOWN = [
    "jeddahhomedecor.com",
    "rhein-chemie.de",
    "busan-textile.co.kr",
    "savannahautoparts.com",
    "msc.com",
    "gmail.com",
]

# ---------------------------------------------------------------- lookalike matrix


@pytest.mark.parametrize(
    ("sender", "imitates"),
    [
        ("jeddah-homedecor.co", "jeddahhomedecor.com"),  # hyphen + TLD swap (the brief's example)
        ("jeddahhomedecor.co", "jeddahhomedecor.com"),  # TLD swap
        ("jeddahhomedecor.net", "jeddahhomedecor.com"),
        ("jeddah-home-decor.com", "jeddahhomedecor.com"),  # hyphens
        ("jeddahhomedec0r.com", "jeddahhomedecor.com"),  # 0 for o
        ("jeddahhomedecr.com", "jeddahhomedecor.com"),  # one deletion
        ("jeddahhomdeecor.com", "jeddahhomedecor.com"),  # transposition
        ("jeddahhomedecor-sa.com", "jeddahhomedecor.com"),  # known name + extra characters
        ("rheinchemie.de", "rhein-chemie.de"),  # hyphen removed
        ("rhein-chernie.de", "rhein-chemie.de"),  # rn for m
        ("rhein-chemie.com", "rhein-chemie.de"),
        ("rhеin-chemie.de", "rhein-chemie.de"),  # Cyrillic е
        ("xn--rhin-chemie-4zb.de", "rhein-chemie.de"),  # punycode homoglyph
        ("busan-textile.co.uk", "busan-textile.co.kr"),  # second-level suffix swap
        ("savannahautopart.com", "savannahautoparts.com"),
        ("savannah-auto-parts.co", "savannahautoparts.com"),
    ],
)
def test_lookalikes_are_detected(sender: str, imitates: str) -> None:
    match = find_lookalike(sender, KNOWN)
    assert match is not None
    assert match.known_domain == imitates


@pytest.mark.parametrize(
    "sender",
    [
        "jeddahhomedecor.com",  # the real one
        "mail.jeddahhomedecor.com",  # its subdomain
        "rhein-chemie.de",
        "hapag-lloyd.com",  # unrelated company
        "maersk.com",
        "one-line.com",
        "msd.com",  # very short known names only match exactly
        "gmail.com",  # free mail is never a lookalike
        "gmial.com",  # and free mail domains are not protected names
        "totallydifferent.org",
    ],
)
def test_legitimate_and_unrelated_domains_are_not_flagged(sender: str) -> None:
    assert find_lookalike(sender, KNOWN) is None


def test_lookalike_reason_explains_the_trick() -> None:
    assert find_lookalike("jeddah-homedecor.com", KNOWN).reason == "hyphens or dots changed"  # type: ignore[union-attr]
    assert find_lookalike("jeddahhomedecor.co", KNOWN).reason == "same name, different ending"  # type: ignore[union-attr]
    assert find_lookalike("jeddahhomedec0r.com", KNOWN).reason == "look-alike characters"  # type: ignore[union-attr]


def test_registrable_handles_second_level_suffixes() -> None:
    assert registrable("mail.acme.co.uk") == ("acme", "co.uk")
    assert registrable("acme.com") == ("acme", "com")
    assert registrable("a.b.acme.com.sa") == ("acme", "com.sa")
    assert registrable("localhost") == ("localhost", "")


def test_skeleton_maps_confusables_and_separators() -> None:
    assert skeleton("rn-0dе1") == skeleton("model")


@pytest.mark.parametrize(
    ("a", "b", "d"),
    [
        ("abc", "abc", 0),
        ("abc", "abd", 1),
        ("abc", "acb", 1),
        ("abc", "", 3),
        ("kitten", "sitting", 3),
    ],
)
def test_edit_distance(a: str, b: str, d: int) -> None:
    assert edit_distance(a, b) == d


@pytest.mark.parametrize(
    ("address", "domain"),
    [("A@B.COM", "b.com"), ("x <y@z.org>", "z.org>".rstrip(">")), ("nope", None), (None, None)],
)
def test_domain_of(address: str | None, domain: str | None) -> None:
    assert domain_of(address) == domain


# ---------------------------------------------------------------- bank-detail change

BANK_CHANGE = [
    "Please note our new bank account details for all future payments.",
    "Kindly remit the balance to our new company bank account.",
    "Our bank details have been changed, please update your records.",
    "Our banking details have been updated with effect from today.",
    "Do not pay to the old account any more.",
    "Please transfer the amount to our new account at Coastal Bank.",
    "We have a different beneficiary account for this invoice.",
    "Updated IBAN attached, please use it for this payment.",
    # Hinglish / Hindi
    "Sir humara naya account number hai, payment usme karna",
    "account number badal gaya hai, naye details bhej rahe hain",
    "bank details change ho gaya hai",
    "purane account mein payment mat karna",
    "हमारा नया खाता नंबर यह है",
    # Arabic script + transliteration
    "يرجى التحويل إلى حساب بنكي جديد",
    "تم تغيير رقم الحساب",
    "please send to hesab jadid from today",
    "taghyir al hesab, use the attached details",
    # Spanish / Portuguese / French / German / Turkish / Chinese
    "Les informamos de nuestra nueva cuenta bancaria.",
    "Por favor note el cambio de datos bancarios.",
    "Segue a nova conta bancária para pagamento.",
    "Veuillez noter notre nouveau RIB.",
    "Changement de coordonnées bancaires à compter de ce jour.",
    "Bitte beachten Sie unsere neue Bankverbindung.",
    "Yeni banka hesabımız ektedir.",
    "我们的银行账户已变更，请付款到新账户。",
]

NOT_BANK_CHANGE = [
    "Please find attached the invoice for PO 4471.",
    "We have a new order for account of Al Noor Foodstuff.",
    "Our account manager has changed; Priya will handle your shipments.",
    "Payment received with thanks.",
    "Please confirm the booking for next week's vessel.",
    "Kindly share the BL draft for approval.",
]


@pytest.mark.parametrize("text", BANK_CHANGE)
def test_bank_detail_change_language_is_detected(text: str) -> None:
    assert detect_bank_change(text) is not None


@pytest.mark.parametrize("text", NOT_BANK_CHANGE)
def test_ordinary_trade_mail_is_not_a_bank_change(text: str) -> None:
    assert detect_bank_change(text) is None


def test_find_iban_masks_the_account() -> None:
    assert find_iban("new IBAN GB82 WEST 1234 5698 7654 32 please") == "GB…5432"
    assert find_iban("GB82 WEST 1234 5698 7654 33") is None  # bad check digits
    assert find_iban("no account here") is None


# ---------------------------------------------------------------- urgency

URGENT = [
    "URGENT: payment needed today",
    "Please process immediately.",
    "Need this ASAP",
    "Pay today itself or the shipment will be held",
    "Must be done by end of day",
    "within 24 hours",
    "Final notice before legal action",
    "Keep this confidential and do not call the office",
    "jaldi karo bhai",
    "turant payment karein",
    "aaj hi bhejna",
    "तुरंत भुगतान करें",
    "عاجل جدا",
    "please send fawran",
    "Es urgente, por favor",
    "Merci de payer immédiatement",
    "Bitte sofort überweisen",
    "请尽快付款",
]


@pytest.mark.parametrize("text", URGENT)
def test_urgency_pressure_is_detected(text: str) -> None:
    assert detect_urgency(text) is not None


@pytest.mark.parametrize(
    "text",
    ["Please find the packing list attached.", "Vessel ETA is next Tuesday.", "Thanks and regards"],
)
def test_calm_mail_has_no_urgency(text: str) -> None:
    assert detect_urgency(text) is None


# ---------------------------------------------------------------- attachments


@pytest.mark.parametrize(
    ("filename", "mime", "hold"),
    [
        ("invoice.exe", None, True),
        ("invoice.pdf.exe", None, True),
        ("payment.js", None, True),
        ("Remittance.vbs", None, True),
        ("setup.msi", None, True),
        ("statement.iso", None, True),
        ("shortcut.lnk", None, True),
        ("proforma.html", None, True),
        ("PO_4471.xlsm", None, True),
        ("contract.docm", None, True),
        ("report.pptm", None, True),
        ("invoice‮fdp.exe", None, True),  # right-to-left override
        ("invoice.pdf", "application/x-msdownload", True),
        ("docs.zip", None, False),
        ("docs.rar", "application/vnd.rar", False),
    ],
)
def test_risky_attachments(filename: str, mime: str | None, hold: bool) -> None:
    verdict = classify_attachment(AttachmentInfo(filename, mime))
    assert verdict is not None
    assert verdict.hold is hold


@pytest.mark.parametrize(
    "filename",
    ["invoice.pdf", "packing list.xlsx", "BL draft.docx", "photo.jpg", "data.csv", "README"],
)
def test_normal_documents_pass(filename: str) -> None:
    assert classify_attachment(AttachmentInfo(filename, "application/pdf")) is None


# ---------------------------------------------------------------- screen + hold policy


def test_clean_mail_from_a_known_party_has_no_flags() -> None:
    result = screen(
        ScreenInput(
            sender_address="anna@rhein-chemie.de",
            subject="BL draft for EXP-0418",
            text="Please find attached the BL draft.",
            attachments=[AttachmentInfo("bl.pdf", "application/pdf")],
            known_domains=KNOWN,
        )
    )
    assert result.hits == ()
    assert result.hold is False
    assert result.hold_reason is None


def test_lookalike_bank_change_is_held_with_all_flags() -> None:
    result = screen(
        ScreenInput(
            sender_address="accounts@jeddah-homedecor.co",
            subject="URGENT: updated bank details",
            text="Please remit today to our new bank account IBAN GB82 WEST 1234 5698 7654 32.",
            attachments=[AttachmentInfo("details.pdf.exe")],
            known_domains=KNOWN,
        )
    )
    assert result.flags == [
        RiskFlag.LOOKALIKE_DOMAIN,
        RiskFlag.BANK_DETAIL_CHANGE,
        RiskFlag.URGENCY_PRESSURE,
        RiskFlag.RISKY_ATTACHMENT,
    ]
    assert result.hold is True
    assert result.hold_reason is RiskFlag.LOOKALIKE_DOMAIN
    bank = next(h for h in result.hits if h.flag is RiskFlag.BANK_DETAIL_CHANGE)
    assert "GB…5432" in bank.detail
    assert "1234 5698" not in bank.detail


def test_bank_change_from_a_real_party_is_still_held() -> None:
    result = screen(
        ScreenInput(
            sender_address="anna@rhein-chemie.de",
            subject=None,
            text="Our bank details have been changed.",
            known_domains=KNOWN,
        )
    )
    assert result.flags == [RiskFlag.BANK_DETAIL_CHANGE]
    assert result.hold is True


def test_urgency_alone_is_flagged_but_not_held() -> None:
    result = screen(
        ScreenInput(sender_address="anna@rhein-chemie.de", subject="Urgent", text="cut-off today")
    )
    assert result.flags == [RiskFlag.URGENCY_PRESSURE]
    assert result.hold is False


def test_archive_alone_is_flagged_but_not_held() -> None:
    result = screen(
        ScreenInput(
            sender_address=None, subject=None, text="", attachments=[AttachmentInfo("a.zip")]
        )
    )
    assert result.flags == [RiskFlag.RISKY_ATTACHMENT]
    assert result.hold is False


def test_forwarded_original_sender_is_screened_too() -> None:
    result = screen(
        ScreenInput(
            sender_address="ops@meridian-exports.example",
            subject="Fwd: invoice",
            text="see below",
            known_domains=KNOWN,
            own_domains=["meridian-exports.example"],
            original_sender_address="billing@rheinchemie.de",
        )
    )
    assert result.flags == [RiskFlag.LOOKALIKE_DOMAIN]


def test_own_mailbox_domain_is_never_a_lookalike() -> None:
    result = screen(
        ScreenInput(
            sender_address="ops@rhein-chemie.com",
            subject=None,
            text="",
            known_domains=KNOWN,
            own_domains=["rhein-chemie.com"],
        )
    )
    assert result.hits == ()
