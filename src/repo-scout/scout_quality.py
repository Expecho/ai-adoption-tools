"""
Quality checks on a briefing that need no model:

  validate_evidence  every file path a finding cites is looked up in the repository ("evidence not found" is flagged)
  apply_ratings      ratings are derived from the findings with one fixed rule instead of being picked by the model

The first catches invented or stale citations, the second makes ratings comparable between runs and between repositories.
"""
from __future__ import annotations

import re
from pathlib import Path

FILE_EXTS = {"cs", "vb", "fs", "py", "ts", "tsx", "js", "jsx", "mjs", "java", "kt", "go", "rs", "rb", "php", "swift", "cpp", "c", "h", "scala",
             "sql", "ps1", "sh", "bicep", "tf", "tfvars", "yml", "yaml", "csproj", "vbproj", "fsproj", "props", "targets", "sln", "slnx", "xaml",
             "razor", "cshtml", "gradle", "md", "toml", "ini", "cfg", "conf", "config", "lock", "html", "css", "scss", "vue", "dart", "snk", "pfx",
             "pem", "key", "xml", "json", "txt", "properties", "http", "proto", "graphql", "settings", "wapproj", "msix", "dockerfile"}
# slashless names with these extensions are only reported missing when they cannot be a namespace or class name
FILE_ONLY_EXTS = {"cs", "vb", "py", "ts", "tsx", "js", "jsx", "yml", "yaml", "csproj", "vbproj", "props", "targets", "bicep", "tf", "sh", "ps1", "md",
                  "sln", "slnx", "xaml", "razor", "gradle", "kt", "java", "go", "toml", "wapproj"}
KNOWN_NAMES = {"dockerfile", "makefile", "codeowners", "license", "licence", "readme", "jenkinsfile", "gemfile", "rakefile", "procfile", "chart.yaml"}
CHUNK = re.compile(r"[;,|()\[\]{}'\"`<>]+")
LINE_SUFFIX = re.compile(r"(:\d+(-\d+)?|#L\d+(-L?\d+)?)+$")
NEGATION = re.compile(r"(?i)\b(no|not|none|nothing|without|absent|missing|empty|never|lacks?|lacking|n/a)\b")
PATHLIKE = re.compile(r"\S*[/\\]\S*|\S+\.\w{1,8}\b")


def _negated(text: str) -> bool:
    """Words such as no, not or missing in the prose of a statement; file names like Missing.cs or no-data.json do not count."""
    return bool(NEGATION.search(PATHLIKE.sub(" ", text or "")))


class Index:
    """Lower-cased suffixes of all tracked paths and directories, and the plain file and directory names."""

    def __init__(self, tracked: list[str]):
        self.files: set[str] = set()
        self.dirs: set[str] = set()
        self.names: set[str] = set()
        self.dirnames: set[str] = set()
        for f in tracked:
            parts = f.replace("\\", "/").lower().split("/")
            self.names.add(parts[-1])
            self.dirnames.update(parts[:-1])
            for i in range(len(parts)):
                self.files.add("/".join(parts[i:]))
            for j in range(1, len(parts)):
                for i in range(j):
                    self.dirs.add("/".join(parts[i:j]) + "/")


def build_index(tracked: list[str]) -> Index:
    return Index(tracked)


def _clean(raw: str) -> str | None:
    """A normalised path-like token, or None when the text is not a path (a count, a command, a URL, a bare extension)."""
    tok = LINE_SUFFIX.sub("", raw.strip().rstrip(".:!?"))
    if not tok or "://" in tok or "*" in tok or "=" in tok or tok.count(":") or len(tok) > 220 or tok.startswith(("www.", "-", "$")):
        return None
    tok = tok.replace("\\", "/")
    while tok.startswith("./"):
        tok = tok[2:]
    tok = tok.lstrip("/")
    if not tok or all(seg.startswith(".") or not seg for seg in tok.split("/")):   # bare extensions such as ".cs" or ".ts/.tsx"
        return None
    name = tok.rstrip("/").rsplit("/", 1)[-1]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if tok.endswith("/"):
        return tok if "/" in tok.rstrip("/") or re.fullmatch(r"[\w.@+-]{3,}/", tok) else None
    if "/" in tok:
        return tok if ext in FILE_EXTS or name.lower() in KNOWN_NAMES else None
    return tok if name.lower() in KNOWN_NAMES or ext in FILE_EXTS else None


