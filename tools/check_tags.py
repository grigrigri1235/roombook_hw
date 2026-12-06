#!/usr/bin/env python3
"""Self-check for the HW3 git checkpoints. Read-only, stdlib only.

    python tools/check_tags.py [--repo DIR] [--packages PACKAGES.md] [--no-tests] [--no-remote]

Reads the map in PACKAGES.md (role -> branch -> tag; format: docs/packages_map.md) and checks,
per tag: it exists, is annotated, has a non-empty message, sits where its role says (package
tags on their branch, every branch starts at the baseline tag, the pre-join tag is on main
before the merges, the joined tag after them), is pushed to origin, and the full test suite
passes on a `git archive` copy of that tag (nothing is checked out, your tree is untouched).
Exit 0 = every check PASS (SKIP does not fail), 1 = some FAIL, 2 = the map cannot be read.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROLES = ("spec", "open-1", "open-2", "baseline", "pre-join", "joined")
PACKAGES = ("spec", "open-1", "open-2")
CHECKS = ("exists", "annotated", "message", "place", "pushed", "tests")
MAIN_ROLES = ("baseline", "pre-join", "joined")


class MapError(Exception):
    pass


@dataclass
class Entry:
    role: str
    branch: str
    tag: str
    results: dict[str, tuple[str, str]] = field(default_factory=dict)  # check -> (PASS|FAIL|SKIP, why)

    def put(self, check: str, status: str, why: str = "") -> None:
        self.results[check] = (status, why)


def parse_map(text: str) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """({role: (branch, tag)}, merge order as a list of roles). Any table row whose first cell
    is a role counts; a numbered line '1. spec' under 'Merge order' gives the order."""
    rows: dict[str, tuple[str, str]] = {}
    for line in text.splitlines():
        cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
        if line.lstrip().startswith("|") and len(cells) >= 3 and cells[0] in ROLES:
            if cells[0] in rows:
                raise MapError(f"role {cells[0]!r} appears twice")
            rows[cells[0]] = (cells[1], cells[2])
    missing = [r for r in ROLES if r not in rows]
    if missing:
        raise MapError("map is missing role(s): " + ", ".join(missing))
    for role, (branch, tag) in rows.items():
        if not branch or not tag or "<" in branch + tag:
            raise MapError(f"role {role!r} still has a placeholder: branch={branch!r} tag={tag!r}")
    tags = [t for _, t in rows.values()]
    if len(set(tags)) != len(tags):
        raise MapError("two roles use the same tag name")
    clash = {b for b, _ in rows.values()} & set(tags)
    if clash:
        raise MapError(f"a tag has the same name as a branch: {', '.join(sorted(clash))}")
    order: list[str] = []
    m = re.search(r"^#+\s*merge order\s*$(.*?)(?=^#|\Z)", text, re.I | re.M | re.S)
    for line in (m.group(1) if m else "").splitlines():
        n = re.match(r"\s*\d+[.)]\s*`?([\w-]+)`?", line)
        if n and n.group(1) in PACKAGES:
            order.append(n.group(1))
    return rows, order


class Git:
    def __init__(self, repo: Path) -> None:
        self.repo = repo

    def run(self, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True, env=env, check=check)

    def out(self, *args: str) -> str | None:
        r = self.run(*args)
        return r.stdout.strip() if r.returncode == 0 else None

    def commit_of(self, ref: str) -> str | None:
        return self.out("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")

    def is_ancestor(self, a: str, b: str) -> bool:
        return self.run("merge-base", "--is-ancestor", a, b).returncode == 0


def check_place(git: Git, entries: dict[str, Entry]) -> None:
    """Fill the 'place' result of every entry (needs 'exists' to have passed)."""
    base = entries["baseline"]
    commit = {r: git.commit_of(f"refs/tags/{e.tag}") for r, e in entries.items()}

    def ok(e: Entry, why: str = "") -> None:
        e.put("place", "PASS", why)

    for role, e in entries.items():
        if commit[role] is None:
            e.put("place", "SKIP", "tag missing")
            continue
        tip = git.commit_of(f"refs/heads/{e.branch}")
        if tip is None:
            e.put("place", "FAIL", f"branch {e.branch!r} does not exist")
        elif not git.is_ancestor(commit[role], tip):
            e.put("place", "FAIL", f"tag is not on branch {e.branch!r} (not an ancestor of its tip)")
        elif role == "baseline":
            ok(e)
        elif commit["baseline"] is None:
            e.put("place", "SKIP", "baseline tag missing")
        elif not git.is_ancestor(commit["baseline"], commit[role]):
            e.put("place", "FAIL", f"not built on the baseline tag {base.tag!r}")
        elif role in PACKAGES:
            _place_package(git, e, role, entries, commit)
        elif role == "pre-join":
            _place_pre_join(git, e, entries, commit)
        else:
            _place_joined(git, e, entries, commit)


def _place_package(git: Git, e: Entry, role: str, entries: dict[str, Entry], commit: dict[str, str | None]) -> None:
    if e.branch == entries["baseline"].branch:
        e.put("place", "FAIL", "a package needs its own branch, not the baseline branch")
    elif commit[role] == commit["baseline"]:
        e.put("place", "FAIL", "tag is on the baseline commit: no work on this branch")
    else:
        for other in PACKAGES:
            c = commit[other]
            if other != role and c and git.is_ancestor(c, commit[role] or ""):
                e.put("place", "FAIL", f"branch already contains {other!r} ({entries[other].tag}): packages must not merge each other")
                return
        e.put("place", "PASS")


def _place_pre_join(git: Git, e: Entry, entries: dict[str, Entry], commit: dict[str, str | None]) -> None:
    if git.run("cat-file", "-e", f"refs/tags/{e.tag}:PACKAGES.md").returncode != 0:
        e.put("place", "FAIL", "PACKAGES.md is not in this commit")
        return
    for pkg in PACKAGES:
        c = commit[pkg]
        if c and git.is_ancestor(c, commit["pre-join"] or ""):
            e.put("place", "FAIL", f"already contains {pkg!r} ({entries[pkg].tag}): the pre-join tag comes before the merges")
            return
    e.put("place", "PASS")


def _place_joined(git: Git, e: Entry, entries: dict[str, Entry], commit: dict[str, str | None]) -> None:
    pre = commit["pre-join"]
    if pre and not git.is_ancestor(pre, commit["joined"] or ""):
        e.put("place", "FAIL", f"not after the pre-join tag {entries['pre-join'].tag!r}")
        return
    lost = [pkg for pkg in PACKAGES if commit[pkg] and not git.is_ancestor(commit[pkg] or "", commit["joined"] or "")]
    if lost:
        e.put("place", "FAIL", "not merged yet: " + ", ".join(f"{p} ({entries[p].tag})" for p in lost))
        return
    merges = len((git.out("rev-list", "--merges", f"{pre}..{commit['joined']}") or "").split()) if pre else 0
    if merges < len(PACKAGES):
        e.put("place", "FAIL", f"only {merges} merge commit(s) after pre-join, expected {len(PACKAGES)} (use git merge --no-ff)")
    else:
        e.put("place", "PASS", f"{merges} merge commits")


def check_remote(git: Git, entries: dict[str, Entry]) -> None:
    if git.out("remote", "get-url", "origin") is None:
        for e in entries.values():
            e.put("pushed", "SKIP", "no remote 'origin'")
        return
    r = git.run("ls-remote", "--tags", "origin")
    if r.returncode != 0:
        for e in entries.values():
            e.put("pushed", "SKIP", "cannot reach origin: " + (r.stderr.strip().splitlines() or ["?"])[-1])
        return
    remote = {}
    for line in r.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        if not ref.endswith("^{}"):
            remote[ref] = sha
    for e in entries.values():
        local = git.out("rev-parse", "--verify", "--quiet", f"refs/tags/{e.tag}")
        if local is None:
            e.put("pushed", "SKIP", "tag missing")
        elif f"refs/tags/{e.tag}" not in remote:
            e.put("pushed", "FAIL", f"not on origin: git push origin {e.tag}")
        elif remote[f"refs/tags/{e.tag}"] != local:
            e.put("pushed", "FAIL", "origin has a different tag with this name")
        else:
            e.put("pushed", "PASS")


def run_suite(git: Git, tag: str, timeout: int = 900) -> tuple[str, str]:
    """Extract the tag with git archive into a temp dir and run pytest there."""
    arch = subprocess.run(["git", "archive", "--format=tar", f"refs/tags/{tag}"], cwd=git.repo, capture_output=True)
    if arch.returncode != 0:
        return "FAIL", "git archive failed"
    with tempfile.TemporaryDirectory(prefix="roombook-tag-") as tmp:
        with tarfile.open(fileobj=io.BytesIO(arch.stdout)) as tar:
            tar.extractall(tmp, filter="data")
        env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(Path(tmp, "src")), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep),
               "PYTHONDONTWRITEBYTECODE": "1"}
        cmd = [os.path.abspath(sys.executable), "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        try:
            r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, env=env, timeout=timeout)
        except subprocess.TimeoutExpired:
            return "FAIL", f"suite took more than {timeout}s"
    last = (r.stdout.strip().splitlines() or ["(no output)"])[-1]
    if r.returncode == 0:
        return "PASS", last
    fails = [ln for ln in r.stdout.splitlines() if ln.startswith(("FAILED", "ERROR"))][:5]
    return "FAIL", "; ".join(fails) or last


def check_tags(repo: Path, packages_md: Path, tests: bool = True, remote: bool = True) -> tuple[list[Entry], list[str]]:
    rows, order = parse_map(packages_md.read_text(encoding="utf-8"))
    git = Git(repo)
    entries = {r: Entry(r, *rows[r]) for r in ROLES}
    notes: list[str] = []
    for e in entries.values():
        ref = f"refs/tags/{e.tag}"
        if git.out("rev-parse", "--verify", "--quiet", ref) is None:
            e.put("exists", "FAIL", f"no tag {e.tag!r}")
            for c in ("annotated", "message", "tests"):
                e.put(c, "SKIP", "tag missing")
            continue
        e.put("exists", "PASS")
        kind = git.out("cat-file", "-t", ref)
        e.put("annotated", "PASS" if kind == "tag" else "FAIL", "" if kind == "tag" else "lightweight tag: use git tag -a -m '<why>'")
        body = git.out("for-each-ref", "--format=%(contents)", ref) if kind == "tag" else ""
        e.put("message", "PASS" if body else "FAIL", "" if body else "empty tag message: say why this point matters")
    check_place(git, entries)
    if remote:
        check_remote(git, entries)
    else:
        for e in entries.values():
            e.put("pushed", "SKIP", "--no-remote")
    for e in entries.values():
        if "tests" in e.results:
            continue
        e.put("tests", *(run_suite(git, e.tag) if tests else ("SKIP", "--no-tests")))
    if order and sorted(order) != sorted(PACKAGES):
        notes.append("merge order does not list all three packages once: " + ", ".join(order))
    if not order:
        notes.append("no 'Merge order' list found in PACKAGES.md (1. spec ...)")
    return list(entries.values()), notes


def render(entries: list[Entry], notes: list[str]) -> str:
    head = f"{'role':<9} {'tag':<28} " + " ".join(f"{c:<9}" for c in CHECKS)
    lines = [head, "-" * len(head)]
    for e in entries:
        cells = " ".join(f"{e.results.get(c, ('SKIP', ''))[0]:<9}" for c in CHECKS)
        lines.append(f"{e.role:<9} {e.tag[:28]:<28} {cells}")
    problems = [f"  {e.role}/{c}: {why}" for e in entries for c in CHECKS
                for st, why in [e.results.get(c, ("SKIP", ""))] if why and st != "PASS"]
    if problems:
        lines += ["", "Details:", *problems]
    lines += [f"note: {n}" for n in notes]
    failed = any(st == "FAIL" for e in entries for st, _ in e.results.values())
    lines += ["", "RESULT: FAIL" if failed else "RESULT: PASS"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Check the HW3 checkpoint tags against the PACKAGES.md map.")
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--packages", type=Path, help="default: <repo>/PACKAGES.md")
    ap.add_argument("--no-tests", action="store_true", help="skip running the suite at each tag")
    ap.add_argument("--no-remote", action="store_true", help="skip the origin check")
    args = ap.parse_args(argv)
    try:
        entries, notes = check_tags(args.repo, args.packages or args.repo / "PACKAGES.md", not args.no_tests, not args.no_remote)
    except (MapError, OSError) as exc:
        print(f"cannot read the map: {exc}")
        return 2
    print(render(entries, notes))
    return 1 if any(st == "FAIL" for e in entries for st, _ in e.results.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
