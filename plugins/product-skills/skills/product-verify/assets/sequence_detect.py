#!/usr/bin/env python3
"""Propose a merge_precheck config by scanning a git repo for shared sequences. Read-only; never applies anything.

Python 3.9 syntax; standard library only; reads tracked files via `git ls-files`, never the network, never writes.
  sequence_detect.py [--repo .] [--config-out FILE]     (--config-out writes the DRAFT to a file you review)
Looks for: (1) numbered ids that start lines in docs (`### D-047 ...`, `ADR-0005`), (2) migration trees with
`revision` / `down_revision` (a stdlib command that counts heads, no alembic needed), (3) `.version(N)` in code
(e.g. Dexie), (4) numbered migration files (reported only: the precheck cannot check file names yet).
Result is `found` or `none_found`. For a project that really has no shared sequences, put
{"no_shared_sequences": true} in the config: the precheck then says so instead of "未檢查序號".
Exit 0: scan done (found or none_found), 1: not a git repo or unreadable.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

DOC_SUFFIXES = {".md", ".txt", ".rst"}
CODE_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs"}
ID_AT_LINE_START = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|[-*][ \t]+)?([A-Z][A-Z0-9]{0,9})-(\d{1,4})\b", re.M)
DEXIE_VERSION = re.compile(r"\.version\((\d+)\)")
HEADS_SCRIPT = (
    "import re,sys,pathlib\n"
    "rev,down=set(),set()\n"
    "for f in pathlib.Path(sys.argv[1]).glob('*.py'):\n"
    " t=f.read_text()\n"
    " m=re.search(r'^revision\\s*(?::[^=\\n]+)?=\\s*[\"\\'](\\w+)[\"\\']',t,re.M)\n"
    " if m: rev.add(m.group(1))\n"
    " for d in re.findall(r'^down_revision\\s*(?::[^=\\n]+)?=\\s*(.+)$',t,re.M):\n"
    "  down.update(re.findall(r'[\"\\'](\\w+)[\"\\']',d))\n"
    "print(len(rev-down))\n"
)
NUMBERED_FILE = re.compile(r"^(\d{3,5})[_-].+\.(?:sql|py|js|ts)$")


def tracked(repo):
    done = subprocess.run(["git", "-C", repo, "ls-files"], capture_output=True, text=True)
    if done.returncode != 0:
        raise ValueError("not a git repository: " + repo)
    return done.stdout.splitlines()


def read(repo, path, limit=1_000_000):
    file = Path(repo) / path
    return file.read_text(encoding="utf-8", errors="ignore") if file.is_file() and file.stat().st_size <= limit else ""


def sequence_like(numbers):
    ordered = sorted(set(numbers))
    return len(ordered) >= 5 and (ordered[-1] - ordered[0]) <= 3 * len(ordered)


def id_candidates(repo, files):
    found = []
    for path in files:
        if Path(path).suffix not in DOC_SUFFIXES:
            continue
        groups = {}
        for prefix, number in ID_AT_LINE_START.findall(read(repo, path)):
            groups.setdefault(prefix, []).append(int(number))
        found += [id_candidate(path, prefix, nums) for prefix, nums in sorted(groups.items()) if sequence_like(nums)]
    return found


def id_candidate(path, prefix, nums):
    return {"kind": "numbered-ids", "resource": {"name": prefix.lower() + "-ids", "file": path, "pattern": prefix + r"-(\d+)"},
            "evidence": {"distinct": len(set(nums)), "range": [min(nums), max(nums)]}}


def dexie_candidates(repo, files):
    found = []
    for path in files:
        if Path(path).suffix in CODE_SUFFIXES:
            nums = [int(n) for n in DEXIE_VERSION.findall(read(repo, path))]
            if len(set(nums)) >= 2:
                found.append({"kind": "code-version", "resource": {"name": "db-version", "file": path, "pattern": r"\.version\((\d+)\)"},
                              "evidence": {"distinct": len(set(nums)), "range": [min(nums), max(nums)]}})
    return found


def migration_dirs(repo, files):
    dirs = {}
    for path in files:
        if path.endswith(".py") and re.search(r"^down_revision\s*(?::[^=\n]+)?=", read(repo, path), re.M):
            dirs.setdefault(str(Path(path).parent), []).append(path)
    return sorted(d for d, items in dirs.items() if len(items) >= 2)


def head_commands(dirs):
    return [{"name": "migration-heads:" + d, "command": ["python3", "-c", HEADS_SCRIPT, d]} for d in dirs]


def numbered_files(files):
    folders = {}
    for path in files:
        if NUMBERED_FILE.match(Path(path).name):
            folders.setdefault(str(Path(path).parent), []).append(Path(path).name)
    return [{"kind": "numbered-files", "dir": d, "count": len(names), "note": "report only: merge_precheck cannot check file-name numbers yet; review by hand"}
            for d, names in sorted(folders.items()) if len(names) >= 3]


def detect(repo):
    files = tracked(repo)
    candidates = id_candidates(repo, files) + dexie_candidates(repo, files)
    commands = head_commands(migration_dirs(repo, files))
    hints = numbered_files(files)
    found = bool(candidates or commands or hints)
    return {"result": "found" if found else "none_found",
            "candidates": candidates, "migration_head_commands": commands, "report_only": hints,
            "proposed_config": {"resources": [c["resource"] for c in candidates], "head_commands": commands},
            "next": "review the draft, then pass it to merge_precheck.py --config" if found else
                    'no shared sequences found; if you confirm there are none, use {"no_shared_sequences": true}'}


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=".")
    parser.add_argument("--config-out")
    args = parser.parse_args(argv[1:])
    try:
        result = detect(args.repo)
        if args.config_out:
            Path(args.config_out).write_text(json.dumps(result["proposed_config"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
