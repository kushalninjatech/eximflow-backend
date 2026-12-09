"""India (IN): export policy and incentive rates per ITC-HS tariff item (ADR 0084).

Export policy. FTP 2023 para 2.01(a): "Exports and Imports shall be 'Free' except when regulated
by way of 'Prohibition', 'Restriction' or 'Exclusive trading through State Trading Enterprises
(STEs)' as laid down in [ITC(HS)]" (DGFT, Foreign Trade Policy chapter 2, retrieved 2026-12-01).
The regulated entries of ITC(HS) Schedule 2 are not loaded yet, so `rules_complete` is False and
the product screen asks the person to confirm the policy of their code.
TODO(verify): load ITC(HS) 2022 Schedule 2 (Export Policy) regulated entries with their dates.

RoDTEP rates. A verified sample of Appendix 4R "RoDTEP Schedule for DTA Exports w.e.f. 10.10.2024"
(DGFT Notification No. 32 dated 30.09.2024): rate as % of FOB, cap in INR per unit of quantity
(UQC). Only the lines of the reference sample (`app/seed/reference/tariff_lines.csv`) are here.
TODO(verify): DGFT re-aligned the schedule with the Customs Tariff from 01.05.2025 (Notification
No. 10/2025-26 dated 26.05.2025) and from 01.05.2026 (Notification No. 15 dated 30.04.2026). Their
lists of changed items, read 2026-12-09, touch only the three rice lines of this sample: 10063010,
10063020 and 10063090 are "Omitted" from 01.05.2025 and replaced by 10063011/12/19 and
10063091/92/99 at 0.9%; the other 32 lines are not listed in either. A customs broker signs off;
the full schedule is not loaded.
TODO(verify): Notification No. 60/2025-26 dated 23.02.2026 limited RoDTEP "with immediate effect"
to 50% of the notified rates and value caps; its corrigendum of 24.02.2026 (S.O. 1124(E)) kept
ITC-HS chapters 01 to 24 at the full rate. Notification No. 66/2025-26 dated 23.03.2026, as read
with its corrigendum of the same date, restored the rates and caps applicable on 22.02.2026 "with
effect from March 23, 2026", so the limit runs 23.02.2026 to 22.03.2026 (texts read 2026-12-09; a
customs broker signs off).
TODO(verify): Notification No. 74/2025-26 dated 31.03.2026 continues the rates "as applicable on
March 31, 2026" (the restored rates) but its "Effect" paragraph says "in force as on 01.03.2026",
inside the 50% window; a customs broker confirms which applies from 01.04.2026. Until then the
full rates from 01.04.2026 outside chapters 1-24 are shown unverified (a factor-1 adjustment), so
costing asks for a confirmation; 23.03.2026 to 31.03.2026 stays verified (Notification 66 as
corrected).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.packs.tariff import ExportPolicy, IncentiveRate, RateAdjustment, TariffData

FTP_2_01 = "https://content.dgft.gov.in/Website/Chapter_2_Revised_FTP_v1.2.2.pdf"
APPENDIX_4R_2024 = "https://content.dgft.gov.in/Website/Appendix+4R+wef+10th+October+2024.pdf"
# DGFT has no published copy of Notification 60 found; this is the APEDA (Department of Commerce)
# mirror of the DGFT PDF.
NOTIFICATION_60_2025 = (
    "https://apeda.gov.in/sites/default/files/dgft_notifications/Notification_60.pdf"
)
CORRIGENDUM_60_2025 = "https://egazette.gov.in/WriteReadData/2026/270629.pdf"
NOTIFICATION_66_2025 = (
    "https://content.dgft.gov.in/Website/dgftprod/1ffbd2bf-78ce-4d6e-8a59-5c0d16fdb1d0/"
    "Notification%2066%20English_0001.pdf"
)
# The corrigendum to Notification 66 (page 2), APEDA mirror; no DGFT copy found.
CORRIGENDUM_66_2025 = (
    "https://apeda.gov.in/sites/default/files/dgft_notifications/Notification_66.pdf"
)
NOTIFICATION_10_2025_CHANGES = (
    "https://content.dgft.gov.in/Website/dgftprod/a56241f4-bcf6-4bc4-99c1-70051f7c19eb/"
    "Changes%20in%20Tariff%20Items%20under%20RoDTEP%20Schedule%204R%20and%204RE%20consequent%20to"
    "%20the%20amendment%20of%20the%20First%20Schedule%20to%20the%20Customs%20Tariff%20Act.pdf"
)
NOTIFICATION_15_2026_CHANGES = (
    "https://content.dgft.gov.in/Changes+to+be+made+in+Appendix+4R+and+Appendix+4RE.pdf"
)
NOTIFICATION_74_2025 = (
    "https://apeda.gov.in/sites/default/files/dgft_notifications/Notification_74.pdf"
)
_FROM = date(2024, 10, 10)

# (tariff item, rate % of FOB, cap INR per unit or None, cap unit) from Appendix 4R (10.10.2024).
_RODTEP_4R_2024: tuple[tuple[str, str, str | None, str], ...] = (
    ("03061720", "3", "42", "KGM"),
    ("08013210", "2.4", "8.5", "KGM"),
    ("08013220", "2.4", "8.5", "KGM"),
    ("09024020", "1.4", None, "KGM"),
    ("09041130", "0.9", None, "KGM"),
    ("09041140", "0.9", None, "KGM"),
    ("09083120", "1", None, "KGM"),
    ("09093129", "1", None, "KGM"),
    ("09093200", "1", None, "KGM"),
    ("09103020", "1", None, "KGM"),
    ("09103030", "1", None, "KGM"),
    ("10063010", "0.9", None, "KGM"),
    ("10063020", "0.9", None, "KGM"),
    ("10063090", "0.9", None, "KGM"),
    ("29023000", "0.7", None, "KGM"),
    ("29051100", "0.7", None, "KGM"),
    ("29051220", "0.7", None, "KGM"),
    ("29141100", "0.7", None, "KGM"),
    ("29141200", "0.7", None, "KGM"),
    ("29152100", "0.8", None, "KGM"),
    ("30049099", "0.7", None, "KGM"),
    ("39011010", "1.5", "1", "KGM"),
    ("39011020", "1.5", "1", "KGM"),
    ("39021000", "1.4", None, "KGM"),
    ("40111010", "1.3", None, "C62"),
    ("42033000", "1.1", None, "KGM"),
    ("52084290", "3.5", "8.5", "MTK"),
    ("64039990", "1.2", None, "PR"),
    ("68022390", "1.7", "1", "KGM"),
    ("69072100", "0.9", None, "MTK"),
    ("73181600", "0.9", None, "KGM"),
    ("84133090", "0.9", None, "C62"),
    ("84818090", "0.9", None, "KGM"),
    ("87089900", "0.5", None, "KGM"),
    ("94036000", "0.7", None, "C62"),
)


# Rice items "Omitted" from Appendix 4R w.e.f. 01.05.2025 (Notification No. 10/2025-26) and the
# items that replace them at the same rate.
_OMITTED_2025 = frozenset({"10063010", "10063020", "10063090"})
_RENUMBERED_FROM = date(2025, 5, 1)
_RODTEP_4R_2025: tuple[tuple[str, str, str | None, str], ...] = tuple(
    (code, "0.9", None, "KGM")
    for code in ("10063011", "10063012", "10063019", "10063091", "10063092", "10063099")
)


def _rodtep(code: str, rate: str, cap: str | None, unit: str) -> IncentiveRate:
    return IncentiveRate(
        programme="RODTEP",
        prefix=code,
        rate_pct=Decimal(rate),
        valid_from=_FROM,
        valid_to=_RENUMBERED_FROM - timedelta(days=1) if code in _OMITTED_2025 else None,
        cap_amount=Decimal(cap) if cap is not None else None,
        cap_currency="INR" if cap is not None else None,
        cap_unit=unit if cap is not None else None,
        source=APPENDIX_4R_2024,
    )


def _rodtep_2025(code: str, rate: str, cap: str | None, unit: str) -> IncentiveRate:
    return IncentiveRate(
        programme="RODTEP",
        prefix=code,
        rate_pct=Decimal(rate),
        valid_from=_RENUMBERED_FROM,
        cap_amount=Decimal(cap) if cap is not None else None,
        cap_currency="INR" if cap is not None else None,
        cap_unit=unit if cap is not None else None,
        source=NOTIFICATION_10_2025_CHANGES,
    )


DATA = TariffData(
    country="IN",
    policy_default=ExportPolicy.FREE,
    policy_default_basis=(
        "FTP 2023 para 2.01(a): exports are free unless ITC(HS) Schedule 2 prohibits, restricts "
        f"or channels them through a State Trading Enterprise ({FTP_2_01})."
    ),
    policy_rules=(),
    rules_complete=False,
    rates=(
        *(_rodtep(*row) for row in _RODTEP_4R_2024),
        *(_rodtep_2025(*row) for row in _RODTEP_4R_2025),
    ),
    adjustments=(
        RateAdjustment(
            programme="RODTEP",
            factor=Decimal("0.5"),
            valid_from=date(2026, 2, 23),
            valid_to=date(2026, 3, 22),
            excluded_chapters=frozenset(range(1, 25)),
            note="Limited to 50% of the notified rate and cap from 23.02.2026 to 22.03.2026 (DGFT "
            "Notification 60/2025-26 and its corrigendum S.O. 1124(E), restored by Notification "
            "66/2025-26 as corrected).",
            # Primary: the gazetted corrigendum (S.O. 1124(E)); Notification 66 (DGFT copy) is in
            # DATA.sources; Notification 60 itself only on the APEDA mirror.
            source=CORRIGENDUM_60_2025,
            verified=False,
        ),
        RateAdjustment(
            programme="RODTEP",
            factor=Decimal(1),
            valid_from=date(2026, 4, 1),
            excluded_chapters=frozenset(range(1, 25)),
            note="Full notified rate and cap from 01.04.2026, awaiting confirmation: Notification "
            '74/2025-26 says both "as applicable on March 31, 2026" and "in force as on '
            '01.03.2026" (when the 50% limit applied).',
            source=NOTIFICATION_74_2025,
            verified=False,
        ),
    ),
    notes=(
        "Rates are a % of the FOB value; a cap limits the amount per unit of quantity.",
        "Export policy: confirm restricted, prohibited and STE items in ITC(HS) Schedule 2.",
    ),
    sources=(
        FTP_2_01,
        APPENDIX_4R_2024,
        NOTIFICATION_10_2025_CHANGES,
        NOTIFICATION_15_2026_CHANGES,
        NOTIFICATION_60_2025,
        CORRIGENDUM_60_2025,
        NOTIFICATION_66_2025,
        CORRIGENDUM_66_2025,
        NOTIFICATION_74_2025,
    ),
)
