#!/usr/bin/env python3
"""Check an evidence manifest against the PR's current head/base: valid, stale, superseded, unrecorded, mismatched.

Python 3.9 syntax; standard library only; reads files, never the network; report-only (no upload, no rerun).
  evidence_check.py MANIFEST --head SHA --base SHA [--root DIR] [--pr-body FILE] [--dest PREFIX] [--criteria FILE]
Manifest: {"evidence": [{"id", "path", "sha256", "head", "base", "command", "key"?}]}. `key` groups reruns of
the same check; a valid item with a key supersedes older items with that key.
Status per item (first match): 版本未記錄 (no head or base recorded) > 檔案與記錄不符 (missing file or sha256
differs) > 有效 (head and base equal the current ones) > 已被取代 (a valid item has the same key) > 過期.
`--pr-body`: a line with 已驗證 that names an evidence id whose status is not 有效 is a violation.
`--criteria`: a JSON list of acceptance-condition ids. Each id needs a 有效 item whose `proves` names it, whose
`expect` is the screen text the condition should show, and whose `text` (a captured DOM, aria or console text
file under --root) contains `expect`; otherwise the id is reported in `uncovered` with the reason. A video that
shows the wrong state fails here because its captured text lacks the expected wording. Not given: unchanged.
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


def proves_of(item):
    value = item.get("proves") or []
    return {value} if isinstance(value, str) else {str(v) for v in value}


def captured_text(item, root):
    """(whitespace-normalised captured text, None) or (None, why it cannot be read)."""
    base = Path(root).resolve()
    path = (base / item["text"]).resolve()
    if base not in path.parents or not path.is_file():
        return None, "captured text file not found under root: %s" % item["text"]
    return " ".join(path.read_text(encoding="utf-8", errors="replace").split()), None


def text_problem(item, root):
    """Why this item cannot prove its `expect` text, or None when the captured text contains it."""
    expect = str(item.get("expect") or "").strip()
    if not expect or not item.get("text"):
        return "item %s has no expect text or captured text file" % item.get("id")
    seen, reason = captured_text(item, root)
    if reason:
        return reason
    return None if " ".join(expect.split()) in seen else "captured text of %s lacks expected text: %s" % (item.get("id"), expect)


def uncovered_by(criterion, pairs, root):
    """None when a valid item proves `criterion`; else the reason, naming the nearest item that tried."""
    reasons = []
    for item, row in pairs:
        if criterion not in proves_of(item):
            continue
        problem = text_problem(item, root) if row["status"] == VALID else "item %s is %s" % (item.get("id"), row["status"])
        if problem is None:
            return None
        reasons.append(problem)
    return "; ".join(reasons) or "no evidence item proves it"


def coverage(items, rows, criteria, root):
    return [{"criterion": c, "reason": r} for c in criteria
            for r in [uncovered_by(c, list(zip(items, rows)), root)] if r]


def build(rows, claims, dest, uncovered=()):
    return {"items": rows, "false_claims": [{"id": i, "status": s} for i, s in claims],
            "rerun": reruns(rows), "upload": uploads(rows, dest), "uncovered": list(uncovered)}


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest")
    parser.add_argument("--head", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--root", default=".")
    parser.add_argument("--pr-body")
    parser.add_argument("--dest", default="pr-evidence")
    parser.add_argument("--criteria")
    return parser


def load_criteria(path):
    return [str(c) for c in json.loads(Path(path).read_text(encoding="utf-8"))] if path else []


def load_claims(args, rows):
    return false_claims(Path(args.pr_body).read_text(encoding="utf-8"), rows) if args.pr_body else []


def evaluate(args):
    items = json.loads(Path(args.manifest).read_text(encoding="utf-8"))["evidence"]
    rows = classify(items, args.head, args.base, args.root)
    return rows, load_claims(args, rows), coverage(items, rows, load_criteria(args.criteria), args.root)


def failing(rows, claims, missing):
    return bool(claims or missing or any(r["status"] not in (VALID, SUPERSEDED) for r in rows))


def main(argv):
    args = build_parser().parse_args(argv[1:])
    try:
        rows, claims, missing = evaluate(args)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print("unreadable input: %s" % error)
        return 1
    print(json.dumps(build(rows, claims, args.dest, missing), ensure_ascii=False))
    return 2 if failing(rows, claims, missing) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
