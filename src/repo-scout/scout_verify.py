"""
Verification run: check the claims of a finished briefing in fresh model contexts and correct what does not hold.

The scouts and the synthesis work with their own context and can be wrong: a control that lives in a base class or middleware
is missed, a finding is overstated, a file or line is cited wrongly. With --verification-run every claim of the briefing that
carries a statement (findings, gaps, violations, integrations, risks, endpoint verdicts that are a violation or a risk, and the
overview) is handed to a new headless Claude session that knows nothing about how the claim came about. That session reads the
repository again, tries to disprove the claim, and returns confirmed, corrected, refuted or unverifiable. The corrections are
applied to the briefing before anything is written, so the HTML report, the issues page, the Markdown, the C4 file and the JSON
all carry the corrected content, and a Verification section lists what was changed and why.

The extraction and the application of results need no model and are tested on their own; the model call is passed in.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

STATEMENT_KEYS = ("finding", "detail", "summary", "why", "description", "on_failure", "usage", "notes")
LABEL_KEYS = ("aspect", "title", "area", "route", "dependency", "operation", "name", "component", "file", "id")
SKIP_TOP = {"repo", "evidence_check", "verification", "recommendations"}   # what the harness or the verifier itself produces
SKIP_KEYS = {"measured"}                                                   # measured by the harness, not claimed by a model
SEVERITY = ("high", "medium", "low")
STATUS = ("good", "partial", "concern", "unknown", "n/a")
SEP_VERDICT = ("ok", "violation", "risk", "public", "unknown")
VERDICTS = ("confirmed", "corrected", "refuted", "unverifiable")
SEP_PATH = ("separation", "endpoints")

RESULT_SCHEMA = {
    "type": "object",
    "properties": {"results": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string"}, "verdict": {"enum": list(VERDICTS)}, "reason": {"type": "string"},
            "text": {"type": "string"}, "evidence": {"type": "string"},
            "severity": {"enum": list(SEVERITY)}, "status": {"enum": list(STATUS)}, "separation_verdict": {"enum": list(SEP_VERDICT)}},
        "required": ["id", "verdict", "reason"]}}},
    "required": ["results"],
}


@dataclass
class Claim:
    id: str
    where: str
    label: str
    kind: str            # "item" (a dict in a list), "string" (a string in a list) or "field" (a string field of a dict)
    container: object    # the list or the dict that holds it
    key: object          # the node itself (item), or the key (field)
    text_key: str = ""   # item: which field holds the statement
    priority: int = 3
    removable: bool = True

    @property
    def node(self) -> dict:
        return self.key if self.kind == "item" else {}

    def statement(self) -> str:
        if self.kind == "item":
            return str(self.node.get(self.text_key) or "")
        if self.kind == "field":
            return str(self.container.get(self.key) or "")
        return str(self.key)

    def view(self) -> dict:
        n = self.node
        out = {"id": self.id, "where": self.where, "label": self.label, "statement": self.statement(), "evidence": str(n.get("evidence") or "")}
        for k in ("status", "severity"):
            if n.get(k):
                out[k] = n[k]
        if self.where.startswith("separation") and n.get("verdict"):
            out["separation_verdict"] = n["verdict"]
        for k in ("route", "method", "authentication", "authorization", "tenant_source", "object_check"):
            if self.where.startswith("separation") and n.get(k):
                out[k] = n[k]
        return {k: v for k, v in out.items() if v not in ("", None)}


def _priority(node: dict, path: tuple) -> int:
    sev = node.get("severity") or node.get("priority")
    state = node.get("status") or node.get("verdict") or node.get("handled")
    if sev == "high" or state in ("concern", "violation", "unhandled"):
        return 0
    if sev == "medium" or state in ("partial", "risk"):
        return 1
    return 2 if path[0] in ("risks", "overview") else 3


def collect(raw: dict) -> list[Claim]:
    """Every claim of the briefing that can be checked against the repository, most serious first."""
    claims: list[Claim] = []

    def add(**kw) -> None:
        claims.append(Claim(id=f"C{len(claims) + 1:03d}", **kw))

    def walk(x, path: tuple) -> None:
        if isinstance(x, dict):
            for k, v in x.items():
                if k in SKIP_KEYS or (len(path) == 0 and k in SKIP_TOP):
                    continue
                walk(v, path + (k,))
        elif isinstance(x, list):
            where = " > ".join(path)
            for item in x:
                if isinstance(item, dict):
                    text_key = next((k for k in STATEMENT_KEYS if str(item.get(k) or "").strip()), "")
                    if not text_key or not ("evidence" in item or path[0] == "risks"):
                        walk(item, path)
                        continue
                    if path[:2] == SEP_PATH and item.get("verdict") not in ("violation", "risk"):
                        continue
                    label = str(item.get("title") or next((item[k] for k in LABEL_KEYS if item.get(k)), ""))
                    add(where=where, label=label[:120], kind="item", container=x, key=item, text_key=text_key,
                        priority=_priority(item, path), removable=path[:2] != SEP_PATH)
                    walk({k: v for k, v in item.items() if isinstance(v, (list, dict))}, path)
                elif isinstance(item, str) and path == ("overview", "capabilities") and item.strip():
                    add(where=where, label=item[:80], kind="string", container=x, key=item, priority=2)
        # strings are not claims on their own

    walk(raw, ())
    ov = raw.get("overview")
    if isinstance(ov, dict):
        for field in ("headline", "purpose"):
            if str(ov.get(field) or "").strip():
                add(where="overview", label=field, kind="field", container=ov, key=field, priority=1, removable=False)
    unique = claims
    unique.sort(key=lambda c: (c.priority, c.where))
    for n, c in enumerate(unique, 1):
        c.id = f"C{n:03d}"
    return unique


def batches(claims: list[Claim], size: int, limit: int) -> tuple[list[list[Claim]], int]:
    """The most serious `limit` claims, grouped by section so that one verifier reads related code. Returns (batches, left out)."""
    chosen = claims[:limit]
    order = {c.id: i for i, c in enumerate(claims)}
    chosen.sort(key=lambda c: (c.where, order[c.id]))
    return [chosen[i:i + size] for i in range(0, len(chosen), size)], max(0, len(claims) - len(chosen))


def _set_text(c: Claim, text: str) -> None:
    if c.kind == "item":
        c.node[c.text_key] = text
    elif c.kind == "field":
        c.container[c.key] = text
    else:
        i = next(i for i, v in enumerate(c.container) if v is c.key)
        c.container[i] = text
        c.key = text


def _snapshot(c: Claim) -> dict:
    n = c.node
    snap = {"statement": c.statement(), "evidence": str(n.get("evidence") or "")}
    for k in ("severity", "status", "verdict"):
        if n.get(k):
            snap[k] = n[k]
    return {k: v for k, v in snap.items() if v}


def apply_results(claims: list[Claim], results: list[dict]) -> dict:
    """Apply the verdicts to the briefing (in place) and return the verification summary. A result for an unknown id is ignored,
    a claim without a result stays as it was and is counted as not checked."""
    by_id = {c.id: c for c in claims}
    counts = {"confirmed": 0, "corrected": 0, "refuted": 0, "unverifiable": 0}
    changes: list[dict] = []
    removals: list[Claim] = []
    done: set[str] = set()
    for r in results:
        c = by_id.get(str(r.get("id")))
        if not c or c.id in done or r.get("verdict") not in VERDICTS:
            continue
        done.add(c.id)
        verdict, reason = r["verdict"], str(r.get("reason") or "").strip()
        text = str(r.get("text") or "").strip()
        before = _snapshot(c)
        if verdict == "refuted":
            if not reason:
                verdict = "unverifiable"          # never throw a claim away without an explanation
            elif "verdict" in c.node and not c.removable:
                new = r.get("separation_verdict")
                c.node["verdict"] = new if new in SEP_VERDICT and new != before.get("verdict") else "unknown"
                if text:
                    c.node[c.text_key] = text
            elif c.kind == "field":
                if text:
                    _set_text(c, text)
                else:
                    verdict = "unverifiable"
            else:
                removals.append(c)
        elif verdict == "corrected":
            changed = False
            if text and text != before["statement"]:
                _set_text(c, text)
                changed = True
            if c.kind == "item":
                ev = str(r.get("evidence") or "").strip()
                if ev and ev != before.get("evidence") and "evidence" in c.node:
                    c.node["evidence"], changed = ev, True
                for key, field, allowed in (("severity", "severity", SEVERITY), ("status", "status", STATUS), ("separation_verdict", "verdict", SEP_VERDICT)):
                    new = r.get(key)
                    if new in allowed and field in c.node and c.node[field] != new and (key != "separation_verdict" or c.where.startswith("separation")):
                        c.node[field], changed = new, True
            if not changed:
                verdict = "confirmed"
        counts[verdict] += 1
        if verdict != "confirmed":
            changes.append({"id": c.id, "where": c.where, "label": c.label, "verdict": verdict, "reason": reason,
                            "before": before, "after": {} if any(c is x for x in removals) else _snapshot(c)})
    for c in removals:
        c.container[:] = [x for x in c.container if x is not c.key]
    return {**counts, "checked": len(done), "changes": changes}


def verify(raw: dict, root: Path, run_claude: Callable, tools: list[str], *, model: str | None, max_turns: int, timeout: int, jobs: int,
           batch_size: int, max_claims: int, instructions: str, dump_dir: Path | None = None, say: Callable[[str], None] = print) -> dict:
    """Verify the briefing in place and return the summary (also stored as raw["verification"]). A failing batch leaves its claims as they were."""
    claims = collect(raw)
    groups, left_out = batches(claims, max(1, batch_size), max(1, max_claims))
    if not claims:
        raw["verification"] = {"claims": 0, "checked": 0, "confirmed": 0, "corrected": 0, "refuted": 0, "unverifiable": 0, "not_checked": 0,
                               "batches_failed": 0, "cost_usd": 0.0, "model": model or "", "changes": []}
        return raw["verification"]
    name = str((raw.get("repo") or {}).get("name") or root.name)
    say(f"Verifying {sum(len(g) for g in groups)} of {len(claims)} claims in {len(groups)} fresh sessions ({jobs} at a time)...")
    results: list[dict] = []
    cost, failed = 0.0, 0

    def one(item: tuple[int, list[Claim]]) -> tuple[list[dict], float, bool]:
        n, group = item
        prompt = (instructions + f"\n\n---\nREPOSITORY: {name}\n\nCLAIMS (JSON)\n"
                  + json.dumps([c.view() for c in group], ensure_ascii=False, separators=(",", ":")))
        try:
            data, info = run_claude(f"verify-{n:02d}", prompt, RESULT_SCHEMA, tools, root, model, max_turns, timeout, dump_dir)
        except RuntimeError as e:
            say(f"  verify-{n:02d}   FAILED {str(e)[:200]}")
            return [], 0.0, True
        say(f"  verify-{n:02d}   done  {info['duration_s']:>4}s  ${info['cost_usd']:.2f}  {len(group)} claims")
        return [x for x in data.get("results", []) if isinstance(x, dict)], info["cost_usd"], False

    with cf.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        for res, spent, bad in pool.map(one, list(enumerate(groups, 1))):
            results += res
            cost += spent
            failed += bad
    summary = apply_results(claims, results)
    summary["claims"] = len(claims)
    summary["not_checked"] = len(claims) - summary["checked"]
    summary.update({"batches_failed": failed, "cost_usd": cost, "model": model or "", "left_out": left_out})
    raw["verification"] = summary
    return summary
