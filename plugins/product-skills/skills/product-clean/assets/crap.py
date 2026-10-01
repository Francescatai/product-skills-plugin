#!/usr/bin/env python3
"""Gate 2: per-function CRAP from a coverage report and a per-function complexity source. Python 3.9 syntax, standard library only; executed on 3.10-3.13.

Exit codes: 0 pass, 2 gate violation, 1 usage or IO error.
CRAP = C^2 * (1 - cov)^3 + C (Savoia/Evans; 文獻補充，非 Uncle Bob 主張). Because CRAP >= C,
a max-crap threshold is also a hard ceiling on cyclomatic complexity.
Coverage is read from coverage.py JSON, lcov or Cobertura; complexity and the line range of each
function either from this file's Python counting rule or from a report another tool produced
(lizard, or any tool adapted to the function list). The gate never builds a parser for a second
language: the formula and the threshold are the same whichever pair of reports it is given.
Python complexity counting rule: 1 + if/ifexp/for/while/except/match-case + comprehensions and their
filters + extra boolean operands, with nested function bodies charged to the nested function.
"""
import argparse
import ast
import csv
import io
import json
from pathlib import Path
import sys
from xml.etree import ElementTree

# ast.match_case only exists from 3.10; keep the tuple loadable on 3.9.
DECISIONS = tuple(kind for kind in (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While,
                                    ast.ExceptHandler, getattr(ast, "match_case", None)) if kind)
NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
LIZARD_COLUMNS = 11
COVERAGE_CALIBER = {
    "coverage-json": "coverage.py statement coverage; an excluded line that never ran counts as uncovered",
    "lcov": "lcov DA line coverage; a line with zero hits counts as uncovered",
    "cobertura": "Cobertura line hits; a line with zero hits counts as uncovered"}
COMPLEXITY_CALIBER = {
    "python-ast": "this gate's Python counting rule; a nested function is charged to itself",
    "lizard-csv": "lizard CCN per function, from the CCN column of its --csv output",
    "functions": "cyclomatic complexity exactly as the supplied function list states it"}
# Three ways a function can leave the gate without being scored, each one a failure: report key,
# the label used in the detail lines, and the verdict's reason.
GAPS = (
    ("unmeasured_files", "no coverage entry",
     "個檔案有函式卻沒有覆蓋率資料；擴大覆蓋率報表的範圍或縮小 --include"),
    ("unlisted_files", "no complexity entry",
     "個檔案有覆蓋率資料卻不在複雜度報表裡；擴大複雜度報表的範圍或縮小 --include"),
    ("unproven_functions", "no coverage lines",
     "個函式的行不在覆蓋率報表裡；兩份報表的行號要出自同一份原始碼"))


def decision_points(node):
    if isinstance(node, DECISIONS):
        return 1
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return 1 + len(node.ifs)
    return 0


def own_nodes(func):
    """Nodes of this function only; a nested definition is measured as its own function."""
    stack, found = list(ast.iter_child_nodes(func)), []
    while stack:
        node = stack.pop()
        if isinstance(node, NESTED):
            continue
        found.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return found


def complexity(func):
    return 1 + sum(decision_points(node) for node in own_nodes(func))


def functions(tree, prefix=""):
    """Every definition, including methods and nested definitions, with a dotted name."""
    found = []
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = f"{prefix}{node.name}"
            found.append((name, node))
            found.extend(functions(node, f"{name}."))
        elif isinstance(node, ast.ClassDef):
            found.extend(functions(node, f"{prefix}{node.name}."))
    return found


def under_root(name, root):
    """An absolute path inside root becomes relative, so two tools' reports line up on one path."""
    path = Path(name)
    if path.is_absolute() and path.is_relative_to(root):
        return path.relative_to(root).as_posix()
    return path.as_posix()


def record(name, function, line, end_line, cyclomatic):
    """One measured function: where it is, how far it reaches, and its cyclomatic complexity."""
    return {"file": name, "function": function, "line": line, "end_line": end_line, "cc": cyclomatic}


def add_record(records, item):
    records.setdefault(item["file"], []).append(item)


