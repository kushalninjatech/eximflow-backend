"""Notification preferences: defaults, and the channels a member wants for a kind (SH-07)."""

from __future__ import annotations

from app.core.record_constants import EMAIL_BY_DEFAULT, PUSH_BY_DEFAULT, NotificationKind
from app.models.notification import NotificationPreference


def default_channels(kind: NotificationKind) -> tuple[bool, bool]:
    return True, kind in EMAIL_BY_DEFAULT


def channels_for(pref: NotificationPreference | None, kind: NotificationKind) -> tuple[bool, bool]:
    """(in_app, email) for this member and kind; unset kinds use the defaults."""
    in_app, email = default_channels(kind)
    if pref is None:
        return in_app, email
    chosen = pref.channels.get(kind.value)
    if not isinstance(chosen, dict):
        return in_app, email
    return bool(chosen.get("in_app", in_app)), bool(chosen.get("email", email))


# --- #98 web push (ADR 0432)
def push_enabled(pref: NotificationPreference | None, kind: NotificationKind) -> bool:
    """Whether this member wants a browser push for `kind`; unset kinds use the defaults."""
    default = kind in PUSH_BY_DEFAULT
    if pref is None:
        return default
    chosen = pref.channels.get(kind.value)
    if not isinstance(chosen, dict):
        return default
    value = chosen.get("push")
    return value if isinstance(value, bool) else default


# --- end #98
