# HW3: Build roombook in packages, with git checkpoints

## Overview

You get **roombook**, a campus room-booking app: Python, about 160k tokens of code, tests and docs. That's more than an agent can read and still think well (see [Context](#context)). So you can't hand it the whole repo. You have to manage what it reads.

In Exercise 1 you add **3 packages** to it, each a plugin in its own folder, on its own git branch:

- **Package 1, the waitlist:** the same spec for everyone, checked by hidden tests.
- **Packages 2 and 3, your own ideas:** anything cool. Graded on quality and creativity. **One of them must be an agent built with LangChain** (see [The agent package](#the-agent-package)).

Then you join the three into `main`, fix what breaks, and push it all to GitHub.

Two rules to remember:

- **The agent writes all the code. You type every git write** (`add`, `commit`, `tag`, `merge`, `push`...). The agent may only read git.
- **Antigravity (`agy`) only, with `gemini-4-hydrogen-medium`, on the free plan.**

## Rules

- **Antigravity CLI only,** model `gemini-4-hydrogen-medium` (pick it with `/model`). No other AI tools, except a separate browser chat for background reading and documentation (e.g. how to use git commands).
- **Work alone.**
- **Linux or Mac.** On Windows, do the whole HW in **WSL**: the repo, the venv, `agy`, git and `gh` all live in WSL. Keep the repo in the WSL file system (`~/...`), not under `/mnt/c`.
- **No new pip packages.** The standard library plus what `pyproject.toml` already lists. One exception: the agent package (below).
- **No network or LLM calls at run time.** Your plugins must work offline. One exception: the agent package, only inside its own route.
- **Use good git practices taught in lesson**
- **Don't change the core to make your plugin easier,** except small seam fixes. If you make one, name it in that package's tag message.

## What you get

A private GitHub template repo, `roombook_hw`, with this assignment as its `README.md`. In it:

- `docs/app.md`: what the app does, how to install and run it, and where to read first.
- `AGENTS.md`: short rules for the coding agent. Yours to change.
- `.github/workflows/test.yml`: GitHub runs `pytest` on every push.
- `docs/`: `architecture.md` ("to work on X, read these files"), `domain_rules.md`, `extension_points.md` (how a plugin plugs in), `spec_waitlist.md` (package 1), `packages_map.md` (the git map you write at the end).
- `src/roombook/`: the app, in 10 folders (the domains, plus `core/`, `storage/`, `web/` and `legacy/`) and `plugins/`.
- `src/roombook/plugins/waitlist/`: package 1's folder, with the HTTP part already done.
- `src/roombook/plugins/_skeleton/`: a starter plugin to copy for packages 2 and 3.
- `tests/`: unit, invariant and end-to-end tests, plus the public waitlist tests.
- `tools/check_tags.py`: checks your branches, tags and map. Read-only.

**Use context management techniques taught in lesson**

## Setup (once)

1. **Tools** (Linux/WSL: `apt`; Mac: `brew`): git, Python 3.12+, and the GitHub CLI `gh`. On Ubuntu/WSL also `sudo apt install python3-venv`. Then sign in: `gh auth login`.
2. **Your repo.** Make a private repo from the template and clone it:

   ```bash
   gh repo create <your-repo> --template grigrigri1235/roombook_hw --private --clone
   cd <your-repo>
   ```

   Or on GitHub: **Use this template → Create a new repository → Private**, then `git clone` it.
3. **Add the course account as a collaborator:** on GitHub, **Settings → Collaborators → Add people → `grigrigri1235`**.
4. **Python** (in the repo root):

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -e ".[dev]"
   pre-commit install
   pytest
   ```

   All tests pass. The waitlist tests show as **skipped** (they start once you add the plugin), and so does one test that needs `node`, if you don't have it. Run `source .venv/bin/activate` in every new terminal. The first commit after `pre-commit install` downloads its checkers once: it needs the network and takes a minute.
5. **Trust the folder in `agy`.** Start `agy` in the repo root. The first time, it asks **"Do you trust the contents of this project?"**: choose **"Yes, I trust this folder"**. `agy` won't work in a folder you don't trust, and it loads the repo's hooks (`.agents/hooks.json`) only there. It saves your choice in `~/.gemini/antigravity-cli/settings.json`, under `trustedWorkspaces`.
6. **Pick the model:** `/model` → `gemini-4-hydrogen-medium`. The default is High, so check the model name at the bottom right.
7. Take a screenshot of `/usage` before your first prompt. `agy usage`, in a terminal, shows the same weekly quota without opening a chat.

## Step 0: the git guard

Before any package, build a **guard** that stops the agent from writing to git. Your agent writes it; you test it and commit it.

**Requirement.** A project hook in your repo that:

- **denies** every git command that isn't on the allowed list (every git command that changes the repo, the index, refs or the remote);
- **allows** only `git status`, `git diff`, `git log` and `git show`;
- tells the agent why it was denied, so it asks you instead of trying again.

**Facts about `agy` hooks**:

- Project hooks live in `.agents/hooks.json`, plus your script next to it (for example `.agents/hooks/git_guard.py`). They run before a tool call (`PreToolUse`). Commands go through the tool `run_command`. The `hooks.json` format is the one from the L5 hooks slides.
- The hook gets JSON on stdin. The command is in `toolCall.args.CommandLine`.
- The hook runs **inside `.agents/`**, through `sh -c`. Use `python3`.
- **To deny:** exit 0 and print `{"decision": "deny", "reason": "..."}` on stdout.
- **For commands you don't block, print nothing.** Don't print `allow`: it can approve the command with no prompt.
- **A broken hook fails open, silently.** A wrong path or a crash in your script means no guard and no error on screen, only a line in the `agy` log (`~/.gemini/antigravity-cli/log/`, look for `pre-tool hook ... failed`).

# EXERCISE 1

## Package 1: waitlist with holds

The spec is `docs/spec_waitlist.md`. Read it first.

- The folder `src/roombook/plugins/waitlist/` already has `register(app)`, the four routes, the parsing, the JSON answers and the errors.
- **You write the logic:** the functions in `logic.py` (they now raise `NotImplementedError`), plus the event handlers, holds and their expiry, who is eligible, payment, mails, the migration and `config.json`. Helper files are fine.
- **Turn it on:** add `waitlist` to `config/plugins.txt`. The public tests in `tests/plugins/waitlist/` start to run. They call the routes, so they don't care how you name your functions.
- **Hidden tests** check the same routes, more cases: at your waitlist tag, and again at your joined tag. They never import your code. They see only HTTP answers, the mail outbox and the payments.
- What breaks a blind change is in `docs/domain_rules.md`: the booking state machine, no overlap (cleaning gap included), the money ledger, one clock.

## Packages 2 and 3: your own ideas

Build something cool on top of roombook. No approval needed.

Two examples, only to show the spirit:
- **Floor map:** an SVG map of a floor, rooms free or taken live, click a room to book it.
- **Smart suggestions:** the room you want is taken, so you get ranked alternatives (another room, another time).

**How to start one:** copy `src/roombook/plugins/_skeleton/` to `src/roombook/plugins/<name>/` and `tests/plugins/_skeleton/` to `tests/plugins/<name>/` (`<name>`: lowercase letters, digits and `_`, starting with a letter). In the copied plugin and test files, replace every `_skeleton` with `<name>`: imports, URL paths, `plugin_state`, `app_plugins` and the demo name. Until you do, your copy still runs the skeleton's code. Add `<name>` to `config/plugins.txt`. The skeleton has the HTTP done: each route calls a function in `logic.py` (marked `# insert your function here` in `routes.py`). You write those functions.

**Each open package must have:**
- its own folder `plugins/<name>/` and `tests/plugins/<name>/`, its own branch, its own tag
- at least one route, and its own unit tests (see [Tests](#tests))
- a demo: a `demo(app)` function in your plugin's `__init__.py` (see `plugins/_example/`), so that `python -m roombook.demo <name>` shows the feature in under 60 s with no setup
- `docs/<name>.md`: one page at most, with one screenshot
- the full test suite green at its tag, and pre-commit passing

**One warning:** two packages that react to the same thing (for example, a slot that frees up) can clash after the join, even when each one is green alone. `python -m roombook.plugins --list` shows who handles what, in which order.

### The agent package

**One of your two open packages must be an agent,** built with LangChain as in L5. What it does is up to you.

**Setup, step by step:** `docs/agent_setup.md` (how to get the free API key, where to put it, the first call, and the free-tier limits).

- **Model:** `gemini-3.5-flash-lite` through `langchain-google-genai`, with your own free API key in the environment variable `GOOGLE_API_KEY`. **Never put the key in the repo**.
- **New packages:** for this package only, add `langchain==1.5.2` and `langchain-google-genai==4.5.2` to `dependencies` in `pyproject.toml`, then run the same install line as in Setup again: `pip install -e ".[dev]"`. (`.` is this folder; `[dev]` is not a variable: it is the group of extra tools named `dev` in `pyproject.toml`, pytest and pre-commit. Type it as is.)
- **It calls the model only inside its own route.** With no key or no network, the app still starts, every other test passes, and the agent's route answers `503` with a clear message.
- **Its unit tests use a fake model** (L5), so `pytest` and GitHub need no key. At least one test checks that the agent calls the right tool.
- **Its demo** uses the real model when `GOOGLE_API_KEY` is set. We run it with our own key.
- Everything in "Each open package must have" still applies.

## Tests

- **Required:** unit tests of your own logic, as in L5: pytest, arrange-act-assert, `parametrize`, `pytest.raises`, the fake gateway, and the repo's fake clock (the `clock` fixture). Test your functions directly.
- **Optional:** route tests. The public waitlist tests show how (read their header comment), and so does `tests/plugins/_skeleton/`.
- `pytest` runs everything in under 30 s. Run it before every commit, and after every merge.

## Git structure

**Names are yours; the structure is required.** The names below are only examples.

```
main:  [template]──guard──●baseline────────────────────●pre-join──M1──M2──M3──fix──●joined
                           ├── waitlist ──c──c──c──●waitlist-tag ─┘   │    │
                           ├── pkg-2    ──c──c──●pkg2-tag ────────────┘    │
                           └── pkg-3    ──c──c──c──●pkg3-tag ──────────────┘
```

1. **Baseline:** the guard commit on `main`, tagged. All three branches start here: `git switch -c <branch> <baseline-tag>`.
2. **One branch per package.** No branch merges another before the join.
3. **A checkpoint tag at the end of each package.** Annotated, and the message says why this point matters:
   `git tag -a <tag> -m "<why>"`
4. **Pre-join:** when all three are ready, add `PACKAGES.md` on `main` (start from `PACKAGES.template.md`, format in `docs/packages_map.md`), commit it, and tag that commit. It maps each role to its branch and tag, the merge order, and the clashes you expect.
5. **Join:** on `main`, once per package, in your order: `git merge --no-ff <package-tag>`, then fix, then `pytest`. Then tag the result.
6. **Push everything:** `git push -u origin <branch>` for each branch, and each tag by name: `git push origin <tag>`.
7. **Check it:** `python tools/check_tags.py`. It prints one PASS / FAIL / SKIP table (it reads `PACKAGES.md`, so run it on `main` after the pre-join commit).

**Commands class didn't show:**

| What | Command |
|---|---|
| Push a new branch and link it | `git push -u origin <branch>` |
| Is the tag annotated? | `git cat-file -t <tag>` → `tag` (good) or `commit` (lightweight, wrong) |
| A tag's message and commit | `git show <tag>` |
| Tags on GitHub | `git ls-remote --tags origin` |
| A merge commit even when git could fast-forward | `git merge --no-ff <tag>` |

### Naming

- A **tag** says what state it marks: `waitlist-ready`, `v0.9.0-pre-join`. Versions follow SemVer, as in L6.
- A **branch** says its purpose: `feat/waitlist`, `try/heatmap`. Pick one scheme and keep it.
- A tag never has the same name as a branch.
- Every tag, all six, is annotated: `git tag -a <tag> -m "<why>"`. `check_tags.py` fails a lightweight tag. The message says **why**, not only what.


## Context

A model's **smart zone** is about 100k–150k tokens of context, and less for smaller models. Above it the model gets worse and burns quota faster.

Good context management keeps the main agent **and every subagent** below that line. How you do it is up to you: when to start a new chat, when to use a subagent, when to compact, what to put in notes files, what to give the agent and what to leave out. Use everything from L3.

**Track it as you go.** Before each new chat, and at the end of each chat, take a `/context` screenshot. Take `/usage` at the start and at the end of the HW.

## Report
A Google Doc, typed there **as you work**:

- **Every context-management method you used:** when, and why that method there. For example: a new chat (when, why, and how full the old one was), a subagent, compaction, a notes file, a plan before code, etc.
Use the L3 methods as your checklist.
- **Every git action you used** and why. Similarly to how you explain every context management method you used.
- **Every time you ran `pytest`** for stuff beyond unit tests

## Grading

Grading works like in HW2, and it is competitive.

- **Compared with the class.** Your features are ranked against everyone else's, with a curve like HW2's.
- **Three things count:** how good they are, how creative they are, and (of course) how correct they are.
- **Correct means:** the waitlist passes the hidden tests at the waitlist tag and again at the joined tag. The required git structure is there. The agent package meets its requirements.
- **The report matters a lot.** We put heavy emphasis on it. Write it with care, as you work.
- **Your research process with the agent:** brainstorming, planning, reviewing...

## Submit

**Due: 17.12.26, 23:59.**

- **The code:** nothing to send. We grade what is on GitHub at that time: `main`, your three package branches and all six tags. Check that `grigrigri1235` is a collaborator on your repo.
- **The report:** by email to eran.b@campus.technion.ac.il, by the same time. Write your full name, ID, a link to your repo, and a link to your report's Google Doc. Share the Doc with eran.ben.elihao@gmail.com **as editor**, so we can see the version history.

## Tips
- **Check /usage and /context often!**
- **Start a chat with a goal and a few paths,** not "read the repo"
- **Write plans before code.** and make sure via grilling that your agent is aligned with your thoughts
- **Run the bash commands yourself** in a second terminal, so the long output doesn't fill the agent's context.
- **Start early.** The free quota refreshes once a week
