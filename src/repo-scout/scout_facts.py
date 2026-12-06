"""
Deterministic facts about a repository, gathered in Python without a model.

The scouts get these as verified starting points, so that counts, file lists and the secret scan are the same on every run
and the model spends its turns on interpretation. Nothing here executes repository code, and the secret scan reports
only file, kind and number of hits: never the matched text.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import scout_endpoints
import scout_maintainability
import scout_observability

SKIP_DIRS = {".git", "node_modules", "bin", "obj", "dist", "build", "__pycache__", ".venv", "venv", ".idea", ".vs", "packages", "coverage", "test-results"}
MAX_TEXT_BYTES = 400_000
MAX_FILES_READ = 4000
BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".gz", ".7z", ".dll", ".exe", ".pdb", ".woff", ".woff2", ".ttf",
              ".eot", ".mp4", ".mov", ".nupkg", ".snk", ".pfx", ".p12", ".jar", ".class", ".so", ".dylib", ".bin", ".xlsx", ".docx",
              ".pptx", ".msix", ".msi", ".vhdx", ".svg", ".map"}

LANGUAGES = {".cs": "C#", ".vb": "VB.NET", ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript", ".jsx": "JavaScript",
             ".mjs": "JavaScript", ".py": "Python", ".java": "Java", ".kt": "Kotlin", ".go": "Go", ".rs": "Rust", ".rb": "Ruby",
             ".php": "PHP", ".swift": "Swift", ".cpp": "C++", ".cc": "C++", ".c": "C", ".h": "C/C++", ".scala": "Scala", ".sql": "SQL",
             ".ps1": "PowerShell", ".sh": "Shell", ".bicep": "Bicep", ".tf": "Terraform", ".html": "HTML", ".css": "CSS", ".scss": "SCSS",
             ".razor": "Razor", ".cshtml": "Razor", ".xaml": "XAML", ".vue": "Vue", ".dart": "Dart"}

SECRET_SPECIFIC = {
    "private key block": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "AWS access key id": r"\bAKIA[0-9A-Z]{16}\b",
    "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{30,}\b",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    "JWT": r"\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}",
    "App Configuration connection string": r"Endpoint=https://[^;\s]+;Id=[^;\s]+;Secret=[^;\s\"']+",
    "storage connection string": r"DefaultEndpointsProtocol=\w+;[^\"'\n]*AccountKey=[^;\"'\s]{20,}",
    "URL with credentials": r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?)://[^/\s:@\"']+:[^@\s\"']{3,}@",
    "SQL connection string with password": r"(?i)(?:Server|Data Source)=[^;\"'\n]+;[^\"'\n]*(?:Password|Pwd)=[^;\"'\s]{3,}",
    "Application Insights instrumentation key": r"InstrumentationKey=[0-9a-fA-F-]{36}",
}
SECRET_SPECIFIC_RE = {k: re.compile(v) for k, v in SECRET_SPECIFIC.items()}
# generic key = value in configuration-like files only (in source code it matches variable names and is mostly noise)
GENERIC_CONFIG_EXT = {".json", ".yml", ".yaml", ".xml", ".config", ".properties", ".ini", ".toml", ".tfvars", ".env", ".ps1", ".sh",
                      ".settings", ".cfg", ".conf", ".bicepparam"}
SECRET_GENERIC_RE = re.compile(r"(?i)\b[\w.-]*(?:secret|password|passwd|pwd|token|api[_-]?key|access[_-]?key|account[_-]?key|private[_-]?key)[\w.-]*[\"']?\s*[=:]\s*[\"']?([^\s\"';,]{8,})")
PLACEHOLDER_RE = re.compile(r"(?i)^https?://[^@\s]*$|^[$<{%@*]|changeme|your[_-]|example|placeholder|x{4,}|dummy|redacted|todo|\*\*\*|^\$\(|\bnull\b|^none$|^true$|^false$")

TEST_PATH_RE = re.compile(r"(?i)(^|/)(tests?|__tests__|spec|specs|e2e|integration[-_]?tests?)(/|$)|\.(test|spec)\.[jt]sx?$|tests?\.(cs|vb)$|(^|/)test_[^/]*\.py$|_test\.(go|py)$|\.tests?(/|$)")
TEST_MARKERS = {
    ".cs": (r"\[(Fact|Theory|Test|TestMethod|TestCase|DataTestMethod)\b", r"\[(Fact|Theory)\(Skip|\[Ignore\b|Skip\s*=", r"\bAssert\.|\.Should\(|Assert\w*\("),
    ".vb": (r"<(Fact|Theory|Test|TestMethod|TestCase)\b", r"<Ignore\b|Skip\s*:?=", r"\bAssert\.|\.Should\("),
    ".ts": (r"\b(it|test)\s*(\.each\([^)]*\))?\s*\(", r"\b(xit|xtest|xdescribe)\s*\(|\.skip\s*\(", r"\bexpect\s*\(|\bassert"),
    ".js": (r"\b(it|test)\s*(\.each\([^)]*\))?\s*\(", r"\b(xit|xtest|xdescribe)\s*\(|\.skip\s*\(", r"\bexpect\s*\(|\bassert"),
    ".py": (r"(?m)^\s*(async\s+)?def test_", r"@pytest\.mark\.skip|@unittest\.skip|pytest\.skip\(", r"(?m)^\s*assert\b|self\.assert|pytest\.raises"),
    ".java": (r"@Test\b|@ParameterizedTest\b", r"@Disabled\b|@Ignore\b", r"\bassert\w*\(|assertThat\("),
    ".kt": (r"@Test\b", r"@Disabled\b|@Ignore\b", r"\bassert\w*\(|assertThat\("),
    ".go": (r"(?m)^func Test\w+\(", r"t\.Skip\(", r"\bt\.(Error|Fatal)\w*\(|assert\."),
}
TEST_MARKERS[".tsx"] = TEST_MARKERS[".jsx"] = TEST_MARKERS[".ts"]
TEST_MARKER_RE = {k: tuple(re.compile(p) for p in v) for k, v in TEST_MARKERS.items()}
COVERAGE_FILES = {"coverlet.runsettings", ".coveragerc", "codecov.yml", ".codecov.yml", "sonar-project.properties", ".nycrc", "jest.config.js",
                  "jest.config.ts", "jest.config.mjs", "vitest.config.ts", "karma.conf.js", "pytest.ini", "tox.ini", "setup.cfg", "stryker-config.json"}

LOCKFILES = {"package-lock.json": "npm", "yarn.lock": "npm", "pnpm-lock.yaml": "npm", "packages.lock.json": "NuGet", "poetry.lock": "pip",
             "Pipfile.lock": "pip", "uv.lock": "pip", "go.sum": "Go", "Cargo.lock": "Rust", "Gemfile.lock": "Ruby", "composer.lock": "PHP",
             "gradle.lockfile": "Java", "pom.xml.lock": "Java"}
AI_MARKERS = {
    "OpenAI / Azure OpenAI": r"(?i)\bopenai\b|azure\.ai\.openai|gpt-[345]",
    "Anthropic": r"(?i)\banthropic\b|claude-[a-z0-9-]+",
    "Google Gemini / Vertex": r"(?i)google[._-]generativeai|google\.genai|vertexai|gemini-",
    "AWS Bedrock": r"(?i)bedrock-runtime|BedrockRuntime|amazon\.bedrock",
    "LangChain / LlamaIndex": r"(?i)langchain|llama[_-]?index",
    "Semantic Kernel / Microsoft.Extensions.AI": r"SemanticKernel|Microsoft\.Extensions\.AI",
    "Hugging Face / local models": r"(?i)huggingface|transformers\b|onnxruntime|ollama",
    "Vector store": r"(?i)pgvector|pinecone|qdrant|chromadb|azure\.search\.documents|weaviate",
    "MCP": r"(?i)modelcontextprotocol|\bMcpServer\b|mcp\.json|@modelcontextprotocol",
}
AI_MARKER_RE = {k: re.compile(v) for k, v in AI_MARKERS.items()}


def _run(args: list[str], cwd: Path, timeout: int = 60) -> str:
    try:
        r = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def tracked_files(scope: Path) -> list[str]:
    """Tracked files below `scope` as paths relative to it (forward slashes); a plain walk when it is not a git repository."""
    out = _run(["git", "ls-files", "-z"], scope)
    if out:
        return sorted(f for f in out.split("\0") if f)
    files = []
    for root, dirs, names in os.walk(scope):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        files += [str((Path(root) / n).relative_to(scope)).replace("\\", "/") for n in names]
    return sorted(files)


def read_text(path: Path) -> str | None:
    try:
        if path.suffix.lower() in BINARY_EXT or path.stat().st_size > MAX_TEXT_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:4096]:
        return None
    return data.decode("utf-8", errors="replace")


def languages(files: list[str]) -> list[dict]:
    counts: dict[str, int] = {}
    for f in files:
        lang = LANGUAGES.get(Path(f).suffix.lower())
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
    total = sum(counts.values()) or 1
    return [{"language": k, "files": v, "share": round(v / total, 3)} for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:10]]


def scan_secrets(files: list[str], scope: Path, texts: dict[str, str]) -> list[dict]:
    """Where credential-like values are committed: file, kind and number of hits. Never the matched text."""
    found: dict[tuple[str, str], list[int]] = {}
    for f in files:
        text = texts.get(f)
        if not text:
            continue
        spans: list[tuple[int, int]] = []
        for kind, rx in SECRET_SPECIFIC_RE.items():
            ms = list(rx.finditer(text))
            if ms:
                found.setdefault((f, kind), [0, 0])[0] += len(ms)
                spans += [m.span() for m in ms]
        if Path(f).suffix.lower() in GENERIC_CONFIG_EXT or Path(f).name.lower().startswith(".env"):
            # a generic match inside a specific one is the same secret: count it once
            hits = [m.group(1) for m in SECRET_GENERIC_RE.finditer(text) if not any(a < m.end() and m.start() < b for a, b in spans)]
            real = [v for v in hits if not PLACEHOLDER_RE.search(v)]
            if real:
                found.setdefault((f, "credential-like key=value in a configuration file"), [0, 0])[0] += len(real)
            if hits and len(hits) > len(real):
                found.setdefault((f, "credential-like key=value in a configuration file"), [0, 0])[1] += len(hits) - len(real)
    out = [{"file": f, "kind": k, "hits": v[0], "placeholder_like": v[1], "in_test_code": bool(TEST_PATH_RE.search(f))}
           for (f, k), v in found.items()]
    # recognisable secret formats first, then generic key=value hits, and test code after real code
    out.sort(key=lambda x: (x["kind"].startswith("credential-like"), x["in_test_code"], -x["hits"], x["file"]))
    return out[:60]


def sensitive_names(files: list[str]) -> list[str]:
    rx = re.compile(r"(?i)(^|/)(\.env[^/]*|[^/]*\.(pfx|p12|pem|key|jks|keystore|snk|tfvars|publishsettings)|id_rsa[^/]*|[^/]*credential[^/]*|[^/]*secret[^/]*)$")
    return [f for f in files if rx.search(f)][:40]


def tests(files: list[str], scope: Path, texts: dict[str, str]) -> dict:
    test_files = [f for f in files if TEST_PATH_RE.search(f) and Path(f).suffix.lower() in TEST_MARKER_RE]
    total = skipped = asserts = 0
    without_assert: list[str] = []
    by_ext: dict[str, int] = {}
    for f in test_files:
        text = texts.get(f)
        if text is None:
            continue
        mark, skip, assertion = TEST_MARKER_RE[Path(f).suffix.lower()]
        n, s, a = len(mark.findall(text)), len(skip.findall(text)), len(assertion.findall(text))
        total += n
        skipped += s
        asserts += a
        by_ext[Path(f).suffix.lower()] = by_ext.get(Path(f).suffix.lower(), 0) + n
        if n and not a:
            without_assert.append(f)
    names = {Path(f).name for f in files}
    return {"test_files": len(test_files), "tests": total, "skipped_markers": skipped, "assertion_tokens": asserts,
            "tests_by_extension": by_ext, "test_files_without_any_assertion": without_assert[:15],
            "coverage_or_test_config_files": sorted(names & COVERAGE_FILES)}


def manifests(files: list[str], scope: Path, texts: dict[str, str]) -> list[dict]:
    eco: dict[str, dict] = {}

    def add(name: str, manifest: str, direct: int) -> None:
        e = eco.setdefault(name, {"ecosystem": name, "manifests": [], "direct_dependencies": 0, "lockfiles": []})
        e["manifests"].append(manifest)
        e["direct_dependencies"] += direct

    for f in files:
        name, text = Path(f).name, texts.get(f)
        if name in LOCKFILES:
            eco.setdefault(LOCKFILES[name], {"ecosystem": LOCKFILES[name], "manifests": [], "direct_dependencies": 0, "lockfiles": []})["lockfiles"].append(f)
        if text is None:
            continue
        if name == "package.json":
            try:
                d = json.loads(text)
                add("npm", f, len(d.get("dependencies") or {}) + len(d.get("devDependencies") or {}))
            except (json.JSONDecodeError, AttributeError):
                add("npm", f, 0)
        elif re.fullmatch(r"requirements[^/]*\.txt", name):
            add("pip", f, sum(1 for l in text.splitlines() if l.strip() and not l.lstrip().startswith(("#", "-"))))
        elif name == "pyproject.toml":
            add("pip", f, len(re.findall(r'(?m)^\s*"[A-Za-z0-9_.\-\[\]]+\s*[<>=!~]', text)))
        elif name.endswith((".csproj", ".vbproj", ".fsproj")):
            add("NuGet", f, len(re.findall(r"<PackageReference\b", text)))
        elif name == "Directory.Packages.props":
            add("NuGet", f, len(re.findall(r"<PackageVersion\b", text)))
        elif name == "go.mod":
            add("Go", f, len(re.findall(r"(?m)^\s+[\w.\-/]+\s+v[\w.\-+]+", text)))
        elif name == "pom.xml":
            add("Maven", f, len(re.findall(r"<dependency>", text)))
        elif name == "build.gradle" or name == "build.gradle.kts":
            add("Gradle", f, len(re.findall(r"(?m)^\s*(implementation|api|compileOnly|runtimeOnly|testImplementation)\b", text)))
        elif name == "Cargo.toml":
            add("Rust", f, len(re.findall(r"(?m)^[\w\-]+\s*=\s*(\"|\{)", text.split("[dependencies]")[-1].split("\n[")[0])) if "[dependencies]" in text else 0)
        elif name == "Gemfile":
            add("Ruby", f, len(re.findall(r"(?m)^\s*gem\s+['\"]", text)))
        elif name == "composer.json":
            add("PHP", f, len((json.loads(text).get("require") or {}) if text.strip().startswith("{") else {}))
    out = []
    for e in eco.values():
        e["manifests"] = e["manifests"][:12]
        e["lockfile_committed"] = bool(e["lockfiles"])
        e["lockfiles"] = e["lockfiles"][:6]
        out.append(e)
    return sorted(out, key=lambda e: e["ecosystem"])


def delivery(files: list[str], scope: Path, texts: dict[str, str]) -> dict:
    lower = [f.lower() for f in files]
    has = lambda pred: [f for f, l in zip(files, lower) if pred(l)][:12]
    workflows = [f for f in files if re.search(r"(?i)(^|/)\.github/workflows/[^/]+\.ya?ml$", f)]
    pinned = tagged = 0
    for f in workflows:
        for m in re.finditer(r"(?m)^\s*-?\s*uses:\s*([^\s#]+)", texts.get(f) or ""):
            ref = m.group(1)
            if ref.startswith("./") or ref.startswith("docker://"):
                continue
            if re.search(r"@[0-9a-f]{40}$", ref):
                pinned += 1
            else:
                tagged += 1
    dockerfiles = [f for f in files if re.search(r"(?i)(^|/)Dockerfile[^/]*$|\.dockerfile$", f)]
    bases = []
    for f in dockerfiles:
        for m in re.finditer(r"(?mi)^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)", texts.get(f) or ""):
            img = m.group(1)
            if img.lower() != "scratch" and "$" not in img:
                bases.append({"file": f, "image": img, "digest_pinned": "@sha256:" in img})
    return {
        "ci": has(lambda l: bool(re.search(r"(^|/)(\.github/workflows/|azure-pipelines|\.gitlab-ci|jenkinsfile|\.circleci/|bitbucket-pipelines)", l))),
        "github_actions": {"workflows": len(workflows), "third_party_actions_pinned_to_sha": pinned, "third_party_actions_tagged_only": tagged},
        "dockerfiles": dockerfiles[:12], "docker_base_images": bases[:20],
        "compose": has(lambda l: bool(re.search(r"(^|/)(docker-)?compose[^/]*\.ya?ml$", l))),
        "helm_charts": has(lambda l: l.endswith("chart.yaml")), "kubernetes_manifests": [f for f in files if re.search(r"(?i)(^|/)(k8s|kubernetes|manifests?)/[^/]+\.ya?ml$", f)][:12],
        "terraform": has(lambda l: l.endswith(".tf")), "bicep": has(lambda l: l.endswith(".bicep")), "arm_templates": has(lambda l: l.endswith("azuredeploy.json")),
        "dependency_update_config": has(lambda l: bool(re.search(r"(^|/)(\.github/dependabot\.ya?ml|renovate\.json5?|\.renovaterc)", l))),
        "codeowners": has(lambda l: l.endswith("codeowners")), "security_policy": has(lambda l: l.endswith("security.md")),
        "licence_files": has(lambda l: bool(re.search(r"(^|/)(licen[sc]e|copying|notice|third[-_]?party)[^/]*$", l))),
        "agent_instruction_files": has(lambda l: bool(re.search(r"(^|/)(agents\.md|claude\.md|\.claude/|\.cursor/|\.github/copilot-instructions\.md|\.mcp\.json)", l))),
        "docs": {"readmes": len(has(lambda l: l.endswith("readme.md"))), "adr_files": len([f for f in lower if re.search(r"(^|/)(adr|adrs|decisions)/", f)]),
                 "docs_folder_files": len([f for f in lower if f.startswith("docs/") or "/docs/" in f])},
    }


def ai_markers(files: list[str], texts: dict[str, str]) -> list[dict]:
    hits: dict[str, list[str]] = {}
    for f in files:
        text = texts.get(f)
        if not text:
            continue
        for name, rx in AI_MARKER_RE.items():
            if rx.search(text):
                hits.setdefault(name, []).append(f)
    return [{"marker": k, "files": len(v), "examples": v[:4]} for k, v in sorted(hits.items(), key=lambda kv: -len(kv[1]))]


def git_stats(scope: Path) -> dict:
    if _run(["git", "rev-parse", "--is-inside-work-tree"], scope).strip() != "true":
        return {"git": False}
    log = _run(["git", "log", "--since=12.months", "--name-only", "--pretty=format:@@%ae|%s"], scope, 120)
    commits = authors = both = fixes = fixes_with_tests = 0
    emails: set[str] = set()
    for block in log.split("@@")[1:]:
        lines = block.strip().splitlines()
        if not lines or "|" not in lines[0]:
            continue
        email, subject = lines[0].split("|", 1)
        paths = [l for l in lines[1:] if l.strip()]
        commits += 1
        emails.add(email.lower())
        touches_test = any(TEST_PATH_RE.search(p) for p in paths)
        touches_src = any(not TEST_PATH_RE.search(p) and Path(p).suffix.lower() in LANGUAGES for p in paths)
        both += touches_test and touches_src
        if re.search(r"(?i)\b(fix|bug|hotfix|regression)\b", subject):
            fixes += 1
            fixes_with_tests += touches_test
    return {"git": True, "total_commits": int(_run(["git", "rev-list", "--count", "HEAD"], scope).strip() or 0),
            "commits_last_12_months": commits, "distinct_authors_last_12_months": len(emails),
            "share_of_recent_commits_touching_source_and_tests": round(both / commits, 2) if commits else None,
            "fix_commits_last_12_months": fixes, "fix_commits_that_touch_tests": fixes_with_tests}


def gather(scope: Path) -> dict:
    """All facts about the files below `scope`."""
    files = tracked_files(scope)
    texts: dict[str, str] = {}
    for f in files[:MAX_FILES_READ * 3]:
        if len(texts) >= MAX_FILES_READ:
            break
        t = read_text(scope / f)
        if t is not None:
            texts[f] = t
    inventory = scout_endpoints.inventory(files, texts)
    return {
        "tracked_files": len(files), "text_files_read": len(texts),
        "languages_by_file_count": languages(files),
        "secret_scan": {"note": "files and kinds only, never values; classify each by reading the file without printing the value",
                        "hits": scan_secrets(files, scope, texts), "sensitive_file_names_tracked": sensitive_names(files)},
        "tests": tests(files, scope, texts),
        "package_ecosystems": manifests(files, scope, texts),
        "delivery_and_docs": delivery(files, scope, texts),
        "ai_markers": ai_markers(files, texts),
        "git_activity": git_stats(scope),
        "maintainability": scout_maintainability.gather(scope, files, texts),
        "observability": scout_observability.gather(files, texts),
        "endpoints": scout_endpoints.summary(inventory),
        "data_access": {"bypass_sites": inventory["bypass_sites"][:60], "scoping_mechanisms": inventory["scoping"]},
        "_endpoint_inventory": inventory,   # the full list, for the separation audit; keys with an underscore never go into a prompt
    }


def format_facts(facts: dict, limit: int = 9000, exclude: tuple = (), only: tuple | None = None) -> str:
    """The facts as compact JSON for a prompt. `exclude` and `only` choose the sections: every scout needs the same base facts,
    only the maintainability scout needs the maintainability measurements."""
    data = {k: v for k, v in facts.items() if not k.startswith("_") and k not in exclude and (only is None or k in only)}
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= limit:
        return text
    if "delivery_and_docs" in data:
        data["delivery_and_docs"] = {k: (v[:4] if isinstance(v, list) else v) for k, v in data["delivery_and_docs"].items()}
    if "secret_scan" in data:
        data["secret_scan"] = {**data["secret_scan"], "hits": data["secret_scan"]["hits"][:25]}
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))[:limit]
