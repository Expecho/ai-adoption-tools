---
name: harness-assessment
description: Assess how well a repository is set up for AI coding agents (its agentic harness) with the bundled Python tool. Runs headless Claude with the read-only assess skill, scores eight pillars (agent instructions, build and verify, feedback speed, deterministic gates, docs, security and governance, agent extensions, observability), and renders a self-contained HTML report with the workflow, timeline, strengths, gaps and recommendations. Use when the user asks to assess, score or review a repository's agentic harness or AI readiness.
argument-hint: <repo path> [--out file.html] [--json file.json] [--model sonnet]
disable-model-invocation: true
---

# Harness assessment

The harness assessment is a Python program in this skill's folder (the base directory shown when the skill loads). It starts a
headless `claude -p` inside the repository with the read-only `assess` skill from `plugin/skills/assess/SKILL.md`, enforces a JSON
schema on the answer, and renders the report with its own `render_html`. **Run it; do not assess the repository yourself in this
conversation and do not rebuild the report by hand.** The Python is the single source of truth, so a run through this skill gives
the same report as running the script directly.

`SKILL_DIR` below means the base directory of this skill.

## 1. Check the setup

- `python --version` must be 3.10 or newer. There is nothing to install: no third-party packages.
- `claude --version` must work and be logged in. If it is missing, say so and stop.
- The `plugin/` folder must sit next to `harness_assessment.py` (it holds the rubric). Do not change either.

## 2. Find out what to assess

The first word of the arguments is the path of the repository (expand `~`; Windows paths are fine). If there is none, ask for it.
The tool assesses one repository per run. For several repositories, run it once per repository, two at a time at most, and
confirm with the user first. It does not scout code quality or security findings: for a full briefing of a repository use the
`repo-scout` skill instead.

## 3. Say what it costs, then run it

A run takes several minutes and costs a few dollars on a large repository. For a single repository the user asked for, start right away;
for more than one, say the cost and get a yes first.

Run it in the background and wait for the completion notice; do not poll in a loop.

```
python SKILL_DIR/harness_assessment.py <repo> --out harness-assessment-<name>.html --json harness-assessment-<name>.json
```

Options: `--model <alias>` (default: the user's Claude Code default), `--max-turns N` (default 100), `--timeout SECONDS` (default 1800),
and `--from-json saved.json` to render a saved assessment again without calling Claude. A timeout or a usage limit ends the run
with an error and writes nothing; run it again or raise `--timeout`.

Write the output next to where the user is working, outside any folder that is committed. The reports describe private repositories:
never commit, publish or paste them somewhere shared unless the user asks.

## 4. Report back

When it has finished, read the JSON (not the HTML) and give a short summary: the headline and overall score, the two **gate**
pillars (security and governance, agent extensions) with their status (`pass`, `warn` or `fail`), every pillar with its score on one
line, the three to five most important gaps, and the highest-priority recommendations with the file or setting each one names.
Then list the absolute path of the HTML and JSON files and offer to open the report. Do not paste the whole report into the chat.

State plainly that indicators that cannot be determined from the repository alone (branch protection, CI run times, flaky tests)
are marked `unknown` rather than guessed, and that the scores describe what the repository shows, not how the team works.
