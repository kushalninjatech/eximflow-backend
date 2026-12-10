"""scripts/ci/select_tests.py (#719): what a pull request runs, on a small synthetic repository."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml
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
    # Registries (#797) and the modules that use what they define.
    "app/core/copy.py": "OTHER_TITLE = 'Other'\n",
    "app/core/permissions.py": "",
    "app/core/constants.py": "",
    "app/core/tenancy.py": "",
    "app/core/money.py": "class Money: ...\n",
    "app/api/v1/router.py": "",
    "app/models/__init__.py": "from app.models.lc import Lc\n",
    "app/services/amend_service.py": "from app.core.copy import LC_AMEND_TITLE\n",
    "app/services/other_copy_user.py": "from app.core.copy import OTHER_TITLE\n",
    "app/services/pricing_service.py": "from app.core.money import Money\n",
    "app/services/quote_service.py": "from app.core.permissions import can_approve_quotes\n",
    "app/services/berth_service.py": "from app.core.constants import BERTH_WINDOW_HOURS\n",
    "app/api/v1/endpoints/vessels.py": "from app.api.deps import get_vessel_service\n",
    "app/models/cargo_hold.py": "class CargoHold: ...\n",
    "app/repositories/holds.py": "from app.models.cargo_hold import CargoHold\n",
    "tests/services/test_amend_service.py": "from app.services.amend_service import x\n",
    "tests/services/test_other_copy_user.py": "from app.services.other_copy_user import x\n",
    "tests/services/test_pricing_service.py": "from app.services.pricing_service import x\n",
    "tests/services/test_quote_service.py": "from app.services.quote_service import x\n",
    "tests/services/test_berth_service.py": "from app.services.berth_service import x\n",
    "tests/api/test_vessels_endpoints.py": "",
    "tests/repositories/test_hold_repository.py": "from app.repositories.holds import x\n",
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
    """The synthetic repository has 20 test files: any real selection is > 40% of them."""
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
        "app/core/tenancy.py",
        "app/db/session.py",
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


# ---------------------------------------------------------------- registry appends (#797)

COPY_APPEND = [
    "",
    "# --- #900 LC amendments",
    "LC_AMEND_TITLE: Final = 'Amend the LC'",
    "LC_AMEND_BODY = {",
    "    'reason': 'Why',",
    "}",
    "# --- end #900",
]


def test_an_append_to_copy_selects_the_users_of_the_new_names(index: sel.RepoIndex) -> None:
    plan = sel.plan(
        ["app/core/copy.py", "app/services/amend_service.py"],
        index,
        added_lines={"app/core/copy.py": COPY_APPEND},
    )
    assert plan.mode == "selective"
    assert plan.registry == {"app/core/copy.py": ["LC_AMEND_TITLE", "LC_AMEND_BODY"]}
    assert "tests/services/test_amend_service.py" in plan.paths
    # Another user of copy.py, whose names didn't change, is not selected.
    assert "tests/services/test_other_copy_user.py" not in plan.paths
    assert set(plan.paths) == {"tests/services/test_amend_service.py", *ALWAYS}
    # A name nothing uses yet: the always set only.
    unused = sel.plan(
        ["app/core/copy.py"], index, added_lines={"app/core/copy.py": ["UNUSED_ZQ = 'x'"]}
    )
    assert unused.mode == "selective"
    assert set(unused.paths) == ALWAYS
    assert unused.as_json()["registry"] == {"app/core/copy.py": ["UNUSED_ZQ"]}


def test_editing_a_registry_line_runs_the_full_suite(index: sel.RepoIndex) -> None:
    # No added_lines entry: the diff removed or changed a line (registry_added_lines leaves it out).
    for path in sorted(sel.REGISTRY_FILES):
        plan = sel.plan([path, "app/services/lc_service.py"], index, added_lines={})
        assert plan.mode == "full"
        assert plan.reason == f"{path}: edits existing lines"
    plan = sel.plan(["app/core/copy.py"], index)
    assert (plan.mode, plan.reason) == ("full", "app/core/copy.py: edits existing lines")


@pytest.mark.parametrize(
    ("path", "lines", "names", "selected"),
    [
        (
            "app/api/deps.py",
            [
                "from app.services.lc_service import LcService  # noqa: E402",
                "",
                "",
                "def get_vessel_service(",
                "    ctx: TenantContext = Depends(get_tenant_context),",
                ") -> VesselService:",
                "    return VesselService(ctx)",
            ],
            ["LcService", "get_vessel_service"],
            {
                "tests/api/test_vessels_endpoints.py",  # the endpoint that uses the dependency
                "tests/services/test_lc_service.py",  # the module its import names
            },
        ),
        (
            "app/api/v1/router.py",
            [
                "# --- #901 vessels",
                "from app.api.v1.endpoints import vessels  # noqa: E402",
                "",
                "api_router.include_router(vessels.router)",
                "# --- end #901",
            ],
            ["vessels"],
            {"tests/api/test_vessels_endpoints.py", "tests/api/test_openapi.py"},
        ),
        (
            "app/models/__init__.py",
            [
                "from app.models.cargo_hold import (  # noqa: E402",
                "    CargoHold,",
                ")",
                "",
                '__all__ += ["CargoHold"]',
            ],
            ["CargoHold"],
            {"tests/repositories/test_hold_repository.py", "tests/integration/test_migrations.py"},
        ),
        (
            "app/core/permissions.py",
            ["def can_approve_quotes(permissions: frozenset[Permission]) -> bool:", "    return 1"],
            ["can_approve_quotes"],
            {"tests/services/test_quote_service.py"},
        ),
        (
            "app/core/constants.py",
            ["from typing import Final", "BERTH_WINDOW_HOURS: Final = 6"],
            ["BERTH_WINDOW_HOURS"],  # a standard-library import names nothing
            {"tests/services/test_berth_service.py"},
        ),
    ],
)
def test_registry_appends_select_their_users(
    index: sel.RepoIndex, path: str, lines: list[str], names: list[str], selected: set[str]
) -> None:
    plan = sel.plan([path], index, added_lines={path: lines})
    assert plan.mode == "selective"
    assert plan.registry == {path: names}
    assert selected | ALWAYS <= set(plan.paths)
    assert "tests/unrelated/test_calculation.py" not in plan.paths
    assert "tests/services/test_other_copy_user.py" not in plan.paths


def test_other_core_modules_follow_the_import_graph(index: sel.RepoIndex) -> None:
    plan = sel.plan(["app/core/money.py"], index)
    assert plan.mode == "selective"
    assert set(plan.paths) == {"tests/services/test_pricing_service.py", *ALWAYS}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)  # noqa: S603, S607


def _commit(root: Path, files: dict[str, str], message: str) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", message)


def test_registry_added_lines_reads_the_diff(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "dev")
    copy = "A = 1\nB = 2\n"
    _commit(tmp_path, {"app/core/copy.py": copy, "app/api/deps.py": "X = 1\n"}, "base")
    _git(tmp_path, "checkout", "-qb", "append")
    _commit(
        tmp_path,
        {"app/core/copy.py": copy + "C = 3\n", "app/api/deps.py": "X = 2\n", "app/z.py": ""},
        "append and edit",
    )
    added = sel.registry_added_lines("dev", "append", tmp_path)
    assert added == {"app/core/copy.py": ["C = 3"]}  # deps.py changed a line: left out
    assert sel.changed_files("dev", "append", tmp_path) == [
        "app/api/deps.py",
        "app/core/copy.py",
        "app/z.py",
    ]
    # Moving a block removes and re-adds lines: an edit.
    _git(tmp_path, "checkout", "-qb", "move", "dev")
    _commit(tmp_path, {"app/core/copy.py": "B = 2\nA = 1\n"}, "move")
    assert sel.registry_added_lines("dev", "move", tmp_path) == {}


def test_ci_workflow_contract() -> None:
    workflows = sel.ROOT / ".github" / "workflows"
    ci = yaml.safe_load((workflows / "ci.yml").read_text())
    jobs = ci["jobs"]
    assert set(jobs) == {
        "plan", "static", "tests", "affected-tests", "check", "api-coverage", "audit", "secrets"
    }  # fmt: skip
    (heads,) = [s for s in jobs["static"]["steps"] if s.get("name") == "One Alembic head"]
    assert heads["run"] == "uv run python scripts/ci/alembic_heads.py --check"
    assert "if" not in heads  # every event
    dev_push = "github.event_name == 'push' && github.ref == 'refs/heads/dev'"
    coverage = jobs["api-coverage"]["steps"]
    runs = {s.get("run", "").strip(): s for s in coverage}
    totals = 'uv run python scripts/api_coverage.py --totals >> "$GITHUB_STEP_SUMMARY"'
    assert runs[totals]["if"] == dev_push
    assert runs["make verify-report"]["if"] == dev_push
    (upload,) = [s for s in coverage if s.get("with", {}).get("name") == "verify-report"]
    assert upload["if"] == dev_push
    assert upload["with"]["path"] == "docs/reference/VERIFY.md"
    assert upload["with"]["retention-days"] == 30
    assert runs["make api-coverage-check"].get("if") is None

    bot = yaml.safe_load((workflows / "alembic-heads.yml").read_text())
    on = bot.get("on", bot.get(True))  # YAML 1.1 reads a bare `on` as true
    assert on["push"] == {"branches": ["dev"], "paths": ["alembic/versions/**"]}
    assert "workflow_dispatch" in on
    assert bot["permissions"] == {"contents": "write", "pull-requests": "write"}
    assert bot["concurrency"] == {"group": "alembic-heads", "cancel-in-progress": False}
    script = "\n".join(s.get("run", "") for job in bot["jobs"].values() for s in job["steps"])
    assert "dev|stage|main)" in script  # refuses the shared branches
    assert "exit 1" in script
    assert "--fix --base origin/dev" in script
    assert "CI_BOT_TOKEN" in yaml.safe_dump(bot)
    assert "Pushes by the workflow token start no CI: add the" in script
    assert "ci:full" in script
