"""Deterministic language detection: only confident English skips the translation reader."""

from __future__ import annotations

import pytest

from app.services.intake.language import detect_language


@pytest.mark.parametrize(
    "text",
    [
        "Dear team, please find attached the BL draft for container CSQU3054383.",
        "Could you share the current status of EXP-0418? Our warehouse needs the ETA.",
        "We will send the revised BL draft by 6 pm today.",
        "PO attached",
        "Noted, thanks",
    ],
)
def test_english_is_confident(text: str) -> None:
    guess = detect_language(text)
    assert guess.confident_english
    assert guess.language == "en"


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("نرجو إرسال عرض سعر لكمية 20 طن من الكمون", "ar"),
        ("कृपया 20 टन जीरा का भाव भेजें", "hi"),
        ("请报价二十吨丙酮", "zh"),
        ("Пожалуйста, пришлите предложение", "ru"),
        ("견적서를 보내주세요", "ko"),
    ],
)
def test_non_latin_scripts_are_named_and_translated(text: str, language: str) -> None:
    guess = detect_language(text)
    assert guess.language == language
    assert not guess.confident_english


@pytest.mark.parametrize(
    "text",
    [
        "Bhai 25 MT jeera chahiye, rate bhejo jaldi, payment LC hoga.",
        "Sir container ka status kya hai? Kab tak port pahunchega?",
        "Haan ji, BL draft aaj shaam 6 baje tak bhej denge.",
    ],
)
def test_hinglish_goes_to_translation(text: str) -> None:
    guess = detect_language(text)
    assert guess.language == "hi"
    assert not guess.confident_english


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Estimado cliente, por favor envíe la factura de la carga con el pedido", "es"),
        ("Bonjour, veuillez nous envoyer la facture pour la commande et merci", "fr"),
        ("Bitte senden Sie uns die Rechnung für die Bestellung, danke", "de"),
    ],
)
def test_european_markers(text: str, language: str) -> None:
    guess = detect_language(text)
    assert guess.language == language
    assert not guess.confident_english


def test_empty_and_numeric_text_need_no_translation() -> None:
    assert detect_language("").confident_english
    assert detect_language("12345 67890").confident_english


def test_latin_text_without_markers_is_uncertain() -> None:
    guess = detect_language("Vessel cargo container shipment invoice packing weights dimensions")
    assert not guess.confident_english
    assert guess.reason == "uncertain"