def source_records(relative, root):
    """Definitions in one Python source, each with the line range it owns."""
    tree = ast.parse((root / relative).read_text(encoding="utf-8"), filename=relative)
    return [record(relative, name, node.lineno, node.end_lineno, complexity(node))
            for name, node in functions(tree)]


def read_sources(coverage, root):
    """The Python walk measures exactly the files the coverage report carries, so it can never
    introduce a file that report cannot score."""
    return {relative: source_records(relative, root) for relative in coverage}


def lizard_record(row, root):
    """A short row is refused rather than read off by one, which would score the wrong function."""
    if len(row) < LIZARD_COLUMNS:
        raise ValueError(f"lizard row needs {LIZARD_COLUMNS} columns: {row}")
    return record(under_root(row[6], root), row[7], int(row[9]), int(row[10]), int(row[1]))


def read_lizard(text, root):
    """`lizard --csv`: NLOC,CCN,token,PARAM,length,location,file,function,long_name,start,end.

    lizard quotes its four name columns, so a signature containing a comma survives the split; the
    header line exists only under --verbose and is skipped by name.
    """
    records = {}
    for row in csv.reader(io.StringIO(text)):
        if row and row[0] != "NLOC":
            add_record(records, lizard_record(row, root))
    return records


def read_functions(text, root):
    """`{"functions": [{"file", "function", "line", "end_line", "cc"}, ...]}`: the adapter target
    for any tool without a reader here."""
    records = {}
    for item in json.loads(text)["functions"]:
        add_record(records, record(under_root(item["file"], root), item["function"],
                                   int(item["line"]), int(item["end_line"]), int(item["cc"])))
    return records


def read_coverage_json(text):
    """coverage.py JSON. Excluded lines count as unproven, so a pragma cannot lower the score."""
    files = {}
    for relative, data in json.loads(text)["files"].items():
        files[relative] = [data["executed_lines"],
                           data["missing_lines"] + data.get("excluded_lines", [])]
    return files


def add_hits(entry, number, hits):
    """Index 0 collects the executed lines and index 1 the unproven ones."""
    entry[0 if hits else 1].append(number)


def add_da(entry, payload):
    """A DA record before any SF record is refused rather than charged to the wrong file."""
    if entry is None:
        raise ValueError("lcov DA record outside any SF section")
    number, hits = payload.split(",")[:2]
    add_hits(entry, int(number), int(hits))


def read_lcov(text):
    """lcov tracefile: SF opens a file section, each DA carries `line,hits[,checksum]`, and
    end_of_record closes it so a stray record is refused instead of charged to the file before it."""
    files, entry = {}, None
    for line in text.splitlines():
        if line.startswith("SF:"):
            entry = files.setdefault(line[3:].strip(), [[], []])
        elif line.startswith("DA:"):
            add_da(entry, line[3:])
        elif line.startswith("end_of_record"):
            entry = None
    return files


def class_lines(element, files):
    """Entries merge by filename, because one file can hold several class elements."""
    name = element.get("filename")
    if name is None:
        raise ValueError("Cobertura class element without a filename attribute")
    entry = files.setdefault(name, [[], []])
    for line in element.findall("lines/line"):
        add_hits(entry, int(line.get("number")), int(line.get("hits")))


def read_cobertura(text):
    """Cobertura XML, as JaCoCo, gcovr, coverage.py and many others can emit.

    The parser is the standard library's, which trusts its input: read your own CI's report, not
    one an untrusted party supplied.
    """
    files = {}
    for element in ElementTree.fromstring(text).iter("class"):
        class_lines(element, files)
    return files


COVERAGE_READERS = {"coverage-json": read_coverage_json, "lcov": read_lcov,
                    "cobertura": read_cobertura}
COMPLEXITY_READERS = {"lizard-csv": read_lizard, "functions": read_functions}
COMPLEXITY_FORMATS = ["python-ast"] + sorted(COMPLEXITY_READERS)


def tally(table, executed, missing):
    """Statement lines charged to their function, split into covered and uncovered."""
    counts = {}
    for index, lines in enumerate((executed, missing)):
        for line in lines:
            name = table.get(line)
            if name is not None:
                counts.setdefault(name, [0, 0])[index] += 1
    return counts


