#!/usr/bin/env python3
"""Static-check audit: does a project configure type checking, linting, a format check and dead-code detection, and are they wired?

Python 3.9 syntax; standard library only; READ-ONLY; never the network; never installs or runs anything. Every finding is static
evidence from files: a tool that is configured and referenced is not a tool that ran or passed.
  static_checks_audit.py [--root DIR] [--require types,lint,format,dead_code] [--json]
Four categories. For each: 已接線 (a config file and an entry point that runs the tool, with file:line), 有配置但沒接到入口,
只有入口引用沒有找到設定 or 未發現. Configs are looked for under DIR and its subfolders to depth 3 (frontend/, backend/ ...).
Entry points: package.json scripts, scripts/*.sh, Makefile, .github/workflows, .pre-commit-config.yaml, .githooks, tox.ini.
Strength notes are only produced for tools whose option meaning is documented (TypeScript compiler options, mypy, ruff, Biome); every
other tool is reported as present or absent. A strength note is an observation with its file:line, never a pass or a fail, and every
suggestion in the output is a PROPOSAL: nothing is changed without the user's yes.
Exit 0: report printed (a missing check is not a violation). Exit 2: a category named in --require is not 已接線.
Exit 1: the root is missing or unreadable.
"""
import argparse
import configparser
import json
import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".worktrees", ".claude", ".mypy_cache",
             ".ruff_cache", "coverage", ".next", "vendor"}
ENTRY_GLOBS = ("package.json", "scripts/*.sh", "*.sh", "Makefile", ".github/workflows/*.yml", ".github/workflows/*.yaml",
               ".pre-commit-config.yaml", ".githooks/*", "tox.ini", "noxfile.py")
MAX_DEPTH = 3
CATEGORIES = ("types", "lint", "format", "dead_code")

# tool -> (category, config file names, command patterns that run it)
TOOLS = {
    "tsc": ("types", ("tsconfig.json", "tsconfig.*.json"), r"\btsc\b|\btypecheck\b"),
    "mypy": ("types", ("mypy.ini", ".mypy.ini"), r"\bmypy\b"),
    "pyright": ("types", ("pyrightconfig.json",), r"\bpyright\b"),
    "ruff": ("lint", ("ruff.toml", ".ruff.toml"), r"\bruff\s+check\b"),
    "biome": ("lint", ("biome.json", "biome.jsonc"), r"\bbiome\s+(ci|check|lint)\b"),
    "eslint": ("lint", ("eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts", ".eslintrc",
                        ".eslintrc.json", ".eslintrc.js", ".eslintrc.cjs", ".eslintrc.yml"), r"\beslint\b"),
    "flake8": ("lint", (".flake8",), r"\bflake8\b|\bpylint\b"),
    "ruff-format": ("format", (), r"\bruff\s+format\b"),
    "biome-format": ("format", (), r"\bbiome\s+(ci|check|format)\b"),
    "prettier": ("format", (".prettierrc", ".prettierrc.json", ".prettierrc.js", "prettier.config.js"), r"\bprettier\b"),
    "black": ("format", (), r"\bblack\b"),
    "knip": ("dead_code", ("knip.json", "knip.jsonc", "knip.config.ts", "knip.config.js", ".knip.json"), r"\bknip\b"),
    "vulture": ("dead_code", (), r"\bvulture\b"),
    "ts-prune": ("dead_code", (), r"\bts-prune\b"),
}
PYPROJECT_TOOLS = {"mypy": "tool.mypy", "ruff": "tool.ruff", "pyright": "tool.pyright", "vulture": "tool.vulture",
                   "black": "tool.black", "flake8": "tool.flake8"}


def jsonc(text):
    """JSON with // and /* */ comments and trailing commas, the way tsconfig.json and biome.json are written."""
    out, i, n, in_string = [], 0, len(text), False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            out.append(ch)
        elif text.startswith("//", i):
            i = text.find("\n", i) if text.find("\n", i) != -1 else n
            continue
        elif text.startswith("/*", i):
            i = text.find("*/", i) + 2 if text.find("*/", i) != -1 else n
            continue
        else:
            out.append(ch)
        i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


