#!/usr/bin/env python3
"""Statically inventory test directories and their declared command entrypoints.

Python 3.9 syntax; standard library only. Never executes a configured command.
Exit 0: no gaps, 2: gaps/unsupported entries, 1: invalid input or unavailable files.
A pass proves static selection only, not execution, success, or CI reachability.
"""
import argparse
import fnmatch
import json
import os
from pathlib import Path
import re
import shlex
import sys

TEST_ROOTS = {"test", "tests", "e2e", "__tests__"}
SKIP = {".git", ".venv", "venv", "node_modules", "__pycache__", ".product-implement"}
PATTERNS = ("test*.py", "*_test.py", "*.test.*", "*.spec.*", "*.feature")
QUIET_FLAGS = {"-q", "-v", "-vv", "-B", "--verbose", "--runInBand", "--run", "--passWithNoTests"}


def relative_path(root, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("paths must be non-empty strings")
    path = Path(value)
    if unsafe_path(path):
        raise ValueError(f"path must stay inside --root: {value}")
    resolved = (root / path).resolve()
    if root != resolved and root not in resolved.parents:
        raise ValueError(f"path escapes --root: {value}")
    return resolved


def unsafe_path(path):
    return path.is_absolute() or ".." in path.parts


def directory(root, value):
    path = relative_path(root, value)
    if not path.is_dir():
        raise ValueError(f"test directory does not exist: {value}")
    return path


def strings(value, label):
    if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
        raise ValueError(f"{label} must be an array of non-empty strings")
    return value


def records(value, label):
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise ValueError(f"{label} must be an array of objects")
    return value


def load_config(path):
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("config must be an object")
    strings(config.get("test_roots", []), "test_roots")
    patterns = strings(config.get("test_patterns", list(PATTERNS)), "test_patterns")
    if not patterns:
        raise ValueError("test_patterns must not be empty")
    records(config.get("entries", []), "entries")
    records(config.get("local_only", []), "local_only")
    return config


def walk(root):
    """Do not traverse symlinks or dependency/cache directories."""
    for base, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not (Path(base) / d).is_symlink())
        yield Path(base), dirs, files


def walk_error(error):
    raise error


def discover_roots(root, configured):
    found = {directory(root, value) for value in configured}
    for base, dirs, _ in walk(root):
        found.update(base / name for name in dirs if name in TEST_ROOTS)
    return sorted(found)


def test_directories(roots, patterns):
    found = set()
    for test_root in roots:
        matching = {base for base, _, files in walk(test_root)
                    if has_test_file(files, patterns)}
        found.update(matching or {test_root})
    return sorted(found)


def has_test_file(files, patterns):
    return any(fnmatch.fnmatch(name, pattern) for name in files for pattern in patterns)


def logical_lines(text):
    text = re.sub(r"\\\r?\n[ \t]*", " ", text)
    return [line.strip().removeprefix("$ ") for line in text.splitlines() if line.strip()]


def markdown_commands(text):
    blocks = re.findall(r"^[ \t]*```(?:bash|sh|shell|console)[ \t]*\n(.*?)^[ \t]*```", text, re.M | re.S)
    return [line for block in blocks for line in logical_lines(block)]


def workflow_commands(text):
    if re.search(r"^\s*(?:working-directory|shell|env):", text, re.M):
        raise ValueError("workflow working-directory/shell/env requires manual scope verification")
    lines = text.splitlines()
    found = []
    for index, line in enumerate(lines):
        match = re.match(r"^(\s*)(?:-\s*)?run:\s*(.*)$", line)
        if match:
            require_workflow_context(lines, index, len(match.group(1)))
            found.extend(workflow_run(lines, index, match))
    return found


def yaml_parents(lines):
    parents = []
    for line in lines:
        match = re.match(r"^(\s*)([\w-]+):", line)
        if match:
            level = len(match.group(1))
            parents = [item for item in parents if item[0] < level]
            parents.append((level, match.group(2)))
    return parents


def require_workflow_context(lines, index, indent):
    names = [name for level, name in yaml_parents(lines[:index]) if level < indent]
    if len(names) != 3 or names[0] != "jobs" or names[-1] != "steps":
        raise ValueError("run command is not inside a supported jobs/job/steps workflow")


def workflow_run(lines, index, match):
    value = match.group(2)
    if value.startswith(">"):
        raise ValueError("folded YAML run blocks require manual verification")
    if value not in {"|", ">", "|-", ">-"}:
        return [value.strip("\"'")]
    block = []
    for line in lines[index + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= len(match.group(1)):
            break
        block.append(line)
    return logical_lines("\n".join(block))


def source_commands(path):
    text = path.read_text(encoding="utf-8")
    if path.name == "package.json":
        return package_commands(text)
    if path.suffix == ".md":
        return markdown_commands(text)
    if path.suffix in {".yml", ".yaml"}:
        return workflow_commands(text)
    if path.suffix in {".sh", ".bash"}:
        return logical_lines(text)
    raise ValueError(f"unsupported command source: {path.name}")


def package_commands(text):
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("scripts", {}), dict):
        raise ValueError("package.json scripts must be an object")
    commands = list(data.get("scripts", {}).values())
    strings(commands, "package.json scripts values")
    return commands


def changes_scope(line):
    line = line.strip()
    if line.startswith("#"):
        return False
    return bool(re.match(r"(?:cd|pushd|popd|if|then|else|fi|for|while|do|done|case|esac|function|export|env)\b", line)
                or re.search(r"[{}]|<<|^\w+=", line))