def owners(records):
    """Line to record index; the innermost definition wins, so parents are not charged twice."""
    table = {}
    for index in sorted(range(len(records)), key=lambda i: records[i]["end_line"] - records[i]["line"],
                        reverse=True):
        for line in range(records[index]["line"], records[index]["end_line"] + 1):
            table[line] = index
    return table


def crap(cyclomatic, coverage):
    return cyclomatic ** 2 * (1 - coverage) ** 3 + cyclomatic


def rows_for(records, executed, missing):
    """One row per function; a function with no measured statement is treated as fully covered."""
    counts = tally(owners(records), executed, missing)
    rows = []
    for index, item in enumerate(records):
        covered, uncovered = counts.get(index, [0, 0])
        statements = covered + uncovered
        coverage = covered / statements if statements else 1.0
        rows.append({"file": item["file"], "function": item["function"], "line": item["line"],
                     "cc": item["cc"], "statements": statements, "uncovered": uncovered,
                     "coverage": round(coverage, 4), "crap": round(crap(item["cc"], coverage), 2)})
    return rows


def in_scope(entries, include):
    """One prefix list narrows both reports, so they keep describing the same scope."""
    return {name: value for name, value in entries.items()
            if not include or any(name.startswith(prefix) for prefix in include)}


def unmeasured(records, coverage):
    """Files with functions but no coverage entry: they cannot be scored, and dropping them
    silently would let a file leave the gate by leaving the coverage report."""
    return sorted(name for name in records if name not in coverage)


def unlisted(coverage, records):
    """Files with coverage but no entry in the complexity report. The Python walk takes its file
    list from the coverage report and cannot produce this; a report another tool wrote can, so
    narrowing that tool's scope must not be a way out of the gate either."""
    return sorted(name for name in coverage if name not in records)


def unproven(rows):
    """Branching functions with no statement charged to them. Two reports that disagree on line
    numbers leave every function empty, and an empty function scores coverage 1.0; a function with
    a branch always owns at least one measurable line, so zero means the reports do not line up."""
    return [f"{row['file']}:{row['line']} {row['function']}"
            for row in rows if row["cc"] > 1 and not row["statements"]]


def gaps_for(records, coverage, rows):
    return {"unmeasured_files": unmeasured(records, coverage),
            "unlisted_files": unlisted(coverage, records),
            "unproven_functions": unproven(rows)}


def collect_rows(records, coverage):
    rows = []
    for name in sorted(records):
        if name in coverage:
            rows.extend(rows_for(records[name], coverage[name][0], coverage[name][1]))
    return rows


def advise(row, max_crap, refactor_cc):
    """CRAP >= CC, so any function above the ceiling in CC alone cannot be rescued by tests."""
    if row["cc"] > refactor_cc:
        return "極高複雜度：先寫特徵測試保護，再拆分責任"
    if row["cc"] > max_crap:
        return "重構優先：CRAP >= CC，補測試無法降到門檻"
    return "先補未覆蓋案例，仍超標再安全重構"


def evaluate(rows, max_crap, refactor_cc):
    """Failures worst first, each with the only repair that can actually reach the threshold."""
    failures = []
    for row in sorted(rows, key=lambda item: item["crap"], reverse=True):
        if row["crap"] > max_crap:
            failures.append(dict(row, action=advise(row, max_crap, refactor_cc)))
    return failures


def crapload(failures, max_crap):
    """Lower bound on remaining work: uncovered lines plus complexity full coverage cannot excuse."""
    return sum(row["uncovered"] + max(0, row["cc"] - max_crap) for row in failures)


def shape(rows):
    """Function count and mean statements; splitting functions to chase the number shows up here."""
    statements = sum(row["statements"] for row in rows)
    return {"functions": len(rows), "statements": statements,
            "mean_statements": round(statements / len(rows), 2) if rows else 0.0}


