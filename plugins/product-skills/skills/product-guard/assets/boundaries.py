#!/usr/bin/env python3
"""Gate 1: check module dependency direction against a rules file. Python 3.9 syntax, standard library only; executed on 3.10-3.13.

Exit codes: 0 pass, 2 gate violation, 1 usage or IO error. Exception: a command-line error argparse
itself rejects (an unknown --format, or --json with --graph) exits 2 via argparse, not 1.
Rules are JSON rather than YAML so that the gate needs no third-party parser.
The dependency graph is either walked from Python sources or read from a report another tool
produced (dependency-cruiser, or any tool adapted to the module map). The gate never builds a
parser for a second language: one rules file and one verdict apply to whichever graph it is given.
"""
import argparse
import ast
import fnmatch
import hashlib
import json
from pathlib import Path
import sys

REPAIRS = ("反轉相依（依賴介面而非實作）", "插入介面（在被依賴側定義，由呼叫側實作）", "拆分模組（把被共用的部分移到允許的層）")


def check_allow(layers, allow):
    """Every allow entry must name declared layers on both sides, so typos cannot silently permit."""
    for name, targets in allow.items():
        unknown = [t for t in targets if t not in layers]
        if name not in layers or unknown:
            raise ValueError(f"allow references unknown layer: {name}: {unknown}")


def load_rules(path):
    """Rules: {"layers": {name: [glob, ...]}, "allow": {name: [name, ...]}}.

    An unknown key is ignored, so the optional `modules` field read by load_modules for the
    graph export cannot change any verdict.
    """
    rules = json.loads(path.read_text(encoding="utf-8"))
    layers = rules["layers"]
    allow = rules.get("allow", {})
    if not isinstance(layers, dict) or not layers:
        raise ValueError("layers must be a non-empty object")
    check_allow(layers, allow)
    return layers, allow


def layer_of(relative, layers):
    """First layer whose glob matches; unmatched files are outside the checked architecture."""
    for name, patterns in layers.items():
        if any(fnmatch.fnmatch(relative, pattern) for pattern in patterns):
            return name
    return None


def from_names(node, package):
    """Dotted names one `from ... import ...` reaches: the module plus each imported name."""
    base = package[:len(package) - node.level + 1] if node.level else []
    prefix = base + ([node.module] if node.module else [])
    reached = [prefix] + [prefix + [alias.name] for alias in node.names]
    return [".".join(parts) for parts in reached if parts]


