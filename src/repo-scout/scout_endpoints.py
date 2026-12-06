"""
Every endpoint of a repository, found without a model, and the places in the code that bypass tenant scoping.

The inventory says WHAT exists and what each endpoint declares about authentication: [Authorize], [AllowAnonymous], a decorator, a
middleware, a guard. It cannot say whether the endpoint keeps customers apart: that needs the handler and the data access it calls
to be read, which the separation audit does, endpoint by endpoint, starting from this list.

Detected: ASP.NET MVC attributes and minimal APIs, Azure Functions HTTP triggers, SignalR hubs, Flask, FastAPI and Django-style
decorators, Express and Fastify style routes, NestJS decorators and Spring mappings. The numbers are approximate (regular
expressions, not parsers).
"""
from __future__ import annotations

import re
from pathlib import Path

import scout_maintainability as sm

CODE = {".cs", ".py", ".js", ".ts", ".mjs", ".java", ".kt", ".vb"}
WEBHOOK = re.compile(r"(?i)webhook|callback|\bipn\b|notification|notify|postback")
ATTR_BLOCK = re.compile(r"^\s*\[")
CLASS_CS = re.compile(r"^\s*(?:(?:public|internal|protected|private|sealed|abstract|partial|static)\s+)*(?:class|record)\s+(\w+)(?:\s*(?:\([^)]*\))?\s*:\s*([\w<>.,\s]+?))?\s*(?:\{|where|$)")
HTTP_ATTR = re.compile(r"\bHttp(Get|Post|Put|Delete|Patch|Head|Options)\b(?:\s*\(\s*(?:@?\"([^\"]*)\")?[^)]*\))?")
ROUTE_ATTR = re.compile(r"\bRoute\s*\(\s*@?\"([^\"]*)\"")
AUTH_ATTR = re.compile(r"\[\s*(?:Authorize|AllowAnonymous)[^\]]*\]|\bAuthorize\([^)]*\)|\bAllowAnonymous\b|\bAuthorize\b")
SIG_CS = re.compile(r"\b(\w+)\s*(?:<[^>]*>)?\s*\(")
MINIMAL = re.compile(r"\.Map(Get|Post|Put|Delete|Patch)\s*\(\s*\"([^\"]*)\"")
FUNC_TRIGGER = re.compile(r"HttpTrigger\(\s*AuthorizationLevel\.(\w+)\s*(?:,([^)]*))?\)")
FUNC_NAME = re.compile(r"\[(?:Function|FunctionName)\(\s*\"([^\"]*)\"")
HUB = re.compile(r"\bclass\s+(\w+)\s*:\s*(?:\w+\.)*Hub\b")
PY_ROUTE = re.compile(r"^\s*@(\w+(?:\.\w+)*)\.(get|post|put|delete|patch|route|api_route)\(\s*['\"]([^'\"]*)['\"]([^\n]*)")
PY_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(\w+)\s*\(([^)]*)")
PY_AUTH_DECORATOR = re.compile(r"(?i)auth|login|jwt|permission|role|require|guard|protect|token")
EXPRESS = re.compile(r"^\s*(?:\w+\.)*(?:app|router|\w*[rR]outer|server|api|fastify)\.(get|post|put|delete|patch|all)\(\s*([`'\"])([^`'\"]+)\2\s*,?(.*)$")
EXPRESS_AUTH = re.compile(r"(?i)\b(\w*(?:auth|guard|jwt|passport|protect|verify|session|ensureLoggedIn|requireUser)\w*)\b")
NEST_METHOD = re.compile(r"^\s*@(Get|Post|Put|Delete|Patch|All)\(\s*(?:['\"]([^'\"]*)['\"])?")
NEST_CLASS = re.compile(r"@Controller\(\s*(?:['\"]([^'\"]*)['\"])?")
SPRING = re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping\(\s*(?:(?:value|path)\s*=\s*)?\{?\s*(?:\"([^\"]*)\")?")
SPRING_AUTH = re.compile(r"@(PreAuthorize|Secured|RolesAllowed|PermitAll)\b[^\n]*")

BYPASS = {
    "EF Core IgnoreQueryFilters": re.compile(r"\bIgnoreQueryFilters\s*\("),
    "raw SQL through EF Core": re.compile(r"\b(?:FromSqlRaw|FromSqlInterpolated|ExecuteSqlRaw|ExecuteSqlInterpolated|ExecuteSqlRawAsync|SqlQuery(?:Raw)?)\s*[<(]"),
    "raw ADO.NET command": re.compile(r"\bnew\s+(?:Sql|Npgsql|MySql|Oracle)Command\s*\("),
    "Dapper query": re.compile(r"\.(?:Query|QueryAsync|QueryFirstOrDefault|QueryFirstOrDefaultAsync|QuerySingleAsync|Execute|ExecuteAsync)\s*[<(]\s*(?:\$?@?\"|[a-z]\w*sql)"),
    "raw Cosmos query": re.compile(r"\bnew\s+QueryDefinition\s*\("),
    "second DbContext created by hand": re.compile(r"\bnew\s+\w*DbContext\s*\("),
    "raw SQL built with an f-string": re.compile(r"(?:\.(?:execute|executemany|raw)|\btext)\(\s*f[\"']"),
    "raw SQL (Python cursor)": re.compile(r"cursor\(\)\.execute\(|\.execute\(\s*[\"'](?:SELECT|UPDATE|DELETE|INSERT)", re.I),
    "raw query (Node)": re.compile(r"\$queryRaw|\$executeRaw|sequelize\.query\(|knex\.raw\(|\.query\(\s*`"),
    "native query (Java)": re.compile(r"createNativeQuery|nativeQuery\s*=\s*true|jdbcTemplate\.(?:query|update)"),
}
SCOPING = {
    "global query filter": r"\bHasQueryFilter\b", "partition key": r"\bPartitionKey\b", "account or tenant id": r"\b(?:account_id|AccountId|tenant_id|TenantId|OrganizationId|organization_id|CompanyId)\b",
    "current account or tenant service": r"\b(?:ICurrentAccount|ICurrentTenant|ITenantProvider|ITenantContext|CurrentAccount|CurrentTenant)\b",
    "row-level security": r"(?i)ROW LEVEL SECURITY|CREATE POLICY|SESSION_CONTEXT|sp_set_session_context",
    "owner or user id": r"\b(?:owner_id|OwnerId|UserId|user_id|CurrentUserId)\b",
}
SCOPING_RE = {k: re.compile(v) for k, v in SCOPING.items()}


def _is_prod(f: str) -> bool:
    return Path(f).suffix.lower() in CODE and not sm.TEST_PATH.search(f.replace("\\", "/")) and not sm.GENERATED.search(f.replace("\\", "/"))


def _join(prefix: str, route: str) -> str:
    parts = [p.strip("/") for p in (prefix or "", route or "") if p and p.strip("/")]
    return "/" + "/".join(parts) if parts else "/"


def _ep(method, route, file, line, name, framework, cls="", base="", authorize=False, anonymous=False, markers=None, notes="") -> dict:
    return {"method": method.upper(), "route": route, "file": file, "line": line, "name": name, "framework": framework, "class": cls, "base": base,
            "authorize": authorize, "anonymous": anonymous, "markers": (markers or [])[:4], "webhook": bool(WEBHOOK.search(f"{route} {name} {cls}")), "notes": notes}


def _csharp(f: str, text: str) -> list[dict]:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[dict] = []
    buf: list[tuple[int, str]] = []
    cls, base, cls_attrs, cls_route = "", "", "", ""
    for i, line in enumerate(lines, 1):
        s = line.strip()
        if not s or s.startswith("//"):
            continue
        if ATTR_BLOCK.match(s):
            buf.append((i, s))
            continue
        m = CLASS_CS.match(line)
        if m:
            cls, base = m.group(1), (m.group(2) or "").strip()
            cls_attrs = " ".join(t for _, t in buf)
            r = ROUTE_ATTR.search(cls_attrs)
            cls_route = r.group(1).replace("[controller]", re.sub(r"Controller$", "", cls)) if r else ""
            buf = []
            if HUB.search(line):
                out.append(_ep("HUB", cls, f, i, cls, "SignalR hub", cls, base, bool(re.search(r"Authorize", cls_attrs)) and "AllowAnonymous" not in cls_attrs,
                               "AllowAnonymous" in cls_attrs, AUTH_ATTR.findall(cls_attrs)))
            continue
        if buf:
            attrs = " ".join(t for _, t in buf)
            sig = SIG_CS.search(s)
            for first, (ln, t) in [(None, x) for x in buf if HTTP_ATTR.search(x[1])]:
                for h in HTTP_ATTR.finditer(t):
                    route = _join(cls_route, h.group(2) or "")
                    anon = "AllowAnonymous" in attrs or "AllowAnonymous" in cls_attrs
                    auth = ("Authorize" in attrs or "Authorize" in cls_attrs) and not anon
                    out.append(_ep(h.group(1), route, f, ln, sig.group(1) if sig else "", "ASP.NET MVC", cls, base, auth, anon,
                                   [m.group(0) for m in AUTH_ATTR.finditer(cls_attrs + " " + attrs) if m.group(0).startswith("[")]))
            trig = FUNC_TRIGGER.search(attrs + " " + " ".join(lines[i - 1: i + 3]))   # the trigger is a parameter attribute
            if trig and FUNC_NAME.search(attrs):
                methods = re.findall(r"\"(get|post|put|delete|patch|head|options)\"", trig.group(2) or "", re.I) or ["ANY"]
                rt = re.search(r"Route\s*=\s*\"([^\"]*)\"", trig.group(2) or "")
                fn = FUNC_NAME.search(attrs)
                for mth in methods:
                    out.append(_ep(mth, "/" + (rt.group(1) if rt else (fn.group(1) if fn else "")), f, buf[0][0], fn.group(1) if fn else (sig.group(1) if sig else ""),
                                   "Azure Functions", cls, base, trig.group(1).lower() != "anonymous", trig.group(1).lower() == "anonymous", [f"AuthorizationLevel.{trig.group(1)}"]))
            buf = []
    for m in MINIMAL.finditer(text):
        line_no = text.count("\n", 0, m.start()) + 1
        chain = "\n".join(lines[line_no - 1: line_no + 5]).split(";")[0]
        anon = ".AllowAnonymous(" in chain
        auth = ".RequireAuthorization(" in chain
        out.append(_ep(m.group(1), m.group(2) if m.group(2).startswith("/") else "/" + m.group(2), f, line_no, "", "ASP.NET minimal API", authorize=auth and not anon, anonymous=anon,
                       markers=re.findall(r"\.(?:RequireAuthorization|AllowAnonymous)\([^)]*\)", chain),
                       notes="group-level authorization is not visible here" if not (auth or anon) else ""))
    return out


def _python(f: str, text: str) -> list[dict]:
    lines = text.replace("\r\n", "\n").split("\n")
    out, buf = [], []
    for i, line in enumerate(lines, 1):
        if line.strip().startswith("@"):
            buf.append((i, line.strip()))
            continue
        m = PY_DEF.match(line)
        if m and buf:
            sig = m.group(2)
            markers = [t for _, t in buf if not PY_ROUTE.match(t) and PY_AUTH_DECORATOR.search(t)]
            if re.search(r"Depends\(\s*\w*(?:user|auth|token|current)\w*", sig, re.I):
                markers.append("Depends(" + re.search(r"Depends\(\s*(\w+)", sig).group(1) + ")")
            for ln, t in buf:
                r = PY_ROUTE.match(t)
                if not r:
                    continue
                methods = re.findall(r"['\"](GET|POST|PUT|DELETE|PATCH)['\"]", r.group(4), re.I) if r.group(2) in ("route", "api_route") else [r.group(2)]
                for mth in methods or ["GET"]:
                    out.append(_ep(mth, r.group(3), f, ln, m.group(1), "Python web framework", authorize=bool(markers), markers=markers))
        if line.strip() and not line.strip().startswith("#"):
            buf = []
    return out


def _block(lines: list[str], i: int) -> tuple[str, str]:
    """The decorators or annotations that sit together around line i (0-based) and the first line after them."""
    a = b = i
    while a > 0 and lines[a - 1].strip().startswith("@"):
        a -= 1
    while b + 1 < len(lines) and lines[b + 1].strip().startswith("@"):
        b += 1
    return " ".join(l.strip() for l in lines[a:b + 1]), (lines[b + 1].strip() if b + 1 < len(lines) else "")


def _js(f: str, text: str) -> list[dict]:
    out = []
    lines = text.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines, 1):
        m = EXPRESS.match(line)
        if m:
            mids = sorted({x for x in EXPRESS_AUTH.findall(m.group(4)) if x.lower() not in ("authorization",)})
            out.append(_ep(m.group(1), m.group(3), f, i, "", "Express or Fastify style", authorize=bool(mids), markers=mids))
    cls_route, guards_cls, cls_name = "", False, ""
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("@Controller"):
            block, _ = _block(lines, i)
            cls_route = (NEST_CLASS.search(block).group(1) or "") if NEST_CLASS.search(block) else ""
            guards_cls = "UseGuards" in block and "@Public(" not in block
            continue
        cm = re.match(r"^(?:export\s+)?(?:abstract\s+)?class\s+(\w+)", s)
        if cm:
            cls_name = cm.group(1)
            continue
        m = NEST_METHOD.match(line)
        if m:
            block, _ = _block(lines, i)
            anon = "@Public(" in block or "@AllowAnonymous" in block
            auth = ("UseGuards" in block or guards_cls) and not anon
            out.append(_ep(m.group(1), _join(cls_route, m.group(2) or ""), f, i + 1, "", "NestJS", cls_name, authorize=auth, anonymous=anon,
                           markers=re.findall(r"@UseGuards\([^)]*\)|@Public\(\)", block)))
    return out


def _java(f: str, text: str) -> list[dict]:
    out = []
    lines = text.replace("\r\n", "\n").split("\n")
    cls_route, cls_auth = "", ""
    for i, line in enumerate(lines):
        m = SPRING.search(line.strip())
        if not m or not line.strip().startswith("@"):
            continue
        block, nxt = _block(lines, i)
        if re.match(r"^(?:public\s+|abstract\s+|final\s+)*(?:class|interface)\b", nxt):   # a mapping on the class itself
            cls_route = m.group(2) or ""
            cls_auth = " ".join(x.group(0) for x in SPRING_AUTH.finditer(block))
            continue
        auth_text = cls_auth + " " + " ".join(x.group(0) for x in SPRING_AUTH.finditer(block))
        anon = "PermitAll" in block
        out.append(_ep("ANY" if m.group(1) == "Request" else m.group(1), _join(cls_route, m.group(2) or ""), f, i + 1, "", "Spring",
                       authorize=bool(auth_text.strip()) and not anon and "PermitAll" not in cls_auth, anonymous=anon,
                       markers=[x.strip() for x in re.findall(r"@(?:PreAuthorize|Secured|RolesAllowed|PermitAll)[^\n@]*", cls_auth + " " + block)][:4]))
    return out


def inventory(files: list[str], texts: dict[str, str]) -> dict:
    """All endpoints of the production code and the places where data access can bypass tenant scoping."""
    endpoints: list[dict] = []
    bypass: list[dict] = []
    scoping: dict[str, list[str]] = {}
    for f in files:
        text = texts.get(f)
        if not text or not _is_prod(f):
            continue
        ext = Path(f).suffix.lower()
        found = []
        if ext == ".cs":
            found = _csharp(f, text)
        elif ext == ".py":
            found = _python(f, text)
        elif ext in (".js", ".ts", ".mjs"):
            found = _js(f, text)
        elif ext in (".java", ".kt"):
            found = _java(f, text)
        endpoints += found
        for kind, rx in BYPASS.items():
            for m in rx.finditer(text):
                if len(bypass) < 150:
                    bypass.append({"file": f, "line": text.count("\n", 0, m.start()) + 1, "kind": kind})
        for name, rx in SCOPING_RE.items():
            if rx.search(text):
                scoping.setdefault(name, []).append(f)
    seen: set[tuple] = set()
    unique = []
    for e in sorted(endpoints, key=lambda e: (e["file"], e["line"], e["method"])):
        key = (e["file"], e["line"], e["method"], e["route"])
        if key not in seen:
            seen.add(key)
            unique.append(e)
    for n, e in enumerate(unique[:2000], 1):
        e["id"] = f"E{n:03d}"
    return {"endpoints": unique[:2000], "bypass_sites": bypass, "scoping": [{"name": k, "files": len(v), "examples": v[:3]} for k, v in sorted(scoping.items(), key=lambda kv: -len(kv[1]))]}


def summary(inv: dict) -> dict:
    """The small version for a prompt: counts, what is declared public, and where tenant scoping can be bypassed."""
    eps = inv["endpoints"]
    short = lambda e: f"{e['method']} {e['route']} ({e['file']}:{e['line']})"
    by_fw: dict[str, int] = {}
    area: dict[str, int] = {}
    for e in eps:
        by_fw[e["framework"]] = by_fw.get(e["framework"], 0) + 1
        a = "/".join(e["file"].split("/")[:3])
        area[a] = area.get(a, 0) + 1
    return {"note": "approximate: read from attributes, decorators and route calls; what an endpoint declares about authentication, not whether it separates tenants",
            "endpoints_found": len(eps), "by_framework": by_fw, "declared_anonymous": sum(1 for e in eps if e["anonymous"]),
            "declared_authorized": sum(1 for e in eps if e["authorize"]), "no_authorization_marker_seen": sum(1 for e in eps if not e["authorize"] and not e["anonymous"]),
            "webhooks": sum(1 for e in eps if e["webhook"]),
            "anonymous_endpoints": [short(e) for e in eps if e["anonymous"]][:40], "webhook_endpoints": [short(e) for e in eps if e["webhook"]][:30],
            "without_any_marker": [short(e) for e in eps if not e["authorize"] and not e["anonymous"]][:40],
            "areas": dict(sorted(area.items(), key=lambda kv: -kv[1])[:15])}


def batches(endpoints: list[dict], size: int = 25, limit: int = 600) -> list[list[dict]]:
    """Endpoints grouped by file (a file's endpoints stay together) into batches of about `size`; at most `limit` endpoints are covered."""
    out: list[list[dict]] = []
    cur: list[dict] = []
    by_file: dict[str, list[dict]] = {}
    for e in endpoints[:limit]:
        by_file.setdefault(e["file"], []).append(e)
    for group in by_file.values():
        for i in range(0, len(group), size):
            chunk = group[i:i + size]
            if cur and len(cur) + len(chunk) > size:
                out.append(cur)
                cur = []
            cur += chunk
    if cur:
        out.append(cur)
    return out
