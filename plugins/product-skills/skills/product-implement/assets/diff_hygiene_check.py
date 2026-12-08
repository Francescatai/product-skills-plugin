#!/usr/bin/env python3
"""Check a diff for comment and document clutter: ticket numbers in comments, commented-out code, bare suppressions, stray new documents.

Python 3.9 syntax; standard library only; never runs git and never the network. Reads a unified diff on stdin or from a file.
  git diff -U0 origin/main | diff_hygiene_check.py [DIFF_FILE] [--layout docs-layout.json] [--ticket-refs any|leading] [--spec-ids] [--list-comments] [--include-tests] [--allow REGEX ...]
Only ADDED lines in code files are judged, so old clutter is left alone. Test files are skipped unless --include-tests.
  ticket ref   a comment-only line with #123 and no URL: the number belongs in the commit or PR, not the code.
               The default `any` flags every one: use it when the rule bans numbers anywhere in a comment.
               `--ticket-refs leading` flags only a comment that STARTS with a ticket or spec id (#123, AUTH-01), for
               projects whose rule allows an id at the end of the line; well-known standards (UTF-8, ISO-8601, SHA-256) are not ids
  spec id      opt in with `--spec-ids`: a spec or design id anywhere in a comment (AUTH-01, AC-TRIP-001-4) or a design-version
               reference (原型 v17, 提案 105 版). A project decides whether its rule bans these; `any` alone never flags them
  listing      opt in with `--list-comments`: also print every added comment line and the count, so a reviewer can check each one
               against the project's whitelist. It judges nothing and does not change the exit code
  dead code    a comment-only line that starts like code (return, const, import, def...) and ends like code (; { } ) , :)
  suppression  eslint-disable, @ts-ignore, @ts-expect-error, noqa, type: ignore, biome-ignore, v8 ignore, pragma: no cover,
               nosec on any added line without a reason: write ` -- <reason>` (biome-ignore: `: <reason>`)
Never flagged: `shortcut:` comments, license lines, comments with a URL. `--allow REGEX` skips matching lines.
`--layout` is JSON {"documents": [".md", ".svg"], "allowed": ["docs/adr/*"], "exempt": ["README.md"]} (fnmatch patterns):
a NEW file with a document suffix that matches neither list is reported as a stray document.
It judges patterns, not meaning: a comment that narrates the code is for a reviewer, not this script.
Exit 0: pass, 2: violation (each names file and line), 1: unreadable input.
"""
import argparse
import fnmatch
import json
import re
import sys
from pathlib import Path, PurePosixPath

HASH_STYLE = {".py", ".sh", ".yml", ".yaml", ".toml", ".rb"}
SLASH_STYLE = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".swift", ".css"}
TEST_DIRS = {"test", "tests", "spec", "specs", "__tests__", "e2e"}
TEST_NAME = re.compile(r"(?:^test_|_test\.|\.test\.|\.spec\.)")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")
TICKET = re.compile(r"#\d{2,}")
STANDARDS = "UTF|ISO|SHA|MD|RFC|AES|RSA|TLS|IPV|CVE|WCAG|IEEE|ANSI|HTTP|PR"
SPEC_ID = r"(?!(?:%s)-)[A-Z]{2}[A-Z0-9]*-\d+[A-Z]?\b" % STANDARDS
LEADING_ID = re.compile(r"^\(?(?:#\d{2,}|%s)" % SPEC_ID)
ANY_SPEC_ID = re.compile(r"\b" + SPEC_ID)
DESIGN_REF = re.compile(r"(?:原型|提案)\s*(?:v\d+|\d+\s*版)")
URL = re.compile(r"https?://")
KEPT = re.compile(r"^\s*shortcut:|SPDX-License|Copyright|License", re.I)
CODE_START = re.compile(r"^(?:(?:return|const|let|var|function|import|export|def|class|print|await|elif)\b|if \(|for \(|while \(|else:)")
CODE_END = re.compile(r"[;{}),:]\s*$")
SUPPRESS = re.compile(r"eslint-disable|@ts-ignore|@ts-expect-error|@ts-nocheck|noqa|type:\s*ignore|biome-ignore|v8 ignore|"
                      r"istanbul ignore|pragma:\s*no cover|nosec|pylint:\s*disable")
REASON = re.compile(r"(?:--|—)\s*\S.{4,}|biome-ignore\s+\S+:\s*\S.{5,}")


def target_path(raw):
    target = raw[4:].strip()
    return None if target == "/dev/null" else target[2:] if target.startswith("b/") else target


def on_diff(raw, state, out):
    state["path"], state["new"] = None, False


def on_new_file(raw, state, out):
    state["new"] = True


def on_target(raw, state, out):
    state["path"] = target_path(raw)
    if state["path"] and state["new"]:
        out["new_files"].append(state["path"])


def on_hunk(raw, state, out):
    match = HUNK.match(raw)
    state["number"] = int(match.group(1)) if match else 0


def on_added(raw, state, out):
    if state["path"]:
        out["lines"].append((state["path"], state["number"], raw[1:]))
        state["number"] += 1


def on_context(raw, state, out):
    if state["path"]:
        state["number"] += 1


# order matters: "+++ " must be tried before "+"
HANDLERS = (("diff --git", on_diff), ("new file mode", on_new_file), ("+++ ", on_target), ("@@", on_hunk),
            ("+", on_added), (" ", on_context))


