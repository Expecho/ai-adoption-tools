# ai-adoption-tools

Small tools for measuring how much AI coding assistance is used in a software organisation.

Licensed under the [MIT License](LICENSE).

## Install as a Claude Code skill

The repo scout and the harness assessment can be used as Claude Code skills (`/repo-scout`, `/harness-assessment`). Both need Python 3.10+ and the `claude` CLI on the PATH.

**As a plugin (no clone needed).** The repository is a Claude Code plugin marketplace:

```
/plugin marketplace add Expecho/ai-adoption-tools
/plugin install ai-adoption-tools@ai-adoption-tools
```

The skills are then called `/ai-adoption-tools:repo-scout` and `/ai-adoption-tools:harness-assessment`; `/plugin update` picks up new versions.

**From a clone.** Run the installer:

```
git clone https://github.com/Expecho/ai-adoption-tools
cd ai-adoption-tools
python src/install_skill.py --list                          # the tools that can be installed
python src/install_skill.py repo-scout                      # personal skill: ~/.claude/skills/repo-scout, all your projects
python src/install_skill.py harness-assessment --project .  # project skill: ./.claude/skills/harness-assessment
```

The installer copies the tool folder (the program and its `plugin/` instructions) next to `SKILL.md` and leaves out tests, evaluations and caches. Run it again to update: the installed copy is replaced. Both skills can only be started by you (`/repo-scout <path>`, `/harness-assessment <path>`), because a run costs money. See the sections below for what each tool does.

## Contents

```
src/pr-reports/ai_pr_report.py      AI-assisted PR/MR report for GitHub orgs and GitLab groups
src/pr-reports/report_config.py     source filters (wildcards) and config validation
src/pr-reports/sources.schema.json  JSON Schema for the config file
src/pr-reports/sources.example.json example config (copy to sources.json, which is git-ignored)
src/pr-reports/test_report_config.py unit tests (python -m unittest, run from src/pr-reports)
src/backlog-reports/ado_story_report.py   Azure DevOps: time in state and AI usage for done user stories
src/backlog-reports/story_config.py        story selection config (area paths, created date, tasks required)
src/backlog-reports/stories.schema.json    JSON Schema for that config
src/backlog-reports/stories.example.json   example (copy to stories.json, which is git-ignored)
src/backlog-reports/test_ado_story_report.py unit tests (python -m unittest, run from src/backlog-reports)
src/harness-assessment/harness_assessment.py   assess the agentic harness of a repository with headless Claude and a skill
src/harness-assessment/plugin/                 Claude Code plugin holding the `assess` skill (rubric and instructions)
src/harness-assessment/SKILL.md                the harness assessment as a Claude Code skill (/harness-assessment): runs the same Python and render_html
src/install_skill.py                           installs repo-scout or harness-assessment as a Claude Code skill (~/.claude/skills or a project)
src/test_install_skill.py                      tests for the installer and the SKILL.md files (python -m unittest, run from src)
src/harness-assessment/test_harness_assessment.py unit tests (python -m unittest, run from src/harness-assessment)
src/repo-scout/repo_scout.py                   brief yourself on a repository: thirteen parallel headless-Claude scouts, a per-endpoint data separation audit, two HTML pages
src/repo-scout/scout_workspace.py              a workspace of git submodules: one report per submodule plus an index page that compares them
src/repo-scout/scout_diagrams.py               C4 (levels 1 to 3), integrations and deployment diagrams (inline SVG) and the Structurizr DSL export
src/repo-scout/scout_export.py                 Mermaid diagrams and the Markdown export
src/repo-scout/scout_issues.py                 the issues page: every issue of the briefing as one prioritised list
src/repo-scout/scout_observability.py          observability and audit measurements: logging, correlation, swallowed exceptions, audit patterns, retention
src/repo-scout/scout_endpoints.py              every endpoint (MVC, minimal API, Functions, Flask, FastAPI, Express, Nest, Spring) and the places that bypass tenant scoping
src/repo-scout/scout_facts.py                  deterministic facts for the scouts: secret scan, tests, dependencies, delivery, git activity
src/repo-scout/scout_maintainability.py        maintainability measurements: size, complexity, duplication, debt, suppressions, change hotspots
src/repo-scout/scout_quality.py                evidence check (cited files must exist) and ratings derived from the findings
src/repo-scout/SKILL.md                        the repo scout as a Claude Code skill (/repo-scout): runs the same Python and render_html
src/repo-scout/scout_verify.py                 --verification-run: every claim of the briefing is checked again in a fresh Claude session and corrected
src/repo-scout/evals/                          a repository with planted problems and a scorer: does every scout find what it should?
src/repo-scout/plugin/                         the instructions of the thirteen read-only scouts (agents/), the endpoint audit and the synthesis prompt
src/repo-scout/test_*.py                       unit tests (python -m unittest, run from src/repo-scout)
```

