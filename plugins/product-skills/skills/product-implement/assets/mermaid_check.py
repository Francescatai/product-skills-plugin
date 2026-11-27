#!/usr/bin/env python3
"""Check mermaid diagram syntax with a mermaid CLI that already exists on this machine. Python 3.9 syntax, standard library only.

It never installs anything and never reports a pass it did not get from the tool.
Exit codes: 0 every diagram parsed, 2 at least one diagram failed to parse, 3 could not check (no usable tool, no diagram found,
or the tool itself could not run). 3 means "not checked", never "passed".
"""
import argparse
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

FENCE = re.compile(r"```mermaid[^\n]*\n(.*?)```", re.S)
# Only these mean "the diagram is wrong". Anything else the tool prints (missing browser, sandbox, crash) is "could not check".
DIAGRAM_ERROR = re.compile(r"Parse error|Lexical error|Syntax error|UnknownDiagramError|No diagram type detected", re.I)
TIMEOUT_SECONDS = 120


def find_tool(explicit):
    """The first mermaid CLI that is already installed: --tool, MERMAID_CLI, PATH, ./node_modules, the npx cache."""
    candidates = [explicit, os.environ.get("MERMAID_CLI"), shutil.which("mmdc"), "node_modules/.bin/mmdc"]
    candidates += sorted(glob.glob(str(Path.home() / ".npm" / "_npx" / "*" / "node_modules" / ".bin" / "mmdc")))
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def diagrams_of(path):
    """(label, text) for a .mmd file (one diagram) or every ```mermaid block of a Markdown file."""
    text = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix.lower() in (".mmd", ".mermaid"):
        return [(path, text)]
    return [("%s#%d" % (path, number), body) for number, body in enumerate(FENCE.findall(text), start=1)]


def first_line(output):
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[0][:200] if lines else "沒有輸出"


def run_tool(tool, text):
    """(finished process, None), or (None, message) when the tool could not run at all."""
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "diagram.mmd"
        source.write_text(text, encoding="utf-8")
        command = [tool, "-i", str(source), "-o", str(Path(work) / "out.svg"), "-q"]
        try:
            return subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT_SECONDS), None
        except (OSError, subprocess.TimeoutExpired) as error:
            return None, "工具沒有跑完：%s" % error


def judge(done):
    """('pass'|'fail'|'unable', message) from a finished tool run."""
    if done.returncode == 0:
        return "pass", ""
    output = done.stderr + done.stdout
    errors = [line for line in output.splitlines() if DIAGRAM_ERROR.search(line)]
    if errors:
        return "fail", first_line(errors[0])
    return "unable", "工具無法執行（不是圖的語法問題）：%s" % first_line(output)


def check_one(tool, text):
    done, problem = run_tool(tool, text)
    return ("unable", problem) if done is None else judge(done)


def refuse(message):
    print("UNABLE 無法檢查：%s" % message)
    return 3


def exit_code(results):
    statuses = {status for _, status, _ in results}
    return 2 if "fail" in statuses else 3 if "unable" in statuses else 0


def collect(files):
    return [item for path in files for item in diagrams_of(path)]


def check_all(tool, diagrams):
    return [(label,) + check_one(tool, text) for label, text in diagrams]


def report(results):
    for label, status, message in results:
        print("%s %s%s" % (status.upper(), label, (": " + message) if message else ""))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("files", nargs="+", help=".mmd files or Markdown files with ```mermaid blocks")
    parser.add_argument("--tool", help="path of an installed mermaid CLI (mmdc); otherwise the first existing one is used")
    args = parser.parse_args(argv)
    diagrams = collect(args.files)
    if not diagrams:
        return refuse("沒有找到任何 mermaid 圖")
    tool = find_tool(args.tool)
    if tool is None:
        return refuse("這台機器上找不到 mermaid 解析工具（mmdc）；沒有檢查，不算通過")
    results = check_all(tool, diagrams)
    report(results)
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())
