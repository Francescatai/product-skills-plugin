#!/usr/bin/env python3
"""Turn a finished runner task into local delivery files: pr-body.md + delivery.json (never pushes, never opens a PR).

Python 3.9 syntax; standard library only; reads JSON files, never the network, never runs git.
  delivery_pack.py pack --report R.json --plan P.json --assessment A.json --head SHA --out DIR
                        --ticket "#123" --skill-path skills/product-xxx/SKILL.md --skill-version X.Y.Z
  delivery_pack.py check DIR --head SHA        (stale when the head moved since the pack was written)
R = the JSON the runner prints, P = the runner plan, A = the latest assessment receipt (gate rows).
Deliverable only when the runner says complete and every task is completed with result 通過; then pr-body.md is
written. Otherwise only delivery-status.md ("未完成") is written, never a pr-body.md. The body refers to the ticket
as a plain reference and never contains closing keywords. A gate row that is not 通過 never shows the word 通過.
Acceptance lines are per task: the runner records no per-criterion result, so every criterion of a passing task
points at the task's evidence file and every criterion of any other task says 未驗證.
Exit 0: written / current, 2: incomplete task (status written) or stale pack, 1: unreadable input.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

CLOSERS = re.compile(r"\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b", re.I)


def clean(text, passed=True):
    text = CLOSERS.sub("[關票字已移除]", str(text))
    return text if passed else text.replace("通過", "[字樣已移除]")


def gate_rows(assessment):
    latest = {}
    for row in assessment.get("rows", []):
        if row.get("phase") == "command" or row["name"] not in latest:
            latest[row["name"]] = {"status": row.get("status"), "summary": row.get("summary", "")}
    return latest


def deliverable(report):
    tasks = report.get("tasks") or []
    return bool(report.get("complete")) and bool(tasks) and all(t.get("status") == "completed" and t.get("result") == "通過" for t in tasks)


def acceptance_lines(plan, report):
    results = {t["task"]: t for t in report.get("tasks", [])}
    lines = []
    for task in plan.get("tasks", []):
        done = results.get(task["id"], {})
        proof = done.get("evidence") if done.get("result") == "通過" else None
        lines += ["- %s → %s" % (clean(c), "證據：" + str(proof) if proof else "未驗證") for c in task.get("acceptance", [])]
    return lines


def gate_lines(gates):
    return ["- %s：%s — %s" % (n, g["status"], clean(g["summary"], g["status"] == "通過")) for n, g in sorted(gates.items())]


def pr_body(ctx, report, plan, gates):
    skipped = [n for n, g in gates.items() if g["status"] != "通過"]
    parts = ["## 變更", "票：%s（一般引用，不關票）" % clean(ctx["ticket"]),
             "基準 commit：%s　head commit：%s" % (report["base_commit"], ctx["head"]), "", "## 關卡結果（四態）"] + gate_lines(gates)
    parts += ["", "## 接受案例對照"] + acceptance_lines(plan, report)
    parts += ["", "## 略過或未完成的步驟", *(["- %s：見上方關卡結果，原因已逐項列出" % n for n in skipped] or ["- 無"])]
    parts += ["", "## skill 路徑＋版本", "%s %s" % (ctx["skill_path"], ctx["skill_version"]),
              "", "## 需要人審與未驗證風險", "- 接受案例對照是依任務層級，不是逐條案例的結果", "- 此草稿由 runner 結果自動產生，尚未經人審"]
    return "\n".join(parts) + "\n"


def status_text(ctx, report, gates):
    rows = ["- %s：%s／%s（%s）" % (t.get("task"), t.get("status"), t.get("result"), clean(t.get("reason", ""), t.get("result") == "通過")) for t in report.get("tasks", [])]
    return "\n".join(["# 未完成", "", "任務尚未完成，沒有產出 PR 本文。head：%s" % ctx["head"], *rows, "", "## 關卡"] + gate_lines(gates)) + "\n"


def delivery_json(ctx, report, gates, state):
    tasks = [{k: t.get(k) for k in ("task", "status", "result", "reason", "evidence")} for t in report.get("tasks", [])]
    return {"state": state, "head": ctx["head"], "base": report.get("base_commit"), "gates": gates, "tasks": tasks,
            "skill": {"path": ctx["skill_path"], "version": ctx["skill_version"]}, "generated": datetime.now(timezone.utc).isoformat()}


def pack(args):
    load = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))
    report, plan, gates = load(args.report), load(args.plan), gate_rows(load(args.assessment))
    ctx = {"head": args.head, "ticket": args.ticket, "skill_path": args.skill_path, "skill_version": args.skill_version}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ok = deliverable(report)
    (out / "delivery.json").write_text(json.dumps(delivery_json(ctx, report, gates, "deliverable" if ok else "incomplete"), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    name, text = ("pr-body.md", pr_body(ctx, report, plan, gates)) if ok else ("delivery-status.md", status_text(ctx, report, gates))
    (out / name).write_text(text, encoding="utf-8")
    print("wrote %s and delivery.json (%s)" % (name, "deliverable" if ok else "incomplete"))
    return 0 if ok else 2


def check(args):
    state = json.loads((Path(args.out_dir) / "delivery.json").read_text(encoding="utf-8"))
    if state.get("head") != args.head:
        print("過期：pack head %s, current head %s" % (state.get("head"), args.head))
        return 2
    print("current: pack matches head " + args.head)
    return 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    make = sub.add_parser("pack")
    for flag in ("report", "plan", "assessment", "head", "out", "ticket", "skill-path", "skill-version"):
        make.add_argument("--" + flag, required=True)
    verify = sub.add_parser("check")
    verify.add_argument("out_dir")
    verify.add_argument("--head", required=True)
    args = parser.parse_args(argv[1:])
    try:
        return pack(args) if args.action == "pack" else check(args)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print("unreadable input: %s" % error)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
