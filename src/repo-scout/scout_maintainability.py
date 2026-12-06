"""
Maintainability measurements, gathered in Python without a model: how big and how complex the code is, how much of it is
copy-pasted, how much debt is marked in it, how many warnings are suppressed, where it changes most often and who changes it.

The numbers are approximations (regular expressions, not parsers) and are labelled as such in the report. They are meant to point
the maintainability scout at the places worth reading, and to give the rating hard facts to stand on.
"""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

BRACE_EXTS = {".cs", ".java", ".kt", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".go", ".rs", ".php", ".swift", ".scala", ".cpp", ".cc", ".c", ".h"}
CODE_EXTS = BRACE_EXTS | {".py", ".vb", ".rb", ".sql", ".ps1", ".sh", ".dart"}
GENERATED = re.compile(r"(?i)(\.min\.|\.designer\.|\.g\.cs$|\.generated\.|(^|/)(migrations?|node_modules|wwwroot/lib|dist|build|bin|obj|vendor|testdata|test-data)/|bundle\.|\.pb\.|_pb2\.|\.d\.ts$)")
TEST_PATH = re.compile(r"(?i)(^|/)(tests?|__tests__|spec|specs|e2e)(/|$)|\.(test|spec)\.[jt]sx?$|tests?\.(cs|vb)$|(^|/)test_[^/]*\.py$|_test\.(go|py)$|\.tests?(/|$)")
CONTROL = {"if", "for", "foreach", "while", "switch", "catch", "using", "lock", "return", "else", "do", "elif", "when", "fixed", "unless", "sizeof", "typeof", "nameof",
           "await", "new", "throw", "yield", "case", "select", "with"}