def report_for(rows, failures, thresholds, scope, formats, gaps):
    """An empty scope is a failure: measuring nothing must not look like measuring clean code."""
    max_crap, refactor_cc = thresholds
    report = {"gate": "crap", "max_crap": max_crap, "refactor_cc": refactor_cc, "scope": scope,
              "coverage_format": formats[0], "complexity_format": formats[1],
              "coverage_caliber": COVERAGE_CALIBER[formats[0]],
              "complexity_caliber": COMPLEXITY_CALIBER[formats[1]],
              "shape": shape(rows), "crapload": crapload(failures, max_crap), "failures": failures}
    report.update(gaps)
    report["passed"] = bool(rows) and not failures and not any(gaps.values())
    return report


def verdict(result):
    """Gaps are named before the empty-scope message, which would otherwise hide them: every file
    missing its counterpart leaves no rows at all."""
    for key, _, reason in GAPS:
        if result[key]:
            return f"FAIL {len(result[key])} {reason}"
    if not result["shape"]["functions"]:
        return "FAIL 範圍內沒有任何函式；檢查 --include 與覆蓋率報表的路徑"
    if result["failures"]:
        return f"FAIL {len(result['failures'])} function(s) over {result['max_crap']}; CRAPload>={result['crapload']}"
    return "PASS"


def render(result):
    lines = [f"gate=crap max_crap={result['max_crap']} refactor_cc={result['refactor_cc']} "
             f"coverage={result['coverage_format']} complexity={result['complexity_format']} "
             f"scope={','.join(result['scope']) or 'all'} shape={result['shape']}"]
    for row in result["failures"]:
        lines.append(f"  CRAP {row['crap']:>8} cc={row['cc']:<3} cov={row['coverage']:.0%} "
                     f"{row['file']}:{row['line']} {row['function']} -> {row['action']}")
    for key, label, _ in GAPS:
        lines.extend(f"  {label}: {name}" for name in result[key])
    lines.append(verdict(result))
    return "\n".join(lines)


def check_source(fmt, path):
    """A report and the built-in Python walk exclude each other, so the scope is never ambiguous."""
    if (fmt == "python-ast") == bool(path):
        raise ValueError("--complexity is required for report formats and rejected for python-ast")


def settle(lines):
    """Each line counts once, and counts as covered if any part of the report saw it run: a report
    that carries one file in several sections must not score it as half covered."""
    executed = sorted(set(lines[0]))
    return [executed, sorted(set(lines[1]).difference(executed))]


def load_coverage(path, fmt, root):
    """{file: [executed lines, unproven lines]}, with paths made relative to root."""
    raw = COVERAGE_READERS[fmt](path.read_text(encoding="utf-8"))
    return {under_root(name, root): settle(lines) for name, lines in raw.items()}


def load_records(args, coverage, root):
    """Python sources are read for the files the coverage report measured; every other format is a
    report another tool produced."""
    if args.complexity_format == "python-ast":
        return read_sources(coverage, root)
    return COMPLEXITY_READERS[args.complexity_format](
        args.complexity.read_text(encoding="utf-8"), root)


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Compute per-function CRAP and enforce a ceiling.")
    parser.add_argument("--coverage", type=Path, required=True, help="Coverage report to read")
    parser.add_argument("--coverage-format", choices=sorted(COVERAGE_READERS), default="coverage-json")
    parser.add_argument("--complexity", type=Path, help="Per-function report another tool produced")
    parser.add_argument("--complexity-format", choices=COMPLEXITY_FORMATS, default="python-ast")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--include", nargs="*", default=[], help="Path prefixes to score")
    parser.add_argument("--max-crap", type=float, default=6.0)
    parser.add_argument("--refactor-cc", type=int, default=30)
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        check_source(args.complexity_format, args.complexity)
        root = args.root.resolve()
        coverage = in_scope(load_coverage(args.coverage, args.coverage_format, root), args.include)
        records = in_scope(load_records(args, coverage, root), args.include)
        rows = collect_rows(records, coverage)
        failures = evaluate(rows, args.max_crap, args.refactor_cc)
        result = report_for(rows, failures, (args.max_crap, args.refactor_cc), args.include,
                            (args.coverage_format, args.complexity_format),
                            gaps_for(records, coverage, rows))
    except (OSError, ValueError, KeyError, TypeError, SyntaxError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
