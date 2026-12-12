"""Encryption at rest (ADR 0067): the ORM events on the models whose columns are encrypted.

Moved from `app/models/__init__.py` by #799; imported by its discovery loop like every model module.
"""

from __future__ import annotations

from app.db.field_encryption import EncryptedColumns, register
from app.db.field_encryption import install as _install_field_encryption
from app.models.accounting import AccountingConnection

# Bank details on document fields are encrypted at rest (ADR 0067): ORM events on these models.
_install_field_encryption()


# Accounting connections (#323).
def _encrypt_accounting_credentials() -> None:
    """The provider tokens (or connected-account id) are encrypted at rest on every row
    (ADR 0067, ADR 0395)."""
    register(
        AccountingConnection,
        EncryptedColumns(
            "accounting_connections", ("credentials_ref",), (), lambda _row, _conn: True
        ),
    )


_encrypt_accounting_credentials()
