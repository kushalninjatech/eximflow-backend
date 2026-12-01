"""Re-encrypt bank details in one tenant (ADR 0067): encrypts values written before field encryption
existed and re-wraps values under the active key after a key rotation. Idempotent."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.db.field_encryption import SENSITIVE_FIELD_KEYS, get_field_cipher, is_sensitive_field
from app.models.company import BANK_SECRET_COLUMNS, CompanyBankAccount
from app.models.document import CanonicalField, DocumentField, FieldCorrection, FieldEvidence
from app.models.party_bank import PartyBankAccount

_COLUMNS: dict[type[Any], tuple[str, ...]] = {
    DocumentField: ("value_text", "normalized"),
    FieldCorrection: ("previous_value", "new_value", "previous_normalized", "new_normalized"),
    FieldEvidence: ("quote",),
    CompanyBankAccount: (*BANK_SECRET_COLUMNS, "ad_code"),
    PartyBankAccount: BANK_SECRET_COLUMNS,
}


async def _sensitive_keys(session: AsyncSession) -> list[str]:
    keys = set((await session.execute(select(CanonicalField.key))).scalars())
    return sorted({k for k in keys if is_sensitive_field(k)} | SENSITIVE_FIELD_KEYS)


async def reencrypt_tenant(session: AsyncSession, *, batch: int = 500) -> int:
    """Rewrite every sensitive value of the session's tenant (RLS scopes it). Returns rows touched."""
    keys = await _sensitive_keys(session)
    cipher = get_field_cipher()  # noqa: F841 - fail before touching rows when keys are missing
    touched = 0
    statements = (
        select(DocumentField).where(DocumentField.field_key.in_(keys)),
        select(FieldCorrection).where(FieldCorrection.field_key.in_(keys)),
        select(FieldEvidence)
        .join(DocumentField, DocumentField.id == FieldEvidence.document_field_id)
        .where(DocumentField.field_key.in_(keys)),
        select(CompanyBankAccount),
        select(PartyBankAccount),
    )
    for stmt in statements:
        result = await session.stream_scalars(stmt.execution_options(yield_per=batch))
        async for row in result:
            for column in _COLUMNS[type(row)]:
                if getattr(row, column) is not None:
                    flag_modified(row, column)
            touched += 1
            if touched % batch == 0:
                await session.flush()
    await session.flush()
    return touched
