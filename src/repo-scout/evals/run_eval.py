#!/usr/bin/env python3
"""
Runs the scouts on the planted fixture and scores them.

    python src/repo-scout/evals/run_eval.py                     # build the fixture, run all scouts, score (costs a few dollars)
    python src/repo-scout/evals/run_eval.py --only security,ai  # only some scouts, the rest count as missed
    python src/repo-scout/evals/run_eval.py --score briefing.json   # score an existing briefing, no model, no cost
    python src/repo-scout/evals/run_eval.py --min-recall 0.8    # exit code 1 below that recall

Use it before and after changing a scout's instructions: it tells you whether the change found more or fewer of the planted
problems. Each run is one sample from a model, so look at trends over a few runs, not at one number.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import repo_scout as rs  # noqa: E402
from evals import fixture, scoring  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Score the repo scout scouts on a repository with planted problems.")
    ap.add_argument("--score", help="score an existing briefing JSON (written by repo_scout.py --json) instead of running the scouts")
    ap.add_argument("--only", help="run only these scouts (comma separated)")
    ap.add_argument("--model", help="model for claude -p")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--keep", help="build the fixture here and keep it (default: a temporary folder)")
    ap.add_argument("--json", dest="json_out", help="write the briefing of this run as JSON")
    ap.add_argument("--min-recall", type=float, default=0.0, help="exit with code 1 when fewer than this share of the planted problems is found")
    args = ap.parse_args(argv)

    if args.score:
        raw = json.loads(Path(args.score).read_text(encoding="utf-8"))
    else:
        work = Path(args.keep) if args.keep else Path(tempfile.mkdtemp(prefix="scout-eval-"))
        fixture.build(work / "repo")
        fixture.init_git(work / "repo")
        print(f"Fixture built in {work / 'repo'}; running the scouts (live CLI queries are off)...", file=sys.stderr)
        raw, info = rs.run_all((work / "repo").resolve(), args.model, 60, 900, args.jobs, False, rs._names(args.only), set(), False, work / "parts", None)
        print(f"Cost ${info['cost_usd']:.2f}" + (f"; not assessed: {', '.join(info['failed'])}" if info["failed"] else ""), file=sys.stderr)
        if args.json_out:
            Path(args.json_out).write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")

    results = scoring.evaluate(rs.normalize(raw))
    print(scoring.report(results))
    return 0 if scoring.summary(results)["recall"] >= args.min_recall else 1


if __name__ == "__main__":
    sys.exit(main())
