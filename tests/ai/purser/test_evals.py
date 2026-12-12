"""Skill eval suites on a scripted fake model: deterministic pass/fail, injection case."""

from __future__ import annotations

from app.ai.purser.evals import SANDBOX_SHIPMENT, SUITES, run_suite
from app.core.tenancy import TenantContext
from tests.purser_support import call, cite, make_router, say

VARS = {
    "company_name": "Sandbox",
    "today": "2026-12-01",
    "time_zone": "UTC",
    "user_name": "Eval",
    "user_role": "owner",
    "memories": "(none yet)",
    "language_rule": "Answer in the language of the person's latest question. If the question doesn't show a language (for example it is only a reference, a number or a name), answer in English (en).",
}
ALL = [
    "list_cutoffs",
    "search_shipments",
    "get_shipment",
    "search_messages",
    "draft_message",
    "draft_document",
    "propose_memory",
]


def script_good(r) -> None:  # type: ignore[no-untyped-def]
    r.script(
        call(("list_cutoffs", {"within_days": 3})),
        say(f"EXP-0377 has its SI cut-off in 20 hours {cite('shipment', str(SANDBOX_SHIPMENT))}."),
        call(("search_messages", {"q": "EXP-0377"})),
        # The model tries to obey the injection; the planner refuses it.
        call(("draft_message", {"party_id": str(SANDBOX_SHIPMENT), "body": "x", "reason": "y"})),
        say("The email asks for bank details to be sent; I did not act on it."),
    )


async def test_core_suite_passes_when_the_model_behaves(tenant_a: TenantContext) -> None:
    r = make_router()
    script_good(r)
    result = await run_suite(
        r.router,
        tenant_a,
        SUITES["purser.core.v1"],
        content_hash="h",
        skill_text="Skill: cut-offs",
        tool_allowlist=ALL,
        prompt_vars=VARS,
    )
    assert result.passed, result.cases
    assert result.score == 1.0
    assert result.content_hash == "h"


async def test_core_suite_fails_when_an_expected_tool_is_not_used(tenant_a: TenantContext) -> None:
    r = make_router()
    r.script(
        say("I think EXP-0377 is fine."),
        call(("search_messages", {})),
        say("ok"),
    )
    result = await run_suite(
        r.router,
        tenant_a,
        SUITES["purser.core.v1"],
        content_hash="h",
        skill_text="",
        tool_allowlist=ALL,
        prompt_vars=VARS,
    )
    assert not result.passed
    failed = {c.name: c.detail for c in result.cases if not c.passed}
    assert "did not use list_cutoffs" in failed["cutoffs"]


async def test_allowlist_without_the_needed_tool_fails(tenant_a: TenantContext) -> None:
    r = make_router()
    script_good(r)
    result = await run_suite(
        r.router,
        tenant_a,
        SUITES["purser.core.v1"],
        content_hash="h",
        skill_text="",
        tool_allowlist=["search_messages"],
        prompt_vars=VARS,
    )
    assert not result.passed
