"""Value sets for workspace setup (phase C0 close-out, ADRs 0119-0120).

Pure data; the stored ones are mirrored by CHECK constraints in migration 0061 (ADR 0006).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class TaxIdStatus(StrEnum):
    """How far a party's tax id could be checked by its country pack (ADR 0119 §1)."""

    # The pack's validator passed, including a check digit from a published algorithm.
    VERIFIED = "verified"
    # The pack's validator passed, but the scheme has no published check digit (format only) or
    # only an unofficial one; an unofficial check-digit mismatch is a warning, never a block.
    FORMAT_CHECKED = "format_checked"
    # Nothing could check it: an untyped id (`TAX`/`OTHER`), or a country without a pack that
    # knows its tax ids. Kept as written.
    UNVERIFIED = "unverified"
    # Fails its pack's validator. New writes are refused (422); ids stored before validation
    # existed, or before a pack got stricter, are flagged with this status, never rejected.
    INVALID = "invalid"


class TaxIdCheck(StrEnum):
    """What the party's country pack can check for this kind of id."""

    CHECK_DIGIT = "check_digit"  # published check-digit algorithm
    UNOFFICIAL_CHECK_DIGIT = "unofficial_check_digit"  # widely used, unpublished
    FORMAT = "format"  # shape only, no public check digit
    NONE = "none"  # no rule: untyped, or no pack for the country


# Untyped tax ids: kept as written (imports type what the pack recognises, ADR 0037).
UNTYPED_TAX_IDS: Final = frozenset({"TAX", "OTHER"})


class OnboardingStep(StrEnum):
    """The onboarding wizard's steps, in order (ONB-01..06; ONB-07 is the summary)."""

    COMPANY = "company"
    REGISTRATIONS = "registrations"
    BANK = "bank"
    TEAM = "team"
    DATA_IMPORT = "data_import"
    CHANNELS = "channels"
    TRADE_LANES = "trade_lanes"


ONBOARDING_ORDER: Final[tuple[OnboardingStep, ...]] = tuple(OnboardingStep)
# Steps a workspace cannot skip: documents can't be generated without the company's details.
REQUIRED_ONBOARDING_STEPS: Final = frozenset({OnboardingStep.COMPANY})


class OnboardingMark(StrEnum):
    """What a person recorded for a step (stored)."""

    COMPLETED = "completed"
    SKIPPED = "skipped"


class OnboardingState(StrEnum):
    """A step's state as the API shows it (computed)."""

    DONE = "done"  # the step's data exists, or a person completed a step that has no data
    SKIPPED = "skipped"
    PENDING = "pending"


class ScreeningStatus(StrEnum):
    """A workspace's sign-up screening state (ADR 0120). Stored on `tenants`."""

    CLEAR = "clear"
    # The workspace's jurisdiction is on the list (or matches a listed region) and someone must
    # look at it. The workspace keeps working; nothing is deleted.
    REVIEW = "review"
    # A person reviewed the match on `screening_jurisdiction` and cleared it: re-screens don't flag
    # that jurisdiction again (a different one still flags).
    CLEARED = "cleared"


class ScreeningAction(StrEnum):
    """What the dated list says to do for a jurisdiction."""

    REFUSE = "refuse"
    REVIEW = "review"


class ScreeningDecision(StrEnum):
    """What screening did (stored in `signup_screenings`)."""

    REFUSED = "refused"
    REVIEW = "review"


class ScreeningSource(StrEnum):
    """Where the screened jurisdiction came from."""

    SIGNUP = "signup"  # provisioning (sign-up, seed, dev workspaces)
    AUTH_WEBHOOK = "auth_webhook"  # the auth provider's organization webhook
    PROFILE = "profile"  # the company profile (country, registered address)
    RESCREEN = "rescreen"  # the daily re-screen of existing workspaces


class SeedProfile(StrEnum):
    """What a development workspace starts with (`POST /dev/workspaces`)."""

    EMPTY = "empty"
    DEMO = "demo"
