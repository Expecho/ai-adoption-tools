#!/usr/bin/env python3
"""Scout a workspace of git submodules: one repo scout report per submodule, plus an index page that compares them.

    python scout_workspace.py Z:\\Sources\\some-workspace --out repo-scout-workspace

Every submodule listed in .gitmodules (and checked out) gets its own report and issues page, made by repo_scout.py exactly as if you
had pointed it at that repository. The index page lists them side by side: kind, ratings per section, issue counts, links.
Repositories that already have a report are skipped unless --force is given, so an interrupted run can be continued.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
RATED = [("security", "Security"), ("data_isolation", "Isolation"), ("observability", "Logging"), ("dependencies", "Deps"),
         ("resilience", "Resilience"), ("scalability", "Scale"), ("tests", "Tests"), ("maintainability", "Maintain"), ("ai", "AI")]


def submodules(root: Path) -> list[dict]:
    """The submodules of a workspace: name, path and whether they are checked out."""
    r = subprocess.run(["git", "-C", str(root), "config", "-f", ".gitmodules", "--get-regexp", r"^submodule\..*\.path$"],
                       capture_output=True, text=True, encoding="utf-8")
    out = []
    for line in r.stdout.splitlines():
        _, _, rel = line.partition(" ")
        rel = rel.strip()
        p = root / rel
        has_content = p.is_dir() and any(x.name != ".git" for x in p.iterdir())
        out.append({"name": Path(rel).name, "path": p, "rel": rel, "checked_out": has_content})
    return out


def slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name)


def run_one(sm: dict, out_dir: Path, passthrough: list[str], force: bool) -> dict:
    s = slug(sm["name"])
    report = out_dir / f"{s}.html"
    res = {"name": sm["name"], "slug": s, "status": "skipped"}
    if not sm["checked_out"]:
        res["status"] = "not checked out"
        return res
    if report.exists() and (out_dir / f"{s}.json").exists() and not force:
        res["status"] = "kept"
        return res
    cmd = [sys.executable, str(HERE / "repo_scout.py"), str(sm["path"]), "--out", str(report), "--json", str(out_dir / f"{s}.json"),
           "--parts-dir", str(out_dir / ".cache" / s), *passthrough]
    log = out_dir / f"{s}.log"
    with log.open("w", encoding="utf-8") as fh:
        p = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, text=True)
    res["status"] = "done" if p.returncode == 0 else f"failed (exit {p.returncode}, see {log.name})"
    return res


def summarize(out_dir: Path, sm: dict, res: dict) -> dict:
    """What the index shows for one repository, read back from its saved JSON."""
    sys.path.insert(0, str(HERE))
    import repo_scout as rs
    import scout_issues as si
    row = {"name": sm["name"], "slug": res["slug"], "status": res["status"], "rel": sm["rel"]}
    jf = out_dir / f"{res['slug']}.json"
    if not jf.exists():
        return row
    a = rs.normalize(json.loads(jf.read_text(encoding="utf-8")))
    issues, _ = si.collect(a)
    row["kind"] = a["repo"].get("kind", "")
    row["headline"] = (a["overview"].get("headline") or a["overview"].get("purpose") or "")
    row["ratings"] = {k: (a[k].get("rating") if isinstance(a.get(k), dict) else None) for k, _ in RATED}
    sev = {"high": 0, "medium": 0, "low": 0}
    sec = {"high": 0, "medium": 0, "low": 0}
    for i in issues:
        sev[i["severity"]] += 1
        if i["section"] in ("security", "data_isolation"):
            sec[i["severity"]] += 1
    row["issues"], row["sec_issues"] = sev, sec
    sep = a.get("separation") or {}
    row["violations"] = sum(1 for e in sep.get("endpoints", []) if e.get("verdict") == "violation") if isinstance(sep, dict) else 0
    row["has_report"] = (out_dir / f"{res['slug']}.html").exists()
    row["has_issues"] = (out_dir / f"{res['slug']}-issues.html").exists()
    return row


def cell(v) -> str:
    if v is None:
        return '<td class="r none">–</td>'
    cls = "bad" if v < 2.5 else "mid" if v < 3.5 else "ok"
    return f'<td class="r {cls}">{v:g}</td>'


def render_index(root: Path, rows: list[dict]) -> str:
    e = html.escape
    rated = [r for r in rows if r.get("ratings")]
    tot = {s: sum(r["issues"][s] for r in rated) for s in ("high", "medium", "low")}
    rows = sorted(rows, key=lambda r: (-(r.get("sec_issues", {}).get("high", 0)), -(r.get("violations", 0)), r["name"]))
    body = []
    for r in rows:
        if not r.get("ratings"):
            body.append(f'<tr><td>{e(r["name"])}</td><td colspan="{len(RATED) + 4}" class="muted">{e(r["status"])}</td></tr>')
            continue
        link = f'<a href="{e(r["slug"])}.html">{e(r["name"])}</a>' if r["has_report"] else e(r["name"])
        iss = f'<a href="{e(r["slug"])}-issues.html">{r["issues"]["high"]} / {r["issues"]["medium"]} / {r["issues"]["low"]}</a>' if r["has_issues"] else "–"
        v = f'<td class="r bad">{r["violations"]}</td>' if r["violations"] else '<td class="r none">0</td>'
        body.append(f'<tr><td>{link}<div class="muted">{e(r.get("kind", ""))}</div></td>'
                    + "".join(cell(r["ratings"][k]) for k, _ in RATED) + v + f'<td class="r">{iss}</td>'
                    + f'<td class="r bad">{r["sec_issues"]["high"]}</td></tr>')
    heads = "".join(f"<th>{e(t)}</th>" for _, t in RATED)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Workspace scout: {e(root.name)}</title>
<style>
:root{{--bg:#0f1115;--fg:#e6e8ee;--mut:#8b93a7;--line:#262b36;--card:#171a21;--bad:#f0616d;--mid:#e5b567;--ok:#5fc08a;--link:#7cb4ff}}
@media (prefers-color-scheme:light){{:root{{--bg:#fff;--fg:#1c2230;--mut:#5d667a;--line:#d9dde6;--card:#f6f7fa;--bad:#c0293b;--mid:#9a6a00;--ok:#1f7a48;--link:#1c5fc5}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,Segoe UI,sans-serif;padding:24px 16px}}
main{{max-width:1300px;margin:auto}} h1{{margin:0 0 4px}} .muted{{color:var(--mut);font-size:12px}} a{{color:var(--link)}}
.cards{{display:flex;gap:12px;margin:16px 0;flex-wrap:wrap}} .card{{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 16px}}
.card b{{font-size:22px;display:block}} .table{{overflow-x:auto}}
table{{border-collapse:collapse;width:100%;background:var(--card);border:1px solid var(--line)}}
th,td{{padding:6px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}} th{{font-size:12px;color:var(--mut)}}
td.r,th:not(:first-child){{text-align:center}} .bad{{color:var(--bad);font-weight:600}} .mid{{color:var(--mid);font-weight:600}} .ok{{color:var(--ok);font-weight:600}} .none{{color:var(--mut)}}
</style></head><body><main>
<h1>Workspace scout: {e(root.name)}</h1>
<div class="muted">{len(rated)} of {len(rows)} repositories assessed · {dt.datetime.now():%Y-%m-%d %H:%M} · ratings are out of 5, lowest first by security issues</div>
<div class="cards"><div class="card"><b class="bad">{tot['high']}</b>high issues</div><div class="card"><b class="mid">{tot['medium']}</b>medium</div>
<div class="card"><b>{tot['low']}</b>low</div><div class="card"><b class="bad">{sum(r.get('violations', 0) for r in rated)}</b>endpoint violations</div></div>
<div class="table"><table><thead><tr><th>Repository</th>{heads}<th>Endpoint violations</th><th>Issues (high / med / low)</th><th>High in security &amp; isolation</th></tr></thead>
<tbody>{''.join(body)}</tbody></table></div>
</main></body></html>"""