SIG_BRACE = re.compile(r"^\s*(?:[\w\[\]<>,.?:*&@()\s]+?\s)?(\w+)\s*\(([^;{}]*)\)\s*(?::[^{;]*|where [^{;]*|=>\s*)?\s*(\{)?\s*$")
SIG_JS = [re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w*)\s*\("),
          re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::\s*[^=]+)?=>\s*\{\s*$")]
SIG_PY = re.compile(r"^(\s*)(?:async\s+)?def\s+(\w+)\s*\(")
SIG_VB = re.compile(r"(?i)^\s*(?:(?:Public|Private|Protected|Friend|Shared|Overrides|Overridable|Shadows|Async|Overloads|MustOverride)\s+)*(Sub|Function)\s+(\w+)")
END_VB = re.compile(r"(?i)^\s*End\s+(Sub|Function)\b")
DECISION_BRACE = re.compile(r"\b(?:if|for|foreach|while|case|catch)\b|&&|\|\||\?\?|\?(?![.?\[])")
DECISION_PY = re.compile(r"\b(?:if|elif|for|while|except|and|or|case)\b")
DECISION_VB = re.compile(r"(?i)(?<!end )\b(?:If|ElseIf|For|ForEach|While|Case|Catch|AndAlso|OrElse)\b")  # "End If" closes a decision, it is not one
STRING = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
LINE_COMMENT = re.compile(r"(//|#).*$")

MARKERS = re.compile(r"\b(TODO|FIXME|HACK|XXX|WORKAROUND|TEMP HACK|KLUDGE)\b")
SUPPRESSIONS = {
    "#pragma warning disable": r"#pragma\s+warning\s+disable", "SuppressMessage": r"\[(?:assembly:\s*)?(?:System\.Diagnostics\.CodeAnalysis\.)?SuppressMessage",
    "eslint-disable": r"eslint-disable", "@ts-ignore / @ts-nocheck / @ts-expect-error": r"@ts-(?:ignore|nocheck|expect-error)", "noqa": r"#\s*noqa\b",
    "type: ignore": r"#\s*type:\s*ignore", "pylint: disable": r"#\s*pylint:\s*disable", "SuppressWarnings": r"@SuppressWarnings", "NOSONAR": r"NOSONAR",
    "TypeScript any (: any, as any)": r"(?::|\bas)\s+any\b",
}
SUPPRESSION_RE = {k: re.compile(v) for k, v in SUPPRESSIONS.items()}
COMMENTED_CODE = re.compile(r"^\s*(?://|#|')\s*(?:if|for|while|return|var|let|const|public|private|def|class|import|using|foreach|try|catch)\b.*[;:{)]\s*$")
TRIVIAL = re.compile(r"^(?:[{}()\[\];,]+|end|else|try|finally|begin|do|then|break;?|continue;?|return;?|pass)$", re.I)
IMPORT = re.compile(r"^(?:using |import |from \S+ import|#include|package |namespace |require\(|Imports )")
WINDOW = 6


def _lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _code_files(files: list[str]) -> list[str]:
    return [f for f in files if Path(f).suffix.lower() in CODE_EXTS and not GENERATED.search(f.replace("\\", "/"))]


def _blank_or_comment(line: str) -> bool:
    s = line.strip()
    return not s or s.startswith(("//", "#", "'", "*", "/*", "<!--", "--", "REM "))


def _strip(line: str) -> str:
    return LINE_COMMENT.sub("", STRING.sub('""', line))


# --------------------------------------------------------------------------------------------------
# Functions: size, complexity, nesting
# --------------------------------------------------------------------------------------------------

def functions_in(path: str, text: str) -> list[dict]:
    """Approximate functions of one file: name, first line, length, decision points (cyclomatic complexity) and nesting depth."""
    ext = Path(path).suffix.lower()
    lines = _lines(text)
    out: list[dict] = []

    def add(name: str, start: int, end: int, decision: re.Pattern, depth: int | None) -> None:
        body = "\n".join(_strip(l) for l in lines[start:end + 1])
        out.append({"file": path, "name": name, "line": start + 1, "lines": end - start + 1, "complexity": 1 + len(decision.findall(body)), "nesting": depth})

    if ext == ".py":
        i = 0
        while i < len(lines):
            m = SIG_PY.match(lines[i])
            if not m:
                i += 1
                continue
            indent = len(m.group(1).expandtabs(4))
            j, last, deepest = i + 1, i, 0
            while j < len(lines):
                s = lines[j]
                if s.strip() and not s.lstrip().startswith("#"):
                    cur = len(s) - len(s.lstrip())
                    cur = len(s.expandtabs(4)) - len(s.expandtabs(4).lstrip())
                    if cur <= indent:
                        break
                    last = j
                    deepest = max(deepest, (cur - indent) // 4)
                j += 1
            add(m.group(2), i, last, DECISION_PY, max(0, deepest - 1))
            i += 1  # nested functions are counted too
        return out
    if ext == ".vb":
        i = 0
        while i < len(lines):
            m = SIG_VB.match(lines[i])
            if m and not lines[i].strip().lower().startswith(("end ", "exit ")):
                j = i + 1
                while j < len(lines) and not END_VB.match(lines[j]):
                    j += 1
                add(m.group(2), i, min(j, len(lines) - 1), DECISION_VB, None)
                i = j
            i += 1
        return out
    if ext not in BRACE_EXTS:
        return out
    i = 0
    while i < len(lines):
        line = lines[i]
        name = None
        s = line.strip()
        if s.startswith(("//", "/*", "*", "#")) or s.endswith(";") and "{" not in s:
            i += 1
            continue
        for rx in SIG_JS:
            m = rx.match(line)
            if m and ext in (".ts", ".tsx", ".js", ".jsx", ".mjs"):
                name = m.group(1) or "(anonymous)"
        if name is None:
            m = SIG_BRACE.match(line)
            if m and m.group(1) not in CONTROL and "=" not in line.split("(", 1)[0] and not re.match(r"^\s*(?:else|return|throw|new|await)\b", line):
                name = m.group(1)
        if name is None:
            i += 1
            continue
        # the opening brace is on this line or on the next non-blank line (Allman style)
        k = i
        if "{" not in _strip(lines[k]):
            k += 1
            while k < len(lines) and not lines[k].strip():
                k += 1
            if k >= len(lines) or lines[k].strip() != "{":
                i += 1
                continue
        depth, deepest, j = 0, 0, k
        started = False
        while j < len(lines):
            code = _strip(lines[j])
            for ch in code:
                if ch == "{":
                    depth += 1
                    started = True
                    deepest = max(deepest, depth)
                elif ch == "}":
                    depth -= 1
            if started and depth <= 0:
                break
            j += 1
        if started and depth <= 0 and j - i < 5000:
            add(name, i, j, DECISION_BRACE, max(0, deepest - 1))
            i = j + 1
        else:
            i += 1
    return out


# --------------------------------------------------------------------------------------------------
# Duplication
# --------------------------------------------------------------------------------------------------

def duplication(texts: dict[str, str], files: list[str]) -> dict:
    """Share of meaningful code lines that sit in a block of six or more lines that occurs more than once, and the file pairs that share most."""
    seen: dict[int, list[tuple[str, int]]] = {}
    meaningful: dict[str, list[tuple[int, str]]] = {}
    total = 0
    for f in _code_files(files):
        text = texts.get(f)
        if not text:
            continue
        rows = []
        for n, line in enumerate(_lines(text), 1):
            s = " ".join(line.split())
            if len(s) < 10 or _blank_or_comment(s) or TRIVIAL.match(s) or IMPORT.match(s):
                continue
            rows.append((n, s))
        meaningful[f] = rows
        total += len(rows)
        for i in range(len(rows) - WINDOW + 1):
            key = hash(tuple(r[1] for r in rows[i:i + WINDOW]))
            locs = seen.setdefault(key, [])
            if len(locs) < 6:
                locs.append((f, i))
    covered: set[tuple[str, int]] = set()
    pairs: dict[tuple[str, str], dict] = {}
    for locs in seen.values():
        if len(locs) < 2:
            continue
        # a block repeated inside one file counts when the copies are far enough apart not to overlap
        distinct = [locs[0]] + [l for l in locs[1:] if l[0] != locs[0][0] or abs(l[1] - locs[0][1]) >= WINDOW]
        if len(distinct) < 2:
            continue
        for f, i in distinct:
            covered.update((f, i + k) for k in range(WINDOW))
        a, b = distinct[0], distinct[1]
        pair = tuple(sorted((a[0], b[0])))
        info = pairs.setdefault(pair, {"windows": 0, "first": {}})
        info["windows"] += 1
        for f, i in (a, b):
            info["first"].setdefault(f, meaningful[f][i][0])
    top = sorted(pairs.items(), key=lambda kv: -kv[1]["windows"])[:8]
    return {"meaningful_lines": total, "duplicated_lines": len(covered), "duplicated_share": round(len(covered) / total, 3) if total else 0.0,
            "top_pairs": [{"files": list(p), "duplicated_lines_about": info["windows"] + WINDOW - 1,
                           "first_lines": {f: n for f, n in info["first"].items()}} for p, info in top]}


# --------------------------------------------------------------------------------------------------
# Markers, suppressions, commented-out code
# --------------------------------------------------------------------------------------------------

def hygiene(texts: dict[str, str], files: list[str]) -> dict:
    markers: dict[str, int] = {}
    marker_files: dict[str, int] = {}
    supp: dict[str, int] = {}
    commented = 0
    commented_files: dict[str, int] = {}
    for f in _code_files(files):
        text = texts.get(f)
        if not text:
            continue
        m = len(MARKERS.findall(text))
        if m:
            marker_files[f] = m
            for kind in MARKERS.findall(text):
                markers[kind] = markers.get(kind, 0) + 1
        for name, rx in SUPPRESSION_RE.items():
            n = len(rx.findall(text))
            if n:
                supp[name] = supp.get(name, 0) + n
        c = sum(1 for l in _lines(text) if COMMENTED_CODE.match(l))
        if c:
            commented += c
            commented_files[f] = c
    top = lambda d, k=6: [{"file": f, "count": n} for f, n in sorted(d.items(), key=lambda kv: -kv[1])[:k]]
    return {"debt_markers": {"total": sum(markers.values()), "by_kind": markers, "top_files": top(marker_files)},
            "suppressed_warnings": {"total": sum(supp.values()), "by_kind": supp},
            "commented_out_code_lines": {"total": commented, "top_files": top(commented_files)}}


# --------------------------------------------------------------------------------------------------
# Size, complexity and the places that change most
# --------------------------------------------------------------------------------------------------

def sizes(texts: dict[str, str], files: list[str]) -> dict:
    sized = []
    funcs: list[dict] = []
    for f in _code_files(files):
        text = texts.get(f)
        if text is None:
            continue
        n = len([l for l in _lines(text) if l.strip()])
        sized.append((f, n))
        funcs += functions_in(f, text)
    prod = [(f, n) for f, n in sized if not TEST_PATH.search(f)]
    pf = [x for x in funcs if not TEST_PATH.search(x["file"])]
    longest = sorted(pf, key=lambda x: -x["lines"])[:8]
    complex_ = sorted(pf, key=lambda x: (-x["complexity"], -x["lines"]))[:12]
    return {"code_files": len(sized), "code_lines": sum(n for _, n in sized), "production_files": len(prod),
            "files_over_500_lines": sum(1 for _, n in prod if n > 500), "files_over_1000_lines": sum(1 for _, n in prod if n > 1000),
            "files_over_2000_lines": sum(1 for _, n in prod if n > 2000),
            "largest_files": [{"file": f, "lines": n} for f, n in sorted(prod, key=lambda x: -x[1])[:10]],
            "functions_found": len(pf), "functions_over_100_lines": sum(1 for x in pf if x["lines"] > 100),
            "functions_with_complexity_over_15": sum(1 for x in pf if x["complexity"] > 15), "functions_with_complexity_over_30": sum(1 for x in pf if x["complexity"] > 30),
            "functions_nested_deeper_than_4": sum(1 for x in pf if (x["nesting"] or 0) > 4),
            "longest_functions": longest, "most_complex_functions": complex_,
            "average_function_lines": round(sum(x["lines"] for x in pf) / len(pf), 1) if pf else 0}, {f: n for f, n in sized}


def churn(scope: Path, line_counts: dict[str, int]) -> dict:
    """The files that changed most in the last 12 months, weighted by size, and how concentrated the changes are on one author."""
    try:
        r = subprocess.run(["git", "log", "--since=12.months", "--name-only", "--pretty=format:@@%ae"], cwd=str(scope), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return {"git": False}
    if r.returncode != 0:
        return {"git": False}
    commits: dict[str, int] = {}
    authors: dict[str, dict[str, int]] = {}
    for block in r.stdout.split("@@")[1:]:
        lines = [l for l in block.splitlines() if l.strip()]
        if not lines:
            continue
        email, paths = lines[0].lower(), lines[1:]
        for p in paths:
            if p in line_counts:
                commits[p] = commits.get(p, 0) + 1
                by_author = authors.setdefault(p, {})
                by_author[email] = by_author.get(email, 0) + 1
    ranked = sorted(commits, key=lambda f: -commits[f] * math.sqrt(max(1, line_counts[f])))[:12]
    hot = []
    for f in ranked:
        total = commits[f]
        top_share = max(authors[f].values()) / total
        hot.append({"file": f, "commits_last_12_months": total, "lines": line_counts[f], "distinct_authors": len(authors[f]),
                    "top_author_share": round(top_share, 2), "tested_nearby": None})
    single = sum(1 for h in hot if h["top_author_share"] >= 0.8 and h["commits_last_12_months"] >= 5)
    return {"git": True, "hotspots": hot, "hotspots_with_one_dominant_author": single}


def tooling(files: list[str], texts: dict[str, str]) -> dict:
    names = {Path(f).name.lower(): f for f in files}
    has = lambda *ns: [n for n in ns if n in names]
    props = " ".join(texts.get(f, "") for f in files if Path(f).name in ("Directory.Build.props", "Directory.Build.targets") or f.endswith(".editorconfig"))
    csproj_all = " ".join(texts.get(f, "") for f in files if f.endswith((".csproj", ".vbproj")))[:300000] + " " + props
    tsconfigs = [texts.get(f, "") for f in files if Path(f).name.lower().startswith("tsconfig") and f.endswith(".json")]
    workflows = " ".join(texts.get(f, "") for f in files if re.search(r"(?i)(\.github/workflows/|azure-pipelines|\.gitlab-ci|jenkinsfile)", f))
    return {
        "editorconfig": bool(has(".editorconfig")),
        "eslint": bool([n for n in names if n.startswith((".eslintrc", "eslint.config"))]),
        "prettier": bool([n for n in names if n.startswith((".prettierrc", "prettier.config"))]),
        "python_linters": has("ruff.toml", ".ruff.toml", ".pylintrc", "mypy.ini", ".flake8", "setup.cfg", "tox.ini"),
        "dotnet_analyzers": {"treat_warnings_as_errors": bool(re.search(r"TreatWarningsAsErrors\s*>\s*true", csproj_all, re.I)),
                             "nullable_enabled": bool(re.search(r"<Nullable>\s*enable", csproj_all, re.I)),
                             "net_analyzers": bool(re.search(r"EnableNETAnalyzers|AnalysisMode|StyleCop|SonarAnalyzer|Roslynator", csproj_all)),
                             "global_analyzer_config": bool(has(".globalconfig"))} if csproj_all.strip() else None,
        "typescript_strict": (any(re.search(r'"strict"\s*:\s*true', t) for t in tsconfigs) if tsconfigs else None),
        "sonar_config": bool(has("sonar-project.properties")),
        "pre_commit": bool(has(".pre-commit-config.yaml") or [f for f in files if f.startswith((".husky/", ".lintstagedrc"))]),
        "lint_or_format_step_in_ci": bool(re.search(r"(?i)eslint|\blint\b|ruff|flake8|pylint|dotnet format|prettier|sonar|stylecop|analy[sz]er", workflows)),
    }


def gather(scope: Path, files: list[str], texts: dict[str, str]) -> dict:
    size, line_counts = sizes(texts, files)
    return {"note": "approximate: regular expressions, not parsers; use to decide what to read, then read it",
            "size_and_complexity": size,
            "duplication": {"production_code": duplication(texts, [f for f in files if not TEST_PATH.search(f)]),
                            "test_code": duplication(texts, [f for f in files if TEST_PATH.search(f)])},
            "hygiene": hygiene(texts, files),
            "change_hotspots": churn(scope, line_counts), "tooling": tooling(files, texts)}
