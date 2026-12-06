#!/usr/bin/env python3
"""Per-function cyclomatic complexity of TypeScript and JavaScript files, in the `functions` shape that crap.py reads.

Python 3.9 syntax. OPTIONAL: needs the third-party packages `tree-sitter` and `tree-sitter-language-pack`
(pip install tree-sitter tree-sitter-language-pack; the grammar may be downloaded on first use). Without them, or when
nothing could be parsed, it says so and exits 3: that is never a pass, and crap.py then lists the files as having no
complexity entry. Never runs project code and never writes files.
  ts_complexity.py PATH... [--root DIR] [--include-tests] > complexity.json
  crap.py --coverage lcov.info --coverage-format lcov --complexity complexity.json --complexity-format functions --root DIR
PATH is a file or a directory (node_modules and test files such as *.test.ts, *.spec.ts, __tests__ are skipped unless
--include-tests). A file with a syntax error is skipped and listed on stderr, not guessed at.
Counting follows crapper's TypeScript rules (https://github.com/unclebob/crapper, BSD Zero Clause): 1 plus each if, for,
for-in/of, while, do, catch, ?:, switch case and default, &&, ||, ??, and ?. Entries are top-level functions, class
methods (named Class.method) and top-level `const f = () => ...`. A callback or handler written inside one of them is
counted in that function, so a React component with many inline handlers scores as one large function.
Exit 0: report written, 3: unable (see stderr), 1: usage error.
"""
import argparse
import json
import sys
from pathlib import Path

SUFFIXES = {".ts": "typescript", ".tsx": "tsx", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript"}
DECISIONS = {"if_statement", "for_statement", "for_in_statement", "while_statement", "do_statement", "catch_clause",
             "ternary_expression", "switch_case", "switch_default", "optional_chain"}
LOGIC = {"&&", "||", "??"}
NOT_COUNTED = {"class_declaration", "abstract_class_declaration", "interface_declaration"}
FUNCTION_TYPES = {"function_declaration", "method_definition", "arrow_function", "function_expression"}
SKIPPED_DIRS = {"node_modules", "dist", "build", "coverage", ".git"}
TEST_PARTS = (".test.", ".spec.")


class Unavailable(Exception):
    pass


def load_parser(grammar):
    try:
        from tree_sitter_language_pack import get_parser
    except ImportError as error:
        raise Unavailable("tree-sitter-language-pack is not installed (%s)" % error)
    try:
        return get_parser(grammar)
    except Exception as error:  # the grammar download or load failed: report, never guess
        raise Unavailable("cannot load the %s grammar (%s)" % (grammar, error))


def has_logic(node):
    return node.type == "binary_expression" and any(child.type in LOGIC for child in node.children)


def bare_optional(node):
    return node.type == "?." and (node.parent is None or node.parent.type != "optional_chain")


def is_decision(node):
    return node.type in DECISIONS or has_logic(node) or bare_optional(node)


def complexity(node):
    score, stack = 1, [node]
    while stack:
        current = stack.pop()
        if current is not node and current.type in NOT_COUNTED:
            continue
        score += 1 if is_decision(current) else 0
        stack.extend(reversed(current.children))
    return score


def end_line(node):
    row, col = node.end_point
    return max(node.start_point[0] + 1, row) if col == 0 else row + 1


def text(data, node):
    return data[node.start_byte:node.end_byte].decode("utf-8", "replace")


def child(node, *types):
    return next((c for c in node.children if c.type in types), None)


def inside_function(node):
    parent = node.parent
    while parent is not None:
        if parent.type in FUNCTION_TYPES:
            return True
        parent = parent.parent
    return False


def class_name(data, node):
    parent = node.parent
    while parent is not None:
        if parent.type in ("class_declaration", "abstract_class_declaration"):
            ident = child(parent, "type_identifier", "identifier")
            return text(data, ident) if ident is not None else None
        parent = parent.parent
    return None


def entry(file, name, span_node, body_node):
    return {"file": file, "function": name, "line": span_node.start_point[0] + 1, "end_line": end_line(span_node), "cc": complexity(body_node)}


def function_entry(node, data, file):
    ident = child(node, "identifier")
    if inside_function(node) or child(node, "statement_block") is None or ident is None:
        return []
    return [entry(file, text(data, ident), node, node)]


def method_entry(node, data, file):
    ident, owner = child(node, "property_identifier", "identifier"), class_name(data, node)
    if child(node, "statement_block") is None or ident is None or not owner:
        return []
    return [entry(file, "%s.%s" % (owner, text(data, ident)), node, node)]


def declarator_entry(declarator, data, file):
    ident, value = child(declarator, "identifier"), child(declarator, "arrow_function", "function_expression")
    return [] if ident is None or value is None else [entry(file, text(data, ident), declarator, value)]


def lexical_entries(node, data, file):
    if inside_function(node):
        return []
    return [e for c in node.children if c.type == "variable_declarator" for e in declarator_entry(c, data, file)]


STARTERS = {"function_declaration": function_entry, "method_definition": method_entry, "lexical_declaration": lexical_entries}


def entries_of(node, data, file):
    """The function entries this one node starts, if any (a node can start none)."""
    starter = STARTERS.get(node.type)
    return starter(node, data, file) if starter else []


def functions_in(source, file, grammar):
    parser = load_parser(grammar)
    data = source.encode("utf-8")
    tree = parser.parse(data)
    if tree.root_node.has_error:
        raise ValueError("syntax error; the file is skipped")
    found, stack = [], [tree.root_node]
    while stack:
        node = stack.pop()
        found += entries_of(node, data, file)
        stack.extend(reversed(node.children))
    return sorted(found, key=lambda e: (e["line"], e["function"]))


def is_test_file(path):
    return any(part in path.name for part in TEST_PARTS) or "__tests__" in path.parts


def wanted(item, include_tests):
    return (item.suffix in SUFFIXES and item.is_file() and not SKIPPED_DIRS.intersection(item.parts)
            and (include_tests or not is_test_file(item)))


def candidates(raw):
    path = Path(raw)
    return sorted(path.rglob("*")) if path.is_dir() else [path]


def files_under(paths, include_tests):
    return [item for raw in paths for item in candidates(raw) if wanted(item, include_tests)]


def relative(path, root):
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def build(paths, root, include_tests):
    functions, skipped = [], []
    for path in files_under(paths, include_tests):
        try:
            functions += functions_in(path.read_text(encoding="utf-8"), relative(path, root), SUFFIXES[path.suffix])
        except (OSError, UnicodeDecodeError, ValueError) as error:
            skipped.append("%s: %s" % (path, error))
    return functions, skipped


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--root", default=".")
    parser.add_argument("--include-tests", action="store_true")
    args = parser.parse_args(argv[1:])
    try:
        functions, skipped = build(args.paths, Path(args.root), args.include_tests)
    except Unavailable as error:
        print("unable: %s. Install with: pip install tree-sitter tree-sitter-language-pack" % error, file=sys.stderr)
        return 3
    for line in skipped:
        print("skipped: " + line, file=sys.stderr)
    if not functions:
        print("unable: no function was measured (nothing matched, or every file was skipped)", file=sys.stderr)
        return 3
    print(json.dumps({"functions": functions}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
