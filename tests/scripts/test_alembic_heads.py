"""scripts/ci/alembic_heads.py (#797): one Alembic head, and re-chaining a branch's new migration
onto the base's head, on throwaway git repositories with fake migration files."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from scripts.ci import alembic_heads as ah

GIT_USER = ("-c", "user.name=t", "-c", "user.email=t@example.com")


def migration(rev: str, down: str | None, slug: str = "x") -> str:
    down_value = f'"{down}"' if down else "None"
    return f'''"""{slug}

Revision ID: {rev}
Revises: {down or ""}
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "{rev}"
down_revision: str | None = {down_value}
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass
'''


def git(root: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", *GIT_USER, *args],  # noqa: S607
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / "alembic" / "versions" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def commit(root: Path, files: dict[str, str], message: str = "c") -> None:
    write(root, files)
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """dev: 0700 -> 0705. The branch `t` forks at 0705; then dev gains 0792 on top of 0705."""
    git(tmp_path, "init", "-q", "-b", "dev")
    commit(
        tmp_path,
        {
            "__init__.py": "",
            "0700_first.py": migration("0700", None),
            "0705_second.py": migration("0705", "0700"),
        },
    )
    git(tmp_path, "checkout", "-qb", "t")
    git(tmp_path, "checkout", "-q", "dev")
    commit(tmp_path, {"0792_held_tracking_polls.py": migration("0792", "0705")}, "dev moves on")
    git(tmp_path, "checkout", "-q", "t")
    return tmp_path


def run(root: Path, *args: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = ah.main([*args, "--root", str(root)])
    return code, capsys.readouterr().out


def test_check_passes_with_one_head(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(repo, "--check", capsys=capsys)
    assert code == 0
    assert "0705 (0705_second.py)" in out


def test_check_fails_with_two_heads_and_prints_both_and_the_fix(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(repo, {"0792_held_tracking_polls.py": migration("0792", "0705")})
    write(repo, {"0745_x.py": migration("0745", "0705")})
    code, out = run(repo, "--check", capsys=capsys)
    assert code == 1
    assert "two heads: 0745 (0745_x.py), 0792 (0792_held_tracking_polls.py)" in out
    assert ah.FIX_HINT in out
    assert "make heads-fix" in out


def test_fix_rechains_the_branch_root_onto_the_base_head(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, {"0745_x.py": migration("0745", "0705")}, "ticket migration")
    code, out = run(repo, "--fix", "--base", "dev", capsys=capsys)
    assert code == 0
    assert "re-chained 0745: 0705 -> 0792" in out
    text = (repo / "alembic/versions/0745_x.py").read_text()
    assert 'down_revision: str | None = "0792"' in text
    assert "\nRevises: 0792\n" in text
    assert "0705" not in text
    # After merging dev the branch has one head.
    git(repo, "commit", "-qam", "re-chain")
    git(repo, "merge", "-q", "--no-edit", "dev")
    assert run(repo, "--check", capsys=capsys)[0] == 0


def test_fix_is_idempotent(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit(repo, {"0745_x.py": migration("0745", "0705")}, "ticket migration")
    assert run(repo, "--fix", "--base", "dev", capsys=capsys)[0] == 0
    once = (repo / "alembic/versions/0745_x.py").read_text()
    code, out = run(repo, "--fix", "--base", "dev", capsys=capsys)
    assert code == 0
    assert "nothing to do" in out
    assert (repo / "alembic/versions/0745_x.py").read_text() == once


def test_fix_rechains_only_the_root_of_a_chain(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(
        repo,
        {"0745_a.py": migration("0745", "0705"), "0746_b.py": migration("0746", "0745")},
        "two chained migrations",
    )
    code, out = run(repo, "--fix", "--base", "dev", capsys=capsys)
    assert code == 0
    assert "re-chained 0745: 0705 -> 0792" in out
    assert 'down_revision: str | None = "0745"' in (repo / "alembic/versions/0746_b.py").read_text()


def test_fix_does_nothing_without_a_split(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # The branch only edits a docstring of an existing migration.
    before = (repo / "alembic/versions/0705_second.py").read_text()
    commit(repo, {"0705_second.py": before.replace('"""x', '"""x, better words')}, "docstring")
    code, out = run(repo, "--fix", "--base", "dev", capsys=capsys)
    assert code == 0
    assert "nothing to do" in out
    assert git(repo, "status", "--porcelain") == ""


def test_fix_never_edits_a_base_file(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # The branch edits 0705 (which exists on dev) and leaves an uncommitted 0794 on 0705: two
    # heads against dev's 0792, but neither file is a migration the branch added, so nothing is
    # re-chained and a person decides.
    edited = migration("0705", "0700", slug="edited on the branch")
    commit(repo, {"0705_second.py": edited, "0701_notes.py": ""}, "edit a base migration")
    write(repo, {"0794_wt.py": migration("0794", "0705")})
    code, out = run(repo, "--fix", "--base", "dev", capsys=capsys)
    assert code == 2
    assert "0 migration roots" in out
    assert (repo / "alembic/versions/0705_second.py").read_text() == edited
    assert (
        'down_revision: str | None = "0705"' in (repo / "alembic/versions/0794_wt.py").read_text()
    )


def test_fix_refuses_a_split_base(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(repo, "checkout", "-q", "dev")
    commit(repo, {"0793_other.py": migration("0793", "0705")}, "dev splits")
    git(repo, "checkout", "-q", "t")
    commit(repo, {"0745_x.py": migration("0745", "0705")}, "ticket migration")
    code, out = run(repo, "--fix", "--base", "dev", capsys=capsys)
    assert code == 2
    assert "dev itself has 2 heads" in out
    assert 'down_revision: str | None = "0705"' in (repo / "alembic/versions/0745_x.py").read_text()


def test_fix_refuses_two_new_roots(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit(
        repo,
        {"0745_a.py": migration("0745", "0705"), "0746_b.py": migration("0746", "0705")},
        "two roots",
    )
    code, out = run(repo, "--fix", "--base", "dev", capsys=capsys)
    assert code == 2
    assert "2 migration roots" in out
    assert "0745 (0745_a.py), 0746 (0746_b.py)" in out


def test_parse_reads_the_real_migrations() -> None:
    root = Path(__file__).resolve().parents[2]
    found = ah.working_tree(root)
    assert len(found) > 100
    assert len(ah.heads(found)) == 1
    assert ah.parse("revision = 'a'\ndown_revision = ('b', 'c')\n", "f").parents == ("b", "c")  # type: ignore[union-attr]
    assert ah.parse("x = 1\n", "f") is None