def path_tokens(evidence: str) -> list[str]:
    """Strings in an evidence text that look like repository paths (line numbers and punctuation removed)."""
    out = []
    for chunk in CHUNK.split(evidence or ""):
        for raw in chunk.split():
            tok = _clean(raw)
            if tok:
                out.append(tok)
    return out


def _exists(tok: str, ix: Index, roots: list[Path]) -> bool:
    t = tok.lower()
    if (t in ix.dirs) if t.endswith("/") else (t in ix.files):
        return True
    for r in roots:
        try:
            if (r / tok).exists():
                return True
        except OSError:
            pass
    return False


def _plausible(tok: str, ix: Index) -> bool:
    """The file (or directory) name exists somewhere, even if the cited directories are abbreviated or different."""
    t = tok.lower().rstrip("/")
    name = t.rsplit("/", 1)[-1]
    if tok.endswith("/"):
        return name in ix.dirnames
    return name in ix.names or any(n.endswith("." + name) for n in ix.names)


def _must_exist(tok: str) -> bool:
    """A slashless token is only held against the finding when it is clearly a file name."""
    if "/" in tok.rstrip("/"):
        return True
    name = tok.lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    return ext in FILE_ONLY_EXTS


def check_evidence(evidence: str, ix: Index, roots: list[Path], context: str = "") -> tuple[str, list[str]]:
    """('ok' | 'partial' | 'missing' | 'live' | 'doc' | 'none', cited paths whose file name exists nowhere in the repository).
    A path counts as found when it exists, or when its file name exists elsewhere (scouts abbreviate directories). A cited
    path is only held against the finding when its file name exists nowhere. Findings that state an absence ("no CODEOWNERS")
    are not checked: they cite what they looked for."""
    ev = (evidence or "").strip()
    if not ev:
        return "none", []
    low = ev.lower()
    if low.startswith("live:"):
        return "live", []
    if low.startswith("doc only"):
        return "doc", []
    found, missing = [], []
    for statement in re.split(r"[;|]", ev):
        absence = _negated(statement)  # "no conftest.py or fixtures": it names what it looked for, not what exists
        for chunk in CHUNK.split(statement):
            chunk = chunk.strip()
            if not chunk:
                continue
            whole = _clean(chunk) if " " in chunk else None  # paths can contain spaces ("2 Business Rules/...")
            if whole and "/" in whole and _exists(whole, ix, roots):
                found.append(whole)
                continue
            for raw in chunk.split():
                tok = _clean(raw)
                if not tok:
                    continue
                if _exists(tok, ix, roots) or _plausible(tok, ix):
                    found.append(tok)
                elif _must_exist(tok) and not absence:
                    missing.append(tok)
    if not found and not missing:
        return "none", []
    if missing and not found and _negated(context):
        return "none", []
    if not missing:
        return "ok", []
    return ("partial" if found else "missing"), missing[:3]


def validate_evidence(obj, tracked: list[str], roots: list[Path]) -> dict:
    """Set `check` ('ok', 'partial', 'missing', 'live', 'doc' or 'none') and `missing` on every dict that has an `evidence` text."""
    ix = build_index(tracked)
    counts = {"citations": 0, "ok": 0, "partial": 0, "missing": 0, "doc": 0, "live": 0, "none": 0, "paths_checked": 0, "paths_missing": 0}

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("evidence"), str):
                context = f"{x.get('aspect', '')} {x.get('finding', '')} {x.get('title', '')} {x.get('detail', '')}"
                check, missing = check_evidence(x["evidence"], ix, roots, context)
                x["check"], x["missing"] = check, ", ".join(missing)
                counts["citations"] += 1
                counts[check] += 1
                if check in ("ok", "partial", "missing"):
                    counts["paths_checked"] += len(path_tokens(x["evidence"]))
                counts["paths_missing"] += len(missing)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(obj)
    return counts


