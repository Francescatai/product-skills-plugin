#!/usr/bin/env python3
"""Classify the latest push run on main as green / red / not_started / unknown.

Python 3.9 syntax; standard library only; reads JSON, never touches the network.
Input: `gh run view <id> --json status,conclusion,jobs` output (file or stdin); a list is
accepted and its first run is used. Only a run whose jobs actually executed steps can be red.
Optional `--head <sha>`: the run must be for that commit, else unknown (a quota stop can leave an old green run as "latest").
Exit 0: green, 2: red / not_started / unknown (do not report "can merge"), 1: unreadable input.
"""
import argparse
import json
import sys

FAILED = {"failure", "cancelled", "timed_out", "startup_failure", "action_required"}


def first_run(data):
    run = data[0] if isinstance(data, list) and data else data
    return run if isinstance(run, dict) else None


def failed_state(jobs):
    if not isinstance(jobs, list) or not jobs:
        return "unknown", "no jobs data: cannot tell a real failure from a run that never started"
    if all(isinstance(job, dict) and not job.get("steps") for job in jobs):
        return "not_started", "every job has zero steps (billing/quota or runner never started)"
    return "red", "run failed and at least one job executed steps"


def finished_state(run):
    conclusion = run.get("conclusion")
    if conclusion == "success":
        return "green", "latest main push run succeeded"
    if conclusion not in FAILED:
        return "unknown", "unrecognized conclusion: " + str(conclusion)
    return failed_state(run.get("jobs"))


def classify(data, head=None):
    run = first_run(data)
    if run is None:
        return "unknown", "no run data"
    if head and run.get("headSha") != head:
        return "unknown", "latest run is for another commit (no run for main's current head, e.g. quota): " + str(run.get("headSha"))
    if run.get("status") != "completed":
        return "unknown", "latest run is not completed: " + str(run.get("status"))
    return finished_state(run)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", nargs="?")
    parser.add_argument("--head")
    args = parser.parse_args(argv[1:])
    try:
        text = open(args.path).read() if args.path else sys.stdin.read()
        state, reason = classify(json.loads(text), args.head)
    except (OSError, ValueError) as error:
        print(json.dumps({"state": "unknown", "reason": "unreadable input: " + str(error)}))
        return 1
    print(json.dumps({"state": state, "reason": reason}, ensure_ascii=False))
    return 0 if state == "green" else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
