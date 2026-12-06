#!/usr/bin/env python3
"""Gate 3: enforce a mutation-testing result and govern its ignore list. Python 3.9 syntax, standard library only; executed on 3.10-3.13.

Exit codes: 0 pass, 2 gate violation, 1 usage or IO error.
This gate does not mutate code; it reads what a mutation engine produced (mutmut, StrykerJS, PIT).
Score follows the mutation-testing-elements definition: detected / (detected + survived + no coverage).
Oracle Gap (coverage minus mutation score) is reported, never judged: it is 文獻補充 and its two
numbers must share one scope before the difference means anything.
"""
import argparse
import json
from pathlib import Path
import re
import sys

STATUS = {"killed": "killed", "Killed": "killed", "survived": "survived", "Survived": "survived",
          "no tests": "no_coverage", "NoCoverage": "no_coverage", "timeout": "timeout", "Timeout": "timeout",
          "skipped": "ignored", "Ignored": "ignored", "CompileError": "invalid", "RuntimeError": "invalid",
          "segfault": "invalid", "Pending": "pending", "not checked": "pending", "suspicious": "pending",
          "check was interrupted by user": "pending"}
UNDETECTED = ("survived", "no_coverage")
RESULT_LINE = re.compile(r"^\s*(\S+__mutmut_\d+):\s*(.+?)\s*$")


def canonical(raw):
    if raw not in STATUS:
        raise ValueError(f"Unknown mutant status: {raw!r}")
    return STATUS[raw]


def parse_elements(data):
    """mutation-testing-elements JSON, as emitted by StrykerJS and the PIT exporter."""
    mutants = []
    for path, entry in sorted(data["files"].items()):
        for mutant in entry["mutants"]:
            line = mutant.get("location", {}).get("start", {}).get("line")
            mutants.append({"id": f"{path}:{mutant['id']}", "status": canonical(mutant["status"]),
                            "file": path, "line": line, "mutator": mutant.get("mutatorName"),
                            "replacement": mutant.get("replacement")})
    return mutants


def parse_mutmut_results(text):
    """`mutmut results` text; it lists only mutants that were not killed.

    An unrecognised status is refused rather than dropped: a silently skipped line would turn an
    unfinished or interrupted run into a pass.
    """
    mutants = []
    for line in text.splitlines():
        match = RESULT_LINE.match(line)
        if match:
            mutants.append({"id": match[1], "status": canonical(match[2]), "file": None, "line": None})
    return mutants


def counts_from(mutants):
    counts = {name: 0 for name in ("killed", "survived", "no_coverage", "timeout", "invalid", "ignored", "pending")}
    for mutant in mutants:
        counts[mutant["status"]] += 1
    return counts


def parse_mutmut_stats(data):
    """`mutmut export-cicd-stats` summary; it carries totals only, so no mutant may be ignored.

    Whatever the reported total does not account for (suspicious exit codes, an interrupted run)
    is pending, never killed.
    """
    counts = counts_from([])
    pairs = (("killed", "killed"), ("survived", "survived"), ("no_coverage", "no_tests"),
             ("timeout", "timeout"), ("invalid", "segfault"), ("ignored", "skipped"))
    for name, key in pairs:
        counts[name] = int(data[key])
    counts["pending"] = max(0, int(data["total"]) - sum(counts.values()))
    return counts


def load_ignores(path):
    """Every entry needs a reason; an unexplained ignore is indistinguishable from cheating."""
    entries = json.loads(path.read_text(encoding="utf-8"))["mutants"]
    missing = [entry.get("id") for entry in entries if not entry.get("reason")]
    if missing:
        raise ValueError(f"Ignored mutants without a reason: {missing}")
    return {entry["id"]: entry["reason"] for entry in entries}


def load_fingerprints(path):
    """What an entry says its mutant is (`mutator`, `replacement`); ids shift when the source is edited."""
    entries = json.loads(path.read_text(encoding="utf-8"))["mutants"]
    return {entry["id"]: {key: entry[key] for key in ("mutator", "replacement") if key in entry}
            for entry in entries}


def same_mutant(mutant, declared):
    """Only fields both sides state are compared; `line` is not, because edits move it."""
    return all(mutant.get(key) in (None, value) for key, value in declared.items())


def apply_ignores(mutants, ignores, fingerprints=None):
    """Ignore only undetected mutants; an id that matches nothing, or names a different mutant, is stale."""
    fingerprints = fingerprints or {}
    used, kept = set(), []
    for mutant in mutants:
        if (mutant["id"] in ignores and mutant["status"] in UNDETECTED
                and same_mutant(mutant, fingerprints.get(mutant["id"], {}))):
            used.add(mutant["id"])
        else:
            kept.append(mutant)
    return kept, sorted(set(ignores) - used)


def score_of(counts):
    detected = counts["killed"] + counts["timeout"]
    valid = detected + counts["survived"] + counts["no_coverage"]
    return round(100.0 * detected / valid, 2) if valid else None


def timeout_ratio_of(counts):
    valid = counts["killed"] + counts["timeout"] + counts["survived"] + counts["no_coverage"]
    return round(counts["timeout"] / valid, 4) if valid else None


def count_blockers(counts, score):
    found = [f"{counts[name]} {name}" for name in UNDETECTED if counts[name]]
    found += [f"{counts['pending']} pending"] if counts["pending"] else []
    return found + (["no measured mutants"] if score is None else [])


def timeout_blockers(counts, limit):
    ratio = timeout_ratio_of(counts)
    if limit is None or ratio is None or ratio <= limit:
        return []
    return [f"timeout ratio {ratio} exceeds {limit}"]


