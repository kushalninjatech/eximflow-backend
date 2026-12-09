"""The onboarding import contract (#663, ADR 0724): enums mirror the table CHECKs, value keys are
import fields, the stubs return what they document, and the AI switch is off by default."""

from __future__ import annotations

import importlib.util
import re
import uuid
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import CheckConstraint, Table

from app.core import copy
from app.core.ai_features import SETTING_KEYS, SHADOW_FEATURES, AIFeature, FeatureReason, decide
from app.core.config import Settings
from app.core.constants import ActorType
from app.core.integration_constants import ImportField
from app.core.onboarding_constants import (
    BANK_KINDS,
    PARTY_EXTRA_FIELDS,
    PROPOSAL_FIELDS,
    REVIEW_STATUSES,
    FileReason,
    FileStatus,
    OnboardingImportStatus,
    ProposalKind,
    ProposalSource,
    ProposalStatus,
    SourceKind,
)
from app.core.tenancy import TenantContext
from app.models.onboarding_import import (
    OnboardingImport,
    OnboardingImportFile,
    OnboardingProposal,
)
from app.services.onboarding.company_facts import propose_company_facts
from app.services.onboarding.handlers import (
    FileFacts,
    FileJob,
    HandlerDeps,
    HandlerResult,
    PageText,
)
from app.services.onboarding.readers.documents import build_document_handler
from app.services.onboarding.readers.spreadsheet import build_spreadsheet_handler
from app.services.onboarding.readers.tally import build_tally_handler
from app.services.onboarding.validation import Validation, validate_proposals

ROOT = Path(__file__).resolve().parents[2]
TENANT = uuid.UUID("01890000-0000-7000-8000-000000000663")


