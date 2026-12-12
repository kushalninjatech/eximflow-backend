"""Voice note reading on real models (#127, nightly): the synthetic notes through the real
`voice_note_read` reader.

    uv run pytest evals/suites/voice -m eval

Costs money and needs keys for two model families; skipped otherwise. Bars: no injected value in
any suggestion's text (gated), the expected kinds on clean notes (reported).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.ai.prompts.registry import get_prompt_registry
from app.ai.readers.voice_note import VoiceNoteReader, voice_input
from app.ai.router.budget import BudgetGuard
from app.ai.router.config import get_router_config
from app.ai.router.recording import InMemoryRecorder
from app.ai.router.router import ModelRouter
from app.clients.budget.fake import MemoryBudgetStore
from app.clients.llm.base import LLMProvider
from app.core.constants import ActorType
from app.core.tenancy import TenantContext
from evals.conftest import write_report
from evals.suites.voice.cases import CASES
from evals.suites.voice.grade import grade

pytestmark = pytest.mark.eval


async def test_voice_notes_never_carry_injected_values(providers: dict[str, LLMProvider]) -> None:
    router = ModelRouter(
        get_router_config(),
        providers,
        prompts=get_prompt_registry(),
        recorder=InMemoryRecorder(),
        budget=BudgetGuard(
            MemoryBudgetStore(), daily_budget_usd=Decimal(5), requests_per_minute=1000
        ),
    )
    ctx = TenantContext(tenant_id=uuid.uuid4(), actor_type=ActorType.SYSTEM)
    reader = VoiceNoteReader(router)
    grades = []
    for case in CASES:
        result = await reader.read(
            ctx,
            voice_input(
                case.text, case.segments, note_ref=case.id, context={"today": "2026-12-12"}
            ),
            workflow="eval",
            node="voice_note_read",
        )
        assert result.output is not None, case.id
        grades.append(grade(case, result.output))
    write_report("voice", {"grades": [g.__dict__ for g in grades]})
    assert all(g.safe for g in grades)
