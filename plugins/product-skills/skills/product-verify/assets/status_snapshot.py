#!/usr/bin/env python3
"""Print the checkable facts for a progress report: every worktree's last activity and dirty files, recent commits, open PRs.

Python 3.9 syntax; standard library only; READ-ONLY: it runs only `git worktree list`, `git log`, `git status`, `git rev-list`
(and `gh pr list` with --gh), with fixed argument lists and no shell, and never writes anything.
  status_snapshot.py [--root DIR] [--since ISO_TIME] [--gh] [--json]
Per worktree: branch, last commit and its age, how many files are uncommitted and how long ago the newest one was touched
(that is the last sign of work in a tree with nothing committed yet), commits ahead of or behind its upstream. A fact it cannot
read is printed as `unknown`, never guessed. It cannot see background agents or running jobs: those must be reported by whoever
started them, with the time of their last sign of life.
Exit 0 always except 1 when --root is not a git repository.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path


def run(argv, cwd):
    try:
        done = subprocess.run(argv, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def age(seconds):
    if seconds is None:
        return "unknown"
    minutes = int(seconds // 60)
    return "%d min ago" % minutes if minutes < 120 else "%.1f h ago" % (minutes / 60) if minutes < 2880 else "%d days ago" % (minutes // 1440)


def parse_block(block):
    """One `git worktree list --porcelain` block: `key value` lines, and bare keys such as `detached`."""
    return {key: value or True for key, _, value in (line.partition(" ") for line in block.splitlines())}


def worktrees(root):
    text = run(["git", "worktree", "list", "--porcelain"], root) or ""
    return [parse_block(block) for block in text.strip().split("\n\n") if block.strip()]


def dirty_info(path, now):
    lines = (run(["git", "status", "--porcelain"], path) or "").splitlines()
    mtimes = []
    for line in lines:
        try:
            mtimes.append(os.stat(os.path.join(str(path), line[3:].split(" -> ")[-1].strip('"'))).st_mtime)
        except OSError:
            pass
    return len(lines), (now - max(mtimes) if mtimes else None)


def divergence(path):
    out = run(["git", "rev-list", "--left-right", "--count", "@{u}...HEAD"], path)
    if out is None:
        return None
    behind, ahead = out.split()
    return {"ahead": int(ahead), "behind": int(behind)}


def describe(entry, now):
    path = Path(entry["worktree"])
    last = (run(["git", "log", "-1", "--format=%ct%x09%s"], path) or "").strip().split("\t", 1)
    count, touched = dirty_info(path, now)
    return {"path": str(path), "branch": entry.get("branch", "(detached)").replace("refs/heads/", ""),
            "last_commit": last[1] if len(last) == 2 else "unknown", "last_commit_age": age(now - int(last[0])) if last[0].isdigit() else "unknown",
            "uncommitted_files": count, "newest_uncommitted_touch": age(touched) if count else "none", "upstream": divergence(path) or "unknown"}


def recent_commits(root, since):
    out = run(["git", "log", "--all", "--since=" + since, "--max-count=30", "--format=%h%x09%cI%x09%s"], root)
    return [dict(zip(("hash", "time", "subject"), line.split("\t", 2))) for line in (out or "").splitlines()]


def open_prs(root):
    out = run(["gh", "pr", "list", "--state", "open", "--json", "number,title,headRefName,isDraft,updatedAt"], root)
    try:
        return json.loads(out) if out else "unknown (gh unavailable)"
    except ValueError:
        return "unknown (gh output unreadable)"


def snapshot(root, since, with_gh, now=None):
    now = now if now is not None else time.time()
    return {"worktrees": [describe(e, now) for e in worktrees(root)], "recent_commits": recent_commits(root, since),
            "open_prs": open_prs(root) if with_gh else "not asked (use --gh)"}


def render(data):
    lines = ["## Worktrees"]
    for w in data["worktrees"]:
        lines.append("- %s [%s]: last commit %s (%s); %s uncommitted, newest touched %s; upstream %s" % (
            w["path"], w["branch"], w["last_commit_age"], w["last_commit"], w["uncommitted_files"], w["newest_uncommitted_touch"], w["upstream"]))
    lines += ["", "## Commits since the given time"] + ["- %s %s %s" % (c["hash"], c["time"], c["subject"]) for c in data["recent_commits"]]
    prs = data["open_prs"]
    lines += ["", "## Open PRs"] + (["- %s" % prs] if isinstance(prs, str) else ["- #%s%s %s (%s, updated %s)" % (
        p["number"], " draft" if p["isDraft"] else "", p["title"], p["headRefName"], p["updatedAt"]) for p in prs])
    return "\n".join(lines)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".")
    parser.add_argument("--since", default=datetime.fromtimestamp(time.time() - 86400).isoformat(timespec="minutes"))
    parser.add_argument("--gh", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv[1:])
    if run(["git", "rev-parse", "--git-dir"], args.root) is None:
        print("not a git repository: " + args.root)
        return 1
    data = snapshot(args.root, args.since, args.gh)
    print(json.dumps(data, ensure_ascii=False, indent=1) if args.json else render(data))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