def blockers(counts, stale, score, max_timeout_ratio=None):
    """A score of None means nothing was measured, which is a failure rather than a clean run."""
    return count_blockers(counts, score) + timeout_blockers(counts, max_timeout_ratio) + ([f"stale ignore ids: {stale}"] if stale else [])


def stale_sources(files, root):
    """The report embeds the source it mutated; a file that changed since then makes the score describe old code."""
    found = []
    for path, entry in sorted(files.items()):
        built_from = entry.get("source")
        target = (root / path).resolve()
        if built_from is None:
            found.append(f"report has no source for {path}; cannot tell whether it is current")
        elif root.resolve() not in target.parents or not target.is_file():
            found.append(f"{path}: file not found under {root}; cannot tell whether the report is current")
        elif target.read_text(encoding="utf-8").replace("\r\n", "\n") != built_from.replace("\r\n", "\n"):
            found.append(f"stale report: {path} changed after the report was built; rerun the mutation run")
    return found


def missing_files(files, expected):
    """A file the change touched must have mutants in the report, or the pass says nothing about it."""
    return [f"no mutants reported for {path}; the run did not cover it" for path in expected
            if not files.get(path, {}).get("mutants")]


def expected_paths(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def scope_problems(args):
    """Report-versus-source checks need file paths and sources, which only the `elements` format carries."""
    if not (args.root or args.expect_files):
        return []
    if args.format != "elements":
        raise ValueError("--root and --expect-files need --format elements (it carries file paths and sources)")
    files = json.loads(args.report.read_text(encoding="utf-8"))["files"]
    stale = stale_sources(files, args.root) if args.root else []
    missing = missing_files(files, expected_paths(args.expect_files)) if args.expect_files else []
    return stale + missing


def report_for(counts, ignored_count, stale, coverage, source, max_timeout_ratio=None, scope=()):
    score = score_of(counts)
    gap = round(coverage - score, 2) if coverage is not None and score is not None else None
    problems = blockers(counts, stale, score, max_timeout_ratio) + list(scope)
    return {"gate": "mutation", "source": source, "counts": counts, "ignored_by_policy": ignored_count,
            "stale_ignores": stale, "timeout_ratio": timeout_ratio_of(counts), "mutation_score": score, "coverage_percent": coverage,
            "oracle_gap": gap, "blockers": problems, "passed": not problems}


def render(result):
    counts = result["counts"]
    lines = [f"gate=mutation source={result['source']} score={result['mutation_score']} "
             f"ignored_by_policy={result['ignored_by_policy']} counts={counts}",
             f"  oracle_gap={result['oracle_gap']} (coverage={result['coverage_percent']}; 僅報告，不判定)"]
    if counts["timeout"]:
        lines.append(f"  timeout_ratio={result['timeout_ratio']} (逾時算偵測到；比例高時先排除環境負載再信分數)")
    lines += [f"  blocker: {item}" for item in result["blockers"]]
    lines.append("PASS" if result["passed"] else "FAIL 存活或未覆蓋突變必須逐一補測試或列入具理由的 ignore")
    return "\n".join(lines)


def merge_totals(counts, path):
    """`mutmut results` lists only undetected mutants, so detected counts come from the summary."""
    totals = parse_mutmut_stats(json.loads(path.read_text(encoding="utf-8")))
    counts.update(killed=totals["killed"], timeout=totals["timeout"], invalid=totals["invalid"])
    return counts


def read_report(path, fmt, ignores, fingerprints=None):
    """Summary formats carry no mutant ids, so they cannot support an ignore list."""
    if fmt == "mutmut-stats":
        if ignores:
            raise ValueError("mutmut-stats has no mutant ids; use `mutmut results` to ignore mutants")
        return parse_mutmut_stats(json.loads(path.read_text(encoding="utf-8"))), 0, []
    text = path.read_text(encoding="utf-8")
    mutants = parse_elements(json.loads(text)) if fmt == "elements" else parse_mutmut_results(text)
    kept, stale = apply_ignores(mutants, ignores, fingerprints)
    return counts_from(kept), len(mutants) - len(kept), stale


def counts_for(args):
    counts, ignored, stale = read_report(args.report, args.format, load_ignores(args.ignore) if args.ignore else {},
                                         load_fingerprints(args.ignore) if args.ignore else {})
    return (merge_totals(counts, args.totals) if args.totals else counts), ignored, stale


def main(argv=None):
    parser = argparse.ArgumentParser(description="Enforce a mutation-testing result.")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--format", choices=["elements", "mutmut-results", "mutmut-stats"], required=True)
    parser.add_argument("--ignore", type=Path, help="JSON: {\"mutants\": [{\"id\": ..., \"reason\": ...}]}")
    parser.add_argument("--totals", type=Path, help="mutmut-stats JSON supplying the detected counts")
    parser.add_argument("--coverage-percent", type=float, help="Same scope as the mutation run")
    parser.add_argument("--max-timeout-ratio", type=float, help="Fail when timeouts exceed this share (0-1); default off")
    parser.add_argument("--root", type=Path, help="Project root; each file's embedded source must equal the file on disk (elements only)")
    parser.add_argument("--expect-files", type=Path, help="Text file, one path per line: each must have mutants in the report (elements only)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        counts, ignored, stale = counts_for(args)
        result = report_for(counts, ignored, stale, args.coverage_percent, str(args.report), args.max_timeout_ratio, scope_problems(args))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
