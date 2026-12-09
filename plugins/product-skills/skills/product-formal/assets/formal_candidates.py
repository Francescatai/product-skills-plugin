#!/usr/bin/env python3
"""List async functions that read a table, wait, then write the same table: places where another operation can slip in between.

Python 3.9 syntax; standard library only; reads source files, never the network; report-only.
  formal_candidates.py [--root DIR] [--src DIR] [--exclude NAME ...] [--limit N] [--json]
Looks at TypeScript and JavaScript files under --src (default `src`, inside --root) for the Dexie style `database.<table>.<operation>`
(also `db.` and `deps.database.`). A candidate is an async function that, following calls down to depth 3, reads a table and later
writes the same one with an `await` in between, and that does not run inside a `transaction(` and whose callers do not all run
inside one. Candidates are ranked: pairs that cross a function boundary first, then more tables, then more callers.
This is a list of places to look, NOT a list of defects. In the one project it was measured on, five of the first five candidates
it ranked were already protected by a transaction or a guard; the one real defect found there sat in a pair that crosses two functions.
It only knows Dexie-style table access in JS/TS. A read and a write that never share a table name, a race through a global variable,
or any other language is not seen. Ask the user to pick a target from the list; do not pick for them.
Exit 0: the scan ran (an empty list is a result). Exit 1: --root or --src is not a directory.
"""
import argparse
import json
import re
import sys
from pathlib import Path

SKIP_DIRS = {"node_modules", ".git", "dist", "build", "coverage", ".next"}
SKIP_FILE = re.compile(r"\.test\.|\.spec\.|\.d\.ts$|/test/|/e2e/")
READ = re.compile(r"\b(?:database|db|deps\.database)\.(\w+)\s*\.(get|bulkGet|toArray|first|count|where|orderBy|toCollection)\b")
WRITE = re.compile(r"\b(?:database|db|deps\.database)\.(\w+)\s*\.(put|add|update|bulkUpdate|bulkPut|bulkAdd|modify|delete|bulkDelete)\b")
FUNCTION = re.compile(r"(?:export\s+)?(async\s+)?function\s+(\w+)\s*(?:<[^>]*>)?\([^)]*\)[^{]*\{", re.S)
DEPTH = 3


def strip_comments(text):
    return re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\n]*", "", text), flags=re.S)


def functions_in(text, path):
    for match in FUNCTION.finditer(text):
        index, depth = match.end(), 1
        while index < len(text) and depth:
            depth += (text[index] == "{") - (text[index] == "}")
            index += 1
        yield {"file": path, "name": match.group(2), "async": bool(match.group(1)), "body": text[match.end():index - 1],
               "line": text.count("\n", 0, match.start()) + 1}


def collect(root, src):
    found = []
    for path in sorted((root / src).rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.suffix not in (".ts", ".tsx", ".js", ".jsx") or any(part in SKIP_DIRS for part in path.parts) or SKIP_FILE.search("/" + relative):
            continue
        found += list(functions_in(strip_comments(path.read_text(encoding="utf-8", errors="ignore")), relative))
    return found


CALL = re.compile(r"\b(\w+)\(")
AWAITED_CALL = re.compile(r"\bawait\s+(?:[\w.]*?)\b(\w+)\(")


def table_effects(functions):
    """name -> (reads, writes) following calls to depth DEPTH; each body is scanned once."""
    by_name = {}
    for fn in functions:
        by_name.setdefault(fn["name"], []).append(fn)
    direct = {n: (set(), set()) for n in by_name}
    calls = {n: set() for n in by_name}
    for name, fns in by_name.items():
        for fn in fns:
            direct[name][0].update(m.group(1) for m in READ.finditer(fn["body"]))
            direct[name][1].update(m.group(1) for m in WRITE.finditer(fn["body"]))
            calls[name].update(c for c in CALL.findall(fn["body"]) if c in by_name and c != name)

    def effects(name, depth, seen):
        reads, writes = set(direct[name][0]), set(direct[name][1])
        if depth and name not in seen:
            for callee in calls[name]:
                r, w = effects(callee, depth - 1, seen | {name})
                reads |= r
                writes |= w
        return reads, writes

    return by_name, {n: effects(n, DEPTH, frozenset()) for n in by_name}


def analyse(functions, exclude):
    by_name, cache = table_effects(functions)
    callers_of = {}
    for fn in functions:
        for callee in set(CALL.findall(fn["body"])):
            if callee in by_name and callee != fn["name"]:
                callers_of.setdefault(callee, []).append(fn)
    rows = []
    for fn in functions:
        if not fn["async"] or fn["name"] in exclude:
            continue
        body, events = fn["body"], []
        for m in READ.finditer(body):
            events.append((m.start(), "R", m.group(1), fn["name"]))
        for m in WRITE.finditer(body):
            events.append((m.start(), "W", m.group(1), fn["name"]))
        for m in AWAITED_CALL.finditer(body):
            callee = m.group(1)
            if callee in by_name and callee != fn["name"]:
                reads, writes = cache[callee]
                events += [(m.start(), "R", t, callee) for t in reads] + [(m.start(), "W", t, callee) for t in writes]
        events.sort()
        pairs = {(t, a, b) for i, (p, kind, t, a) in enumerate(events) if kind == "R"
                 for (p2, k2, t2, b) in events[i + 1:] if k2 == "W" and t2 == t and p2 > p and "await" in body[p:p2 + 1] and (a, p) != (b, p2)}
        if not pairs or "transaction(" in body:
            continue
        callers = callers_of.get(fn["name"], [])
        if callers and all("transaction(" in c["body"] for c in callers):
            continue
        rows.append({"name": fn["name"], "file": fn["file"], "line": fn["line"], "tables": sorted({t for t, _, _ in pairs}),
                     "pairs": len(pairs), "cross_function": any(a != b for _, a, b in pairs), "callers": len(callers)})
    rows.sort(key=lambda r: (not r["cross_function"], -len(r["tables"]), -r["callers"], r["file"], r["line"]))
    return rows


def render(rows, limit):
    lines = ["候選共 %d 個（只是「值得去看」的清單，不是缺陷清單；由使用者挑，不要替他挑）：" % len(rows)]
    for number, row in enumerate(rows[:limit], 1):
        lines.append("%d. %s:%d %s｜表 %s｜%s｜呼叫者 %d" % (number, row["file"], row["line"], row["name"], "、".join(row["tables"]),
                                                          "跨函式" if row["cross_function"] else "單一函式", row["callers"]))
    if len(rows) > limit:
        lines.append("（還有 %d 個沒有列出，用 --limit 調整）" % (len(rows) - limit))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".")
    parser.add_argument("--src", default="src")
    parser.add_argument("--exclude", nargs="*", default=[])
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if not (root / args.src).is_dir():
        print("not a directory: %s" % (root / args.src))
        return 1
    rows = analyse(collect(root, args.src), set(args.exclude))
    print(json.dumps(rows, ensure_ascii=False, indent=2) if args.json else render(rows, args.limit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
