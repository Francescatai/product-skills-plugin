#!/usr/bin/env python3
"""Turn TLC (the TLA+ model checker) text output into numbered plain-language steps.

Python 3.9 syntax; standard library only; reads a file or stdin, never the network; report-only.
  tlc_trace_to_steps.py [FILE] [--json]
Reads the whole output of `tlc2.TLC`. Finds the verdict (no error, an invariant or action property that is violated,
a violated temporal property, a deadlock, or another TLC error), the state counts, and the counterexample trace. For every
state after the first it names the action TLC took and which variables changed, so a reader who does not know TLA+ can
follow the shortest path to the violation.
This does not check the model and does not say whether the model is right: a trace is only a trace of the model. Whether
the real code does the same is a separate step.
Exit 0: TLC reported no error. Exit 2: a violation or deadlock with the steps printed. Exit 1: unreadable input or output
that is not recognised as TLC output.
"""
import argparse
import json
import re
import sys
from pathlib import Path

NO_ERROR = re.compile(r"Model checking completed\. No error has been found\.")
INVARIANT = re.compile(r"^Error: Invariant (\S+) is violated\.")
ACTION_PROPERTY = re.compile(r"^Error: Action property (\S+) is violated\.")
TEMPORAL = re.compile(r"^Error: Temporal properties were violated\.")
DEADLOCK = re.compile(r"^Error: Deadlock reached\.")
OTHER_ERROR = re.compile(r"^Error: (.+)$")
STATE = re.compile(r"^State (\d+): <(.*)>\s*$")
BACK_TO = re.compile(r"^Back to state (\d+):")
STUTTER = re.compile(r"^Stuttering")
VARIABLE = re.compile(r"^/\\ (\w+) = (.*)$")
STATS = re.compile(r"(\d+) states generated, (\d+) distinct states found")
ACTION_NAME = re.compile(r"^([A-Za-z_]\w*)\b")


def verdict_of(lines):
    """(kind, name) of the first verdict line; kind is ok, invariant, action_property, temporal, deadlock, error or None."""
    for line in lines:
        if NO_ERROR.search(line):
            return "ok", None
        for kind, pattern in (("invariant", INVARIANT), ("action_property", ACTION_PROPERTY)):
            found = pattern.match(line)
            if found:
                return kind, found.group(1)
        if TEMPORAL.match(line):
            return "temporal", None
        if DEADLOCK.match(line):
            return "deadlock", None
    for line in lines:
        found = OTHER_ERROR.match(line)
        if found and not found.group(1).startswith("The behavior up to this point"):
            return "error", found.group(1).strip()
    return None, None


def states_of(lines):
    """Ordered list of {number, label, action, variables} for the counterexample, plus a note on how it ends."""
    states, current, ending = [], None, None
    for line in lines:
        header = STATE.match(line)
        if header:
            label = header.group(2)
            action = None if label.startswith("Initial") else (ACTION_NAME.match(label) or [None, label])[1]
            current = {"number": int(header.group(1)), "label": label, "action": action, "variables": {}, "last": None}
            states.append(current)
            continue
        back = BACK_TO.match(line)
        if back:
            ending = "回到狀態 %s，從那裡開始無限重複" % back.group(1)
            current = None
            continue
        if STUTTER.match(line):
            ending = "到這裡停住不再前進（無限重複同一個狀態）"
            current = None
            continue
        if current is None:
            continue
        if not line.strip():
            current = None    # TLC separates states with a blank line; whatever follows is not part of this state
            continue
        variable = VARIABLE.match(line)
        if variable:
            current["variables"][variable.group(1)] = variable.group(2)
            current["last"] = variable.group(1)
        elif current["last"] and not line.startswith(("Error", "State", "Back", "Finished", "Progress")):
            current["variables"][current["last"]] += " " + line.strip()
    return states, ending


def steps_of(states):
    """For each state: the action and the variables whose value changed since the previous state."""
    steps, previous = [], {}
    for state in states:
        changes = {k: {"from": previous.get(k), "to": v} for k, v in state["variables"].items() if previous.get(k) != v}
        steps.append({"number": state["number"], "action": state["action"], "changes": changes, "state": dict(state["variables"])})
        previous = state["variables"]
    return steps


def analyse(text):
    lines = text.splitlines()
    kind, name = verdict_of(lines)
    stats = STATS.search(text)
    states, ending = states_of(lines)
    return {"verdict": {"kind": kind, "name": name},
            "states_generated": int(stats.group(1)) if stats else None,
            "distinct_states": int(stats.group(2)) if stats else None,
            "steps": steps_of(states), "ending": ending}


VERDICT_TEXT = {"invariant": "違反不變量 %s", "action_property": "違反動作性質 %s", "temporal": "違反時間性質（活性）",
                "deadlock": "走到無法再前進的狀態（死結）", "error": "TLC 回報錯誤：%s"}


def render(result):
    kind, name = result["verdict"]["kind"], result["verdict"]["name"]
    lines = []
    if kind == "ok":
        lines.append("結果：沒有發現違反。這只代表在模型與界限之內沒有反例，不代表真實程式碼沒有問題。")
    else:
        lines.append("結果：" + VERDICT_TEXT[kind] % ((name,) if "%s" in VERDICT_TEXT[kind] else ()))
    if result["distinct_states"] is not None:
        lines.append("檢查了 %d 個不重複的狀態（共產生 %d 個）。" % (result["distinct_states"], result["states_generated"]))
    steps = result["steps"]
    if steps:
        lines.append("反例共 %d 個狀態，從初始狀態走到違反（TLC 回報的是最短路徑）：" % len(steps))
        for step in steps:
            if step["action"] is None:
                shown = "；".join("%s = %s" % (k, v) for k, v in step["state"].items())
                lines.append("步驟 %d（初始）：%s" % (step["number"], shown))
            else:
                changed = "；".join("%s：%s → %s" % (k, c["from"], c["to"]) for k, c in step["changes"].items()) or "沒有變數改變"
                lines.append("步驟 %d：做 %s。%s" % (step["number"], step["action"], changed))
        if result["ending"]:
            lines.append(result["ending"] + "。")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", nargs="?", help="TLC output; stdin when omitted")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        text = Path(args.file).read_text(encoding="utf-8", errors="replace") if args.file else sys.stdin.read()
    except OSError as problem:
        print("cannot read input: %s" % problem)
        return 1
    result = analyse(text)
    if result["verdict"]["kind"] is None:
        print("input is not recognised as TLC output (no verdict line found)")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else render(result))
    return 0 if result["verdict"]["kind"] == "ok" else 2


if __name__ == "__main__":
    sys.exit(main())
