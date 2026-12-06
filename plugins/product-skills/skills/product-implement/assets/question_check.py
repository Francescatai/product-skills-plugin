#!/usr/bin/env python3
"""Check a drafted question to the user before it is sent: decision first, a way to answer, a recommendation, no unexplained jargon.

Python 3.9 syntax; standard library only; never the network. Report-only. Two inputs:
  question_check.py [DRAFT_FILE] [--glossary WORDS_FILE]        draft text from a file or stdin
  question_check.py --hook [--glossary WORDS_FILE]              PreToolUse JSON for AskUserQuestion on stdin
A draft that never asks the user to decide (no 要你決定 / 需要你裁決 / 回「好」 / 待決) passes untouched. Otherwise, in the text:
  order        the decision comes before any 證據 / 已知限制 / 略過 / 沒驗證 / 風險 section
  answerable   the decision block has two or more A/B options, or says 回「好」 adopts the recommendation
  recommend    the decision block contains 建議
  yes-no       no "要不要…？" style question (answering "no" can mean either thing)
  jargon       in the decision block, code spans, PR-2c / #652 style ids, commit hashes, file paths and glossary words
               (指紋, 盲測, 上界, lane, 接線, 雜湊, 夾具, outbox, plus --glossary words, one per line) each need a plain
               explanation right after them in （）, or should be left out
With --hook only the yes-no and jargon checks apply, over the question and option texts. This does not judge whether the
explanation is good, only that one exists. Exit 0: pass (hook: allow), 2: violation (hook: deny, listed on stderr), 1: unreadable input.
"""
import argparse
import json
import re
import sys
from pathlib import Path

CUE = re.compile(r"要你(?:決定|裁決|看過)|需要你(?:決定|裁決)|請你(?:決定|裁決)|回[「\"]好[」\"]|待決")
LIMITS = re.compile(r"^\s*(?:\*\*|#+\s*)\s*(?:證據|已知限制|略過|沒驗證|風險)")
OPTION = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?[A-D][.．、:：)）]")
ADOPT = re.compile(r"回[「\"]好[」\"]")
YES_NO = re.compile(r"(?:要不要|是否要|可不可以|能不能|好不好)[^。\n]*[?？]")
JARGON = re.compile(r"`[^`\n]+`|\bPR-\d+[a-z]?\b|#\d{2,}|\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b|[\w.-]+/[\w./-]*\.\w+")
WORDS = ("指紋", "盲測", "上界", "lane", "接線", "雜湊", "夾具", "outbox")
GLOSS = re.compile(r"^\s{0,2}[（(]")


def terms(glossary):
    return re.compile("|".join(re.escape(w) for w in WORDS + tuple(glossary)))


def is_boundary(line):
    return re.match(r"^\s*(?:\*\*|#+\s)", line) is not None and not OPTION.match(line)


def decision_block(lines):
    """From the first line that asks for a decision to the next bold or heading line; (start index, text)."""
    start = next((i for i, line in enumerate(lines) if CUE.search(line)), None)
    if start is None:
        return None, ""
    end = next((i for i in range(start + 1, len(lines)) if is_boundary(lines[i])), len(lines))
    return start, "\n".join(lines[start:end])


def jargon_problems(block, glossary):
    found = []
    for match in list(JARGON.finditer(block)) + list(terms(glossary).finditer(block)):
        if not GLOSS.match(block[match.end():match.end() + 3]):
            found.append("`%s` is unexplained jargon; say what it is in a few words in （）, or leave it out" % match.group(0).strip("`"))
    return sorted(set(found))


def order_problems(lines, start):
    if any(LIMITS.match(line) for line in lines[:start]):
        return ["the decision comes after evidence or limits; put what you need decided first"]
    return []


def answer_problems(block):
    if sum(1 for line in block.splitlines() if OPTION.match(line)) < 2 and not ADOPT.search(block):
        return ["no way to answer: give A/B options, or say that replying 「好」 adopts the recommendation"]
    return []


def recommend_problems(block):
    return [] if "建議" in block else ["no recommendation in the decision block"]


def yes_no_problems(block):
    return ["a yes/no question; write the options as actions (A do it, B do not)"] if YES_NO.search(block) else []


def text_problems(text, glossary):
    lines = text.splitlines()
    start, block = decision_block(lines)
    if start is None:
        return []
    return (order_problems(lines, start) + answer_problems(block) + recommend_problems(block)
            + yes_no_problems(block) + jargon_problems(block, glossary))


def hook_text(event):
    parts = []
    for question in event["tool_input"]["questions"]:
        parts.append(question["question"])
        parts += ["%s %s" % (o.get("label", ""), o.get("description", "")) for o in question.get("options", [])]
    return "\n".join(parts)


def hook_problems(text, glossary):
    return yes_no_problems(text) + jargon_problems(text, glossary)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("draft", nargs="?")
    parser.add_argument("--hook", action="store_true")
    parser.add_argument("--glossary")
    return parser


def read_glossary(path):
    lines = Path(path).read_text(encoding="utf-8").splitlines() if path else []
    return [w.strip() for w in lines if w.strip()]


def read_draft(args, stdin):
    return Path(args.draft).read_text(encoding="utf-8") if args.draft else (stdin or sys.stdin).read()


def check(args, stdin):
    glossary, raw = read_glossary(args.glossary), read_draft(args, stdin)
    return hook_problems(hook_text(json.loads(raw)), glossary) if args.hook else text_problems(raw, glossary)


def unreadable(error, hook):
    print("unreadable input: %s" % error, file=sys.stderr if hook else sys.stdout)
    return 0 if hook and not isinstance(error, OSError) else 1


def report(found, hook):
    out = sys.stderr if hook else sys.stdout
    for line in found:
        print("question: " + line, file=out)
    if not hook:
        print("%d violations" % len(found))
    return 2 if found else 0


def main(argv, stdin=None):
    args = build_parser().parse_args(argv[1:])
    try:
        found = check(args, stdin)
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError) as error:
        return unreadable(error, args.hook)
    return report(found, args.hook)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
