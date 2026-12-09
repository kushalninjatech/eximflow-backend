"""scripts/ci/select_tests.py (#719): what a pull request runs, on a small synthetic repository."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.ci import select_tests as sel

# Doc names are built from parts: this file must not name a real doc (a test naming a doc runs
# for a pull request that changes it).
HANDOFF = "docs/HAND" + "OFF.md"
FILES = {
    "app/__init__.py": "",
    "app/main.py": "from app.api import deps\n",
    "app/api/deps.py": "from app.services.lc_service import LcService\n",
    "app/api/v1/endpoints/shipments.py": "from app.services import shipment_service\n",
    "app/services/lc_service.py": "from app.repositories.lc import LcRepository\n",
    "app/services/shipment_service.py": "from ..repositories import shipments\n",
    "app/repositories/lc.py": "",
    "app/repositories/shipments.py": "",
    "app/packs/ae/tax.py": "",
    "app/packs/ae/rates.yaml": "",
    "app/models/lc.py": "",
    "tests/conftest.py": "from app.main import create_app\n",
    "tests/lc_support.py": "from app.repositories.lc import LcRepository\n",
    "tests/services/test_lc_service.py": "from app.services.lc_service import LcService\n",
    "tests/services/test_uses_support.py": "from tests.lc_support import x\n",
    "tests/integration/lc/test_presentations_api.py": "",
    "tests/integration/lc/test_migration_0498.py": "",
    "tests/integration/test_migrations.py": "",
    "tests/integration/test_rls_all_tables.py": "",
    "tests/api/test_shipments_endpoints.py": "",
    "tests/api/test_openapi.py": "from tests.openapi_spec import openapi_spec\n",
    "tests/packs/test_ae_tax.py": "",
    "tests/packs/test_de_tax.py": "",
    "tests/scripts/test_plan.py": "",
    "tests/docs/test_handoff.py": f"TEXT = (ROOT / '{HANDOFF}').read_text()\n",
    "tests/unrelated/test_calculation.py": "",
}


@pytest.fixture(scope="module")
def index(tmp_path_factory: pytest.TempPathFactory) -> sel.RepoIndex:
    root: Path = tmp_path_factory.mktemp("repo")
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return sel.RepoIndex.build(root)


ALWAYS = {"tests/scripts/test_plan.py", "tests/integration/test_rls_all_tables.py"}


@pytest.fixture(autouse=True)
def whole_repo_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """The synthetic repository has 13 test files: any real selection is > 40% of them."""
    monkeypatch.setattr(sel, "FULL_SHARE", 1.0)


def test_a_service_change_selects_its_importers_its_domain_and_the_always_set(
    index: sel.RepoIndex,
) -> None:
    plan = sel.plan(["app/services/lc_service.py"], index)
    assert plan.mode == "selective"
    assert set(plan.paths) == {
        "tests/services/test_lc_service.py",  # imports it
        "tests/integration/lc/test_presentations_api.py",  # the lc folder
        *ALWAYS,
    }
    # The migration round trip in the lc folder runs only for alembic/ or app/models/ changes;
    # "lc" doesn't match "calculation".
    assert plan.shards == 1


def test_imports_are_followed_through_modules_and_relative_imports(index: sel.RepoIndex) -> None:
    plan = sel.plan(["app/repositories/lc.py"], index)
    # lc_service imports the repository; tests/lc_support too, and a test imports the support.
    assert {"tests/services/test_lc_service.py", "tests/services/test_uses_support.py"} <= set(
        plan.paths
    )
    plan = sel.plan(["app/repositories/shipments.py"], index)
    # shipment_service imports it relatively; the endpoint that imports the service brings its
    # domain's API tests.
    assert "tests/api/test_shipments_endpoints.py" in plan.paths


def test_an_api_change_runs_the_openapi_contract_tests(index: sel.RepoIndex) -> None:
    plan = sel.plan(["app/api/v1/endpoints/shipments.py"], index)
    assert {"tests/api/test_shipments_endpoints.py", "tests/api/test_openapi.py"} <= set(plan.paths)


def test_a_migration_adds_every_migration_round_trip(index: sel.RepoIndex) -> None:
    plan = sel.plan(["alembic/versions/0700_x.py", "app/models/lc.py"], index)
    assert {
        "tests/integration/lc/test_migration_0498.py",
        "tests/integration/test_migrations.py",
    } <= set(plan.paths)
    assert "migrations" in plan.reason


def test_a_changed_migration_test_runs_even_without_a_migration(index: sel.RepoIndex) -> None:
    plan = sel.plan(["tests/integration/lc/test_migration_0498.py"], index)
    assert "tests/integration/lc/test_migration_0498.py" in plan.paths
    assert "tests/integration/test_migrations.py" not in plan.paths


def test_a_pack_change_runs_that_packs_tests_only(index: sel.RepoIndex) -> None:
    plan = sel.plan(["app/packs/ae/rates.yaml"], index)
    assert "tests/packs/test_ae_tax.py" in plan.paths
    assert "tests/packs/test_de_tax.py" not in plan.paths


@pytest.mark.parametrize(
    "path",
    [
        "app/core/config.py",
        "app/db/session.py",
        "app/api/deps.py",
        "app/main.py",
        "tests/conftest.py",
        "tests/integration/lc/conftest.py",
        "pyproject.toml",
        "uv.lock",
        "alembic/env.py",
        "tests/sharding.py",
        ".github/workflows/ci.yml",
    ],
)
def test_shared_foundations_run_the_full_suite(index: sel.RepoIndex, path: str) -> None:
    plan = sel.plan([path, "app/services/lc_service.py"], index)
    assert plan.mode == "full"
    assert path in plan.reason


def test_the_label_forces_the_full_suite(index: sel.RepoIndex) -> None:
    assert sel.plan(["docs/" + "zq.md"], index, labels=["ci:full"]).mode == "full"


def test_a_large_selection_becomes_the_full_suite(
    index: sel.RepoIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sel, "FULL_SHARE", 0.1)
    plan = sel.plan(["app/services/lc_service.py"], index)
    assert plan.mode == "full"
    assert "selection is" in plan.reason


def test_docs_only_runs_nothing_unless_a_test_reads_the_file(index: sel.RepoIndex) -> None:
    # Names split so that this file doesn't name them (a test naming a doc runs for it).
    assert sel.plan(["docs/agents/" + "notes_zq.md", "guide_zq" + ".md"], index).mode == "none"
    plan = sel.plan([HANDOFF], index)
    assert plan.mode == "selective"
    assert "tests/docs/test_handoff.py" in plan.paths
    assert sel.plan([], index).mode == "none"


def test_markdown_inside_app_is_not_docs(index: sel.RepoIndex) -> None:
    assert sel.plan(["app/ai/prompts/reader.md"], index).mode == "selective"


def test_shards_follow_the_measured_seconds(index: sel.RepoIndex) -> None:
    small = {t: 1.0 for t in index.tests}
    heavy = {**small, "tests/services/test_lc_service.py": 3 * sel.SHARD_BUDGET_S}
    plan = sel.plan(["app/services/lc_service.py"], index, durations=heavy)
    assert plan.shards == 4  # 3 budgets plus a few seconds
    assert sel.plan(["app/services/lc_service.py"], index, durations=small).shards == 1
    huge = {**small, "tests/services/test_lc_service.py": 100 * sel.SHARD_BUDGET_S}
    assert sel.plan(["app/services/lc_service.py"], index, durations=huge).shards == sel.MAX_SHARDS


def test_module_names_and_domains() -> None:
    assert sel.module_of("app/services/__init__.py") == "app.services"
    assert sel.module_of("connectors/tally-bridge/src/eximflow_tally_bridge/x.py") == (
        "eximflow_tally_bridge.x"
    )
    assert sel.module_of("docs/" + "zq.md") is None
    assert sel.domain_tokens("app/clients/carriers/fake.py") == {"carriers"}
    assert sel.domain_tokens("app/services/export_controls/rules.py") == {"export_controls"}
    assert sel.matches_domain("tests/integration/export_controls/test_checks.py", "export_controls")
    assert sel.matches_domain("tests/api/test_shipment_split.py", "shipments")
    assert not sel.matches_domain("tests/unrelated/test_calculation.py", "lc")


def test_github_output(tmp_path: Path) -> None:
    out = tmp_path / "out"
    unread = "docs/no-test-reads" + "-this.md"  # split: this file must not name it
    assert sel.main(["--files", unread, "--github-output", str(out)]) == 0
    lines = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert lines["mode"] == "none"
    assert lines["shards"] == "[]"