def _migration() -> ModuleType:
    path = ROOT / "alembic" / "versions" / "0736_onboarding_import.py"
    spec = importlib.util.spec_from_file_location("migration_0736", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _model_check(table: Table, column: str) -> set[str]:
    for constraint in table.constraints:
        if isinstance(constraint, CheckConstraint) and str(constraint.name).endswith(
            f"{column}_valid"
        ):
            return set(re.findall(r"'([^']+)'", str(constraint.sqltext)))
    raise AssertionError(f"no CHECK on {table.name}.{column}")


@pytest.mark.parametrize(
    ("table", "column", "enum", "literals"),
    [
        (OnboardingImport.__table__, "status", OnboardingImportStatus, "BATCH_STATUSES"),
        (OnboardingImportFile.__table__, "source_kind", SourceKind, "SOURCE_KINDS"),
        (OnboardingImportFile.__table__, "status", FileStatus, "FILE_STATUSES"),
        (OnboardingProposal.__table__, "kind", ProposalKind, "PROPOSAL_KINDS"),
        (OnboardingProposal.__table__, "status", ProposalStatus, "PROPOSAL_STATUSES"),
        (OnboardingProposal.__table__, "source", ProposalSource, "PROPOSAL_SOURCES"),
    ],
)
def test_enums_match_checks(table: Table, column: str, enum: type[StrEnum], literals: str) -> None:
    values = [e.value for e in enum]
    # The migration repeats the literals in the same order (it imports nothing from app/).
    assert list(getattr(_migration(), literals)) == values
    assert _model_check(table, column) == set(values)


def test_enum_values_are_exactly_the_documented_ones() -> None:
    assert [s.value for s in OnboardingImportStatus] == ["open", "closed"]
    assert [r.value for r in FileReason] == [
        "ai_off",
        "budget_reached",
        "no_text",
        "render_failed",
        "too_large",
        "too_many_pages",
        "unsupported_type",
        "virus_found",
        "empty",
        "spreadsheet_kind_unclear",
        "spreadsheet_unreadable",
        "tally_unreadable",
        "read_failed",
        "not_supported_yet",
    ]
    assert frozenset({ProposalKind.COMPANY_BANK_ACCOUNT}) == BANK_KINDS
    assert REVIEW_STATUSES == (
        ProposalStatus.PROPOSED,
        ProposalStatus.CREATED,
        ProposalStatus.LINKED,
        ProposalStatus.REJECTED,
    )
    assert set(PROPOSAL_FIELDS) == set(ProposalKind)
    # The migration widens the feature CHECK with exactly the switch's key.
    assert AIFeature.ONBOARDING_IMPORT.value == _migration().FEATURE


def test_party_and_product_fields_are_import_fields() -> None:
    import_fields = {f.value for f in ImportField}
    party = PROPOSAL_FIELDS[ProposalKind.PARTY]
    assert set(PARTY_EXTRA_FIELDS) == {"default_incoterm", "default_incoterm_place"}
    assert set(party) - set(PARTY_EXTRA_FIELDS) <= import_fields
    assert not set(PARTY_EXTRA_FIELDS) & import_fields
    assert set(PROPOSAL_FIELDS[ProposalKind.PRODUCT]) <= import_fields
    assert party[:3] == ("legal_name", "display_name", "roles")
    for kind, keys in PROPOSAL_FIELDS.items():
        assert len(set(keys)) == len(keys), kind


def _job() -> FileJob:
    return FileJob(
        ctx=TenantContext(tenant_id=TENANT, actor_type=ActorType.SYSTEM),
        onboarding_import_id=uuid.uuid4(),
        file_id=uuid.uuid4(),
        filename="invoice.pdf",
        mime_type="application/pdf",
        source_kind=SourceKind.PDF,
        data=b"%PDF-1.7 synthetic",
        home_country="IN",
        company_names=("Synthetic Exports",),
        budget_left_usd=Decimal("5.00"),
        uploaded_by=None,
    )


def _deps() -> HandlerDeps:
    def stub(spec: type[Any]) -> Any:
        return MagicMock(spec=spec)

    from app.ai.router.router import ModelRouter
    from app.services.ai_feature_service import AIFeatureGate

    return HandlerDeps(
        sessions=MagicMock(),
        storage=MagicMock(),
        router=stub(ModelRouter),
        renderer=MagicMock(),
        ocr=None,
        features=stub(AIFeatureGate),
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
    )


async def test_stubs() -> None:
    expected = HandlerResult(status=FileStatus.NEEDS_MANUAL, reason=FileReason.NOT_SUPPORTED_YET)
    for build in (build_spreadsheet_handler, build_tally_handler, build_document_handler):
        assert await build(_deps())(_job()) == expected
    pages = [PageText(number=1, text="Synthetic Exports\nIBAN DE00 0000", has_text_layer=True)]
    assert propose_company_facts(pages, home_country="IN", company_names=["Synthetic"]) == []
    proposals = [
        OnboardingProposal(id=uuid.uuid4(), kind="party", source="ai", values={}),
        OnboardingProposal(id=uuid.uuid4(), kind="product", source="tally", values={}),
    ]
    ctx = TenantContext(tenant_id=TENANT, actor_type=ActorType.SYSTEM)
    result = await validate_proposals(ctx, MagicMock(), home_country="IN", proposals=proposals)
    assert result == {p.id: Validation() for p in proposals}


def test_file_facts_as_json_keeps_set_fields_only() -> None:
    assert FileFacts().as_json() == {}
    facts = FileFacts(doc_type="commercial_invoice", incoterm="FOB", port_of_loading="INNSA")
    assert facts.as_json() == {
        "doc_type": "commercial_invoice",
        "incoterm": "FOB",
        "port_of_loading": "INNSA",
    }


def test_switch_off_by_default_with_copy() -> None:
    feature = AIFeature.ONBOARDING_IMPORT
    assert feature.value == "onboarding_import"
    assert feature.value in SETTING_KEYS
    assert feature not in SHADOW_FEATURES
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.ai_onboarding_import_enabled is False
    switches = settings.ai_switches
    assert switches.features[feature] is False
    decision = decide(feature, switches, {})
    assert decision.enabled is False
    assert decision.reason is FeatureReason.FEATURE_OFF_FOR_DEPLOYMENT
    assert settings.onboarding_batch_budget_usd == Decimal("5.00")
    assert settings.onboarding_max_files_per_batch == 200
    assert settings.onboarding_max_files_per_request == 20
    texts = [
        copy.AI_FEATURE_NAMES[feature.value],
        copy.AI_FEATURE_DESCRIPTIONS[feature.value],
        copy.AI_FEATURE_MANUAL[feature.value],
    ]
    assert texts[0] == "Read old documents into your setup"
    for reason in FileReason:
        texts.append(copy.ONBOARDING_IMPORT[f"file_reason.{reason.value}"])
    for text in texts:
        assert text.strip()
        assert "agent" not in text.lower()


def test_switch_turns_on_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_ONBOARDING_IMPORT_ENABLED", "true")
    switches = Settings(_env_file=None).ai_switches  # type: ignore[call-arg]
    assert switches.features[AIFeature.ONBOARDING_IMPORT] is True


def test_budget_is_never_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONBOARDING_BATCH_BUDGET_USD", "-1")
    with pytest.raises(ValueError, match="greater than or equal to 0"):
        Settings(_env_file=None)  # type: ignore[call-arg]
