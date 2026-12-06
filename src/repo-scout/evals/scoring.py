"""Scores a briefing against the expectations of the planted fixture. No model is involved."""
from __future__ import annotations

import re

import scout_diagrams as dg

from .expected import EXPECTATIONS

TEXT_KEYS = ("aspect", "finding", "evidence", "title", "detail", "summary", "name", "licence", "component", "dependency", "on_failure", "area", "kind",
             "description", "mechanism", "responsibility", "provider", "models", "usage", "verdict", "notes", "dimension", "version", "status")


def resolve(briefing: dict, path: str):
    node = briefing
    for part in path.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node


def items_of(node) -> list[tuple[str, str | None]]:
    """(text, status) for every finding-like item below a section."""
    if node is None:
        return []
    if isinstance(node, str):
        return [(node, None)]
    if isinstance(node, dict):
        text = " ".join(str(node[k]) for k in TEXT_KEYS if node.get(k) not in (None, ""))
        out = [(text, node.get("status") if isinstance(node.get("status"), str) else None)]
        for v in node.values():
            if isinstance(v, (list, dict)):
                out += items_of(v)
        return out
    if isinstance(node, list):
        out = []
        for x in node:
            out += items_of(x)
        return out
    return []


def _measure(briefing: dict, exp: dict) -> tuple[bool, str]:
    """Checks that look at the shape of the briefing instead of matching text."""
    kind = exp["kind"]
    if kind == "graph":
        g = dg.build_graph(briefing.get("architecture") or {})
        dropped = [f"{d['from']} -> {d['to']}" for d in g["dropped"]]
        return (len(g["edges"]) >= exp["min_edges"] and len(g["dropped"]) <= exp["max_dropped"],
                f"{len(g['nodes'])} nodes, {len(g['edges'])} edges, {len(dropped)} dropped" + (f": {'; '.join(dropped[:4])}" if dropped else ""))
    if kind == "min_count":
        node = resolve(briefing, exp["path"])
        n = len(node) if isinstance(node, (list, dict)) else 0
        return n >= exp["min"], f"{n} in {exp['path']}"
    if kind == "evidence":
        ev = briefing.get("evidence_check") or {}
        missing = ev.get("paths_missing", 0)
        return missing <= exp["max_missing"], f"{missing} of {ev.get('paths_checked', 0)} cited paths not found"
    if kind == "coverage":
        c = (briefing.get("separation") or {}).get("coverage") or {}
        found, audited = c.get("found", 0), c.get("audited", 0)
        return found >= exp["min_found"] and audited == found, f"{audited} of {found} endpoints audited"
    if kind == "endpoint_verdict":
        rows = [e for e in (briefing.get("separation") or {}).get("endpoints") or []
                if re.search(exp["route"], e.get("route", "")) and (not exp.get("method") or e.get("method") == exp["method"])]
        if not rows:
            return False, "the endpoint is not in the audit"
        return all(e["verdict"] in exp["allowed"] for e in rows), "; ".join(f"{e['method']} {e['route']} = {e['verdict']}" for e in rows)[:200]
    if kind == "min_value":
        value = resolve(briefing, exp["path"])
        return isinstance(value, (int, float)) and value >= exp["min"], f"{exp['path'].rsplit('.', 1)[-1]} = {value}"
    if kind == "rating_max":
        value = resolve(briefing, exp["path"])
        return value is not None and value <= exp["max"], f"{exp['path']} = {value}"
    raise ValueError(f"unknown expectation kind: {kind}")


def evaluate(briefing: dict, expectations: list[dict] | None = None) -> list[dict]:
    """One result per expectation: met or not, and the text of the first item that met it."""
    results = []
    for exp in expectations or EXPECTATIONS:
        kind = exp.get("kind", "match")
        if kind != "match":
            met, note = _measure(briefing, exp)
            results.append({"id": exp["id"], "scout": exp["scout"], "planted": exp["planted"], "met": met, "where": kind, "match": note})
            continue
        hit = None
        for path in exp["sections"]:
            for text, status in items_of(resolve(briefing, path)):
                if all(re.search(p, text, re.I | re.S) for p in exp["patterns"]) and (not exp.get("status") or status in exp["status"]):
                    hit = (path, text[:200])
                    break
            if hit:
                break
        met = (hit is None) if exp.get("absent") else (hit is not None)
        results.append({"id": exp["id"], "scout": exp["scout"], "planted": exp["planted"], "met": met, "where": hit[0] if hit else "",
                        "match": hit[1] if hit else ""})
    return results


def summary(results: list[dict]) -> dict:
    by_scout: dict[str, list[bool]] = {}
    for r in results:
        by_scout.setdefault(r["scout"], []).append(r["met"])
    return {"met": sum(r["met"] for r in results), "total": len(results),
            "recall": round(sum(r["met"] for r in results) / max(1, len(results)), 2),
            "by_scout": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(by_scout.items())}}


def report(results: list[dict]) -> str:
    s = summary(results)
    lines = [f"Planted problems found: {s['met']} of {s['total']} (recall {s['recall']:.0%})", "By scout: " + ", ".join(f"{k} {v}" for k, v in s["by_scout"].items()), ""]
    for r in results:
        lines.append(f"  {'FOUND' if r['met'] else 'MISSED':<7} {r['scout']:<12} {r['id']:<30} {r['planted']}")
        if r["met"]:
            lines.append(f"           in {r['where']}: {r['match'][:110]}")
    return "\n".join(lines)
