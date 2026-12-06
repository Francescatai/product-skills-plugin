#!/usr/bin/env python3
"""Check an agent rule table: every rule below prose level names what enforces it and proof that it can fail.

Python 3.9 syntax; standard library only; reads files, never the network; report-only. Format:
  {"rules": [{"id", "rule", "level", "evidence", "version", "enforcer", "proof", "times"}]}
  rule_table_check.py TABLE [--root DIR]
`level` is one of architecture, type, lint, test, doc. `evidence` names the past mistake (issue, PR, quote).
`version` is the product-skills X.Y.Z that was loaded when the mistake was last seen, so a later release can be
checked against it.
`enforcer` and `proof` are paths under --root (default: the current directory): the check or lint, and the
test or fixture that shows it failing on the past mistake. Both are required below `doc` and must exist.
`times` counts how often the mistake happened (default 1). A `doc` rule with times >= 2 is a repeat: prose
did not stop it, so raise the level. This does not run the enforcer or judge the proof; it proves they exist.
Exit 0: pass, 2: violation (each names the rule), 1: unreadable file or unrecognized format.
"""
import argparse
import json
import re
import sys
from pathlib import Path

LEVELS = ("architecture", "type", "lint", "test", "doc")
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
FORMAT = 'recognized format: {"rules": [{"id": ..., "rule": ..., "level": ..., "evidence": ...}]}'


def text_of(rule, key):
    return str(rule.get(key) or "").strip()


def missing_path(rule, key, root):
    value = text_of(rule, key)
    if not value:
        return "no %s" % key
    return None if (root / value).is_file() else "%s file not found: %s" % (key, value)


def prose_problem(rule):
    times = rule.get("times", 1)
    if not isinstance(times, int) or times < 1:
        return ["times must be a whole number >= 1"]
    if times >= 2:
        return ["repeated %d times and still prose only; raise it to architecture, type, lint or test" % times]
    return []


def basic_problems(rule):
    checks = ((text_of(rule, "level") in LEVELS, "level must be one of %s" % ", ".join(LEVELS)),
              (text_of(rule, "rule"), "empty rule"),
              (text_of(rule, "evidence"), "no evidence of the past mistake"),
              (SEMVER.match(text_of(rule, "version")), "version must look like 0.2.22 (the skill version loaded when it was last seen)"))
    return [message for ok, message in checks if not ok]


def path_problems(rule, root):
    return [p for p in (missing_path(rule, k, root) for k in ("enforcer", "proof")) if p]


def rule_problems(rule, root):
    if not isinstance(rule, dict):
        return ["not an object"]
    level, found = text_of(rule, "level"), basic_problems(rule)
    if level == "doc":
        return found + prose_problem(rule)
    return found + (path_problems(rule, root) if level in LEVELS else [])


def duplicate_ids(rules):
    ids = [text_of(r, "id") for r in rules if isinstance(r, dict) and text_of(r, "id")]
    return sorted({i for i in ids if ids.count(i) > 1})


def label(rule, number):
    return (text_of(rule, "id") if isinstance(rule, dict) else "") or "#%d" % number


def per_rule_problems(rules, root):
    return ["rule %s: %s" % (label(r, n), p) for n, r in enumerate(rules, 1) for p in rule_problems(r, root)]


def id_problems(rules):
    duplicated = ["rule %s: id used more than once" % i for i in duplicate_ids(rules)]
    missing = ["rule #%d: no id" % n for n, r in enumerate(rules, 1) if isinstance(r, dict) and not text_of(r, "id")]
    return duplicated + missing


def table_problems(rules, root):
    return per_rule_problems(rules, root) + id_problems(rules)


def load_rules(path):
    """(rules, None) or (None, the message to print)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return None, "unreadable rule table: %s" % error
    rules = data.get("rules") if isinstance(data, dict) else None
    return (rules, None) if isinstance(rules, list) else (None, "unrecognized rule table; " + FORMAT)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("table")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv[1:])
    rules, error = load_rules(args.table)
    if error:
        print(error)
        return 1
    found = table_problems(rules, Path(args.root))
    for line in found:
        print("violation: " + line)
    print("%d rules, %d violations" % (len(rules), len(found)))
    return 2 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
