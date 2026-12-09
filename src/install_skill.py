#!/usr/bin/env python3
"""Install one of the tools in this folder as a Claude Code skill.

    python install_skill.py repo-scout                    # personal skill: ~/.claude/skills/repo-scout (all your projects)
    python install_skill.py harness-assessment --project .   # project skill: ./.claude/skills/harness-assessment
    python install_skill.py repo-scout --dest D           # any other skills folder
    python install_skill.py --list                        # the tools that can be installed

A tool can be installed when its folder has a SKILL.md. The program and everything it needs (the plugin folder with the scout or
assessment instructions) are copied next to SKILL.md; tests, evaluations and caches are left out. Run it again to update the
installed copy: the old copy is replaced.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP_DIRS = {"evals", "__pycache__", ".cache"}


def tools() -> list[str]:
    return sorted(p.name for p in HERE.iterdir() if (p / "SKILL.md").is_file())


def wanted(src_root: Path, path: Path) -> bool:
    rel = path.relative_to(src_root)
    if any(part in SKIP_DIRS for part in rel.parts):
        return False
    return not (path.is_file() and (path.name.startswith("test_") or path.suffix == ".pyc"))


def install(tool: str, dest_root: Path) -> Path:
    src_root = HERE / tool
    if tool not in tools():
        raise ValueError(f"unknown tool '{tool}' (no SKILL.md in {src_root}); available: {', '.join(tools()) or 'none'}")
    target = dest_root / tool
    if target.exists():
        shutil.rmtree(target)
    for src in sorted(src_root.rglob("*")):
        if src.is_file() and wanted(src_root, src):
            out = target / src.relative_to(src_root)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Install a tool of this repository as a Claude Code skill.")
    ap.add_argument("tool", nargs="?", help=f"the tool to install ({', '.join(tools())})")
    ap.add_argument("--list", action="store_true", help="list the tools that can be installed")
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--project", metavar="DIR", help="install into DIR/.claude/skills (a project skill)")
    where.add_argument("--dest", metavar="DIR", help="install into this skills folder")
    args = ap.parse_args(argv)
    if args.list or not args.tool:
        print("\n".join(tools()))
        return 0 if args.list else 2
    if args.dest:
        root = Path(args.dest).expanduser()
    elif args.project:
        root = Path(args.project).expanduser() / ".claude" / "skills"
    else:
        root = Path.home() / ".claude" / "skills"
    try:
        target = install(args.tool, root)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"Installed {target}\nStart a new Claude Code session and run /{args.tool} <path>.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