### `ai_pr_report.py`

Scans every repository of a GitHub organisation or GitLab group, classifies each pull request and its commits as AI-assisted or not, and writes a self-contained HTML report (optionally also JSON) with:

- AI-assisted PRs per repository
- % of PRs that are AI-assisted, per month
- % of committed code (lines added in merged PRs) that is AI-generated, per month
- a repository x month heatmap
- the kind of work (feature, bug fix, refactor, ...) of AI-assisted PRs, classified with headless Claude (`claude -p`)

Detected tools: Claude (Claude Code), GitHub Copilot and Cursor. Detection is based on the PR author, the branch name, and markers in the PR description, commit messages and commit authors (for example `Co-Authored-By: Claude`). The rules live in the `TOOLS` dict at the top of the script.

#### Requirements

- Python 3.10+, no third-party packages
- For GitHub: the [GitHub CLI](https://cli.github.com/) (`gh`), authenticated with access to the organisation (`gh auth login`)
- For GitLab: the [GitLab CLI](https://gitlab.com/gitlab-org/cli) (`glab`), authenticated via `glab auth login` or a `GITLAB_TOKEN`. Use a classic personal (or group) access token with the `read_api` scope and at least the Reporter role: it enables the fast GraphQL path. Fine-grained tokens are not accepted by GitLab's GraphQL API, so the tool falls back to the much slower REST path (one call per merge request and commit)
- Optional: the `claude` CLI on the PATH, for purpose classification (`--classify none` skips it)

#### Usage

```sh
python src/pr-reports/ai_pr_report.py --org my-org                       # one GitHub org, last 12 months
python src/pr-reports/ai_pr_report.py --source gitlab --org my-group     # one GitLab group
python src/pr-reports/ai_pr_report.py --config sources.json              # orgs, groups and repos from a config file
python src/pr-reports/ai_pr_report.py --config sources.json --dry-run    # list what would be scanned, fetch nothing
python src/pr-reports/ai_pr_report.py --org my-org --since 2026-01-01
python src/pr-reports/ai_pr_report.py --org my-org --classify all        # classify every PR, not just AI ones
python src/pr-reports/ai_pr_report.py --org my-org --repos RepoA 'api-*'
python src/pr-reports/ai_pr_report.py --org my-org --out report.html --json prs.json
```

On GitLab, merge requests are treated as PRs. With GraphQL, a project's merge requests, commits and total added lines come back in a few calls, and per-commit line counts are only fetched for AI commits of partly-AI merge requests. The GitLab code share therefore uses each merge request's net diff, which is slightly lower than the sum over commits used on GitHub and in the REST fallback. Run `--help` for all options. Fetched data is cached per repository in `.cache/` (12 hours by default).

#### Choosing what is scanned (config file)

A config file selects GitHub orgs, GitLab groups and repositories, and combines them in one report. Copy `sources.example.json` to `sources.json` (git-ignored, so your org and group names stay private) and pass it with `--config`. The `$schema` key gives autocompletion in editors.

```json
{
  "$schema": "./sources.schema.json",
  "since": "2026-01-01",
  "github": {
    "orgs":  { "include": ["my-org"] },
    "repos": { "exclude": ["*-archive", "demo-*"] }
  },
  "gitlab": {
    "groups": { "include": ["my-group", "my-group/team-*"], "exclude": ["my-group/sandbox*"] },
    "repos":  { "include": ["app-*", "shared-lib"], "exclude": ["my-group/app-prototype"] }
  },
  "options": { "includeArchived": false, "includeBots": false }
}
```

- `github.orgs` / `gitlab.groups` choose where to look and need at least one `include`. `repos` filters the repositories found there.
- Every filter is a pair of arrays, `include` and `exclude`, of names or wildcards. A name is processed if it matches an `include` pattern (an empty `include` means everything) and no `exclude` pattern, so `exclude` always wins.
- Wildcards: `*` matches within one path segment, `**` also across `/`, `?` matches one character. Matching is case-insensitive and against the whole name.
- Repo patterns without a `/` match the bare repository name in any org or group. Patterns with a `/` match the full path (`org/repo`, `group/sub/project`).
- Literal org and group names are used as-is. Wildcard names are matched against the orgs you belong to (GitHub) or the groups your token can list (GitLab, which needs a token that can read groups).
- Patterns that match nothing are reported on stderr, which usually means a typo.
- Command-line flags override the config: `--source` limits the run to one platform, `--org` replaces that platform's orgs/groups, `--repos` replaces the repo include list, and `--since` and the `--include-*` flags win over the config's `since` and `options`.

#### Privacy

The report and cache contain PR titles, descriptions, commit messages and author emails from your organisation. They are git-ignored here; do not publish them if the repositories are private.

### `ado_story_report.py` (Azure DevOps backlog)

Looks at the user stories (or another work item type) that reached `Done` and reports how long they sat in each state and whether they were solved with AI:

- time per state (New, Approved, Refined, Committed, Testable, ...) with median, mean and P90
- three phases: **created** (time in Proposed-category states), **committed** (InProgress-category states) and **lead time** (creation until done)
- the same figures split into AI-assisted, not AI and no PR data, plus trend charts, a per-month table and a filterable story list
- a per-repository breakdown next to the overall figures: a story belongs to the repositories of its matched PRs (once in each) and is AI in a repository when that repository's PR is AI-assisted

A story counts as AI-assisted when one of its linked pull / merge requests (on the story itself or on its child tasks, since developers usually link from the task) is AI-assisted in the JSON written by `ai_pr_report.py --json`, so run that first. Stories without a linked PR found in that data are shown as "no PR data" rather than "not AI". GitHub PR links created by Azure Boards (which only contain a repository id and a PR number) are matched by PR number plus creation time; GitLab merge request links and plain URLs match directly. Azure Repos pull requests are not matched.

```sh
python src/backlog-reports/ado_story_report.py                          # org/project from `az devops configure`
python src/backlog-reports/ado_story_report.py --org my-org --project MyProject --since 2026-01-01
python src/backlog-reports/ado_story_report.py --prs src/pr-reports/ai-prs.json --out ai-stories.html --json ai-stories.json
```

#### Choosing which stories are used (config file)

By default every story of the type that reached `Done` in the period is used. A config file narrows that. Copy `stories.example.json` to `stories.json` (git-ignored, so your area paths stay private) and pass it with `--config`:

```json
{
  "$schema": "./stories.schema.json",
  "areaPaths": { "include": ["MyProject\Team A", "MyProject\Team B*"], "exclude": ["MyProject\Team A\Operations"] },
  "createdSince": "2025-01-01",
  "requireTasks": true
}
```

- `areaPaths`: `include` / `exclude` lists of area paths. A pattern matches the area and everything below it (like `UNDER` in Azure DevOps). `*` matches within one level, `**` across levels, `?` one character; case-insensitive. `exclude` wins, an empty `include` means every area. Patterns that match no story are reported on stderr.
- `createdSince`: only stories created on or after this date (also available as `--created-since`, which wins over the config).
- `requireTasks`: only stories with at least one child work item. Useful when pull requests are linked from tasks, because a story without tasks usually has no PR to find.

The report header lists the active selection. `--since` still controls the done date.

Authentication uses your Azure CLI login (`az login`). A login can span several Entra tenants and only one backs the organization, so the tool tries each tenant until Azure DevOps accepts one (`--tenant` pins it). Alternatively set a personal access token in `ADO_PAT`. State histories are cached in `.cache/`. The report contains story titles and is git-ignored.

### `harness_assessment.py` (agentic harness of a repository)

Takes the path of a repository (Windows, macOS or Linux; `~` is expanded) and assesses how well it is set up for AI coding agents. It runs headless Claude (`claude -p`) inside that repository with the `assess` skill from `plugin/skills/assess/SKILL.md`, loaded for this run only with `--plugin-dir` and invoked explicitly as `/harness-assessment:assess <path>`. The skill returns a structured assessment (enforced with `--json-schema`), which the script renders as one self-contained HTML file, optionally also JSON.

The report contains:

- a verdict, an overall maturity score (1-5) and the gate status
- a score per pillar with checkable indicators (met / partial / absent / unknown, with evidence): agent instructions, build and verify, feedback speed, deterministic gates, docs and discoverability, security and governance (gate), agent extensions / supply chain (gate), observability
- the standard agentic workflow (work item to retro) and which steps the repository supports
- a timeline of harness milestones taken from git history
- strengths, gaps and prioritised recommendations

The two gate pillars cap the overall score at 3.0 while either scores 2 or lower. Indicators that cannot be read from the repository (branch protection, CI timings, flaky tests, issue quality) are reported as unknown, not guessed.

```sh
python src/harness-assessment/harness_assessment.py C:\Sources\my-repo
python src/harness-assessment/harness_assessment.py ~/src/my-repo --out my-repo.html --json my-repo.json
python src/harness-assessment/harness_assessment.py ~/src/my-repo --model sonnet
python src/harness-assessment/harness_assessment.py ~/src/my-repo --from-json my-repo.json   # re-render without calling Claude
```

**As a Claude Code skill.** `python src/install_skill.py harness-assessment` installs `src/harness-assessment/` as the skill `/harness-assessment <path>` (same options as the repo scout skill). It checks the setup, runs `harness_assessment.py` in the background (which in turn runs the read-only `assess` skill from `plugin/` in headless Claude) and summarises the JSON: overall score, the two gate pillars, every pillar, the main gaps and recommendations. The skill does not assess anything itself and renders nothing by hand, so the report is identical to running the script directly; it can only be started by you, because a run costs money. The `plugin/` `assess` skill remains what the script loads with `--plugin-dir`; it is not what you install.

The assessment is read-only: the run is allowed Read, Glob, Grep and read-only `git` commands, with Edit, Write and web tools denied. It starts with `--setting-sources user`, so hooks and settings of the assessed repository are not executed. A run takes several minutes and costs a few dollars on a large repository. Reports describe private repositories and are git-ignored (`harness-assessment-*.html`, `.json`).

### `repo_scout.py` (what is this repository and how does it run)

Takes the path of a repository and produces a briefing for someone who has never seen it. It runs thirteen read-only specialist scouts in parallel and audits every endpoint for data separation, each as its own headless Claude (`claude -p`) inside the repository with its own instructions (`plugin/agents/<scout>.md`) and a result shape enforced with `--json-schema`, and renders one self-contained HTML file with diagrams, optionally also JSON and the C4 model.

Requirements: Python 3.10+ without third-party packages, and the `claude` CLI on the PATH (logged in). Optional, for the live deep dives: `gh`, `glab`, `az` and `helm`, logged in.

The report answers:

1. **What it does**: purpose, users, main capabilities, external integrations
2. **Tech stack**: languages, frameworks, runtimes, databases, tooling, with versions and where each was found, plus findings on declared versus pinned versions and on stack sprawl
3. **Architecture**: style, components with location and responsibility, how they interact, main flow, patterns, plus findings on layering and dependency direction, coupling, module boundaries and documentation drift, drawn as diagrams: a C4 system context and container diagram, an integrations map (every external system with direction, mechanism, authentication and how its failure is handled) and a deployment view (nested environments, clusters and services with the containers they host); the same model is exported as Structurizr DSL (`--c4 workspace.dsl`, also embedded in the report)
4. **Deployment**: build and packaging, containers, IaC, CI/CD, environments, configuration and secrets, rollout and rollback, plus the deployment topology that is drawn as nested boxes in the deployment view (see 3)
5. **Security**: all ten OWASP Top 10 (2021) categories, encryption (in transit, at rest, key management, password hashing), data masking and minimisation (logs, API responses, non-production data), secrets in the repo, dependency hygiene, scans, container hardening (rated 1-5), plus **data isolation** between customers and between users (rated 1-5): the isolation model, a finding per layer (identity, API, business layer, data access, database, cache, jobs, files, search and exports, logs, admin access, tests) and concrete violations with how they could be exploited
6. **Database**: stores, access layer, schema management, main entities, consistency, backup evidence
7. **Scalability and resilience**: scalability is judged over six rated dimensions (module separation, data schema, tech stack, infrastructure, concurrency, parallelisation) plus statelessness, data access patterns, resource limits, backpressure and multi-tenant scaling, and ends in a verdict naming how far it scales as it stands, what limits it first and the change that lifts it; resilience is judged over ten rated dimensions (retry mechanisms, fallbacks and timeouts, connection loss handling, failure recovery, messaging, infrastructure, rollbacks, transactions, logging, data safety), lists every runtime dependency with what happens when it fails and whether that is handled, and ends in a verdict naming the first failure that is not handled
8. **Dependencies, licences and lifecycle**: package ecosystems with direct dependency counts and lockfiles, supply-chain hygiene (pinning, registries and dependency confusion, install scripts, pinned CI actions and base images, SBOM, Dependabot or Renovate, vulnerability scanning), licences with a risk against how the product is delivered (copyleft, commercial components), and end-of-life status of runtimes, frameworks and base images (rated 1-5; end-of-life dates come from the model's knowledge, not an online lookup, so verify them)
9. **AI integrations and MCP**: models and AI services with versions, MCP servers and clients, skills, tools and agents (runtime in the product or dev-time for coding agents), and findings on model choice and version pinning, data residency, fallbacks, prompt handling and injection defences, tokens and cost controls, logging, auditability, tool and MCP security, output handling, evaluation and governance (rated 1-5, or reported as "no AI found")
10. **Tests**: which test suites exist (unit, integration, API, UI, end-to-end, contract, performance, security) with counts, what is used for testing (frameworks, runners, mocking, coverage, e2e, load, mutation tools), whether the tests deliver actual value judged from a sample of real tests (assertion quality, over-mocking, skipped and flaky tests, tests that only check that nothing throws), the biggest untested risks (critical logic, tenant isolation, failure paths, migrations), coverage evidence and thresholds, CI gating and speed, test data, regression tests for bug fixes and how much recent change touches tests (rated 1-5). The tests are never run: the scout reads them, and with the CLIs it can look at CI run history for pass rates, durations and reruns
11. **Maintainability**: how safely and quickly the code can be changed and understood (rated 1-5). The harness measures size, an estimate of cyclomatic complexity and nesting per function, duplicated blocks (production and test code apart), debt markers (TODO, FIXME, HACK), suppressed warnings, commented-out code, the files that change most in the last 12 months with how many authors change them, and which analysers, formatters and linters are configured. These numbers are approximate (regular expressions, not parsers) and are shown in the report as such; the scout uses them to decide what to read and then judges the worst offenders: whether the complexity is essential or accidental, whether duplication is copy-paste or generated, god classes and coupling, readability and consistency, error handling, whether tooling is enforced (a configuration that is not enforced in CI or a hook counts as partial), change hotspots and bus factor, and whether a newcomer can build and run it as documented. It names the files that are hardest to change and what would help. Hard facts cap the rating: 20% or more duplicated production code caps it at 2.5 (12% at 3), ten production files over 2000 lines at 2.5 (three at 3), fifty functions with complexity over 30 at 2.5 (ten at 3)
12. **Logging, observability and audit trails**: whether the people who run the system can see what it does, diagnose a failure, detect abuse and later reconstruct who did what to which data (rated 1-5). The harness measures (counts and file names only, never the matched text) the logging, telemetry and tracing libraries, unstructured logging (`print`, `console.log`, `Console.WriteLine`), log messages built with string interpolation, correlation id markers, health and metrics endpoints, audit patterns (CreatedBy and ModifiedBy, audit log types, history tables, soft delete, event sourcing), whether the code around login and impersonation logs anything, swallowed exceptions (empty or silent handlers), possible sensitive or personal data in log calls, debug level in production configuration, and what the infrastructure code says about retention, diagnostic settings, alert rules and immutability. The scout reads what these point at and judges logging quality at the error paths, correlation, sensitive data in logs, telemetry and alerting, security-event and business audit trails, attribution, tamper-evidence and retention. Its key deliverable is an **audit trace**: it finds the three to five most sensitive operations in the code (money movement, permission change, impersonation, bulk export, deletion, key use), follows each through the code and says whether an audit record is written, what it holds, where it is stored and whether the actor could alter it. With the CLIs it also reads the live diagnostic settings, log retention (management plane only, never the logs), Application Insights retention, alert rules and storage immutability. Hard facts cap the rating: a sensitive operation without an audit record caps it at 3 (three of them at 2.5), 100 or more swallowed exceptions at 3, no logging framework at 2.5
13. **Data separation per endpoint**: the harness finds every endpoint without a model (ASP.NET MVC attributes and minimal APIs, Azure Functions HTTP triggers, SignalR hubs, Flask and FastAPI decorators, Express and Fastify routes, NestJS and Spring mappings) with what each declares about authentication (`[Authorize]`, `[AllowAnonymous]`, decorators, middleware, guards) and lists the places where data access can bypass tenant scoping (`IgnoreQueryFilters`, raw SQL, hand-made contexts). Auditors then read **every** endpoint, 25 at a time and in parallel: they open the handler, follow the call into the data access and decide whether the endpoint keeps customers apart and users apart within a customer: authentication, authorization, where the tenant comes from (the principal, or request input the caller controls), the object-level check (IDOR), whether each read and write is scoped, the user level inside the tenant, and leaks. Each endpoint gets a verdict (separated, violation, risk, public by design, not determined), a severity, and the audited details shown in a table of its own on the details page: method and route, file and line, what it declares, authentication and authorization, where the tenant comes from, the object check, the data scope, the user level, why, and evidence. Code that is not an endpoint but violates separation (an unscoped query, a job that runs across tenants) is listed too. An endpoint that could not be audited (a failed batch, over the limit) is "not determined", never "separated". Violations feed the data isolation rating (one reachable cross-customer violation caps it at 2) and the issues page

It ends with the top risks and prioritised recommendations. Every finding carries a status (good / partial / concern / unknown / n/a) and evidence (a file path, dependency or count). What the repository cannot show (production topology, cloud settings, real traffic) is marked unknown rather than guessed, and ratings describe the repository, not the running system. The scouts are told never to reproduce secret values they find. Documentation is treated as a claim, not as evidence: READMEs, ADRs, diagrams, comments and even names can be outdated, so every scout must verify what it reports in code, configuration, infrastructure code, CI definitions or live CLI output, reports documentation that the code contradicts as drift, marks anything it could only read in a document as `doc only:` and unverified (never rated good), and checks that a named mechanism (a filter, a policy, a retry, a test) is actually wired up and used.

```sh
python src/repo-scout/repo_scout.py C:\Sources\my-repo
python src/repo-scout/repo_scout.py ~/src/my-repo --out my-repo.html --json my-repo.json
python src/repo-scout/repo_scout.py ~/src/my-repo --model sonnet
python src/repo-scout/repo_scout.py ~/src/my-repo --c4 workspace.dsl     # also write the C4 model for Structurizr
python src/repo-scout/repo_scout.py ~/src/my-repo --md report.md         # also write the report as Markdown, with Mermaid diagrams
python src/repo-scout/repo_scout.py ~/src/my-repo --issues issues.html   # choose where the issues page goes (default: next to the report)
python src/repo-scout/repo_scout.py ~/src/my-repo --no-issues            # do not write the issues page
python src/repo-scout/repo_scout.py ~/src/my-repo --scope apps/api       # scout one deployable unit of a monorepo
python src/repo-scout/repo_scout.py ~/src/my-repo --only security,tests      # re-run two scouts, reuse the rest
python src/repo-scout/repo_scout.py ~/src/my-repo --skip ai,ops --jobs 4     # leave scouts out, run four at a time
python src/repo-scout/repo_scout.py ~/src/my-repo --no-cli                   # no live gh, glab, az or helm queries
python src/repo-scout/repo_scout.py ~/src/my-repo --only separation          # run the per-endpoint data separation audit again, reuse the scouts
python src/repo-scout/repo_scout.py ~/src/my-repo --no-endpoint-audit        # skip the endpoint audit (it costs about one model call per 25 endpoints)
python src/repo-scout/repo_scout.py ~/src/my-repo --endpoint-batch 15 --max-endpoints 300   # smaller batches, audit at most 300 endpoints
python src/repo-scout/repo_scout.py ~/src/my-repo --from-json my-repo.json   # re-render without calling Claude
python src/repo-scout/repo_scout.py ~/src/my-repo --verification-run          # verify the finished briefing in fresh sessions and correct it
python src/repo-scout/repo_scout.py ~/src/my-repo --from-json my-repo.json --verification-run --json my-repo-verified.json   # verify an existing report
```

The script runs the thirteen scouts itself, in parallel (`--jobs`, default 6), each as its own headless Claude (`claude -p`) in the repository: `architecture-scout`, `techstack-scout`, `dependency-scout`, `ai-scout`, `test-scout`, `maintainability-scout`, `observability-scout`, `security-scout`, `isolation-scout`, `scalability-scout`, `resilience-scout`, `data-scout` and `ops-scout` (instructions in `plugin/agents/`, each limited to Read, Glob, Grep, read-only `git` and the read-only CLI commands described below). Every scout returns only its own section of the briefing as structured output; the script copies those sections into the report unchanged, so nothing can be lost or retyped in a merge. One more call (`plugin/synthesis.md`) writes the overview, the risks and the recommendations from them: it carries over every high-severity finding and spot-checks the five most severe claims against the code (for a claimed secret it checks that the file is tracked and holds the pattern without printing the value). Orchestrating from a model with background subagents was tried first and dropped: the model ended its turn before the subagents had reported, was forced to return a result early, and rescheduled itself into a second run.

Every specialist can do live deep dives when the CLIs are installed and logged in, and says so in its evidence with a `live:` prefix. The invocation tells them which of `gh`, `glab`, `az` and `helm` exist. They check authentication first, query only this repository and the Azure resources and Helm releases named in its infrastructure code, and skip a tool that is missing or not logged in (the affected aspects become unknown). What they look for live: pipeline runs and branch protection (deployment, security), Dependabot and code-scanning alert counts and Azure Defender findings (security), data-store RBAC, firewall and public-access settings and per-tenant container counts (data isolation), SKUs, backup and failover settings and Cosmos partition keys and indexing (database), actual replicas, autoscale settings and 30 days of utilisation metrics (scalability), and zone redundancy, alert rules, dead-letter and error metrics, failed deployments and rollback history (resilience).

Only read verbs are allowed (`list`, `show`, `view`, `status`, `history`, `az monitor metrics list`, plain GET API calls, and `az rest` GET against `https://management.azure.com/` only). Secrets, keys, tokens, connection strings, app settings, CI variables, Helm values, secret-scanning alerts, logs and every data-plane command (blobs, queues, rows) are blocked by deny rules, and the agents are told to report people and customer identifiers as counts. Not included on purpose: `kubectl` (a plain `get -o yaml` prints environment values) and `curl` (it would send requests to arbitrary live hosts). The runs use your own credentials, so a report can describe a live environment: use `--no-cli` to switch the deep dives off.

Before the scouts start, the script gathers facts without a model (`scout_facts.py`, about 5 to 30 seconds) and gives them to every scout as verified starting points: the languages by file count, exact counts of tests, skipped tests and assertions, the direct dependencies per ecosystem and whether a lockfile is committed, CI, container, IaC and documentation files, how many third-party actions are pinned to a commit, the base images of the Dockerfiles, AI SDK markers, git activity over the last 12 months (authors, the share of changes that touch both source and tests, whether bug fixes come with a test), and a secret scan over every tracked text file. Only the maintainability scout also receives the maintainability measurements, only the observability scout the observability measurements, and only the isolation scout the endpoint inventory and the places that can bypass scoping, so the other scouts' prompts stay small. The scan reports file, kind and number of hits and never the matched text; the security scout classifies each hit by reading the file. Scouts interpret the facts instead of rediscovering them, which is what keeps repeated runs consistent (an earlier model-only run once missed a committed connection string that the scan now always lists). The facts are kept in `_facts.json` next to the per-scout results.

Two checks run after the merge, with no model (`scout_quality.py`). **Evidence check**: every file path a finding cites is looked up in the repository. A citation is flagged when the file name exists nowhere in the repository (directory abbreviations, paths with spaces, bare extensions and claims of an absence such as "no CODEOWNERS" are not held against a finding), and the report marks those findings and says how many citations failed. **Derived ratings**: the 1 to 5 ratings are computed from the findings instead of being picked by the model: good counts 1, partial 0.5, unknown 0.4, concern 0, the mean is mapped onto 1 to 5 and capped by hard facts (a committed secret caps security at 2.5, a reachable cross-customer violation caps isolation at 2, an end-of-life runtime caps dependencies at 3, high-severity test gaps cap tests at 3 or 2.5, a high-risk licence caps dependencies at 2.5). Scalability and resilience are the mean of their dimension ratings, each derived from its own findings when there are at least two. Each rated section says how its rating was derived and what the scout itself had said. Sections with fewer than three findings keep the scout's rating.

**As a Claude Code skill.** `src/repo-scout/` is also a skill folder (`SKILL.md`). `python src/install_skill.py repo-scout` copies the program, the scout instructions and `SKILL.md` to `~/.claude/skills/repo-scout` (`--project DIR` installs it into a repository's `.claude/skills` instead, `--dest` anywhere else; run it again to update; `--list` shows what can be installed). In a new Claude Code session `/repo-scout <path> [options]` then checks the setup, picks `repo_scout.py` or `scout_workspace.py` (a folder with `.gitmodules`), tells you the cost, runs the Python in the background, and summarises the result from the JSON. The skill does not scout anything itself: the thirteen scouts, the facts, the ratings and `render_html` are the same code, so the report is identical to running the script by hand. The skill can only be started by you (`disable-model-invocation`), because a run costs money.

**Verification run** (`--verification-run`, `scout_verify.py`). The scouts and the synthesis each work in one context and can be wrong: a control that lives in a base class or middleware is missed, a finding is overstated, a citation points at the wrong line. With the flag, once the briefing is complete, every claim that carries a statement (findings, gaps, isolation violations, integrations, the overview, risks, and endpoint verdicts that are a violation or a risk) is handed to a new `claude -p` session that has none of the scouts' context: only the claim, its evidence and the repository (`plugin/verify.md`, read-only like the scouts). The verifier reads the code again, tries to disprove the claim, and answers `confirmed`, `corrected` (new text, evidence, severity or status), `refuted` (with the file and line that show otherwise) or `unverifiable`. The answers are applied to the briefing before anything is written, so the HTML report, the issues page, the Markdown, the C4 file and the JSON all carry the corrected content; refuted findings are removed (an endpoint keeps its row and gets the verdict the code supports), a refutation without a reason is not trusted, the evidence check and the derived ratings are run again on the corrected findings, and a Verification section lists what was changed, why and what could not be verified. Claims are checked most serious first, grouped by section, `--verify-batch` per session (default 10) and at most `--verify-max-claims` in total (default 150; the rest is reported as not checked); `--verify-model` picks another model for the verifiers (for example a stronger one than the scouts used). A failed verification session leaves its claims as they were. Endpoints that the audit found separated are not re-checked, and the section summaries and the overview text are not rewritten, so they can still describe a finding that was removed: the Verification section says so. `--verification-run` also works together with `--from-json`, to verify a report you already have without scouting again, and is passed on by `scout_workspace.py`. Cost scales with the number of claims: one measured run checked 4 claims for $0.08 in 17 seconds, so a full 150-claim pass is a few dollars per repository, comparable to the scout run itself; lower `--verify-max-claims` to cap it.

Each scout has its own timeout (`--timeout`, default 900 s) and turn limit (`--max-turns`, default 60). If a scout finishes but does not return its result, its session is resumed to ask for it (cheap, the context is cached); if a scout fails or times out, the report marks its section as not assessed and says so at the top, instead of losing the run. Results are kept per scout in `.cache/repo-scout/<repo>/` (git-ignored): `--only security,tests` re-runs just those scouts, `--skip ai` leaves some out and `--reuse` runs only the scouts that have no result yet; the others are taken from the last run. The endpoint audit is a stage of its own in this scheme (`--only separation`, `--skip separation`) and its result is kept in `separation.json` next to them. `--parts-dir DIR` changes where those results are kept, and `--dump-raw DIR` saves the raw output of every attempt for debugging. Session transcripts are kept by Claude Code in its normal project folder for the scouted path.

**The issues page.** Next to the report the tool writes a second page, `<report>-issues.html`, with every issue of the briefing as one flat, prioritised list: security first, then data isolation, then dependencies and licences, resilience, scalability, tests, maintainability, architecture, deployment, database, AI, tech stack and the overall risks. An issue is a finding that is a concern or only partly met, a violation, an untested risk, a risk, a dependency whose failure is not handled, an end-of-life component, a risky licence or a maintainability hotspot; findings that could not be determined are not issues, they are only counted. Each issue has an id (`SEC-01`, `ISO-02`, ...), a severity, the finding, its evidence with the same check marks as in the report, and what would help where a scout said so. A concern is high in security and data isolation and medium elsewhere, a partly met finding is one step lower, and violations, gaps and risks keep the severity their scout gave them. The page opens with a table of the issues per section, and has a search box and a severity filter. The main report links to it (first item of the contents bar and in the risks section) and it links back; `--issues FILE` chooses where it goes and `--no-issues` skips it.

The report is one self-contained HTML file with a toolbar (search the findings, show only concerns, partial or unknown findings, collapse or expand all sections; sections also fold when you click their heading), a print stylesheet that always prints in a light palette and shows every section, and the diagrams described above: C4 level 1 and 2, C4 level 3 for the three or four most complex containers, the integrations map and the deployment view. Relations that name elements which are not listed are not silently dropped: the report says how many were left out and which. `--md FILE` writes the same briefing as Markdown with Mermaid diagrams, which GitHub, GitLab and Azure DevOps wikis render, and `--c4 FILE` writes the Structurizr DSL; both are also embedded in the HTML. The only script in the report only filters and folds what is on the page; without scripting everything simply stays visible.

`--scope apps/api` scouts one folder of a monorepo: the scouts work in that folder, the facts and the secret scan cover only it, and they may read shared files outside it (a parent `Directory.Build.props`, shared libraries) when that folder depends on them and then say so. Results are kept per scope.

**Workspaces of submodules.** `python src/repo-scout/scout_workspace.py <workspace>` reads `.gitmodules` and runs the scout on every checked-out submodule (`git submodule update --init` first), each with its own report and issues page, written to `repo-scout-<workspace>/`. It ends with `index.html`, which lists every repository side by side: kind, ratings per section, endpoint violations, issue counts and links, most serious security issues first. Options: `--out` (folder), `--repos` (repositories at the same time, default 2) and `--jobs` (scouts per repository, default 6), `--only` and `--skip` (comma separated submodule names; the index still lists all of them), `--force` (scout again; without it a repository that already has a report is kept, so an interrupted run can be resumed), `--no-endpoint-audit`, `--no-cli` and `--model`, which are passed on to every repository. The scout reports what is checked out, not the commit the workspace records. Expect roughly $2 per repository plus the endpoint audit.

**Evaluation.** `evals/` holds a small multi-tenant invoicing app with problems planted on purpose, 48 checks in all (some are about what the scouts must extract, the quality of the result or a decoy that must not be reported, rather than a planted problem): (a committed connection string, an invoice endpoint without an account check, an unauthenticated admin export, SQL built with an f-string, a tenant filter that nothing calls, a README and an ADR that the code contradicts, an end-of-life Python, an AGPL dependency, tag-pinned actions, an outbound call without timeout or retry, tests that assert nothing, an AI call that puts customer notes into the prompt, insecure Bicep settings, an impersonation endpoint open to any signed-in user, the login code that logs the password and swallows exceptions, and for maintainability a 190-line function with 30 branches, a block copied between two files, debt markers, suppressed warnings and commented-out code) and `evals/expected.py` says what each scout has to report about them. `python src/repo-scout/evals/run_eval.py` builds the app in a temporary repository, runs the scouts, and prints which planted problems were found, per scout (`--only` to run some, `--min-recall` to fail below a threshold, `--score briefing.json` to score an existing briefing with no model and no cost). Run it before and after changing a scout's instructions; one run is one sample of a model, so compare trends over a few runs. The fixture assembles its secret-looking value at run time, so no secret literal sits in this repository.

The run is read-only in the same way as the harness assessment (Read, Glob, Grep and read-only `git`; Edit, Write and web tools denied; `--setting-sources user` so the repository's own hooks do not run). Reports describe private repositories, so the report files (`repo-scout-*.html`, `.json`, `.dsl`), the per-scout results (`.cache/`) and the raw debug output (`raw-*`) are git-ignored.
