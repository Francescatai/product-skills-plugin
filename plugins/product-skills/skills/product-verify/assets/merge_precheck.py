#!/usr/bin/env python3
"""Report-only pre-merge check for parallel PRs: rebased? shared numbers colliding? files overlapping?

Python 3.9 syntax; standard library only. Reads git (rev-parse, merge-base, rev-list, diff, show) and runs
only the "head count" commands the project lists in its config. It never rebases, pushes, merges, edits
files or renumbers; a suggested number is advice for whoever merges.
  merge_precheck.py [--repo .] [--base origin/main] [--head HEAD] [--config merge-precheck.json] [--batch REF ...]
Config (optional; `sequence_detect.py` drafts it; {"no_shared_sequences": true} = a human confirmed there are none): {"resources": [{"name", "file", "pattern"}], "head_commands": [{"name", "command": [...]}]}
  pattern = regex with one group capturing the number (e.g. "D-(\\d+)"); a head command must print the
  number of heads (e.g. a wrapper around `alembic heads | wc -l`) and that number must be 1. Run it in a
  checkout of the PR head (or of the merge ref), because the command sees the working tree.
Items are pass / fail / 未執行 (could not run: reason given); 未執行 is never a pass. Exit 0: all pass,
2: any fail or 未執行, 1: unreadable input.
"""
import argparse
import json
import re
import subprocess
import sys


def git(repo, *args):
    done = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if done.returncode != 0:
        raise ValueError("git " + " ".join(args) + ": " + done.stderr.strip())
    return done.stdout


def numbers(text, pattern):
    return {int(m) for m in re.findall(pattern, text)}


def added_text(repo, base_commit, head, path):
    diff = git(repo, "diff", "--unified=0", base_commit, head, "--", path)
    return "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))


def show(repo, ref, path):
    done = subprocess.run(["git", "-C", repo, "show", ref + ":" + path], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else ""


def rebase_check(repo, base, head):
    tip, merge_base = git(repo, "rev-parse", base).strip(), git(repo, "merge-base", base, head).strip()
    behind = int(git(repo, "rev-list", "--count", head + ".." + base).strip())
    if merge_base == tip:
        return {"check": "rebase", "status": "pass"}, merge_base
    return {"check": "rebase", "status": "fail", "detail": "behind %s by %d commit(s); rebase first" % (base, behind)}, merge_base


def resource_check(repo, base, head, merge_base, resource):
    pattern = resource["pattern"]
    mine = numbers(added_text(repo, merge_base, head, resource["file"]), pattern)
    theirs = numbers(show(repo, base, resource["file"]), pattern) - numbers(show(repo, merge_base, resource["file"]), pattern)
    clash = sorted(mine & theirs)
    if not clash:
        return {"check": resource["name"], "status": "pass"}
    top = max(numbers(show(repo, base, resource["file"]), pattern))
    return {"check": resource["name"], "status": "fail", "detail": "already in %s: %s; highest there is %d, next free is %d" % (base, clash, top, top + 1)}


def head_command_check(repo, spec):
    try:
        done = subprocess.run(spec["command"], cwd=repo, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        return {"check": spec["name"], "status": "未執行", "detail": "cannot run: " + str(error)}
    heads = done.stdout.strip()
    if done.returncode != 0 or not heads.isdigit():
        return {"check": spec["name"], "status": "未執行", "detail": "command failed or printed no number: " + (done.stderr.strip() or heads)[:200]}
    return {"check": spec["name"], "status": "pass" if heads == "1" else "fail", "detail": "heads=" + heads}


def overlap(repo, base, refs, resources):
    touched = {}
    for ref in refs:
        mb = git(repo, "merge-base", base, ref).strip()
        for path in git(repo, "diff", "--name-only", mb, ref).split():
            touched.setdefault(path, []).append(ref)
    rows = [{"file": p, "refs": r, "note": "需要定順序"} for p, r in sorted(touched.items()) if len(r) > 1]
    return {"check": "overlap", "status": "fail" if rows else "pass", "files": rows}


def run_checks(args, config):
    first, merge_base = rebase_check(args.repo, args.base, args.head)
    items = [first]
    resources = config.get("resources") or []
    items += [resource_check(args.repo, args.base, args.head, merge_base, r) for r in resources]
    items += [head_command_check(args.repo, s) for s in config.get("head_commands") or []]
    if args.batch:
        items.append(overlap(args.repo, args.base, args.batch, resources))
    return items


def sequence_notes(config):
    if config.get("resources") or config.get("head_commands"):
        return []
    if config.get("no_shared_sequences") is True:
        return ["專案宣告沒有共享序號，略過序號檢查（宣告由人確認）"]
    return ["未設定序號資源，未檢查序號；可先執行 sequence_detect.py 產生設定草稿"]


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=".")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--config")
    parser.add_argument("--batch", nargs="*")
    args = parser.parse_args(argv[1:])
    try:
        config = json.load(open(args.config)) if args.config else {}
        items = run_checks(args, config)
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 1
    notes = sequence_notes(config)
    print(json.dumps({"items": items, "notes": notes}, ensure_ascii=False))
    return 0 if all(i["status"] == "pass" for i in items) else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
