#!/usr/bin/env python3
"""Check a formal-verification coverage record: does it still describe the code it covers?

Python 3.9 syntax; standard library only; reads files and runs `git` read-only, never the network; report-only.
  formal_record_check.py RECORD [--root DIR] [--json]
RECORD is a Markdown file with one field per line (the label, a colon, the value; lists are comma separated):
  規則：  the rule in one to three sentences
  涵蓋：  the files and functions the check covers (paths under --root, optionally `path:function`)
  界限：  the bounds and assumptions (for example "1 個待送項、1 個 flusher")
  重跑：  the one command that reruns the check
  sync commit：  the commit at which the check was last confirmed to describe the code
  模型：  optional; the model or proof file under --root
Outcomes, one for the whole record:
  同步   every field is present, covered files exist, and none changed since the sync commit.
  漂移   a covered file changed after the sync commit (names them): the check may describe code that no longer exists, so a pass
         proves nothing until someone reads the change and moves the sync commit forward.
  不完整 a field is missing, a covered file or the model file is missing, or the sync commit is not in the repository.
This never runs the rerun command and never judges the model. Exit 0: 同步. Exit 2: 漂移 or 不完整. Exit 1: unreadable record or
--root is not a git work tree.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REQUIRED = ("規則", "涵蓋", "界限", "重跑", "sync commit")
FIELD = re.compile(r"^\s*(?:[-*]\s*)?(規則|涵蓋|界限|重跑|sync commit|模型)\s*[：:]\s*(.*?)\s*$")


def git(root, *args):
    done = subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout.strip()


def fields_of(text):
    found = {}
    for line in text.splitlines():
        match = FIELD.match(line)
        if match and match.group(1) not in found:
            found[match.group(1)] = match.group(2).strip("` ")
    return found


def paths_of(value):
    """Covered paths: `path` or `path:function`; commas or the Chinese comma separate."""
    out = []
    for part in re.split(r"[,，、]", value):
        part = part.strip().strip("`")
        if part:
            out.append(part.split(":", 1)[0].strip())
    return out


def check(record_text, root):
    fields = fields_of(record_text)
    problems = [("欄位", "缺少欄位：%s" % name) for name in REQUIRED if not fields.get(name)]
    covered = paths_of(fields.get("涵蓋", ""))
    missing = [path for path in covered if not (root / path).is_file()]
    problems += [("檔案", "涵蓋的檔案不存在：%s" % path) for path in missing]
    model = fields.get("模型")
    if model and not (root / model).is_file():
        problems.append(("檔案", "模型檔不存在：%s" % model))
    sync = fields.get("sync commit", "")
    drifted, sync_known = [], False
    if sync:
        code, _ = git(root, "cat-file", "-e", sync + "^{commit}")
        sync_known = code == 0
        if not sync_known:
            problems.append(("commit", "sync commit 不在這個儲存庫裡：%s" % sync))
    if sync_known:
        existing = [path for path in covered if path not in missing]
        if existing:
            _, changed = git(root, "diff", "--name-only", sync, "HEAD", "--", *existing)
            drifted = [line for line in changed.splitlines() if line]
    if problems:
        outcome = "不完整"
    elif drifted:
        outcome = "漂移"
    else:
        outcome = "同步"
    return {"outcome": outcome, "problems": [text for _, text in problems], "drifted_files": drifted, "sync_commit": sync, "covered": covered}


def render(result):
    lines = ["結果：" + result["outcome"]]
    lines += ["- " + text for text in result["problems"]]
    if result["drifted_files"]:
        lines.append("sync commit %s 之後改過的涵蓋檔案：" % result["sync_commit"][:12])
        lines += ["- " + path for path in result["drifted_files"]]
        lines.append("通過不代表正確：要先讀這些改動，確認模型描述的還是現在的程式碼，才把 sync commit 往前移。")
    if result["outcome"] == "同步":
        lines.append("涵蓋的 %d 個檔案在 sync commit 之後沒有改動。這只說明記錄沒有過期，不說明檢查通過。" % len(result["covered"]))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("record")
    parser.add_argument("--root", default=".")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        text = Path(args.record).read_text(encoding="utf-8")
    except OSError as problem:
        print("cannot read record: %s" % problem)
        return 1
    if git(root, "rev-parse", "--is-inside-work-tree")[1] != "true":
        print("--root is not a git work tree: %s" % root)
        return 1
    result = check(text, root)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))
    return 0 if result["outcome"] == "同步" else 2


if __name__ == "__main__":
    sys.exit(main())