def parse(diff):
    """Return (added lines as (path, number, text), new files as paths)."""
    state, out = {"path": None, "new": False, "number": 0}, {"lines": [], "new_files": []}
    for raw in diff.splitlines():
        handler = next((h for prefix, h in HANDLERS if raw.startswith(prefix)), None)
        if handler:
            handler(raw, state, out)
    return out["lines"], out["new_files"]


def is_test(path):
    parts = PurePosixPath(path).parts
    return bool(TEST_DIRS.intersection(parts[:-1])) or bool(TEST_NAME.search(parts[-1]))


SLASH_LEADS = ("///", "//", "/**", "/*", "*/", "*")


def hash_body(stripped):
    return stripped[1:].strip() if stripped.startswith("#") and not stripped.startswith("#!") else None


def slash_body(stripped):
    lead = next((l for l in SLASH_LEADS if stripped.startswith(l)), None)
    return None if lead is None else stripped[len(lead):].strip()


def comment_body(text, suffix):
    stripped = text.strip()
    if suffix in HASH_STYLE:
        return hash_body(stripped)
    return slash_body(stripped) if suffix in SLASH_STYLE else None


TICKET_MESSAGE = {"any": "ticket number in a comment; delete it (the commit and PR carry it), keep only the explanation",
                  "leading": "comment starts with a ticket or spec id; say the reason first, and delete the number unless your project allows an id at the end of the line"}
SPEC_MESSAGE = "spec id or design-version reference in a comment; delete it (the PR or change record carries it), keep only the explanation"


def suppression_problems(text):
    if SUPPRESS.search(text) and not REASON.search(text):
        return ["suppression without a reason; write ` -- <why it is safe>` or fix the code"]
    return []


def ticket_problems(body, ticket_refs):
    pattern = LEADING_ID if ticket_refs == "leading" else TICKET
    return [TICKET_MESSAGE[ticket_refs]] if pattern.search(body) and not URL.search(body) else []


def spec_id_problems(body):
    found = (ANY_SPEC_ID.search(body) or DESIGN_REF.search(body)) and not URL.search(body)
    return [SPEC_MESSAGE] if found else []


def dead_code_problems(body):
    return ["commented-out code; delete it (git keeps the history)"] if CODE_START.match(body) and CODE_END.search(body) else []


def line_problems(text, suffix, ticket_refs="any", spec_ids=False):
    body = comment_body(text, suffix)
    found = suppression_problems(text)
    if body is None or KEPT.search(body):
        return found
    ticket = ticket_problems(body, ticket_refs)
    return found + ticket + ([] if ticket or not spec_ids else spec_id_problems(body)) + dead_code_problems(body)


def layout_problems(new_files, layout):
    documents = set(layout.get("documents", []))
    allowed = list(layout.get("allowed", [])) + list(layout.get("exempt", []))
    return ["%s: new document outside the declared locations (%s); put it there, or in the PR body if it is a one-off report"
            % (p, ", ".join(layout.get("allowed", [])) or "none declared")
            for p in new_files if PurePosixPath(p).suffix in documents and not any(fnmatch.fnmatch(p, a) for a in allowed)]


def judged(path, include_tests):
    return PurePosixPath(path).suffix in HASH_STYLE | SLASH_STYLE and (include_tests or not is_test(path))


def file_line_problems(path, number, text, allow, ticket_refs, spec_ids=False):
    if any(rule.search(text) for rule in allow):
        return []
    return ["%s:%d: %s" % (path, number, p) for p in line_problems(text, PurePosixPath(path).suffix, ticket_refs, spec_ids)]


def problems(diff, layout=None, include_tests=False, allow=(), ticket_refs="any", spec_ids=False):
    lines, new_files = parse(diff)
    found = [m for path, number, text in lines if judged(path, include_tests)
             for m in file_line_problems(path, number, text, allow, ticket_refs, spec_ids)]
    return found + (layout_problems(new_files, layout) if layout else [])


def is_listed(path, text, include_tests):
    body = comment_body(text, PurePosixPath(path).suffix)
    return judged(path, include_tests) and bool(body) and not KEPT.search(body)


def added_comments(diff, include_tests=False):
    """Every added comment line as "path:number: text", except kept ones (shortcut, license)."""
    return ["%s:%d: %s" % (path, number, text.strip()) for path, number, text in parse(diff)[0]
            if is_listed(path, text, include_tests)]


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("diff", nargs="?")
    parser.add_argument("--layout")
    parser.add_argument("--include-tests", action="store_true")
    parser.add_argument("--ticket-refs", choices=("any", "leading"), default="any")
    parser.add_argument("--spec-ids", action="store_true")
    parser.add_argument("--list-comments", action="store_true")
    parser.add_argument("--allow", action="append", default=[])
    return parser


def read_inputs(args, stdin):
    diff = Path(args.diff).read_text(encoding="utf-8") if args.diff else (stdin or sys.stdin).read()
    layout = json.loads(Path(args.layout).read_text(encoding="utf-8")) if args.layout else None
    return diff, layout, [re.compile(rule) for rule in args.allow]


def main(argv, stdin=None):
    args = build_parser().parse_args(argv[1:])
    try:
        diff, layout, allow = read_inputs(args, stdin)
    except (OSError, UnicodeDecodeError, ValueError, re.error) as error:
        print("unreadable input: %s" % error)
        return 1
    found = problems(diff, layout, args.include_tests, allow, args.ticket_refs, args.spec_ids)
    for line in found:
        print("violation: " + line)
    print("%d violations" % len(found))
    if args.list_comments:
        listing = added_comments(diff, args.include_tests)
        print("\n".join("comment: " + line for line in listing))
        print("%d added comment lines" % len(listing))
    return 2 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