def read_json(path):
    try:
        return jsonc(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def walk(root):
    """Every file under root to MAX_DEPTH, skipping dependency and cache folders."""
    found = []
    for path in sorted(root.rglob("*")):
        parts = path.relative_to(root).parts
        if len(parts) > MAX_DEPTH + 1 or any(p in SKIP_DIRS for p in parts[:-1]):
            continue
        if path.is_file():
            found.append(path)
    return found


def matches(name, patterns):
    return any(re.fullmatch(re.escape(p).replace(r"\*", ".*"), name) for p in patterns)


def toml_section(text, section):
    """The (line number, key, raw value) triples inside [section] and its sub-tables, from a pyproject.toml; no TOML library needed."""
    rows, current = [], None
    for number, line in enumerate(text.splitlines(), 1):
        header = re.match(r"\s*\[([^\]]+)\]\s*$", line)
        if header:
            current = header.group(1).strip()
            continue
        pair = re.match(r"\s*([A-Za-z0-9_.-]+)\s*=\s*(.*)$", line)
        if pair and current and (current == section or current.startswith(section + ".")):
            rows.append((number, current + "." + pair.group(1) if current != section else pair.group(1), pair.group(2).strip()))
    return rows


def ini_section(path, names):
    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        return {}
    return next((dict(parser[n]) for n in names if parser.has_section(n)), {})


def rel(path, root):
    return path.relative_to(root).as_posix()


def configs(root, files):
    """tool -> [(relative path, line, label)] for every config the project carries."""
    found = {}
    for path in files:
        for tool, (_, names, _) in TOOLS.items():
            if names and matches(path.name, names):
                found.setdefault(tool, []).append((rel(path, root), 1, path.name))
        if path.name == "pyproject.toml":
            text = path.read_text(encoding="utf-8", errors="ignore")
            for tool, section in PYPROJECT_TOOLS.items():
                rows = toml_section(text, section)
                header = re.search(r"^[ \t]*\[%s(\.[^\]]*)?\]" % re.escape(section), text, re.M)
                if rows or header:
                    line = text.count("\n", 0, header.start()) + 1 if header else rows[0][0]
                    found.setdefault(tool, []).append((rel(path, root), line, "[%s]" % section))
        if path.name in ("setup.cfg", "tox.ini") and ini_section(path, ("mypy",)):
            found.setdefault("mypy", []).append((rel(path, root), 1, "[mypy]"))
    return found


def entry_files(root, files):
    return [p for p in files if any(matches(rel(p, root), [g]) or matches(p.name, [g]) for g in ENTRY_GLOBS)]


def wiring(root, files):
    """tool -> [(relative path, line, text)] for entry-point lines that run it; package.json is read as scripts and dependencies."""
    found = {}
    for path in entry_files(root, files):
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if line.lstrip().startswith(("#", "//")):
                continue
            for tool, (_, _, pattern) in TOOLS.items():
                if re.search(pattern, line):
                    found.setdefault(tool, []).append((rel(path, root), number, line.strip()[:100]))
    return found


def dependency_names(root, files):
    names = {}
    for path in files:
        if path.name == "package.json":
            data = read_json(path) or {}
            for key in ("dependencies", "devDependencies"):
                for dep, version in (data.get(key) or {}).items():
                    names[dep] = version
        if path.name in ("pyproject.toml", "requirements.txt", "requirements-dev.txt"):
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                match = re.search(r"\b(mypy|ruff|vulture|black|flake8|pyright)\b", line)
                if match:
                    names.setdefault(match.group(1), "%s:%d" % (rel(path, root), number))
    return names


def key_line(text, key):
    """First line that mentions the key, else 1; used as file:line evidence for an option."""
    for number, line in enumerate(text.splitlines(), 1):
        if re.search(r'["\']?%s["\']?\s*[:=]' % re.escape(key), line):
            return number
    return 1


def tsconfig_notes(root, path):
    data = read_json(path)
    if not isinstance(data, dict):
        return []
    text, name = path.read_text(encoding="utf-8", errors="ignore"), rel(path, root)
    options = data.get("compilerOptions") or {}
    notes = []
    if "extends" in data:
        notes.append((name, 1, "這份設定 extends 另一份，下面只看這份檔案本身寫了什麼"))
    if options.get("strict") is False:
        notes.append((name, key_line(text, "strict"), "strict 明確關閉"))
    elif "strict" not in options:
        notes.append((name, key_line(text, "compilerOptions"), "沒有明寫 strict；是否生效依 TypeScript 版本而異，請用 tsc --showConfig 確認"))
    for flag in ("noUncheckedIndexedAccess", "noImplicitOverride"):
        if not options.get(flag):
            notes.append((name, key_line(text, "compilerOptions"), "未開 %s（它不在 strict 內，要另外開）" % flag))
    return notes


def mypy_settings(path):
    text = path.read_text(encoding="utf-8", errors="ignore")
    if path.name == "pyproject.toml":
        return {key.split(".")[-1].replace("-", "_"): value.lower() for _, key, value in toml_section(text, "tool.mypy")}
    return {k.replace("-", "_"): v.lower() for k, v in ini_section(path, ("mypy",)).items()}


def mypy_notes(root, path):
    settings = mypy_settings(path)
    if settings.get("strict") == "true" or settings.get("disallow_untyped_defs") == "true":
        return []
    return [(rel(path, root), 1, "沒有開 strict，也沒有開 disallow_untyped_defs：沒有型別註記的函式不會被檢查")]


def ruff_notes(root, path):
    text = path.read_text(encoding="utf-8", errors="ignore")
    if re.search(r"^\s*(extend-)?select\s*=", text, re.M):
        return []
    return [(rel(path, root), 1, "沒有設定 select 或 extend-select，只跑 Ruff 的預設規則；實際啟用哪些請在專案內跑 ruff check --show-settings 確認")]


def biome_notes(root, path):
    data = read_json(path)
    if not isinstance(data, dict):
        return []
    name, notes = rel(path, root), []
    linter = data.get("linter") or {}
    if linter.get("enabled") is False:
        notes.append((name, 1, "linter 被關閉"))
    if (linter.get("rules") or {}).get("recommended") is False and "preset" not in (linter.get("rules") or {}):
        notes.append((name, 1, "recommended 規則被關閉，也沒有指定 preset"))
    if (data.get("formatter") or {}).get("enabled") is False:
        notes.append((name, 1, "formatter 被關閉"))
    return notes


def pyright_notes(root, path):
    data = read_json(path) if path.suffix == ".json" else None
    mode = (data or {}).get("typeCheckingMode") if isinstance(data, dict) else None
    return [(rel(path, root), 1, "typeCheckingMode 是 %s，只做最寬鬆的檢查" % mode)] if mode in ("off", "basic") else []


def format_command_notes(entries):
    """A format command that rewrites files cannot serve as a check."""
    if any(re.search(r"--check|--diff|\bci\b", text) for _, _, text in entries):
        return []
    out = []
    for path, number, text in entries:
        if re.search(r"\bruff\s+format\b(?!.*(--check|--diff))|\bblack\b(?!.*(--check|--diff))|\bprettier\b(?!.*(--check|-c\b))", text):
            out.append((path, number, "這行的 format 指令沒有 --check：它會改檔，不能當檢查用"))
    return out


NOTE_BUILDERS = (("tsc", "tsconfig", tsconfig_notes), ("mypy", "mypy", mypy_notes), ("ruff", "ruff", ruff_notes),
                 ("biome", "biome", biome_notes), ("pyright", "pyright", pyright_notes))


def strength_notes(root, found):
    notes = []
    for tool, _, builder in NOTE_BUILDERS:
        for path, _, _ in found.get(tool, []):
            full = root / path
            if tool != "tsc" or full.name == "tsconfig.json":
                notes.extend(builder(root, full))
    return notes


# manifest file name -> language. Only the stack FACTS come from here; no tool is ever chosen for the project.
MANIFESTS = {"package.json": "JavaScript/TypeScript", "tsconfig.json": "TypeScript", "pyproject.toml": "Python", "setup.cfg": "Python",
             "requirements.txt": "Python", "Pipfile": "Python", "go.mod": "Go", "Cargo.toml": "Rust", "pom.xml": "Java",
             "build.gradle": "Java/Kotlin", "build.gradle.kts": "Java/Kotlin", "Gemfile": "Ruby", "composer.json": "PHP",
             "mix.exs": "Elixir", "Package.swift": "Swift", "pubspec.yaml": "Dart"}
SUFFIXES = {".csproj": "C#", ".sln": "C#", ".fsproj": "F#"}
FRAMEWORKS = ("react", "next", "vue", "nuxt", "svelte", "angular", "vite", "express", "nestjs", "fastify", "django", "flask",
              "fastapi", "sqlalchemy", "pytest", "vitest", "jest", "playwright")
RECOGNISED = {"JavaScript/TypeScript", "TypeScript", "Python"}
CRITERIA = {
    "types": "能在不執行程式的情況下讓錯的型別寫法失敗；嚴格程度可設定；能唯讀執行並以非零結束碼回報",
    "lint": "規則可設定並能明寫啟用哪些；能唯讀執行並以非零結束碼回報；錯誤訊息要看得出該怎麼改",
    "format": "有只檢查不改檔的模式；失敗時回非零；與 lint 不互相打架",
    "dead_code": "能列出未使用的檔案、匯出或函式；有處理誤報的允許清單；先記下既有結果，只擋新增",
}


def stack_facts(root, files):
    """Languages, frameworks and package managers read from manifests and dependency names; facts only."""
    languages = {}
    for path in files:
        name = MANIFESTS.get(path.name) or SUFFIXES.get(path.suffix)
        if name:
            languages.setdefault(name, []).append(rel(path, root))
    if not languages and any(p.suffix == ".py" for p in files[:300]):
        languages["Python"] = []
    text = " ".join(p.read_text(encoding="utf-8", errors="ignore").lower() for p in files
                    if p.name in ("package.json", "pyproject.toml", "requirements.txt"))
    frameworks = sorted(f for f in FRAMEWORKS if re.search(r"[\"'\s/@^~=<>]%s[\"'\s=<>~^\[,]" % re.escape(f), " " + text + " "))
    managers = sorted({name for name, marker in (("pnpm", "pnpm-lock.yaml"), ("npm", "package-lock.json"), ("yarn", "yarn.lock"),
                                                 ("uv", "uv.lock"), ("poetry", "poetry.lock"), ("pipenv", "Pipfile.lock"))
                       if any(p.name == marker for p in files)})
    return {"languages": {k: v[:3] for k, v in sorted(languages.items())}, "frameworks": frameworks, "package_managers": managers,
            "unrecognised_languages": sorted(set(languages) - RECOGNISED)}


def category_state(tools, configured, wired, deps, category):
    present = [t for t in tools if t in configured or (t in deps and category != "format")]
    live = [t for t in tools if t in wired and (t in present or category == "format")]
    if live:
        return "已接線", live
    if present or any(t in configured for t in tools):
        return "有配置但沒接到入口", present
    return ("只有入口引用沒有找到設定", [t for t in tools if t in wired]) if any(t in wired for t in tools) else ("未發現", [])


def gap_for(category, state, stack):
    """A gap is described by what a tool must do, never by a tool name; choosing one needs the stack, the user's needs and current docs."""
    if state == "已接線":
        return None
    if state == "未發現" and stack["unrecognised_languages"] and not (set(stack["languages"]) & RECOGNISED):
        return {"status": "無法判定", "reason": "這個腳本不認得 %s 的工具，請人工確認專案有沒有這類檢查" % "、".join(stack["unrecognised_languages"])}
    return {"status": "缺口" if state == "未發現" else "待接線", "needs": CRITERIA[category]}


def audit(root):
    files = walk(root)
    found, wired, deps = configs(root, files), wiring(root, files), dependency_names(root, files)
    stack = stack_facts(root, files)
    result = {}
    for category in CATEGORIES:
        tools = [t for t, (c, _, _) in TOOLS.items() if c == category]
        state, used = category_state(tools, found, wired, deps, category)
        result[category] = {
            "state": state, "tools": used,
            "config": [e for t in tools for e in found.get(t, [])],
            "entry": [e for t in tools for e in wired.get(t, [])][:6],
            "gap": gap_for(category, state, stack)}
    notes = strength_notes(root, found) + format_command_notes([e for t in ("ruff-format", "prettier", "black") for e in wired.get(t, [])])
    return {"root": str(root), "stack": stack, "categories": result, "notes": notes}


LABELS = {"types": "型別檢查", "lint": "lint", "format": "格式檢查", "dead_code": "死碼與未使用匯出"}


def render(report):
    stack = report["stack"]
    lines = ["靜態檢查稽核（唯讀、靜態證據；沒有執行任何檢查，沒有改任何檔案）",
             "堆疊：語言 %s；框架 %s；套件管理 %s" % ("、".join(stack["languages"]) or "未辨認", "、".join(stack["frameworks"]) or "未辨認",
                                              "、".join(stack["package_managers"]) or "未辨認")]
    for category, body in report["categories"].items():
        lines.append("%s：%s%s" % (LABELS[category], body["state"], "（" + "、".join(body["tools"]) + "）" if body["tools"] else ""))
        lines += ["  設定 %s:%d %s" % entry for entry in body["config"][:4]]
        lines += ["  入口 %s:%d %s" % entry for entry in body["entry"][:3]]
        gap = body["gap"]
        if gap:
            lines.append("  %s：%s" % (gap["status"], gap.get("needs") or gap["reason"]))
    lines += ["觀察 %s:%d %s" % note for note in report["notes"]]
    lines.append("缺口只描述工具要做到什麼，沒有挑工具：選哪個要依這個堆疊、使用者的需求與當前官方文件另外擬建議。建議逐條經使用者同意，補上的每個動作也要各自同意。")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--require", default="", help="comma-separated categories that must be 已接線")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not args.root.is_dir():
        print("root is not a directory: %s" % args.root)
        return 1
    report = audit(args.root.resolve())
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
    required = [c for c in args.require.split(",") if c]
    unknown = [c for c in required if c not in CATEGORIES]
    if unknown:
        print("unknown category in --require: %s" % ",".join(unknown))
        return 1
    return 2 if any(report["categories"][c]["state"] != "已接線" for c in required) else 0


if __name__ == "__main__":
    sys.exit(main())
