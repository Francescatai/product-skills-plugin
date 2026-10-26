#!/usr/bin/env python3
"""Check that change agreements and tickets carry the sections product-change requires. Python 3.9 syntax, standard library only; executed on 3.10-3.13.

Exit codes: 0 pass, 2 a file misses a required section, 1 usage or IO error.
It checks presence only: whether a section is right is a reviewer's call, not this script's.
A file with a `tickets` directory anywhere in its path is checked as a ticket, anything else as a
change agreement. Text still equal to the template's placeholder counts as not filled in; headings
inside fenced code blocks do not count.
"""
import argparse
import json
from pathlib import Path
import re
import sys

# Each entry: (label, alternatives). A heading matches when it starts with one of the alternatives;
# older agreements wrote 接受案例 where the template now says 接受條件, and both mean the same section.
CHANGE_SECTIONS = (("目的與來源", ("目的與來源",)), ("接受條件", ("接受條件", "接受案例")),
                   ("圖示", ("圖示",)), ("不做事項", ("不做事項",)))
TICKET_SECTIONS = (("交付成果", ("交付成果",)), ("接受案例", ("接受案例",)),
                   ("圖示", ("圖示",)), ("Blocked by", ("Blocked by",)))
TICKET_FIELDS = ("來源", "技術就緒", "執行授權")
# The templates' placeholder text (assets/change.md, assets/ticket.md); a test keeps them in sync.
PLACEHOLDERS = frozenset((
    "描述這次要解決的問題，連結已確認的對話、issue 或設計；區分現況與期望。",
    "用條件、動作、可觀察結果表達本次接受的行為；必要時含邊界及失敗案例。",
    "涉及資料關聯、互動順序或模組結構時放最小圖，標明哪部分是現況、哪部分是提案；都不涉及時寫「不適用，因為…」並省略其餘內容。"
    "模組結構圖的現況那一半由 `boundaries.py --graph` 的輸出產出，不手畫。",
    "列出容易被誤認為包含在此次的範圍。",
    "描述可驗收的完整行為及本票不做事項。",
    "記錄輸入或前置條件、動作、預期結果。",
    "本票涉及資料關聯、互動順序或模組結構時放最小圖，標明現況與提案；都不涉及時寫「不適用，因為…」。",
    "列出真正阻塞的票識別碼、原因與解除條件；沒有則記無。",
    "連結變更約定或原始 issue。",
    "就緒／阻塞／待釐清，說明接受條件、決策與前置依據。",
    "已獲准的範圍或尚待確認，引用使用者指示／決策來源；既有授權涵蓋本票時直接沿用。",
))
# The diagram section answers the question either way: a diagram, or a stated reason it does not apply.
DIAGRAM_ANSWER = re.compile(r"```mermaid|不適用")
HEADING = re.compile(r"^##[ \t]+(\S.*?)[ \t]*$", re.M)
FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[ \t]*$", re.M | re.S)


def headings(text):
    """Level-2 heading matches that are not inside a fenced code block."""
    fences = [match.span() for match in FENCE.finditer(text)]
    return [mark for mark in HEADING.finditer(text)
            if not any(start <= mark.start() < end for start, end in fences)]


def sections(text):
    """Level-2 headings mapped to their bodies, in document order; a repeated heading keeps the first."""
    found = {}
    marks = headings(text)
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        found.setdefault(mark.group(1), text[mark.end():end].strip())
    return found


def body_for(found, alternatives):
    for heading, body in found.items():
        if heading.startswith(alternatives):
            return body
    return None


def section_problem(found, label, alternatives):
    body = body_for(found, alternatives)
    if body is None:
        return f"缺少「## {label}」"
    if not body:
        return f"「## {label}」是空的"
    if body in PLACEHOLDERS:
        return f"「## {label}」還是模板的預設文字"
    if label == "圖示" and not DIAGRAM_ANSWER.search(body):
        return "「## 圖示」沒有 mermaid 圖，也沒有寫明不適用的理由"
    return None


def field_problem(text, field):
    """Accepts `欄：`, `欄:`, a bullet or bold around the name; the value must not be the placeholder."""
    match = re.search(rf"^[ \t>*-]*\**{field}\**[ \t]*[:：][ \t]*(\S.*?)[ \t]*$", text, re.M)
    if not match:
        return f"缺少「{field}：」欄"
    if match.group(1) in PLACEHOLDERS:
        return f"「{field}：」還是模板的預設文字"
    return None


def field_problems(text):
    return [field_problem(text, field) for field in TICKET_FIELDS]


def problems_in(text, is_ticket):
    found = sections(text)
    required = TICKET_SECTIONS if is_ticket else CHANGE_SECTIONS
    problems = [section_problem(found, label, alternatives) for label, alternatives in required]
    if is_ticket:
        problems += field_problems(text)
    return [problem for problem in problems if problem]


def check_one(path):
    is_ticket = "tickets" in path.parent.parts
    result = {"path": str(path), "kind": "ticket" if is_ticket else "change"}
    try:
        result["problems"] = problems_in(path.read_text(encoding="utf-8"), is_ticket)
    except (OSError, UnicodeDecodeError) as exc:  # one unreadable file must not hide the others
        result.update(problems=[f"無法讀取：{exc}"], error=True)
    return result


def check(paths):
    return [check_one(path) for path in paths]


def render(results):
    lines = []
    for result in results:
        status = "FAIL" if result["problems"] else "PASS"
        lines.append(f"{status} {result['path']} ({result['kind']})")
        lines += [f"  - {problem}" for problem in result["problems"]]
    failed = sum(1 for result in results if result["problems"])
    lines.append(f"{len(results)} checked, {failed} failed")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check change agreements and tickets for required sections.")
    parser.add_argument("paths", nargs="+", type=Path, help="change.md or tickets/*.md files")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    results = check(args.paths)
    print(json.dumps(results, ensure_ascii=False, indent=2) if args.json else render(results))
    if any(result.get("error") for result in results):
        return 1
    return 2 if any(result["problems"] for result in results) else 0


if __name__ == "__main__":
    sys.exit(main())
