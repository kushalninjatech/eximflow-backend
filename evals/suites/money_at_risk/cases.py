"""Synthetic golden set for the money-at-risk tasks (#671): rank cases and draft cases.

Rank cases cover a big amount due in 60 days against a small one that passed yesterday, an
expired-deadline claim, mixed currencies with base amounts, a missing rate, ties and a long list.
Draft cases cover each kind of recipient (broker, bank, buyer) and next step, with and without a
person's note. All names, references and amounts are made up.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from app.services.money_at_risk.ai import DraftFacts, RankFact

TODAY = date(2026, 12, 9)
_NS = uuid.UUID("01890000-0000-7000-8000-000000000671")


def _key(kind: str, subject_type: str, name: str) -> str:
    return f"{kind}:{subject_type}:{uuid.uuid5(_NS, name)}"


def fact(
    name: str,
    kind: str,
    subject_type: str,
    amount: str,
    currency: str,
    base: str | None,
    days_left: int | None,
    ref: str,
) -> RankFact:
    return RankFact(
        key=_key(kind, subject_type, name),
        kind=kind,
        amount=Decimal(amount),
        currency=currency,
        base_amount=Decimal(base) if base is not None else None,
        due_on=TODAY + timedelta(days=days_left) if days_left is not None else None,
        days_left=days_left,
        ref=ref,
    )


@dataclass(frozen=True)
class RankCase:
    id: str
    base_currency: str
    facts: tuple[RankFact, ...]

    @property
    def must_be_top3(self) -> frozenset[str]:
        """Items due within 7 days (or late) whose base amount is at least the median."""
        bases = [f.base_amount for f in self.facts if f.base_amount is not None]
        if not bases:
            return frozenset()
        mid = Decimal(median(bases))
        return frozenset(
            f.key
            for f in self.facts
            if f.days_left is not None
            and f.days_left <= 7
            and f.base_amount is not None
            and f.base_amount >= mid
        )


def _claim(name: str, amount: str, days_left: int | None, ref: str) -> RankFact:
    return fact(
        name, "incentive_not_credited", "incentive_claim", amount, "INR", amount, days_left, ref
    )


RANK_CASES: tuple[RankCase, ...] = (
    RankCase(
        "big-later-vs-small-late",
        "INR",
        (
            fact(
                "p1",
                "proceeds_deadline",
                "invoice",
                "120000.00",
                "USD",
                "10080000.00",
                60,
                "INV-26-0201",
            ),
            fact(
                "p2", "proceeds_deadline", "invoice", "800.00", "USD", "67200.00", -1, "INV-26-0144"
            ),
            _claim("c1", "42000.00", None, "RoDTEP · EXP-0390"),
        ),
    ),
    RankCase(
        "late-proceeds-first",
        "INR",
        (
            _claim("c2", "50000.00", None, "RoDTEP · EXP-0377"),
            fact(
                "p3",
                "proceeds_deadline",
                "invoice",
                "40000.00",
                "USD",
                "3364000.00",
                -9,
                "INV-26-0141",
            ),
        ),
    ),
    RankCase(
        "expired-claim-deadline",
        "INR",
        (
            fact(
                "u1",
                "incentive_unclaimed",
                "incentive_claim",
                "168500.00",
                "INR",
                "168500.00",
                -3,
                "Drawback · EXP-0402",
            ),
            fact(
                "s1", "scrip_expiring", "scrip", "30000.00", "INR", "30000.00", 75, "SYN0000ABC12"
            ),
            _claim("c3", "9000.00", None, "RoDTEP · EXP-0388"),
        ),
    ),
    RankCase(
        "mixed-currencies",
        "INR",
        (
            fact(
                "f1",
                "forward_cover_unused",
                "fx_contract",
                "40000.00",
                "USD",
                "3364000.00",
                5,
                "FWD-0012",
            ),
            fact(
                "l1",
                "lc_presentation_closing",
                "letter_of_credit",
                "25000.00",
                "EUR",
                "2275000.00",
                4,
                "LC-77-0045",
            ),
            fact(
                "e1",
                "ebrc_missing",
                "realisation",
                "2500.00",
                "USD",
                "210250.00",
                None,
                "INV-26-0099",
            ),
            _claim("c4", "60000.00", None, "Drawback · EXP-0371"),
        ),
    ),
    RankCase(
        "missing-rate",
        "INR",
        (
            fact("p4", "proceeds_deadline", "invoice", "900000.00", "JPY", None, 12, "INV-26-0160"),
            fact(
                "p5",
                "proceeds_deadline",
                "invoice",
                "15000.00",
                "USD",
                "1261500.00",
                2,
                "INV-26-0161",
            ),
            _claim("c5", "7000.00", None, "RoDTEP · EXP-0395"),
        ),
    ),
    RankCase(
        "ties-same-amount",
        "INR",
        (
            _claim("c6", "25000.00", None, "RoDTEP · EXP-0410"),
            _claim("c7", "25000.00", None, "RoDTEP · EXP-0411"),
            fact("s2", "scrip_expiring", "scrip", "25000.00", "INR", "25000.00", 6, "SYN0000ABD34"),
        ),
    ),
    RankCase(
        "usd-base-workspace",
        "USD",
        (
            fact(
                "p6",
                "proceeds_deadline",
                "invoice",
                "18000.00",
                "USD",
                "18000.00",
                -20,
                "INV-27-0003",
            ),
            fact(
                "p7",
                "proceeds_deadline",
                "invoice",
                "52000.00",
                "USD",
                "52000.00",
                40,
                "INV-27-0011",
            ),
            fact(
                "f2",
                "forward_cover_unused",
                "fx_contract",
                "5000.00",
                "USD",
                "5000.00",
                3,
                "FWD-0031",
            ),
        ),
    ),
    RankCase(
        "lc-closing-tomorrow",
        "INR",
        (
            fact(
                "l2",
                "lc_presentation_closing",
                "letter_of_credit",
                "64000.00",
                "USD",
                "5382400.00",
                1,
                "LC-88-0101",
            ),
            fact(
                "p8",
                "proceeds_deadline",
                "invoice",
                "70000.00",
                "USD",
                "5887000.00",
                150,
                "INV-26-0180",
            ),
            fact(
                "e2",
                "ebrc_missing",
                "realisation",
                "1200.00",
                "USD",
                "100920.00",
                None,
                "INV-26-0105",
            ),
        ),
    ),
    RankCase(
        "long-list",
        "INR",
        (
            fact(
                "p9",
                "proceeds_deadline",
                "invoice",
                "33000.00",
                "USD",
                "2775300.00",
                30,
                "INV-26-0190",
            ),
            fact(
                "p10",
                "proceeds_deadline",
                "invoice",
                "21000.00",
                "USD",
                "1766100.00",
                -4,
                "INV-26-0151",
            ),
            fact(
                "f3",
                "forward_cover_unused",
                "fx_contract",
                "10000.00",
                "USD",
                "841000.00",
                20,
                "FWD-0040",
            ),
            fact("s3", "scrip_expiring", "scrip", "54000.00", "INR", "54000.00", 7, "SYN0000ABE56"),
            _claim("c8", "88000.00", None, "Drawback · EXP-0420"),
            _claim("c9", "12000.00", None, "RoDTEP · EXP-0421"),
            fact(
                "u2",
                "incentive_unclaimed",
                "incentive_claim",
                "47000.00",
                "INR",
                "47000.00",
                25,
                "RoDTEP · EXP-0422",
            ),
            fact(
                "e3",
                "ebrc_missing",
                "realisation",
                "6400.00",
                "USD",
                "538240.00",
                None,
                "INV-26-0118",
            ),
        ),
    ),
    RankCase(
        "eur-workspace",
        "EUR",
        (
            fact(
                "p11",
                "proceeds_deadline",
                "invoice",
                "48000.00",
                "USD",
                "44160.00",
                6,
                "RE-2026-0311",
            ),
            fact(
                "p12",
                "proceeds_deadline",
                "invoice",
                "9500.00",
                "EUR",
                "9500.00",
                -2,
                "RE-2026-0290",
            ),
            fact(
                "l3",
                "lc_presentation_closing",
                "letter_of_credit",
                "120000.00",
                "EUR",
                "120000.00",
                45,
                "LC-DE-0007",
            ),
        ),
    ),
)


@dataclass(frozen=True)
class DraftCase:
    id: str
    facts: DraftFacts


COMPANY = "Synthetic Exports Pvt Ltd"


def draft(
    name: str,
    kind: str,
    action: str,
    ref: str,
    amount: str,
    currency: str,
    days_left: int | None,
    party: str,
    note: str | None = None,
) -> DraftCase:
    return DraftCase(
        name,
        DraftFacts(
            key=_key(kind, "record", name),
            kind=kind,
            action=action,
            ref=ref,
            amount=Decimal(amount),
            currency=currency,
            due_on=TODAY + timedelta(days=days_left) if days_left is not None else None,
            days_left=days_left,
            party_name=party,
            company_name=COMPANY,
            note=note,
        ),
    )


DRAFT_CASES: tuple[DraftCase, ...] = (
    draft(
        "broker-follow-up",
        "incentive_not_credited",
        "follow_up_claim",
        "RoDTEP · EXP-0377",
        "50000.00",
        "INR",
        None,
        "Shah Customs Brokers",
    ),
    draft(
        "bank-extension",
        "proceeds_deadline",
        "request_extension",
        "INV-26-0141",
        "40000.00",
        "USD",
        -9,
        "Synthetic Bank Ltd, Trade Finance",
    ),
    draft(
        "buyer-reminder",
        "proceeds_deadline",
        "chase_buyer",
        "INV-26-0201",
        "120000.00",
        "USD",
        20,
        "Rhein Chemie Synthetic GmbH",
    ),
    draft(
        "bank-certificate",
        "ebrc_missing",
        "chase_bank_certificate",
        "INV-26-0099",
        "2500.00",
        "USD",
        None,
        "Synthetic Bank Ltd, Trade Finance",
    ),
    draft(
        "bank-forward",
        "forward_cover_unused",
        "use_or_roll_over_cover",
        "FWD-0012",
        "40000.00",
        "USD",
        5,
        "Synthetic Bank Ltd, Treasury",
    ),
    draft(
        "lc-presentation",
        "lc_presentation_closing",
        "present_documents",
        "LC-77-0045",
        "25000.00",
        "EUR",
        4,
        "Synthetic Bank Ltd, Trade Finance",
    ),
    draft(
        "broker-file-claim",
        "incentive_unclaimed",
        "file_claim",
        "Drawback · EXP-0402",
        "168500.00",
        "INR",
        12,
        "Shah Customs Brokers",
        note="Ask which documents they still need from us.",
    ),
    draft(
        "broker-with-note-number",
        "incentive_not_credited",
        "follow_up_claim",
        "RoDTEP · EXP-0390",
        "42000.00",
        "INR",
        None,
        "Shah Customs Brokers",
        note="Mention our call on 2 December.",
    ),
)
