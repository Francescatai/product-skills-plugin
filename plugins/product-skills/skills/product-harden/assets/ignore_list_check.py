#!/usr/bin/env python3
"""Check a mutation ignore list without running mutation: ids present and unique, reasons real.

Python 3.9 syntax; standard library only; report-only. Format: {"mutants": [{"id": ..., "reason": ...}]}.
  ignore_list_check.py IGNORE_FILE [--min-reason N]
Violations (each names the entry number): missing/empty id, missing or whitespace-only reason, reason
shorter than N characters (after stripping), duplicate ids (both reasons shown). It does not judge
whether a reason is true. Exit 0: pass, 2: violation, 1: unreadable file or unrecognized format.
"""
import argparse
import json
import sys

FORMAT = 'recognized format: {"mutants": [{"id": "<mutant id>", "reason": "<why>"}]}'


def reason_problem(index, entry, minimum):
    reason = str(entry.get("reason") or "").strip()
    if not reason:
        return ["entry %d has an empty reason" % index]
    if len(reason) < minimum:
        return ["entry %d reason is %d characters, minimum is %d" % (index, len(reason), minimum)]
    return []


def entry_problems(index, entry, minimum):
    if not isinstance(entry, dict):
        return ["entry %d is not an object" % index]
    missing_id = [] if str(entry.get("id") or "").strip() else ["entry %d has no id" % index]
    return missing_id + reason_problem(index, entry, minimum)


def reasons_by_id(entries):
    seen = {}
    for entry in entries:
        if isinstance(entry, dict) and str(entry.get("id") or "").strip():
            seen.setdefault(entry["id"], []).append(entry.get("reason"))
    return seen


def duplicates(entries):
    return ["duplicate id %s with reasons %s" % (key, reasons) for key, reasons in sorted(reasons_by_id(entries).items()) if len(reasons) > 1]


def check(data, minimum):
    entries = data.get("mutants") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError(FORMAT)
    found = [p for i, e in enumerate(entries, 1) for p in entry_problems(i, e, minimum)]
    return found + duplicates(entries)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path")
    parser.add_argument("--min-reason", type=int, default=1)
    args = parser.parse_args(argv[1:])
    try:
        with open(args.path, encoding="utf-8") as stream:
            found = check(json.load(stream), args.min_reason)
    except (OSError, ValueError) as error:
        print("unreadable or unrecognized ignore list: %s" % error)
        return 1
    for item in found:
        print("FAIL " + item)
    if not found:
        print("PASS ignore list has unique ids and non-empty reasons")
    return 2 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