def validate_source_location(root, source):
    if source.name == "package.json" and source.parent != root:
        raise ValueError("nested package.json requires manual working-directory verification")
    if source.suffix in {".yml", ".yaml"} and source.parent != root / ".github/workflows":
        raise ValueError("YAML command sources must be .github/workflows files")


def scoped_commands(root, source):
    validate_source_location(root, source)
    commands = source_commands(source)
    if any(changes_scope(line) for line in commands):
        raise ValueError("source changes working directory or shell scope; verify selection manually")
    return commands


def tokens(command):
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command must be a non-empty string")
    if any(char in command for char in (";", "|", "&", "`", "$", "<", ">", "\n")):
        raise ValueError("dynamic commands or shell control operators are unsupported")
    return shlex.split(command, comments=True)


def python_runner(parts):
    parts = [part for part in parts[1:] if part != "-B"]
    if parts[:2] == ["-m", "pytest"]:
        return "paths", parts[2:]
    if parts[:3] == ["-m", "unittest", "discover"]:
        return "unittest", parts[3:]
    raise ValueError("only Python pytest/unittest discover entrypoints are supported")


def runner(parts):
    if not parts:
        raise ValueError("empty command")
    executable = Path(parts[0]).name
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", executable):
        return python_runner(parts)
    if executable == "vitest" and parts[1:2] == ["run"]:
        return "paths", parts[2:]
    if executable in {"pytest", "jest", "vitest"}:
        return "paths", parts[1:]
    return node_runner(parts)


def node_runner(parts):
    if parts[0] == "npx":
        parts = parts[1:]
    if parts[:2] in (["playwright", "test"], ["vitest", "run"]):
        return "paths", parts[2:]
    if parts[:1] == ["jest"]:
        return "paths", parts[1:]
    raise ValueError("unsupported/indirect test runner; register its concrete selection command")


def unittest_paths(args):
    if len(args) >= 2 and args[0] in {"-s", "--start-directory"}:
        remaining = args[2:]
        if all(arg in QUIET_FLAGS for arg in remaining):
            return [args[1]]
    raise ValueError("unittest requires explicit -s/--start-directory and no selection filters")


def unsupported_option(arg):
    return arg.startswith("-") and arg not in QUIET_FLAGS


def explicit_paths(args):
    if any(unsupported_option(arg) for arg in args):
        raise ValueError("selection/configuration options require manual scope verification")
    paths = [arg for arg in args if arg not in QUIET_FLAGS]
    if not paths:
        raise ValueError("test entrypoint requires explicit directory arguments")
    return paths


def selected_paths(command):
    mode, args = runner(tokens(command))
    return unittest_paths(args) if mode == "unittest" else explicit_paths(args)


def contains(parent, child):
    return child == parent or parent in child.parents


def validate_entry(root, entry):
    target = directory(root, entry["directory"])
    source = relative_path(root, entry["source"])
    command = entry["command"]
    expected = tokens(command)
    commands = scoped_commands(root, source)
    if not any(same_command(candidate, expected) for candidate in commands):
        raise ValueError("command was not found as an active source command")
    selected = [directory(root, value) for value in selected_paths(command)]
    if not any(contains(parent, target) for parent in selected):
        raise ValueError("command does not select the declared directory")
    return target


def same_command(candidate, expected):
    try:
        return tokens(candidate) == expected
    except ValueError:
        return False


def entry_results(root, entries):
    covered, unsupported = [], []
    for entry in entries:
        try:
            covered.append(validate_entry(root, entry))
        except PermissionError:
            raise
        except (ValueError, KeyError, TypeError, OSError) as exc:
            unsupported.append({"entry": entry, "reason": str(exc)})
    return covered, unsupported


def local_exceptions(root, entries):
    found = []
    for entry in entries:
        path = directory(root, entry["directory"])
        reason = entry.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("local_only requires a non-empty reason")
        found.append((path, reason))
    return found


def report(root, config):
    roots = discover_roots(root, config.get("test_roots", []))
    discovered = test_directories(roots, config.get("test_patterns", PATTERNS))
    if not discovered:
        raise ValueError("no test directories found; register custom names in test_roots")
    covered, unsupported = entry_results(root, config.get("entries", []))
    local = local_exceptions(root, config.get("local_only", []))
    gaps = [path.relative_to(root).as_posix() for path in discovered
            if not any(contains(parent, path) for parent in covered + [item[0] for item in local])]
    return result(root, discovered, gaps, unsupported, local)


def result(root, discovered, gaps, unsupported, local):
    return {"status": "失敗" if gaps or unsupported else "通過", "evidence": "static",
            "directories": [path.relative_to(root).as_posix() for path in discovered],
            "gaps": gaps, "unsupported": unsupported,
            "local_only": [{"directory": path.relative_to(root).as_posix(), "reason": reason}
                           for path, reason in local],
            "limitation": "Static entry selection only; no commands executed, no CI reachability or test-success claim."}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        output = report(root, load_config(args.config))
    except PermissionError as exc:
        print(json.dumps({"status": "阻塞", "reason": str(exc)}, ensure_ascii=False))
        return 1
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "未執行", "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 2 if output["status"] == "失敗" else 0


if __name__ == "__main__":
    sys.exit(main())
