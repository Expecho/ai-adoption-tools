---
name: repo-scout
description: Brief yourself on a repository, or on a workspace of git submodules, with the repo scout. Runs the bundled Python tool (thirteen read-only headless-Claude scouts, a per-endpoint data separation audit, an optional verification run) and renders the self-contained HTML report, the issues page, Markdown and the Structurizr C4 model. Use when the user asks to scout, assess, audit or get a briefing on a repository, or to verify an existing scout report.
argument-hint: <repo or workspace path> [--verification-run] [--scope dir] [--out file.html]
disable-model-invocation: true
---

# Repo scout

The repo scout is a Python program in this skill's folder (the base directory shown when the skill loads). It does the work itself:
it gathers facts without a model, starts the scouts as separate `claude -p` sessions, derives the ratings, and renders the report with
its own `render_html`. **Run it; do not scout the repository yourself and do not rebuild the report by hand.** The Python is the single
source of truth, so a run through this skill gives the same report as running the script directly.

`SKILL_DIR` below means the base directory of this skill.

## 1. Check the setup

- `python --version` must be 3.10 or newer. There is nothing to install: no third-party packages.
- `claude --version` must work and be logged in (the tool starts `claude -p`). If it is missing, say so and stop.
- Do not use `pip`, and do not change the tool's files.

## 2. Find out what to scout

The first word of the arguments is the path (expand `~`; Windows paths are fine). If there is none, ask for it.

- A folder with a `.gitmodules` file is a **workspace**: use `scout_workspace.py`. Submodules that are not checked out are skipped,
  so suggest `git submodule update --init` when many are empty.
- Anything else is a single repository: use `repo_scout.py`. For a monorepo, one deployable unit can be scouted with `--scope <folder>`.
- A folder with several independent repositories that is not a workspace is not supported as one run. Run `repo_scout.py` once per
  repository (two at a time at most), or build a temporary `.gitmodules` that lists them.

## 3. Say what it costs, then run it

A scout costs roughly $2 per repository plus the endpoint audit and takes 5 to 15 minutes. `--verification-run` adds a few dollars
(each claim is re-checked in a fresh session). Tell the user this and get a yes before starting a workspace, `--verification-run`
on a workspace, or anything over a handful of repositories. A single repository the user explicitly asked for can start right away.

Run it in the background and wait for the completion notice; do not poll in a loop.

```
python SKILL_DIR/repo_scout.py <repo> --out <name>.html --json <name>.json --md <name>.md --c4 <name>.dsl
python SKILL_DIR/scout_workspace.py <workspace> --out repo-scout-<name> --repos 2
```

Write the output next to where the user is working, outside any folder that is committed, with names based on the repository. The
reports describe private code and its weaknesses: never commit, publish or paste them somewhere shared unless the user asks.

Useful options (all are in `--help`):

| Option | Effect |
| --- | --- |
| `--verification-run` | after the briefing, re-check every claim in fresh sessions and correct or remove what does not hold; adds a Verification section |
| `--verify-max-claims N`, `--verify-batch N`, `--verify-model M` | cap, batch size and model of the verification |
| `--from-json saved.json` | render again, or verify an existing report, without scouting |
| `--only a,b` / `--skip a,b` / `--reuse` | run some scouts again and take the rest from the last run (kept in `.cache/repo-scout/`) |
| `--no-endpoint-audit`, `--no-cli`, `--model M`, `--jobs N` | skip the endpoint audit, forbid gh/glab/az/helm, choose the model, scouts at a time |
| `--force` (workspace) | scout again even where a report exists; without it an interrupted run resumes |

If a scout fails (a usage limit, a timeout) the report says "not assessed" for that section. Running the same command again
continues: finished scouts are kept, so use `--only <failed scouts>` or `--reuse` instead of starting over.

## 4. Report back

When it has finished, read the JSON (not the HTML) and give the user a short briefing: what the application is for, the ratings, the
three to five most serious issues with their evidence, the evidence-check result, and, after a verification run, how many claims were
confirmed, corrected, removed and not checked. Then list the absolute paths of the files (report, issues page, Markdown, C4, JSON; for
a workspace the `index.html`). Offer to open the report. Do not paste the whole report into the chat.

State plainly that this is an AI-made briefing of a repository snapshot: the ratings describe what the repository shows, not the
running system, and anything marked `?` could not be determined from the files.