def imported_modules(tree, package):
    """Absolute dotted names, with relative imports resolved against the file's package."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.extend((name, node.lineno) for name in from_names(node, package))
    return found


def resolve(module, root):
    """Map a dotted name to a file inside root, or None when it is external."""
    parts = module.split(".")
    for candidate in (Path(*parts).with_suffix(".py"), Path(*parts, "__init__.py")):
        if (root / candidate).is_file():
            return candidate.as_posix()
    return None


def file_edges(path, root):
    """(line, target relative path) for every import of this project resolved from path."""
    relative = path.relative_to(root)
    package = list(relative.parent.parts)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    edges = []
    for module, line in imported_modules(tree, package):
        target = resolve(module, root)
        if target and target != relative.as_posix():
            edges.append((line, target))
    return edges


def graph_of_python(root, layers):
    """Walk Python sources under root into (nodes, edges).

    Only layered files are parsed: a file the rules never cover must not fail the gate with its
    own syntax error.
    """
    nodes, edges = [], []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        nodes.append(relative)
        if layer_of(relative, layers) is not None:
            edges.extend((relative, line, target) for line, target in file_edges(path, root))
    return nodes, edges


def graph_of_cruiser(data):
    """dependency-cruiser `--output-type json`: every cruised module with its resolved targets.

    A dependency it could not resolve keeps its raw specifier rather than being dropped; like any
    external name it simply falls outside every layer.
    """
    nodes, edges = [], []
    for module in data["modules"]:
        source = module["source"]
        nodes.append(source)
        edges.extend((source, None, item["resolved"]) for item in module["dependencies"])
    return nodes, edges


def check_targets(source, targets):
    """A string value would iterate into single characters and match nothing, so refuse it."""
    if not isinstance(targets, list) or not all(isinstance(item, str) for item in targets):
        raise ValueError(f"module map entry is not a list of dependency names: {source}")


def graph_of_map(data):
    """`{"module": [dependency, ...]}`, which `madge --json` emits and any tool can be adapted to."""
    if not isinstance(data, dict):
        raise ValueError("module map must be an object of module name -> list of dependencies")
    nodes, edges = [], []
    for source, targets in data.items():
        check_targets(source, targets)
        nodes.append(source)
        edges.extend((source, None, target) for target in targets)
    return nodes, edges


READERS = {"dependency-cruiser": graph_of_cruiser, "module-map": graph_of_map}
FORMATS = ["python-ast"] + sorted(READERS)


def check_source(fmt, report_path):
    """A report and the built-in Python walk exclude each other, so the scope is never ambiguous."""
    if (fmt == "python-ast") == bool(report_path):
        raise ValueError("--report is required for report formats and rejected for python-ast")


def graph_for(fmt, report_path, root, layers):
    """(scope string, (nodes, edges)): the directory that was walked, or the report that was read."""
    if fmt == "python-ast":
        return str(root), graph_of_python(root, layers)
    return str(report_path), READERS[fmt](json.loads(report_path.read_text(encoding="utf-8")))


def out_of_bounds(source_layer, target_layer, allow):
    """Same-layer and unlayered targets are always fine; anything else must be listed in allow."""
    return target_layer not in (None, source_layer) and target_layer not in allow.get(source_layer, [])


def violations(edges, layers, allow):
    """Edges whose source layer is not allowed to depend on the target layer."""
    found = []
    for source, line, target in edges:
        source_layer = layer_of(source, layers)
        target_layer = layer_of(target, layers)
        if source_layer is not None and out_of_bounds(source_layer, target_layer, allow):
            found.append({"file": source, "line": line, "from_layer": source_layer,
                          "to_layer": target_layer, "imports": target})
    return found


def split_nodes(nodes, layers):
    """Which files the rules actually cover, so silence is not mistaken for safety.

    Deduplicates like `graph_nodes` does, so `checked_files + len(unlayered_files)` always equals
    the node count a `--graph` export reports for the same graph.
    """
    unique = sorted(set(nodes))
    layered = [name for name in unique if layer_of(name, layers) is not None]
    return layered, [name for name in unique if layer_of(name, layers) is None]


def declared_modules(path):
    """(declared, problem): the report reads `modules` on its own, so a bad field is described
    in the report instead of raised, and the verdict still never depends on it."""
    try:
        return load_modules(path), None
    except ValueError as exc:
        return [], str(exc)


def files_by_layer(files, layers):
    """{layer: sorted files}, with the layers themselves sorted so the report is stable."""
    grouped = {}
    for name in files:
        grouped.setdefault(layer_of(name, layers), []).append(name)
    return {layer: grouped[layer] for layer in sorted(grouped)}


def module_state(inside, grouped):
    """What a declared module shows; None when every checked file sits in one layer."""
    if not inside:
        return "empty"
    if not grouped:
        return "uncovered"
    return "split" if len(grouped) > 1 else None


def module_finding(module, nodes, layers):
    """One declared module, or None when there is nothing to report about it.

    A module whose files no glob matches is `uncovered`, never silently aligned: not measured is
    not the same as aligned.
    """
    inside = [name for name in nodes if contains(module, name)]
    layered, unlayered = split_nodes(inside, layers)
    grouped = files_by_layer(layered, layers)
    state = module_state(inside, grouped)
    if state is None:
        return None
    return {"module": module, "state": state, "layers": grouped, "unlayered_files": unlayered}


def module_layer_report(nodes, layers, declared, problem):
    """Declared modules whose files span several layers: a signal to read, not a violation.

    Only declared modules are checked. Without a declaration nothing is checked, rather than
    falling back to top-level directories, which would mostly be noise such as dist/ or docs/.
    """
    unique = sorted(set(nodes))
    modules = sorted(set(declared))
    findings = [finding for finding in (module_finding(module, unique, layers)
                                        for module in modules) if finding]
    return {"declared": modules, "problem": problem, "findings": findings}


def report(rules_path, scope, fmt, layers, found, layered, unlayered):
    """The verdict plus the read-only module report; `passed` is computed before and apart from it."""
    return {"gate": "boundaries", "rules": str(rules_path),
            "rules_sha256": hashlib.sha256(rules_path.read_bytes()).hexdigest(),
            "format": fmt, "scope": scope, "layers": sorted(layers), "checked_files": len(layered),
            "unlayered_files": unlayered, "violations": found, "repairs": list(REPAIRS),
            "passed": bool(layered) and not found,
            "module_layers": module_layer_report(layered + unlayered, layers,
                                                 *declared_modules(rules_path))}


def graph_nodes(nodes, layers):
    """Every discovered project module, including files the rules do not cover."""
    result = []
    for name in sorted(set(nodes)):
        layer = layer_of(name, layers)
        result.append({"id": name, "layer": layer, "covered": layer is not None})
    return result


def graph_edges(nodes, edges, layers, allow):
    """Non-self edges whose source and target are both known nodes.

    This is not the same filter as the gate's own violation check: `violations()` judges a target
    by matching its name against the layer globs, regardless of whether that name was ever
    discovered as a node. An edge whose target is external, or is simply a module the source
    walked/report never separately listed (an unresolved path, an incompletely enumerated report),
    is dropped here even when `violations()` still counts it. `violations` stays the authoritative
    list of what violates the rules; a `violation` flag on an edge here only describes edges that
    made it into this graph.
    """
    internal = set(nodes)
    result = []
    for source, line, target in edges:
        if source == target or source not in internal or target not in internal:
            continue
        source_layer = layer_of(source, layers)
        target_layer = layer_of(target, layers)
        result.append({"source": source, "target": target, "line": line,
                       "from_layer": source_layer, "to_layer": target_layer,
                       "violation": source_layer is not None
                       and out_of_bounds(source_layer, target_layer, allow)})
    return sorted(result, key=lambda item: (item["source"], item["target"],
                                             item["line"] if item["line"] is not None else -1))


def ancestors(node):
    """Directory ids that contain this node, shallowest first; a top-level file has none."""
    parts = node.split("/")[:-1]
    return ["/".join(parts[:depth + 1]) for depth in range(len(parts))]


def contains(module, node):
    """Whether node sits under module; "" is the project root and contains everything."""
    return not module or node.startswith(f"{module}/")


def module_tree(nodes):
    """{parent id: sorted child ids} over the directory tree, where "" is the project root.

    Only a directory becomes a key, so a key is exactly "a node that can be drilled into".
    The hierarchy is computed from the paths, so it cannot drift from the files on disk.
    """
    tree = {"": set()}
    for node in nodes:
        parent = ""
        for child in ancestors(node) + [node]:
            tree.setdefault(parent, set()).add(child)
            parent = child
    return {parent: sorted(children) for parent, children in tree.items()}


def load_modules(path):
    """The optional `modules` field: which directories to see first, not a copy of the tree.

    It carries intent and stays sparse; the hierarchy itself is a fact read from the paths.
    The verdict never reads this field, so a rules file without it behaves exactly as before.
    """
    declared = json.loads(path.read_text(encoding="utf-8")).get("modules", [])
    if not isinstance(declared, list) or not all(isinstance(item, str) for item in declared):
        raise ValueError("modules must be a list of directory paths")
    stripped = [item.strip("/") for item in declared]
    if not all(map(str.strip, stripped)):
        raise ValueError("modules must not contain an empty directory path")
    return stripped


def nested_declarations(declared):
    """Declared modules that sit inside another declared module.

    The inner one would never become a root (`is_root` stops at its ancestor first), so it
    would silently have no effect — the same failure as declaring an empty directory.
    """
    return sorted({inner for outer in declared for inner in declared
                    if outer != inner and contains(outer, inner)})


def check_modules(declared, tree):
    """A declared module holding no analysed file is a typo, so it fails instead of vanishing."""
    unknown = [item for item in declared if not item or item not in tree]
    if unknown:
        raise ValueError(f"modules names directories that hold no analysed file: {unknown}")
    nested = nested_declarations(declared)
    if nested:
        raise ValueError(f"modules must not nest inside each other: {nested}")


def is_root(node, declared):
    """A declared module, or a node with no declared module anywhere beneath it."""
    return node in declared or not any(contains(node, item) for item in declared)


def module_roots(tree, declared):
    """The first drill-down level: declared modules, or the project top level when none is declared.

    The roots never nest and together cover every node, so declaring only a few modules still
    cannot hide the rest of the project behind them.
    """
    found, queue = [], list(tree[""])
    while queue:
        node = queue.pop()
        if is_root(node, declared):
            found.append(node)
        else:
            queue.extend(tree[node])
    return sorted(found)


def module_node(module, nodes, layers, children):
    """A directory as one node: it lists every layer it covers instead of claiming a single one.

    `unlayered_files` names the files themselves, the same shape the report uses at the top
    level, so the field means one thing wherever it appears in the payload.
    """
    inside = [name for name in nodes if contains(module, name)]
    layered, unlayered = split_nodes(inside, layers)
    checked = [layer_of(name, layers) for name in layered]
    return {"id": module, "layers": sorted(set(checked)), "covered": bool(layered),
            "checked_files": len(layered), "unlayered_files": unlayered,
            "children": children}


def graph_modules(nodes, layers, tree):
    """Every directory holding an analysed file, at every depth."""
    return [module_node(module, nodes, layers, tree[module])
            for module in sorted(module for module in tree if module)]


def rollup_pairs(source, target):
    """Every module-or-file pair one file edge rolls up to; a nested pair is internal and drops."""
    for left in ancestors(source) + [source]:
        for right in ancestors(target) + [target]:
            if left != right and not contains(left, right) and not contains(right, left):
                yield left, right


def graph_module_edges(edges):
    """Aggregated edges at every granularity, counted from the file edges each one covers."""
    totals = {}
    for edge in edges:
        for pair in rollup_pairs(edge["source"], edge["target"]):
            total, violating = totals.get(pair, (0, 0))
            totals[pair] = (total + 1, violating + bool(edge["violation"]))
    return [{"source": source, "target": target, "count": total, "violations": violating,
             "violation": bool(violating)}
            for (source, target), (total, violating) in sorted(totals.items())]


def graph_report(result, nodes, edges, layers, allow, declared=()):
    """Add the internal graph to a verdict report; this schema is intentionally not stable yet."""
    unique = sorted(set(nodes))
    tree = module_tree(unique)
    check_modules(declared, tree)
    exported = dict(result)
    exported["nodes"] = graph_nodes(unique, layers)
    exported["edges"] = graph_edges(unique, edges, layers, allow)
    exported["modules"] = graph_modules(unique, layers, tree)
    exported["module_roots"] = module_roots(tree, declared)
    exported["module_edges"] = graph_module_edges(exported["edges"])
    return exported


def verdict(result):
    if not result["checked_files"]:
        return "FAIL 沒有任何檔案落在分層規則內；檢查 layers 的路徑 glob"
    if result["violations"]:
        return f"FAIL {len(result['violations'])} violation(s); 修復手段限：" + "；".join(result["repairs"])
    return "PASS"


def location(item):
    """Graph reports carry no line numbers, so there the file alone locates the edge."""
    return f"{item['file']}:{item['line']}" if item["line"] else item["file"]


MODULE_HEADING = "模組與層對照（唯讀，不影響結束碼）："


def render_finding(finding):
    """Facts only: spanning layers has no standard repair, so none is suggested."""
    module, files = finding["module"], finding["unlayered_files"]
    if finding["state"] == "empty":
        return [f"  {module}：底下沒有被分析的檔案，無法判斷"]
    if finding["state"] == "uncovered":
        return [f"  {module}：未涵蓋，底下 {len(files)} 個檔案都沒有被分層 glob 命中，不代表對齊"]
    lines = [f"  {module}：分屬 {len(finding['layers'])} 層"]
    lines.extend(f"    {layer}：{', '.join(names)}" for layer, names in finding["layers"].items())
    if files:
        lines.append(f"    （未涵蓋）：{', '.join(files)}")
    return lines


def render_modules(section):
    if section["problem"]:
        return [MODULE_HEADING + f"modules 宣告無法使用，未檢查（{section['problem']}）"]
    if not section["declared"]:
        return [MODULE_HEADING + "規範檔沒有宣告 modules（沒寫或為空清單），沒有可檢查的模組宣告；不以頂層目錄代替"]
    findings = section["findings"]
    if not findings:
        return [MODULE_HEADING + f"宣告 {len(section['declared'])} 個模組，每個模組底下被分層命中的檔案都屬於同一層"]
    lines = [MODULE_HEADING + f"宣告 {len(section['declared'])} 個模組，{len(findings)} 個需要看"]
    for finding in findings:
        lines.extend(render_finding(finding))
    return lines


def render(result):
    lines = [f"gate=boundaries format={result['format']} scope={result['scope']} "
             f"layers={','.join(result['layers'])} checked={result['checked_files']} "
             f"unlayered={len(result['unlayered_files'])} rules_sha256={result['rules_sha256'][:12]}"]
    for item in result["violations"]:
        lines.append(f"  {location(item)}: {item['from_layer']} -> {item['to_layer']} ({item['imports']})")
    lines.extend(render_modules(result["module_layers"]))
    lines.append(verdict(result))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check module dependency direction.")
    parser.add_argument("--rules", type=Path, default=Path("architecture-rules.json"))
    parser.add_argument("--root", type=Path, default=Path("."), help="Walked by python-ast")
    parser.add_argument("--format", choices=FORMATS, default="python-ast")
    parser.add_argument("--report", type=Path, help="Dependency graph another tool produced")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="Emit the machine-readable verdict")
    output.add_argument("--graph", action="store_true",
                        help="Emit the complete internal dependency graph as JSON, "
                             "at file and at module granularity")
    args = parser.parse_args(argv)
    try:
        check_source(args.format, args.report)
        layers, allow = load_rules(args.rules)
        scope, (nodes, edges) = graph_for(args.format, args.report, args.root.resolve(), layers)
        layered, unlayered = split_nodes(nodes, layers)
        result = report(args.rules, scope, args.format, layers, violations(edges, layers, allow),
                        layered, unlayered)
        emitted = (graph_report(result, nodes, edges, layers, allow, load_modules(args.rules))
                   if args.graph else result)
    except (OSError, ValueError, KeyError, TypeError, SyntaxError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(emitted, ensure_ascii=False, indent=2) if args.json or args.graph
          else render(result))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
