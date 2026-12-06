#!/usr/bin/env python3
"""PreToolUse hook: run the PR body checks locally when a command is `gh pr create` or `gh pr edit`. No CI needed.

Python 3.9 syntax; standard library only; never the network. Reads the hook JSON on stdin
({"tool_name": "Bash", "tool_input": {"command": ...}, "cwd": ...}).
  python3 -I pr_body_hook.py [--require-skill-line] [--allow REGEX ...]
Checks the body from `--body-file PATH` / `-F PATH`; with no body file it checks the whole command text, which
holds an inline `--body` or heredoc. Runs pr_leftover_check; with --require-skill-line also pr_body_check.
Exit 0: allow (not a PR command, no hook JSON to read, or all checks pass). Exit 2: deny, with the violations on
stderr so the agent can fix the body; a named body file that cannot be read is also a deny. This hook is not
installed by the package; the project wires it (see hook.md), and a hook can be turned off by whoever owns the host.
"""
import argparse
import importlib.util
import json
import re
import shlex
import sys
from pathlib import Path

PR_COMMAND = re.compile(r"\bgh\s+pr\s+(?:create|edit)\b")
HERE = Path(__file__).resolve().parent


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def body_file_of(command):
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    for index, word in enumerate(words[:-1]):
        if word in ("--body-file", "-F"):
            return words[index + 1]
    return None


def body_text(command, cwd):
    """The text to check, or (None, reason) when a named body file cannot be read."""
    named = body_file_of(command)
    if named is None:
        return command, None
    path = Path(named) if Path(named).is_absolute() else Path(cwd or ".") / named
    try:
        return path.read_text(encoding="utf-8"), None
    except (OSError, UnicodeDecodeError) as error:
        return None, "cannot read body file %s: %s" % (named, error)


def violations(text, allow, require_skill_line):
    found = sibling("pr_leftover_check").problems(text, allow)
    if require_skill_line:
        found += sibling("pr_body_check").problems(text, None)
    return found


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--allow", action="append", default=[])
    parser.add_argument("--require-skill-line", action="store_true")
    return parser


def read_event(args, stdin):
    event = json.loads((stdin or sys.stdin).read())
    return event, event["tool_input"]["command"], [re.compile(rule) for rule in args.allow]


def is_pr_command(command):
    return isinstance(command, str) and PR_COMMAND.search(command) is not None


def main(argv, stdin=None):
    args = build_parser().parse_args(argv[1:])
    try:
        event, command, allow = read_event(args, stdin)
    except (ValueError, KeyError, TypeError, re.error) as error:
        print("pr_body_hook: no readable hook input, allowing: %s" % error, file=sys.stderr)
        return 0
    if not is_pr_command(command):
        return 0
    text, reason = body_text(command, event.get("cwd"))
    found = [reason] if reason else violations(text, allow, args.require_skill_line)
    for line in found:
        print("PR body: " + line, file=sys.stderr)
    return 2 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
