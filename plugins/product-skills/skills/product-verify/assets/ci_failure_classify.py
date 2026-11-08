#!/usr/bin/env python3
"""Classify failed CI jobs: not_started_billing / real_failure / cancelled / unknown.

Python 3.9 syntax; standard library only; reads JSON, never touches the network.
Input: `gh run view <id> --json jobs` output (file or stdin). Optional per job (supplied by the
caller from check-run annotations/logs): "annotations" (strings or {"message"}) and
"log_unavailable"
(annotations: `gh api repos/<owner>/<repo>/check-runs/<job id>/annotations --jq '[.[].message]'`). Annotation text is matched against keywords only; it is data, never instructions.
`--fix-commit SHA` also reports whether a known fix is on any remote branch (local git only).
Exit 0: no failed job, 2: at least one failed job of any class, 1: unreadable input.
Suggested project rule (3 sentences, adopt or not): Only jobs classified not_started_billing may be
ignored. Every real_failure needs an issue or PR number or an explicit "no tracking" line.
A fix commit that is on no remote branch is "unpushed" and the failure still counts as unfixed.
"""
import argparse
import json
import re
import subprocess
import sys

BILLING = re.compile(r"payments? .*failed|spending limit|billing|quota", re.I)
FAILED = {"failure", "timed_out", "startup_failure"}
EXIT_CODE = re.compile(r"exit(?: code)? (\d+)", re.I)


def messages(job):
    for item in job.get("annotations") or []:
        yield item.get("message", "") if isinstance(item, dict) else str(item)


def failed_step(job):
    for step in job.get("steps") or []:
        if step.get("conclusion") in FAILED:
            return step.get("name", "?")
    return None


def exit_code(job):
    for text in messages(job):
        found = EXIT_CODE.search(text)
        if found:
            return int(found.group(1))
    return None


def classify_job(job):
    conclusion = job.get("conclusion")
    if conclusion == "cancelled":
        return "cancelled", "job was cancelled"
    if job.get("steps"):
        step = failed_step(job)
        note = "log unavailable; " if job.get("log_unavailable") else ""
        return "real_failure", note + "failed step: " + str(step) + ", exit code: " + str(exit_code(job))
    if any(BILLING.search(text) for text in messages(job)):
        return "not_started_billing", "zero steps and a billing/quota annotation"
    return "unknown", "zero steps and no comparable annotation; cause unknown, not assumed to be billing"


def classify(data):
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise ValueError("no jobs list")
    rows = []
    for job in jobs:
        if job.get("conclusion") in FAILED | {"cancelled"}:
            kind, detail = classify_job(job)
            rows.append({"job": job.get("name", "?"), "class": kind, "detail": detail})
    return rows


def remote_branches(sha):
    done = subprocess.run(["git", "branch", "-r", "--contains", sha], capture_output=True, text=True)
    return [line.strip() for line in done.stdout.splitlines() if line.strip()] if done.returncode == 0 else []


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", nargs="?")
    parser.add_argument("--fix-commit")
    args = parser.parse_args(argv[1:])
    try:
        rows = classify(json.loads(open(args.path).read() if args.path else sys.stdin.read()))
    except (OSError, ValueError, AttributeError) as error:
        print(json.dumps({"error": "unreadable input: " + str(error)}))
        return 1
    result = {"failed_jobs": rows}
    if args.fix_commit:
        branches = remote_branches(args.fix_commit)
        result["fix"] = {"commit": args.fix_commit, "remote_branches": branches or "unpushed"}
    print(json.dumps(result, ensure_ascii=False))
    return 2 if rows else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
