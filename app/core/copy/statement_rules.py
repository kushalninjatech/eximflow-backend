"""#266 statement column rules per bank account."""

from __future__ import annotations

from typing import Final

STATEMENT_RULES: Final[dict[str, str]] = {
    "statement_rule_invalid": "This column rule can't be used: {reason}",
    "reason_amount_and_pair": (
        "name either one amount column or a credit and a debit column, not both"
    ),
    "reason_amount_or_pair": "name one amount column, or both a credit and a debit column",
    "reason_same_column": "the credit and the debit column must be different columns",
    "reason_bad_json": "the rule field isn't a valid column rule ({detail})",
    "reason_no_rule": "this account has no column rule saved; send one to test",
    "statement_rule_columns": "The file has no column named {columns}.",
    "statement_rule_file": "This file can't be read with the column rule: {detail}",
    "rule_saved_summary": "Statement column rule of {label} saved",
    "rule_removed_summary": "Statement column rule of {label} removed",
    "rule_unreadable": "The saved column rule of this account can't be read; save it again.",
}


# Wrapped for localisation (#799): later modules import the wrapped objects.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