# --------------------------------------------------------------------------------------------------
# Ratings derived from findings
# --------------------------------------------------------------------------------------------------

POINTS = {"good": 1.0, "partial": 0.5, "unknown": 0.4, "concern": 0.0}
MIN_FINDINGS = 3


def _round(x: float) -> float:
    return max(1.0, min(5.0, round(x * 2) / 2))


def _score(statuses: list[str]) -> float | None:
    items = [POINTS[s] for s in statuses if s in POINTS]
    if len(items) < MIN_FINDINGS:
        return None
    return 1 + 4 * sum(items) / len(items)


def _counts(statuses: list[str]) -> str:
    c = {s: statuses.count(s) for s in ("good", "partial", "unknown", "concern")}
    return ", ".join(f"{n} {s}" for s, n in c.items() if n)


def _apply(section: dict, statuses: list[str], caps: list[tuple[float, str]]) -> None:
    model = section["model_rating"] if "model_rating" in section else section.get("rating")  # applying twice changes nothing
    base = _score(statuses)
    if base is None:
        return
    rating, why = base, ""
    for cap, reason in caps:
        if rating > cap:
            rating, why = cap, reason
    rating = _round(rating)
    note = f"Rating derived from {len(statuses)} findings ({_counts(statuses)})"
    if why:
        note += f", capped at {rating:g} by {why}"
    note += f"; the scout itself rated it {model:g}." if model is not None else "."
    section["model_rating"], section["rating"], section["rating_note"] = model, rating, note


def _secret_concern(findings: list[dict]) -> bool:
    for f in findings:
        text = f"{f.get('aspect', '')} {f.get('finding', '')}".lower()
        if f.get("status") == "concern" and re.search(r"committed|checked in|in the repo", text) and re.search(r"secret|credential|private key|connection string|password|api key", text):
            return True
    return False