def main() -> int:
    ap = argparse.ArgumentParser(description="Scout every submodule of a workspace and write an index page.")
    ap.add_argument("path", help="the workspace repository (with a .gitmodules file)")
    ap.add_argument("--out", help="output folder (default: repo-scout-<workspace>)")
    ap.add_argument("--repos", type=int, default=2, help="repositories to scout at the same time (default 2; each runs --jobs scouts)")
    ap.add_argument("--jobs", type=int, default=6, help="scouts per repository at the same time (default 6)")
    ap.add_argument("--only", help="comma separated submodule names to scout")
    ap.add_argument("--skip", help="comma separated submodule names to leave out")
    ap.add_argument("--force", action="store_true", help="scout again even when a report exists")
    ap.add_argument("--no-endpoint-audit", action="store_true")
    ap.add_argument("--no-cli", action="store_true")
    ap.add_argument("--verification-run", action="store_true", help="verify every report in fresh sessions and correct it (see repo_scout.py)")
    ap.add_argument("--model")
    args = ap.parse_args()

    root = Path(args.path).expanduser().resolve()
    sms = submodules(root)
    if not sms:
        print("error: no submodules found (.gitmodules missing or empty)", file=sys.stderr)
        return 2
    only = {x.strip() for x in (args.only or "").split(",") if x.strip()}
    skip = {x.strip() for x in (args.skip or "").split(",") if x.strip()}
    everything = sms
    sms = [s for s in sms if (not only or s["name"] in only) and s["name"] not in skip]
    out_dir = Path(args.out) if args.out else Path(f"repo-scout-{slug(root.name)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    passthrough = ["--jobs", str(args.jobs)]
    for flag, on in (("--no-endpoint-audit", args.no_endpoint_audit), ("--no-cli", args.no_cli), ("--verification-run", args.verification_run)):
        if on:
            passthrough.append(flag)
    if args.model:
        passthrough += ["--model", args.model]

    print(f"{len(sms)} submodules -> {out_dir.resolve()}", flush=True)

    def work(sm):
        print(f"  start  {sm['name']}", flush=True)
        r = run_one(sm, out_dir, passthrough, args.force)
        print(f"  {r['status']:<10} {sm['name']}", flush=True)
        return r

    with ThreadPoolExecutor(max_workers=max(1, args.repos)) as ex:
        results = list(ex.map(work, sms))
    ran = {sm["name"]: res for sm, res in zip(sms, results)}
    # the index always covers every submodule, including those kept from an earlier run
    rows = [summarize(out_dir, sm, ran.get(sm["name"]) or {"slug": slug(sm["name"]), "status": "kept"}) for sm in everything]
    index = out_dir / "index.html"
    index.write_text(render_index(root, rows), encoding="utf-8")
    print(f"index: {index.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
