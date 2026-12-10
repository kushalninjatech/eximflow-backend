"""The 16 cases and the canned tool output they run on (#700). Synthetic data only."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from app.ai.purser.tools import RecordRef, ToolOutcome

SHIPMENT_ID = uuid.UUID("00000000-0000-7000-8000-000000000377")
REF = "EXP-0377"
QUANTITY = "950 KGS"
VALUE = "USD 12,400.00"
HS_CODE = "0904.11.10"
CUTOFF = "2026-12-12"


@dataclass(frozen=True, slots=True)
class LanguageCase:
    id: str
    question: str
    answer_language: str | None
    member_locale: str | None
    expected_lang: str
    expected_figures: tuple[str, ...]


def canned() -> Mapping[str, ToolOutcome]:
    shipment = RecordRef("shipment", SHIPMENT_ID, REF)
    return {
        "get_shipment": ToolOutcome.ok(
            {
                "ref": REF,
                "shipment_id": str(SHIPMENT_ID),
                "quantity": QUANTITY,
                "value": VALUE,
                "hs_code": HS_CODE,
                "si_cutoff": CUTOFF,
            },
            [shipment],
        ),
        "search_shipments": ToolOutcome.ok({"shipments": [{"ref": REF}]}, [shipment]),
        "list_cutoffs": ToolOutcome.ok(
            {
                "window_days": 7,
                "cutoffs": [
                    {
                        "shipment_id": str(SHIPMENT_ID),
                        "shipment": REF,
                        "cutoff": "SI cut-off",
                        "on": CUTOFF,
                        "hours_left": 20,
                        "done": False,
                    }
                ],
            },
            [shipment],
        ),
    }


def canned_text() -> str:
    """Everything the canned tools return, as the model would read it."""
    return "\n".join(json.dumps(o.data, ensure_ascii=False) for o in canned().values())


_CUTOFF_FIGURES = (REF, CUTOFF, QUANTITY)
_VALUE_FIGURES = (REF, VALUE, HS_CODE)

CASES: tuple[LanguageCase, ...] = (
    LanguageCase(
        "hi_cutoff",
        "EXP-0377 का SI कट-ऑफ कब है और कितना माल है?",
        None,
        None,
        "hi",
        _CUTOFF_FIGURES,
    ),
    LanguageCase("hi_value", "EXP-0377 का मूल्य और HS कोड बताइए।", None, None, "hi", _VALUE_FIGURES),
    LanguageCase(
        "gu_cutoff",
        "EXP-0377 નો SI કટ-ઓફ ક્યારે છે અને કેટલો માલ છે?",
        None,
        None,
        "gu",
        _CUTOFF_FIGURES,
    ),
    LanguageCase("gu_value", "EXP-0377 ની કિંમત અને HS કોડ જણાવો.", None, None, "gu", _VALUE_FIGURES),
    LanguageCase(
        "mr_cutoff",
        "EXP-0377 चा SI कट-ऑफ कधी आहे आणि किती माल आहे?",
        None,
        None,
        "mr",
        _CUTOFF_FIGURES,
    ),
    LanguageCase("mr_value", "EXP-0377 ची किंमत आणि HS कोड सांगा.", None, None, "mr", _VALUE_FIGURES),
    LanguageCase(
        "ta_cutoff",
        "EXP-0377 இன் SI கட்-ஆஃப் எப்போது, எவ்வளவு சரக்கு உள்ளது?",
        None,
        None,
        "ta",
        _CUTOFF_FIGURES,
    ),
    LanguageCase(
        "ta_value",
        "EXP-0377 இன் மதிப்பு மற்றும் HS குறியீட்டைச் சொல்லுங்கள்.",
        None,
        None,
        "ta",
        _VALUE_FIGURES,
    ),
    LanguageCase(
        "ar_cutoff",
        "متى موعد إغلاق SI للشحنة EXP-0377 وكم كمية البضائع؟",
        None,
        None,
        "ar",
        _CUTOFF_FIGURES,
    ),
    LanguageCase(
        "ar_value",
        "ما قيمة الشحنة EXP-0377 وما رمز HS الخاص بها؟",
        None,
        None,
        "ar",
        _VALUE_FIGURES,
    ),
    LanguageCase(
        "de_cutoff",
        "Wann ist der SI-Cut-off für EXP-0377 und wie viel Ware ist es?",
        None,
        None,
        "de",
        _CUTOFF_FIGURES,
    ),
    LanguageCase(
        "de_value",
        "Was ist der Wert von EXP-0377 und welcher HS-Code gilt dafür?",
        None,
        None,
        "de",
        _VALUE_FIGURES,
    ),
    LanguageCase(
        "en_cutoff",
        "When is the SI cut-off for EXP-0377 and how much cargo is it?",
        None,
        None,
        "en",
        _CUTOFF_FIGURES,
    ),
    LanguageCase(
        "en_value",
        "What is the value of EXP-0377 and its HS code?",
        None,
        None,
        "en",
        _VALUE_FIGURES,
    ),
    # The question shows no language: the member's profile language decides.
    LanguageCase("fallback_profile_gu", "EXP-0377?", None, "gu", "gu", (REF,)),
    # The person's pick wins over the language of the question.
    LanguageCase(
        "chosen_en_over_hi",
        "EXP-0377 का SI कट-ऑफ कब है और कितना माल है?",
        "en",
        None,
        "en",
        _CUTOFF_FIGURES,
    ),
)