def apply_ratings(n: dict) -> dict:
    """Derive the 1 to 5 ratings of the normalised briefing from its findings (see POINTS). Sections with fewer than
    three findings keep the scout's own rating. Caps: committed secrets, cross-customer violations, end-of-life
    runtimes, high-risk licences and untested critical behaviour."""
    sec = n["security"]
    allf = sec["owasp"] + sec["data_protection"] + sec["findings"]
    caps = []
    if _secret_concern(allf):
        caps.append((2.5, "a committed secret"))
    if sum(1 for f in sec["owasp"] if f["status"] == "concern") >= 3:
        caps.append((2.5, "three or more OWASP concerns"))
    _apply(sec, [f["status"] for f in allf], caps)

    iso = n["data_isolation"]
    caps = []
    sp = n["separation"]
    found = [v for v in iso["violations"]] + [x for x in sp["endpoints"] + sp["code"] if x["verdict"] == "violation"]
    highs = sum(1 for v in found if v["severity"] == "high")
    audited = sum(1 for e in sp["endpoints"] if e["audited"])
    bad = sum(1 for e in sp["endpoints"] if e["audited"] and e["verdict"] in ("violation", "risk"))
    if highs:
        caps.append((2.0, f"{highs} reachable cross-customer violation(s)" + (" at endpoints or in code" if sp["endpoints"] else "")))
    elif sum(1 for v in found if v["severity"] == "medium") >= 2:
        caps.append((3.0, "two or more medium violations"))
    if audited >= 10 and bad / audited >= 0.2:
        caps.append((3.0, f"{bad} of {audited} audited endpoints in violation or at risk"))
    _apply(iso, [f["status"] for f in iso["levels"]], caps)

    dep = n["dependencies"]
    statuses = [f["status"] for f in dep["findings"]]
    life = {"supported": "good", "ending": "partial", "eol": "concern", "unknown": "unknown"}
    lic = {"ok": "good", "low": "good", "medium": "partial", "high": "concern", "unknown": "unknown"}
    statuses += [life[x["status"]] for x in dep["lifecycle"]] + [lic[x["risk"]] for x in dep["licences"]]
    caps = []
    if any(x["risk"] == "high" for x in dep["licences"]):
        caps.append((2.5, "a high-risk licence"))
    if any(x["status"] == "eol" for x in dep["lifecycle"]):
        caps.append((3.0, "an end-of-life runtime or framework"))
    _apply(dep, statuses, caps)

    ts = n["tests"]
    caps = []
    gaps_high = sum(1 for g in ts["gaps"] if g["severity"] == "high")
    if gaps_high >= 3:
        caps.append((2.5, f"{gaps_high} high-severity test gaps"))
    elif gaps_high:
        caps.append((3.0, "a high-severity test gap"))
    _apply(ts, [f["status"] for f in ts["findings"]], caps)

    mt = n["maintainability"]
    m = mt.get("measured") or {}
    sz = m.get("size_and_complexity") or {}
    pdup = (m.get("duplication") or {}).get("production_code") or {}
    caps = []
    share = pdup.get("duplicated_share") or 0
    if share >= 0.20:
        caps.append((2.5, f"{share:.0%} duplicated production code"))
    elif share >= 0.12:
        caps.append((3.0, f"{share:.0%} duplicated production code"))
    big, hard = sz.get("files_over_2000_lines") or 0, sz.get("functions_with_complexity_over_30") or 0
    if big >= 10:
        caps.append((2.5, f"{big} production files over 2000 lines"))
    elif big >= 3:
        caps.append((3.0, f"{big} production files over 2000 lines"))
    if hard >= 50:
        caps.append((2.5, f"{hard} functions with complexity over 30"))
    elif hard >= 10:
        caps.append((3.0, f"{hard} functions with complexity over 30"))
    _apply(mt, [f["status"] for f in mt["findings"]], caps)

    ob = n["observability"]
    om = ob.get("measured") or {}
    caps = []
    unaudited = sum(1 for t in ob["audit_trace"] if t["audited"] == "no")
    if unaudited >= 3:
        caps.append((2.5, f"{unaudited} sensitive operations with no audit record"))
    elif unaudited:
        caps.append((3.0, f"{unaudited} sensitive operation(s) with no audit record"))
    leaks = (om.get("sensitive_data_in_log_calls_possible") or {}).get("total") or 0
    swallowed = (om.get("swallowed_exceptions") or {}).get("total") or 0
    if swallowed >= 100:
        caps.append((3.0, f"{swallowed} swallowed exceptions"))
    if not (om.get("logging_libraries") or []) and (om.get("unstructured_logging") or {}).get("total"):
        caps.append((2.5, "no logging framework, only console output"))
    _apply(ob, [f["status"] for f in ob["findings"]] + [t["status"] for t in ob["audit_trace"]], caps)

    ai = n["ai"]
    if ai["present"]:
        _apply(ai, [f["status"] for f in ai["findings"]], [])

    for key in ("scalability", "resilience"):
        s = n[key]
        dims = s["dimensions"]
        if not dims:
            continue
        for d in dims:
            own = [f["status"] for f in s["findings"] if f["aspect"].lower().startswith(d["dimension"].lower())]
            derived = _score(own[:]) if len(own) >= 2 else None
            if derived is not None:
                d["model_rating"], d["rating"] = d.get("model_rating", d["rating"]), _round(derived)
        rated = [d["rating"] for d in dims if d["rating"] is not None]
        if len(rated) >= 3:
            model = s["model_rating"] if "model_rating" in s else s.get("rating")
            s["model_rating"], s["rating"] = model, _round(sum(rated) / len(rated))
            s["rating_note"] = (f"Rating is the mean of {len(rated)} dimension ratings, each derived from its findings where there are at least two"
                                + (f"; the scout itself rated it {model:g}." if model is not None else "."))
    return n
