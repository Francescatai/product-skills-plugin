#!/usr/bin/env python3
"""Adoption check: which product-* skill copies exist, whether they match a source, and which gates a project's entry points reference.

Python 3.9 syntax; standard library only; READ-ONLY; never the network. Every finding is static evidence: a gate that is
referenced is not a gate that ran or passed. It does not say which skill version a session loaded; only the copies on disk.
  adoption_check.py [--root DIR] [--skills-dir DIR ...] [--reference DIR] [--alias GATE=PATH ...] [--require NAMES] [--json]
Copies: lists each product-* copy under DIR/.agents/skills, DIR/skills and every --skills-dir (the home directory is never read
unless you pass it): path, body version line, frontmatter version, content hash, and, with --reference (a directory that holds
product-* copies, e.g. the repo's skills/), whether the content equals the source and which files differ.
Wiring: scans .claude/settings*.json, .github/workflows, scripts/*.sh, package.json, Makefile, .pre-commit-config.yaml,
.githooks for boundaries.py, crap.py, mutation_gate.py, check_test_entries.py, approval_gate.py. Per gate: 已引用 (file:line),
已引用但不擋 (continue-on-error: true or `|| true`), 只有檔案、沒有入口引用, 無法判定 (a renamed file such as crap.mjs exists;
say so with --alias crap=tools/gates/crap.mjs), 未接線.
Exit 0: report printed (not being wired is not a violation). Exit 2: a copy differs from --reference, or a gate named in
--require is not 已引用. Exit 1: a given directory is missing or unreadable.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

GATES = ("boundaries.py", "crap.py", "mutation_gate.py", "check_test_entries.py", "approval_gate.py")
ENTRY_GLOBS = (".claude/settings*.json", ".github/workflows/*.yml", ".github/workflows/*.yaml", "scripts/*.sh", "package.json",
               "Makefile", ".pre-commit-config.yaml", ".githooks/*")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "dist", "build", ".worktrees", ".claude"}
BODY_VERSION = re.compile(r"^版本：(\S*)[ \t]*$", re.M)
FRONT_VERSION = re.compile(r'^metadata:\n  version: "([^"]+)"', re.M)
MAX_BYTES = 1000000
NO_CI_NOTE = "沒有 hook 或 CI 時，門檻只是指令層的約定"


def walk(root):
    for base, dirs, files in os.walk(str(root)):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            yield Path(base) / name


def file_map(directory):
    return {p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(walk(directory)) if p.is_file() and not p.is_symlink()}


def digest(files):
    return hashlib.sha256("\n".join("%s %s" % item for item in sorted(files.items())).encode("utf-8")).hexdigest()[:12]


def describe_copy(directory):
    files = file_map(directory)
    text = (directory / "SKILL.md").read_text(encoding="utf-8", errors="replace") if "SKILL.md" in files else ""
    body, front = BODY_VERSION.findall(text), FRONT_VERSION.search(text)
    return {"path": str(directory), "name": directory.name, "body_version": body[-1] if body else None,
            "frontmatter_version": front.group(1) if front else None, "digest": digest(files), "files": files}


def copies_in(skills_dir):
    return [describe_copy(d) for d in sorted(Path(skills_dir).glob("product-*")) if d.is_dir() and not d.is_symlink()]


def differing_files(left, right):
    return sorted(name for name in set(left) | set(right) if left.get(name) != right.get(name))


def compare(copy, references):
    source = next((r for r in references if r["name"] == copy["name"]), None)
    if source is None:
        return {"found": False}
    return {"found": True, "same": copy["digest"] == source["digest"], "different_files": differing_files(copy["files"], source["files"])}


def usable(path):
    return path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_BYTES


def entry_files(root):
    return sorted(p for p in {p for pattern in ENTRY_GLOBS for p in Path(root).glob(pattern)} if usable(p))


def read_lines(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def mentions(line, name):
    return not line.lstrip().startswith("#") and re.search(r"(?<![\w.-])" + re.escape(name), line) is not None


def step_bounds(lines, index):
    start = next((i for i in range(index, -1, -1) if re.match(r"^\s*-\s", lines[i])), 0)
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = next((i for i in range(index + 1, len(lines)) if re.match(r"^\s{0,%d}-\s" % indent, lines[i])), len(lines))
    return start, end


def lets_failure_pass(path, lines, index):
    if "|| true" in lines[index]:
        return True
    if path.suffix not in (".yml", ".yaml"):
        return False
    start, end = step_bounds(lines, index)
    return any(re.search(r"continue-on-error:\s*true", line) for line in lines[start:end])


def references(root, entries, name):
    found = []
    for path in entries:
        lines = read_lines(path)
        found += [{"file": path.relative_to(root).as_posix(), "line": i + 1, "blocking": not lets_failure_pass(path, lines, i)}
                  for i, line in enumerate(lines) if mentions(line, name)]
    return found


def has_file(root, name, alias):
    return (Path(root) / alias).exists() if alias else any(p.name == name for p in walk(root))


def renamed_candidates(root, name):
    stem = name.rsplit(".", 1)[0]
    return [p.relative_to(root).as_posix() for p in walk(root) if p.stem == stem and p.name != name][:3]


def classify(refs, exists, candidates):
    if refs:
        return "已引用" if any(r["blocking"] for r in refs) else "已引用但不擋"
    if exists:
        return "只有檔案、沒有入口引用"
    return "無法判定" if candidates else "未接線"


def gate_status(root, entries, gate, aliases):
    alias = aliases.get(gate.rsplit(".", 1)[0])
    name = Path(alias).name if alias else gate
    refs = references(root, entries, name)
    candidates = [] if alias else renamed_candidates(root, gate)
    status = classify(refs, has_file(root, gate, alias), candidates)
    note = "改名了嗎？用 --alias %s=<路徑> 指定：%s" % (gate.rsplit(".", 1)[0], ", ".join(candidates)) if status == "無法判定" else ""
    return {"gate": gate, "status": status, "evidence": refs, "note": note}


def parse_aliases(values):
    pairs = [v.split("=", 1) for v in values if "=" in v]
    return {key.strip().rsplit(".py", 1)[0] if key.strip().endswith(".py") else key.strip(): path.strip() for key, path in pairs}


def default_dirs(root, extra):
    return [Path(root) / ".agents" / "skills", Path(root) / "skills"] + [Path(d) for d in extra]


def collect_copies(root, extra):
    return [copy for directory in default_dirs(root, extra) if directory.is_dir() for copy in copies_in(directory)]


def unmet(statuses, required):
    wanted = {name.strip().rsplit(".py", 1)[0] for name in required.split(",") if name.strip()}
    return sorted(s["gate"] for s in statuses if s["gate"].rsplit(".", 1)[0] in wanted and s["status"] != "已引用")


def build(args):
    root = Path(args.root)
    references_ = copies_in(args.reference) if args.reference else []
    copies = collect_copies(root, args.skills_dir)
    for copy in copies:
        copy["vs_reference"] = compare(copy, references_) if args.reference else None
    entries = entry_files(root)
    aliases = parse_aliases(args.alias)
    statuses = [gate_status(root, entries, gate, aliases) for gate in GATES]
    return {"copies": copies, "gates": statuses, "entry_files": [p.relative_to(root).as_posix() for p in entries]}


def copy_line(copy):
    note = copy["vs_reference"]
    state = "" if not note or not note["found"] else (" 內容與來源相同" if note["same"] else " 內容雜湊不同：" + ", ".join(note["different_files"][:6]))
    return "- %s 本文版本行=%s frontmatter=%s 雜湊=%s%s" % (copy["path"], copy["body_version"] or "無本文版本行", copy["frontmatter_version"] or "無", copy["digest"], state)


def gate_line(item):
    where = ", ".join("%s:%d%s" % (r["file"], r["line"], "" if r["blocking"] else "（不擋）") for r in item["evidence"][:4])
    return "- %s：%s（靜態證據）%s%s" % (item["gate"], item["status"], " " + where if where else "", " " + item["note"] if item["note"] else "")


def render(report):
    lines = ["## skill 副本（靜態證據，只列磁碟上的副本，不代表 session 載入哪一版）"] + [copy_line(c) for c in report["copies"]]
    lines += ["", "## 專案接線（靜態證據：接線不等於有跑）"] + [gate_line(g) for g in report["gates"]]
    return "\n".join(lines + ([NO_CI_NOTE + "。"] if not report["entry_files"] else []))


def differs(copy):
    note = copy["vs_reference"]
    return bool(note and note["found"] and not note["same"])


def exit_code(report, required):
    return 2 if any(differs(c) for c in report["copies"]) or unmet(report["gates"], required) else 0


def printable(report):
    return dict(report, copies=[{k: v for k, v in c.items() if k != "files"} for c in report["copies"]])


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".")
    parser.add_argument("--skills-dir", action="append", default=[])
    parser.add_argument("--reference")
    parser.add_argument("--alias", action="append", default=[])
    parser.add_argument("--require", default="")
    parser.add_argument("--json", action="store_true")
    return parser


def missing_dirs(args):
    given = [args.root] + args.skills_dir + ([args.reference] if args.reference else [])
    return [d for d in given if not Path(d).is_dir()]


def main(argv):
    args = build_parser().parse_args(argv[1:])
    missing = missing_dirs(args)
    if missing:
        print("not a readable directory: " + ", ".join(missing))
        return 1
    report = build(args)
    print(json.dumps(printable(report), ensure_ascii=False, indent=1) if args.json else render(report))
    for gate in unmet(report["gates"], args.require):
        print("required gate is not 已引用: " + gate, file=sys.stderr)
    return exit_code(report, args.require)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
