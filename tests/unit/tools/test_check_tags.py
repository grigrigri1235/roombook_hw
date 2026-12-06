"""tools/check_tags.py against throwaway git repos (never the real one)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("check_tags", Path(__file__).resolve().parents[3] / "tools" / "check_tags.py")
assert SPEC and SPEC.loader
ct = importlib.util.module_from_spec(SPEC)
sys.modules["check_tags"] = ct
SPEC.loader.exec_module(ct)

MAP = """# Packages
| role | branch | tag |
|---|---|---|
| spec | waitlist | waitlist-ready |
| open-1 | `pkg-two` | `pkg-two-ready` |
| open-2 | pkg-three | pkg-three-ready |
| baseline | main | v0.0-baseline |
| pre-join | main | v0.9-pre-join |
| joined | main | v1.0.0 |

## Merge order
1. spec
2. open-1
3. open-2

## Expected clashes
- config/plugins.txt
"""


def git(repo: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args]
    return subprocess.run(cmd, cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def commit(repo: Path, name: str, text: str = "x") -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-m", f"add {name}")


def tag(repo: Path, name: str, msg: str = "why this point matters") -> None:
    git(repo, "tag", "-a", name, "-m", msg)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """baseline -> 3 package branches -> pre-join (adds PACKAGES.md) -> 3 --no-ff merges -> joined."""
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    commit(r, "pytest.ini", "[pytest]\ntestpaths = tests\n")
    commit(r, "tests/test_ok.py", "def test_ok():\n    assert True\n")
    tag(r, "v0.0-baseline")
    for branch, t in (("waitlist", "waitlist-ready"), ("pkg-two", "pkg-two-ready"), ("pkg-three", "pkg-three-ready")):
        git(r, "switch", "-q", "-c", branch, "v0.0-baseline")
        commit(r, f"{branch}.txt")
        tag(r, t)
    git(r, "switch", "-q", "main")
    commit(r, "PACKAGES.md", MAP)
    tag(r, "v0.9-pre-join")
    for branch in ("waitlist", "pkg-two", "pkg-three"):
        git(r, "merge", "--no-ff", "-m", f"merge {branch}", branch)
    tag(r, "v1.0.0")
    return r


def run(repo: Path, *extra: str) -> tuple[int, str]:
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = ct.main(["--repo", str(repo), "--no-remote", *extra])
    return code, buf.getvalue()


def result(repo: Path, role: str, check: str, **kw: bool) -> str:
    entries, _ = ct.check_tags(repo, repo / "PACKAGES.md", tests=kw.get("tests", False), remote=False)
    return {e.role: e for e in entries}[role].results[check][0]


def test_all_good_with_full_suite_at_each_tag(repo: Path) -> None:
    code, out = run(repo)
    assert code == 0, out
    assert "RESULT: PASS" in out and out.count("PASS") > 25


def test_parse_map_roles_order_and_placeholders() -> None:
    rows, order = ct.parse_map(MAP)
    assert rows["open-1"] == ("pkg-two", "pkg-two-ready") and order == ["spec", "open-1", "open-2"]
    with pytest.raises(ct.MapError, match="placeholder"):
        ct.parse_map(MAP.replace("pkg-three-ready", "<tag>"))
    with pytest.raises(ct.MapError, match="missing"):
        ct.parse_map(MAP.replace("| joined | main | v1.0.0 |", ""))
    with pytest.raises(ct.MapError, match="same name"):
        ct.parse_map(MAP.replace("| spec | waitlist | waitlist-ready |", "| spec | waitlist | main |"))


def test_unreadable_map_exits_2(repo: Path) -> None:
    (repo / "PACKAGES.md").write_text("nothing here")
    assert run(repo)[0] == 2


def test_missing_tag_fails(repo: Path) -> None:
    git(repo, "tag", "-d", "pkg-two-ready")
    code, out = run(repo, "--no-tests")
    assert code == 1 and "no tag 'pkg-two-ready'" in out


def test_lightweight_tag_fails(repo: Path) -> None:
    git(repo, "tag", "-d", "waitlist-ready")
    git(repo, "tag", "waitlist-ready", "waitlist")
    assert result(repo, "spec", "annotated") == "FAIL"
    assert result(repo, "open-1", "annotated") == "PASS"


def test_tag_on_wrong_branch_fails(repo: Path) -> None:
    git(repo, "tag", "-f", "-a", "pkg-two-ready", "-m", "oops", "pkg-three")
    assert result(repo, "open-1", "place") == "FAIL"


def test_package_must_not_contain_another_package(repo: Path) -> None:
    git(repo, "switch", "-q", "pkg-two")
    git(repo, "merge", "-q", "--no-ff", "-m", "peek", "waitlist")
    git(repo, "tag", "-f", "-a", "pkg-two-ready", "-m", "again", "pkg-two")
    git(repo, "switch", "-q", "main")
    assert result(repo, "open-1", "place") == "FAIL"


def test_prejoin_after_merges_fails(repo: Path) -> None:
    git(repo, "tag", "-f", "-a", "v0.9-pre-join", "-m", "late", "main")
    assert result(repo, "pre-join", "place") == "FAIL"


def test_joined_needs_all_packages_merged(repo: Path) -> None:
    git(repo, "tag", "-f", "-a", "v1.0.0", "-m", "early", "v0.9-pre-join")
    assert result(repo, "joined", "place") == "FAIL"


def test_failing_suite_at_a_tag_is_reported(repo: Path) -> None:
    git(repo, "switch", "-q", "waitlist")
    commit(repo, "tests/test_bad.py", "def test_bad():\n    assert False\n")
    git(repo, "tag", "-f", "-a", "waitlist-ready", "-m", "red", "waitlist")
    git(repo, "switch", "-q", "main")
    code, out = run(repo)
    assert code == 1 and "test_bad" in out


def test_pushed_check_against_a_bare_origin(repo: Path, tmp_path: Path) -> None:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    git(repo, "remote", "add", "origin", str(bare))
    entries, _ = ct.check_tags(repo, repo / "PACKAGES.md", tests=False, remote=True)
    assert {e.results["pushed"][0] for e in entries} == {"FAIL"}
    git(repo, "push", "-q", "origin", "--all")
    git(repo, "push", "-q", "origin", "--tags")
    entries, _ = ct.check_tags(repo, repo / "PACKAGES.md", tests=False, remote=True)
    assert {e.results["pushed"][0] for e in entries} == {"PASS"}


def test_no_remote_is_skip_not_fail(repo: Path) -> None:
    entries, _ = ct.check_tags(repo, repo / "PACKAGES.md", tests=False, remote=True)
    assert {e.results["pushed"][0] for e in entries} == {"SKIP"}


def test_shipped_template_parses() -> None:
    template = Path(__file__).resolve().parents[3] / "PACKAGES.template.md"
    rows, order = ct.parse_map(template.read_text(encoding="utf-8"))
    assert set(rows) == set(ct.ROLES) and order == list(ct.PACKAGES)
