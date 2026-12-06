#!/usr/bin/env python3
"""Check a PR body for unfixed review leftovers: each must say a human has to decide, or sit under an out-of-scope section with an owning ticket.

Python 3.9 syntax; standard library only; reads a file or stdin, never the network. Report-only.
  pr_leftover_check.py [BODY_FILE] [--allow REGEX ...]
A line that says something stays unfixed (未修, 沒修, 未處理, 留待, 遺留, 待修, 這次沒做, 本次不修) passes only when it also has
`需人為判斷：<reason>` or names a user decision (使用者決定, 使用者裁決, 使用者確認), or sits under a heading with 範圍外 and names an
owning ticket `#123`. `--allow REGEX` skips lines a project already decided for good, for example a standing "do not chase CI" rule.
A line that also says it is fixed (已修, 已處理, 已補, 已解決, 已改, 修完, 修好) or denies a leftover (沒有遺留項, 不是遺留項) is not one. A heading with such a word is fine when its section lists nothing (無, 沒有,
none). Fenced code blocks are ignored. It does not judge whether the stated reason is true or whether a ticket exists.
Exit 0: pass, 2: violation (each names the line number), 1: unreadable input.
"""
import argparse
import re
import sys

FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[ \t]*$", re.M | re.S)
LEFTOVER = re.compile(r"未修(?!改|版本)|沒修|未處理|留待|遺留|待修|(?:這次|本次|本票)(?:沒|不)(?:做|修)")
FIXED = re.compile(r"已修|已處理|已補|已解決|已改|修完|修好")
DENIED = re.compile(r"(?:沒有|無|不是|並非)[^，。；\n]{0,4}(?:未修|遺留|待修|未處理)")
FOOTER = re.compile(r"^[\W_]*Generated (?:by|with)\b", re.I)
JUDGMENT = re.compile(r"需人為判斷[：:]\s*\S|使用者(?:已)?(?:決定|裁決|確認)")
TICKET = re.compile(r"#\d+")
HEADING = re.compile(r"^#{1,6}\s+(.*)$")
EMPTY = re.compile(r"^[-*\s]*(?:無|沒有|none)\W*$", re.I)


def blank_fences(text):
    return FENCE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


NOT_LEFTOVER = (EMPTY, FOOTER, FIXED, DENIED)


def allowed(line, heading):
    if JUDGMENT.search(line):
        return True
    return "範圍外" in heading and TICKET.search(line) is not None


def exempt(line, skip):
    """No word at all, a footer, an empty list, a fixed item, a denial, or a line the project decided for good (--allow)."""
    return not re.search(r"\w", line) or any(rule.search(line) for rule in NOT_LEFTOVER + tuple(skip))


def message(heading):
    return "unfixed item has no 需人為判斷：<reason>" + (" or owning ticket under 範圍外" if "範圍外" in heading else "")


def line_problem(line, heading, skip=()):
    if heading_of(line) is not None or exempt(line, skip):
        return None
    if not (LEFTOVER.search(line) or LEFTOVER.search(heading)):
        return None
    return None if allowed(line, heading) else message(heading)


def heading_of(line):
    found = HEADING.match(line)
    return found.group(1) if found else None


def problems(text, skip=()):
    heading, found = "", []
    for number, line in enumerate(blank_fences(text).splitlines(), 1):
        title = heading_of(line)
        if title is not None:
            heading = title
            continue
        problem = line_problem(line, heading, skip)
        if problem:
            found.append("line %d: %s: %s" % (number, problem, line.strip()[:80]))
    return found


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("body", nargs="?")
    parser.add_argument("--allow", action="append", default=[])
    return parser


def read_text(args):
    return open(args.body, encoding="utf-8").read() if args.body else sys.stdin.read()


def main(argv):
    args = build_parser().parse_args(argv[1:])
    try:
        skip = [re.compile(rule) for rule in args.allow]
        text = read_text(args)
    except (OSError, UnicodeDecodeError, re.error) as error:
        print("unreadable input: %s" % error)
        return 1
    found = problems(text, skip)
    for line in found:
        print("violation: " + line)
    print("%d violations" % len(found))
    return 2 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
