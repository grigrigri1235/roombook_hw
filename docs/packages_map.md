# The PACKAGES.md map

`PACKAGES.md` sits at the repo root on `main`. It is the one place that says which branch and
tag is which package. `tools/check_tags.py` and the grader read it and never guess names.
Start from `PACKAGES.template.md` (it has an example).

## Format

Three sections. Only the first is machine-read strictly.

1. **`## Map`**: a markdown table with the columns `role | branch | tag`, one row per role.
   All six roles are required, written exactly like this (backticks around names are allowed):

   | role | meaning | branch | tag points at |
   |---|---|---|---|
   | `spec` | package 1, the waitlist | its branch | its last commit |
   | `open-1` | your first open package | its branch | its last commit |
   | `open-2` | your second open package | its branch | its last commit |
   | `baseline` | the `main` commit all three package branches start from | `main` | your git-guard commit on `main`, before any package work |
   | `pre-join` | "all three are ready": the commit that adds `PACKAGES.md` | `main` | that commit, before any merge |
   | `joined` | the result after the three merges and the fixes | `main` | the final commit |

2. **`## Merge order`**: a numbered list of `spec`, `open-1`, `open-2`, each once, in the order you merge.
3. **`## Expected clashes`**: bullet list. Say where you expect conflicts (or green-but-wrong merges)
   and how you will resolve them. Write it before the merges, then compare with what happened.

Rules the check enforces:

- Every cell is filled (no `<placeholder>`), no two roles share a tag, no tag has a branch's name.
- Branch and tag names are free. Names are graded: tags say what state they mark, releases are SemVer.
- Each tag is annotated (`git tag -a <tag> -m "<why this point matters>"`), with a non-empty message.
- The three package branches start at the `baseline` tag and never merge each other.
- Each package tag is on its own branch; the `pre-join` tag is on `main`, contains `PACKAGES.md`
  and none of the packages; the `joined` tag is on `main` after the `pre-join` tag, contains all
  three packages and at least three merge commits (`git merge --no-ff <tag>`).
- Every tag is on `origin` (`git push origin <tag>`; skipped with a warning if there is no remote).
- The full test suite passes at every tag.

## Check yourself

```
python tools/check_tags.py             # everything, including the suite at each of the six tags
python tools/check_tags.py --no-tests  # quick: tags, place and push only
python tools/check_tags.py --no-remote # offline
```

It is read-only: it runs `git archive <tag>` into a temp folder and runs `pytest` there, so your
working tree and branch are untouched. It prints one PASS / FAIL / SKIP table (or, with no readable `PACKAGES.md`, one error line and exit 2), then details for
every cell that is not PASS, and exits 0 only if nothing FAILs.

Useful by hand: `git show <tag>` (message and commit), `git cat-file -t <tag>` (`tag` = annotated,
`commit` = lightweight, wrong), `git ls-remote --tags origin`.
