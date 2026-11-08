#!/usr/bin/env python3
"""Check an evidence manifest against the PR's current head/base: valid, stale, superseded, unrecorded, mismatched.

Python 3.9 syntax; standard library only; reads files, never the network; report-only (no upload, no rerun).
  evidence_check.py MANIFEST --head SHA --base SHA [--root DIR] [--pr-body FILE] [--dest PREFIX]
Manifest: {"evidence": [{"id", "path", "sha256", "head", "base", "command", "key"?}]}. `key` groups reruns of
the same check; a valid item with a key supersedes older items with that key.
Status per item (first match): 版本未記錄 (no head or base recorded) > 檔案與記錄不符 (missing file or sha256
differs) > 有效 (head and base equal the current ones) > 已被取代 (a valid item has the same key) > 過期.
`--pr-body`: a line with 已驗證 that names an evidence id whose status is not 有效 is a violation.
Output lists rerun commands for 過期 items and the files to upload for 有效 items (prefix `--dest`).
Exit 0: nothing stale or unrecorded and no false claim, 2: otherwise, 1: unreadable input.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

UNRECORDED, MISMATCH, VALID, SUPERSEDED, STALE = "版本未記錄", "檔案與記錄不符", "有效", "已被取代", "過期"


def file_problem(item, root):
    path = Path(root) / item["path"]
    if not path.is_file():
        return "file missing: " + item["path"]
    return None if hashlib.sha256(path.read_bytes()).hexdigest() == item.get("sha256") else "sha256 differs from the manifest"


def first_status(item, head, base, root):
    if not item.get("head") or not item.get("base"):
        return UNRECORDED, "no head/base SHA recorded"
    problem = file_problem(item, root)
    if problem:
        return MISMATCH, problem
    if item["head"] == head and item["base"] == base:
        return VALID, ""
    return STALE, "bound to head %s base %s, now head %s base %s" % (item["head"][:8], item["base"][:8], head[:8], base[:8])


def row_of(item, head, base, root):
    status, detail = first_status(item, head, base, root)
    return {"status": status, "detail": detail, "id": item.get("id"), "path": item.get("path"), "key": item.get("key"), "command": item.get("command")}


def live_keys(rows):
    return {r["key"] for r in rows if r["status"] == VALID and r["key"]}


def superseded(row, live):
    return row["status"] == STALE and row["key"] in live


def supersede(rows):
    live = live_keys(rows)
    for row in rows:
        if superseded(row, live):
            row["status"], row["detail"] = SUPERSEDED, "a valid rerun with the same key exists"
    return rows


def classify(items, head, base, root):
    return supersede([row_of(i, head, base, root) for i in items])


def names_id(line, ident):
    return re.search(r"(?<![\w-])" + re.escape(ident) + r"(?![\w-])", line) is not None


def claims_in_line(line, bad):
    return [(i, s) for i, s in bad.items() if names_id(line, i)]


def false_claims(body, rows):
    bad = {r["id"]: r["status"] for r in rows if r["status"] != VALID and r["id"]}
    found = []
    for line in body.splitlines():
        if "已驗證" in line:
            found += claims_in_line(line, bad)
    return found


def upload_of(row, dest):
    return {"file": row["path"], "to": dest.rstrip("/") + "/" + row["id"] + "/" + Path(row["path"]).name}


def reruns(rows):
    return [r["command"] for r in rows if r["status"] == STALE and r["command"]]


def uploads(rows, dest):
    return [upload_of(r, dest) for r in rows if r["status"] == VALID]


def build(rows, claims, dest):
    return {"items": rows, "false_claims": [{"id": i, "status": s} for i, s in claims],
            "rerun": reruns(rows), "upload": uploads(rows, dest)}


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest")
    parser.add_argument("--head", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--root", default=".")
    parser.add_argument("--pr-body")
    parser.add_argument("--dest", default="pr-evidence")
    args = parser.parse_args(argv[1:])
    try:
        items = json.load(open(args.manifest, encoding="utf-8"))["evidence"]
        rows = classify(items, args.head, args.base, args.root)
        claims = false_claims(open(args.pr_body, encoding="utf-8").read(), rows) if args.pr_body else []
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print("unreadable input: %s" % error)
        return 1
    print(json.dumps(build(rows, claims, args.dest), ensure_ascii=False))
    return 2 if claims or any(r["status"] not in (VALID, SUPERSEDED) for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
