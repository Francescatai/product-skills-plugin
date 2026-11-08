#!/usr/bin/env python3
"""Check that a PR body names the skill it used: one line with a SKILL.md path AND a version.

Python 3.9 syntax; standard library only; reads a file or stdin, never the network. Report-only.
  pr_body_check.py [BODY_FILE] [--expect-version X.Y.Z]
Pass when one line holds both `skills/product-xxx/SKILL.md` and `X.Y.Z`, or a line
"未使用 product-* skill：<non-empty reason>". Fenced code blocks do not count. This proves the
author WROTE the line, not that the session loaded that version (see issue #152).
Exit 0: pass, 2: violation (what is missing is listed), 1: unreadable input.
"""
import argparse
import re
import sys

FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[ \t]*$", re.M | re.S)
PATH = re.compile(r"skills/product-[a-z]+/SKILL\.md")
VERSION = re.compile(r"(?<![\w.])\d+\.\d+\.\d+(?![\w.])")
WAIVER = re.compile(r"^\W*未使用 product-\* skill[：:]\s*(\S.*)$")


def prose(text):
    return FENCE.sub("", text)


def declared(lines):
    return [line for line in lines if PATH.search(line) and VERSION.search(line)]


def missing_parts(lines):
    joined = "\n".join(lines)
    parts = [name for name, rule in (("SKILL.md path", PATH), ("version", VERSION)) if not rule.search(joined)]
    return ", ".join(parts) or "them on the same line"


def version_problem(found, expect):
    versions = sorted({v for line in found for v in VERSION.findall(line)})
    if expect and expect not in versions:
        return ["version in body %s differs from expected %s" % (versions, expect)]
    return []


def problems(text, expect):
    lines = prose(text).splitlines()
    if any(WAIVER.match(line) for line in lines):
        return []
    found = declared(lines)
    if not found:
        return ["no single line has both a SKILL.md path and a version; missing: " + missing_parts(lines)]
    return version_problem(found, expect)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("body", nargs="?")
    parser.add_argument("--expect-version")
    args = parser.parse_args(argv[1:])
    try:
        text = open(args.body, encoding="utf-8").read() if args.body else sys.stdin.read()
    except (OSError, UnicodeDecodeError) as error:
        print("unreadable PR body: %s" % error)
        return 1
    found = problems(text, args.expect_version)
    for item in found:
        print("FAIL " + item)
    if not found:
        print("PASS skill path and version are written (this does not prove they were loaded)")
    return 2 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
