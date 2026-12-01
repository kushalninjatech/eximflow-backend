from __future__ import annotations

import pytest

from app.db.rls import tenant_rls_sql


def test_forces_rls_with_a_null_safe_predicate() -> None:
    sql = tenant_rls_sql("shipments")
    assert "ALTER TABLE shipments FORCE ROW LEVEL SECURITY" in sql
    assert any("NULLIF(current_setting('app.tenant_id', true), '')::uuid" in s for s in sql)


def test_rejects_unsafe_table_names() -> None:
    with pytest.raises(ValueError, match="unsafe"):
        tenant_rls_sql("shipments; DROP TABLE x")
