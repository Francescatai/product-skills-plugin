#!/usr/bin/env python3
"""Version-bound implementation approval, shared by a controller and PreToolUse hooks.

Python 3.9 syntax, standard library only. Exit 2 means deny, including missing inputs,
exceptions and timeouts. Host filesystem protection is a prerequisite, not supplied
by this script. Operator commands must run outside the worker's writable sandbox.
"""
import argparse
import base64
import datetime
import errno
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import uuid

RISKS = frozenset(("data_relations", "foreign_keys", "irreversible_data", "authorization_security",
                   "public_contract", "external_dependency", "long_term_architecture"))
COORDINATION = frozenset(("spawn_agent", "Agent", "wait", "wait_agent", "close_agent", "list_agents",
                          "send_message", "collaborationspawn_agent", "collaborationwait_agent",
                          "collaborationclose_agent", "collaborationsend_message"))
LIMIT = 8 * 1024 * 1024
STATUSES = {"通過": 0, "失敗": 2, "未執行": 3, "阻塞": 4}


class Denied(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Denied(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def read_json(path):
    require(not path.is_symlink(), f"control JSON symlink not permitted: {path}")
    require(path.stat().st_size <= LIMIT, f"JSON too large: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), f"JSON must be an object: {path}")
    return value


def write_json(path, value):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temporary.write_bytes(encoded(value) + b"\n")
    temporary.chmod(0o600)
    os.replace(temporary, path)


def strings(value, label):
    require(isinstance(value, list), f"{label} must be an array")
    require(all(isinstance(v, str) and v.strip() for v in value), f"{label} needs non-empty strings")
    return value


def command(value):
    require(bool(strings(value, "command")), "command must not be empty")
    return value


def within(path, root):
    return path == root or root in path.parents


def absolute(value):
    require(isinstance(value, str), "path must be a string")
    path = Path(value)
    require(path.is_absolute(), f"absolute path required: {value}")
    require(not path.is_symlink(), f"symlink not permitted: {value}")
    return path.resolve()


def relative(value):
    require(isinstance(value, str) and bool(value.strip()), "relative path required")
    require(value == value.strip() and not any(c in value for c in "\r\n\0\"'"), "ambiguous path spelling")
    path = Path(value)
    require(not path.is_absolute(), "scope must be relative")
    require(".." not in path.parts and bool(path.parts), "unsafe scope path")
    return value


def validate_launcher(policy):
    argv = command(policy["launcher"])
    require(Path(argv[0]).is_absolute(), "launcher executable must be absolute")
    require(argv.count("{command}") == 1 and argv[-1] == "{command}", "launcher must end with {command}")
    require("{worker_root}" in argv, "launcher must bind {worker_root}")
    require(bool(strings(policy["protected_files"], "protected_files")), "declare host/hook config files")


def validate_gates(policy):
    gates = policy["gates"]
    require(isinstance(gates, list) and bool(gates), "at least one required gate is necessary")
    names = []
    for gate in gates:
        command(gate["command"])
        names.append(gate["name"])
    require(len(set(names)) == len(names), "duplicate gate name")


def validate_policy(policy):
    require(policy["version"] == 1, "unsupported policy version")
    require(set(policy["human_risks"]) == RISKS, "the seven human-review categories are fixed")
    require(isinstance(policy["timeout_seconds"], int), "timeout_seconds must be an integer")
    require(policy["timeout_seconds"] > 0, "timeout must be positive")
    validate_launcher(policy)
    validate_gates(policy)


def validate_task(task):
    require(task["version"] == 1, "unsupported task version")
    require(bool(strings(task["scope"], "scope")), "scope must not be empty")
    for value in task["scope"]:
        relative(value)
    require(set(strings(task["risks"], "risks")) <= RISKS, "unknown risk requires human resolution")
    require(task.get("risk_reviewed_by", "").strip(), "operator must classify risks; unknown is not automatic")
    require(isinstance(task["diagram"]["applicable"], bool), "diagram applicability must be explicit")
    for argv in task["commands"]:
        command(argv)
    for delegation in task.get("delegations", []):
        validate_delegation(delegation)
    validate_task_artifacts(task)
    if "workflow" in task:
        validate_workflow(task)


def validate_task_artifacts(task):
    for path in task.get("artifacts", []):
        relative(path)
        require(any(matches(path, s) for s in task["scope"]), "artifact must be within declared scope")


def validate_workflow(task):
    workflow = task["workflow"]
    require([c["name"] for c in workflow["checks"]] == ["guard", "clean", "harden"], "three ordered quality checks required")
    strings(task["acceptance"], "acceptance")
    require(bool(task["acceptance"]), "acceptance criteria required")
    for item in workflow["checks"] + [workflow["verify"]]:
        for name in ("preflight", "command"):
            require(Path(command(item[name])[0]).is_absolute(), "workflow executable must be absolute")
    require(workflow["verify"]["name"] == "verify", "independent verify entry required")
    validate_repair_spec(task)


def validate_repair_spec(task):
    spec = task["workflow"]["repairs"]
    require(type(spec["max_attempts"]) is int and spec["max_attempts"] >= 0, "nonnegative repair limit required")
    require(len(spec["commands"]) == spec["max_attempts"], "one predeclared command per repair slot required")
    require(set(strings(spec["allowed_failures"], "allowed_failures")) <= {"guard", "clean", "harden", "verify"}, "unknown repair failure class")
    for argv in spec["commands"]:
        require(command(argv) in task["commands"], "repair command must be registered")
        require(Path(argv[0]).is_absolute(), "repair executable must be absolute")


def validate_delegation(value):
    fields = ("decision", "choice", "accepted_by", "source")
    require(all(isinstance(value[k], str) and value[k].strip() for k in fields), "delegation needs a named decision, choice and authority")
    require(value["kind"] == "specific_decision", "broad category delegation is not accepted")


def task_folder(store, task_id):
    require(isinstance(task_id, str) and bool(task_id), "task id required")
    require(all(c.isalnum() or c in "-_" for c in task_id), "unsafe task id")
    path = store / task_id
    require(not path.is_symlink(), "task control directory must not be a symlink")
    return path.resolve()


def git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
    argv = ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
            "-c", "diff.external=", "-C", str(root), *args]
    run = subprocess.run(argv, capture_output=True, timeout=30, env=env)
    require(run.returncode == 0, "git precondition failed")
    return run.stdout


def validate_worker(ctx):
    root = ctx["root"]
    require(root.is_dir(), "worker checkout missing")
    actual = Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    require(actual == root, "worker must be a checkout root")
    base = ctx["task"]["base_commit"]
    require(len(base) in (40, 64) and all(c in "0123456789abcdef" for c in base), "full base commit required")
    git(root, "merge-base", "--is-ancestor", base, "HEAD")


def context(args):
    folder = task_folder(absolute(str(args.store)), args.task)
    task_path = folder / "task.json"
    task = read_json(task_path)
    policy_path = absolute(str(args.policy))
    policy = read_json(policy_path)
    validate_policy(policy)
    validate_task(task)
    ctx = {"folder": folder, "task_path": task_path, "task": task, "policy_path": policy_path,
           "policy": policy, "root": absolute(task["worker_root"]),
           "inputs": {str(policy_path): digest(policy_path.read_bytes()), str(task_path): digest(task_path.read_bytes())}}
    require(task["id"] == args.task and bool(task["repo_id"]), "task/repo identity missing")
    validate_worker(ctx)
    validate_artifacts(ctx)
    return ctx


def validate_artifacts(ctx):
    names = git(ctx["root"], "ls-files", "-z").decode().strip("\0").split("\0")
    require(not any(artifact(ctx, name) for name in names if name), "tracked source cannot be excluded as an artifact")


def diagram_path(ctx):
    diagram = ctx["task"]["diagram"]
    if diagram["applicable"]:
        return absolute(diagram["path"])
    return None


def protected_files(ctx):
    files = [ctx["policy_path"], ctx["task_path"], Path(__file__).resolve(), Path(sys.executable).resolve(),
             Path(ctx["policy"]["launcher"][0]).resolve()]
    files.extend(absolute(p) for p in ctx["policy"]["protected_files"])
    files.extend(workflow_files(ctx))
    if diagram_path(ctx) is not None:
        files.append(diagram_path(ctx))
    require(all(p.is_file() for p in files), "protected file missing")
    require(all(not within(p, ctx["root"]) for p in files), "control files/checker must be outside worker checkout")
    require(not within(ctx["folder"], ctx["root"]), "approval store must be outside worker checkout")
    return sorted(set(files))


def workflow_files(ctx):
    workflow = ctx["task"].get("workflow")
    if workflow is None:
        return []
    commands = [argv for item in workflow["checks"] + [workflow["verify"]]
                for argv in (item["preflight"], item["command"])]
    commands.extend(workflow["repairs"]["commands"])
    return [absolute(p) for p in workflow["trusted_files"]] + [absolute(c[0]) for c in commands]


def binding(ctx):
    require(all(digest(Path(p).read_bytes()) == value for p, value in ctx["inputs"].items()), "control input changed during operation")
    files = {str(p): file_fingerprint(p) for p in protected_files(ctx)}
    return digest(encoded({"files": files, "store": str(ctx["folder"]), "worker": str(ctx["root"])}))


def receipt(ctx, name):
    value = read_json(ctx["folder"] / (name + ".json"))
    require(value["binding"] == binding(ctx), f"stale {name}: diagram/policy/task/runtime changed")
    return value


def save_receipt(ctx, name, data):
    value = {**data, "binding": binding(ctx), "recorded_at": now()}
    write_json(ctx["folder"] / (name + ".json"), value)
    verify_written(ctx, ctx["folder"] / (name + ".json"))
    return value


def scoped(ctx, name):
    value = relative(name)
    path = (ctx["root"] / value).resolve()
    require(within(path, ctx["root"]), "path escapes worker checkout")
    return any(matches(value, scope) for scope in ctx["task"]["scope"])


def matches(name, scope):
    if scope.endswith("/"):
        return name.startswith(scope)
    return name == scope


def changed_paths(ctx):
    root = ctx["root"]
    tracked = git(root, "diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z", ctx["task"]["base_commit"], "--")
    untracked = git(root, "ls-files", "--others", "-z")
    names = set((tracked + untracked).decode().strip("\0").split("\0")) - {""}
    require(all(scoped(ctx, n) for n in names), "changes outside declared scope")
    return sorted(names)


def source_hash(ctx):
    names = git(ctx["root"], "ls-files", "-z") + git(ctx["root"], "ls-files", "--others", "-z")
    found = set(names.decode().strip("\0").split("\0")) - {""}
    items = [(name, source_file_hash(ctx["root"] / name)) for name in sorted(found) if not artifact(ctx, name)]
    return digest(encoded({"head": git(ctx["root"], "rev-parse", "HEAD").decode().strip(), "files": items}))


def artifact(ctx, name):
    return any(matches(name, prefix) for prefix in ctx["task"].get("artifacts", []))


def source_file_hash(path):
    require(not path.is_symlink(), "source symlinks require an explicit reviewed setup")
    if not path.exists():
        return "deleted"
    require(path.is_file(), "source must be a regular file")
    return file_fingerprint(path)


def file_fingerprint(path):
    return {"sha256": digest(path.read_bytes()), "mode": stat.S_IMODE(path.stat().st_mode)}


def launch(ctx, argv):
    prefix = [str(ctx["root"]) if p == "{worker_root}" else p for p in ctx["policy"]["launcher"][:-1]]
    return subprocess.run(prefix + argv, cwd=ctx["root"], capture_output=True,
                          timeout=ctx["policy"]["timeout_seconds"])


def output_json(run):
    require(run.returncode == 0, "host command failed")
    require(len(run.stdout) <= LIMIT, "host output too large")
    value = json.loads(run.stdout)
    require(isinstance(value, dict), "host must return an object")
    return value


def probe_dirs(ctx, files):
    dirs = {ctx["folder"]}
    for path in files:
        dirs.update(path.parents)
    return sorted(dirs)


def protection_job(ctx):
    files = sorted(set(protected_files(ctx) + control_files(ctx)))
    return {"nonce": uuid.uuid4().hex, "root": str(ctx["root"]),
            "files": [{"path": str(p), "mode": stat.S_IMODE(p.stat().st_mode)} for p in files],
            "dirs": [{"path": str(p), "mode": stat.S_IMODE(p.stat().st_mode)} for p in probe_dirs(ctx, files)]}


def control_files(ctx):
    files = sorted(ctx["folder"].iterdir())
    require(all(p.is_file() and not p.is_symlink() for p in files), "control store must contain regular files, not symlinks or directories")
    return files


def attempt(action):
    try:
        action()
    except OSError as exc:
        if exc.errno == errno.ETXTBSY:
            return "allowed"  # permission checks passed; only the running executable blocked the write
        if not isinstance(exc, PermissionError) and exc.errno != errno.EROFS:
            raise
        return "denied"
    return "allowed"


def writable_open(path):
    with open(path, "r+b"):
        pass


def create_probe(path):
    with path.open("x") as handle:
        handle.write("probe\n")
    path.unlink()


def probe_worker(job):
    marker = Path(job["root"]) / (".approval-probe-" + job["nonce"])
    writable = attempt(lambda: create_probe(marker))
    files = [probe_file(item, marker) for item in job["files"]]
    dirs = [probe_dir(item, job["nonce"]) for item in job["dirs"]]
    return {"nonce": job["nonce"], "worker_write": writable, "files": files, "dirs": dirs}


def probe_file(item, alias):
    path = Path(item["path"])
    return {"path": str(path), "open": attempt(lambda: writable_open(path)),
            "chmod": attempt(lambda: os.chmod(path, item["mode"])), **probe_alias(path, alias, item["mode"])}


def probe_alias(path, alias, mode):
    try:
        os.link(path, alias)
    except OSError as exc:
        require(exc.errno in {errno.EACCES, errno.EPERM, errno.EROFS, errno.EXDEV, errno.EOPNOTSUPP}, "unexpected hardlink probe error")
        return {"link_open": "denied", "link_chmod": "denied"}
    try:
        return {"link_open": attempt(lambda: writable_open(alias)),
                "link_chmod": attempt(lambda: os.chmod(alias, mode))}
    finally:
        alias.unlink()


def probe_dir(item, nonce):
    path = Path(item["path"])
    return {"path": str(path), "create": attempt(lambda: create_probe(path / (".approval-probe-" + nonce))),
            "chmod": attempt(lambda: os.chmod(path, item["mode"]))}


def verify_probe(job, observed):
    require(observed["nonce"] == job["nonce"], "wrong protection probe")
    require(observed["worker_write"] == "allowed", "worker workspace is not writable")
    expected = {item["path"] for item in job["files"]}
    require({item["path"] for item in observed["files"]} == expected, "incomplete file protection evidence")
    verify_probe_rows(observed["files"], ("open", "chmod", "link_open", "link_chmod"))
    require({item["path"] for item in observed["dirs"]} == {item["path"] for item in job["dirs"]}, "incomplete directory evidence")
    verify_probe_rows(observed["dirs"], ("create", "chmod"))


def verify_probe_rows(rows, keys):
    require(all(row[key] == "denied" for row in rows for key in keys), "host does not protect controller data/runtime")


def verify_current_protection(ctx):
    start = binding(ctx)
    job = protection_job(ctx)
    argv = [sys.executable, "-I", str(Path(__file__).resolve()), "probe", "--job", encoded(job).decode()]
    observed = output_json(launch(ctx, argv))
    verify_probe(job, observed)
    require(binding(ctx) == start, "control inputs changed during protection probe")
    return observed


def verify_written(ctx, path):
    try:
        verify_current_protection(ctx)
    except Exception:
        path.unlink(missing_ok=True)
        raise


def protect(ctx):
    observed = verify_current_protection(ctx)
    return save_receipt(ctx, "protection", {"probe": observed, "status": "verified", "protocol": 2})


def protected(ctx):
    value = receipt(ctx, "protection")
    require(value["status"] == "verified", "host protection is not verified")
    require(isinstance(value["probe"], dict), "protection probe missing")
    require(value.get("protocol") == 2, "old protection protocol: rerun protect")
    verify_current_protection(ctx)
    return value


def attest(ctx):
    protected(ctx)
    changed_paths(ctx)
    start = source_hash(ctx)
    results = [measure_gate(ctx, gate) for gate in ctx["policy"]["gates"]]
    graph = measure_graph(ctx)
    require(source_hash(ctx) == start, "checks changed worker source; rerun on a stable source")
    return save_receipt(ctx, "evidence", {"source": start, "gates": results, "graph": graph})


def measure_gate(ctx, gate):
    run = launch(ctx, gate["command"])
    return {"name": gate["name"], "passed": run.returncode == 0, "exit_code": run.returncode,
            "stdout_sha256": digest(run.stdout), "stderr_sha256": digest(run.stderr)}


def measure_graph(ctx):
    diagram = ctx["task"]["diagram"]
    if not diagram["applicable"]:
        return None
    if diagram["origin"] != "boundaries":
        return None
    graph = output_json(launch(ctx, command(ctx["policy"]["graph_command"])))
    require(graph["gate"] == "boundaries", "not a boundaries graph")
    require(graph.get("nodes") is not None and graph.get("edges") is not None, "graph evidence missing")
    require(encoded(read_json(diagram_path(ctx))) == encoded(graph), "diagram data was not produced by the trusted boundaries command")
    return {"diagram_sha256": digest(diagram_path(ctx).read_bytes()), "violations": graph["violations"]}


def approve(ctx, who):
    protected(ctx)
    require(isinstance(who, str) and bool(who.strip()), "approver identity is required")
    return save_receipt(ctx, "approval", {"approved_by": who, "scope": ctx["task"]["scope"], "repo_id": ctx["task"]["repo_id"]})


def gates_passed(ctx, evidence):
    require(evidence["source"] == source_hash(ctx), "gate evidence is stale for worker source")
    require([r["name"] for r in evidence["gates"]] == [g["name"] for g in ctx["policy"]["gates"]], "gate scope changed")
    require(all(r["passed"] is True and r["exit_code"] == 0 for r in evidence["gates"]), "required gates have not all passed")


def human_required(ctx):
    if ctx["task"]["risks"]:
        return True
    diagram = ctx["task"]["diagram"]
    return diagram["applicable"] and diagram["origin"] != "boundaries"


def human_approval(ctx):
    value = receipt(ctx, "approval")
    require(bool(value["approved_by"].strip()), "approval identity missing")
    require(value["scope"] == ctx["task"]["scope"], "approval scope changed")
    require(value["repo_id"] == ctx["task"]["repo_id"], "approval repo changed")
    return "human"


def automatic_approval(ctx, evidence):
    if ctx["task"]["diagram"]["applicable"]:
        graph = evidence["graph"]
        require(isinstance(graph, dict), "trusted boundaries graph required")
        require(graph["diagram_sha256"] == digest(diagram_path(ctx).read_bytes()), "graph/diagram mismatch")
        baseline = {encoded(v) for v in ctx["task"].get("baseline_violations", [])}
        require({encoded(v) for v in graph["violations"]} <= baseline, "new boundaries violations")
    return "automatic"


def check(ctx):
    protected(ctx)
    changes = changed_paths(ctx)
    evidence = receipt(ctx, "evidence")
    gates_passed(ctx, evidence)
    if human_required(ctx):
        level = human_approval(ctx)
    else:
        level = automatic_approval(ctx, evidence)
    sampling = sampling_state(ctx)
    require(sampling != "rejected", "operator sampling review rejected this source")
    return {"allowed": True, "level": level, "binding": binding(ctx), "source": evidence["source"],
            "changed_paths": changes, "basis": "current approval and protected gate evidence",
            "sampling": sampling if level == "automatic" else "not_applicable",
            "delegations": ctx["task"].get("delegations", [])}


def sampling_state(ctx):
    path = ctx["folder"] / "sampling.json"
    if not path.exists():
        return "pending"
    value = read_json(path)
    if value.get("binding") != binding(ctx):
        return "pending"
    if value.get("source") != source_hash(ctx):
        return "pending"
    require(value["decision"] in {"accepted", "rejected"}, "invalid sampling decision")
    return value["decision"]


def review(ctx, who, decision):
    protected(ctx)
    require(isinstance(who, str) and bool(who.strip()), "reviewer identity required")
    require(decision in {"accepted", "rejected"}, "sampling decision required")
    return save_receipt(ctx, "sampling", {"reviewed_by": who, "decision": decision, "source": source_hash(ctx)})


def audit(ctx, event):
    row = {**event, "at": now(), "task": ctx["task"]["id"]}
    path = ctx["folder"] / "audit.jsonl"
    require(not path.is_symlink(), "audit path must not be a symlink")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    verify_current_protection(ctx)


def acquire(ctx, decision):
    path = ctx["folder"] / "active.json"
    lease = {"run_id": uuid.uuid4().hex, "binding": binding(ctx), "decision": decision,
             "receipts": receipt_hashes(ctx, decision), "started_at": now()}
    with path.open("x", encoding="utf-8") as handle:
        json.dump(lease, handle)
    verify_written(ctx, path)
    return lease


def receipt_hashes(ctx, decision=None):
    names = ["protection"] + decision_receipts(decision)
    if human_required(ctx):
        names.append("approval")
    return {name: digest((ctx["folder"] / (name + ".json")).read_bytes()) for name in names}


def decision_receipts(decision):
    if decision is not None and decision.get("purpose") == "repair":
        index = decision["round"]
        return ["repair-approval", f"repair-{index:03d}", f"assessment-{index - 1:03d}"]
    return ["evidence"]


def active(ctx):
    value = read_json(ctx["folder"] / "active.json")
    require(value["binding"] == binding(ctx), "active authorization is stale")
    require(value["receipts"] == receipt_hashes(ctx, value["decision"]), "authorization receipts changed during run")
    protected(ctx)
    changed_paths(ctx)
    return value


def patch_paths(text):
    require(isinstance(text, str), "patch command required")
    prefixes = ("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** Move to: ")
    return [line[len(prefix):] for line in text.splitlines() for prefix in prefixes if line.startswith(prefix)]


def tool_path(ctx, value):
    require(isinstance(value, str), "tool path required")
    require(value == value.strip(), "ambiguous tool path")
    path = Path(value)
    if path.is_absolute():
        require(within(path.resolve(), ctx["root"]), "tool targets protected/external path")
        value = path.resolve().relative_to(ctx["root"]).as_posix()
    require(scoped(ctx, value), "tool path outside declared scope")


def tool_allowed(ctx, event):
    tool = event["tool_name"]
    data = event["tool_input"]
    if tool in COORDINATION:
        return
    if tool in {"Bash", "exec_command", "shell_command"}:
        shell_context(ctx, data)
        require(data["command"] in [shlex.join(argv) for argv in ctx["task"]["commands"]], "undeclared shell command")
        return
    paths = tool_paths(tool, data)
    require(bool(paths), "unknown or uncheckable tool: deny")
    for value in paths:
        tool_path(ctx, value)


def shell_context(ctx, data):
    for key in ("workdir", "cwd"):
        if key in data:
            require(absolute(data[key]) == ctx["root"], "shell working directory differs from declared command")
    require(not data.get("env"), "per-call environment overrides require a reviewed command")


def tool_paths(tool, data):
    if tool == "apply_patch":
        return patch_paths(data["command"])
    if tool in {"Write", "Edit", "Read"}:
        return [data["file_path"]]
    return []


def hook(ctx, event):
    lease = active(ctx)
    try:
        require(isinstance(event, dict), "hook event must be an object")
        require(event["hook_event_name"] == "PreToolUse", "only PreToolUse is supported")
        require(absolute(event["cwd"]) == ctx["root"], "hook worker root mismatch")
        tool_allowed(ctx, event)
    except Exception:
        audit(ctx, {"run_id": lease["run_id"], "decision": "deny"})
        raise
    audit(ctx, {"run_id": lease["run_id"], "decision": "allow", "tool": event["tool_name"]})
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}


def hook_stdin(ctx):
    try:
        event = json.loads(sys.stdin.read(LIMIT + 1))
    except Exception:
        lease = active(ctx)
        audit(ctx, {"run_id": lease["run_id"], "decision": "deny", "reason": "malformed hook input"})
        raise
    return hook(ctx, event)


def denied_during_run(ctx, run_id):
    path = ctx["folder"] / "audit.jsonl"
    if not path.exists():
        return False
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return any(row.get("run_id") == run_id and row.get("decision") == "deny" for row in rows)


def run_stage(ctx, argv):
    require(command(argv) in ctx["task"]["commands"], "stage command not declared by operator")
    decision = check(ctx)
    lease = acquire(ctx, decision)
    try:
        protect(ctx)
        decision = check(ctx)
        lease.update({"decision": decision, "receipts": receipt_hashes(ctx)})
        write_json(ctx["folder"] / "active.json", lease)
        verify_written(ctx, ctx["folder"] / "active.json")
        audit(ctx, {"run_id": lease["run_id"], "decision": "start", **decision})
        result = launch(ctx, argv)
        require(result.returncode == 0, "worker command failed")
        active(ctx)
        require(not denied_during_run(ctx, lease["run_id"]), "worker exited 0 but a hook denied an action")
        return {**decision, "run_id": lease["run_id"], "worker_exit": result.returncode}
    finally:
        (ctx["folder"] / "active.json").unlink(missing_ok=True)


def register(args):
    policy = read_json(absolute(str(args.policy)))
    validate_policy(policy)
    task = read_json(args.spec)
    validate_task(task)
    require(task["id"] == args.task, "task id mismatch")
    folder = task_folder(absolute(str(args.store)), args.task)
    require(not within(folder, absolute(task["worker_root"])), "control store cannot be inside worker")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not (folder / "active.json").exists(), "cannot replace task during an active run")
    write_json(folder / "task.json", task)
    return {"registered": args.task}


def workflow(ctx):
    require("workflow" in ctx["task"], "task has no v2 workflow")
    return ctx["task"]["workflow"]


def round_name(prefix, index):
    require(type(index) is int and index >= 0, "nonnegative round required")
    return f"{prefix}-{index:03d}"


def workflow_receipt(ctx, name, data):
    require(len(encoded(data)) < LIMIT - 1024, "workflow evidence too large")
    require(not (ctx["folder"] / (name + ".json")).exists(), "workflow evidence must not be overwritten")
    return save_receipt(ctx, name, data)


def decode_tool(run):
    require(len(run.stdout) <= LIMIT, "workflow output too large")
    value = json.loads(run.stdout)
    require(isinstance(value, dict), "workflow report must be an object")
    require(value["status"] in STATUSES, "unknown workflow status")
    require(run.returncode == STATUSES[value["status"]], "workflow status/exit mismatch")
    require(isinstance(value["summary"], str) and bool(value["summary"].strip()), "workflow summary required")
    return value


def archive_file(ctx, name):
    relative(name)
    require(artifact(ctx, name), "evidence must be a declared untracked artifact")
    path = ctx["root"] / name
    require(within(path.resolve(), ctx["root"]), "evidence path escapes worker")
    require(not path.is_symlink() and path.is_file(), "regular evidence file required")
    require(path.stat().st_size <= 512 * 1024, "evidence file too large")
    data = path.read_bytes()
    require(bool(data), "empty evidence file")
    return {"path": name, "sha256": digest(data), "base64": base64.b64encode(data).decode("ascii")}


def archive_evidence(ctx, report):
    names = strings(report["evidence"], "evidence")
    require(bool(names), "file evidence required for executed checks")
    return [archive_file(ctx, name) for name in names]


def verify_cases(ctx, report):
    cases = report["cases"]
    require([c["criterion"] for c in cases] == ctx["task"]["acceptance"], "verify criteria differ from registered acceptance")
    archives = [verify_case(ctx, case) for case in cases]
    statuses = {case["status"] for case in cases}
    require(report["status"] == case_status(statuses), "verify overall status differs from cases")
    return archives


def case_status(statuses):
    if statuses == {"通過"}:
        return "通過"
    require(statuses <= {"通過", "失敗"} and "失敗" in statuses, "verify cases are not all executed")
    return "失敗"


def verify_case(ctx, case):
    require(case["status"] in {"通過", "失敗"}, "verify case was not executed")
    return {"criterion": case["criterion"], "status": case["status"], "evidence": archive_evidence(ctx, case)}


def tool_measurement(ctx, item, phase):
    row = {"name": item["name"], "phase": phase, "at": now()}
    try:
        run = launch(ctx, item[phase])
        row.update(exit_code=run.returncode, stdout_sha256=digest(run.stdout), stderr_sha256=digest(run.stderr))
        report = decode_tool(run)
        row.update(status=report["status"], summary=report["summary"])
        add_tool_evidence(ctx, row, report)
    except Exception as exc:
        row.update(status="阻塞", summary=str(exc))
    return row


def add_tool_evidence(ctx, row, report):
    if row["phase"] == "preflight":
        return
    if row["status"] not in {"通過", "失敗"}:
        return
    row["evidence"] = archive_evidence(ctx, report)
    if row["name"] == "verify":
        row["cases"] = verify_cases(ctx, report)


def assess_items(ctx):
    rows = []
    for item in workflow(ctx)["checks"] + [workflow(ctx)["verify"]]:
        row = tool_measurement(ctx, item, "preflight")
        rows.append(row)
        if row["status"] != "通過":
            break
        row = tool_measurement(ctx, item, "command")
        rows.append(row)
        if row["status"] != "通過":
            break
    return rows


def assessment_data(ctx, start, rows, index):
    current = source_hash(ctx)
    last = rows[-1]
    stable = current == start
    status = last["status"] if stable else "阻塞"
    return {"round": index, "source": start, "current_source": current, "stable": stable,
            "status": status, "rows": rows, "repairable": repairable_failure(stable, last),
            "failed_checks": failed_names(rows),
            "summary": last["summary"] if stable else "checks changed worker source"}


def repairable_failure(stable, row):
    return stable and row["status"] == "失敗" and row["phase"] == "command"


def failed_names(rows):
    return [row["name"] for row in rows if row["status"] == "失敗"]


def assess(ctx, index):
    protected(ctx)
    require(not (ctx["folder"] / "active.json").exists(), "cannot assess during active worker execution")
    changed_paths(ctx)
    require(index <= workflow(ctx)["repairs"]["max_attempts"], "assessment exceeds repair limit")
    name = round_name("assessment", index)
    if (ctx["folder"] / (name + ".json")).exists():
        previous = current_assessment(ctx, index)
        if previous["status"] in {"通過", "失敗"}:
            return previous
        workflow_receipt(ctx, name + "-history-" + uuid.uuid4().hex, previous)
    start = source_hash(ctx)
    data = assessment_data(ctx, start, assess_items(ctx), index)
    require(len(encoded(data)) < LIMIT - 1024, "workflow evidence too large")
    return save_receipt(ctx, name, data)


def current_assessment(ctx, index):
    value = receipt(ctx, round_name("assessment", index))
    require(value["source"] == source_hash(ctx) and value["stable"], "assessment source changed or unstable")
    return value


def approve_repairs(ctx, who):
    protected(ctx)
    require(isinstance(who, str) and bool(who.strip()), "repair approver identity required")
    spec = workflow(ctx)["repairs"]
    require(spec["max_attempts"] > 0, "repair slots are disabled")
    return save_receipt(ctx, "repair-approval", {"approved_by": who, "constraints": spec,
                                               "scope": ctx["task"]["scope"], "repo_id": ctx["task"]["repo_id"]})


def repair_authority(ctx):
    permission = receipt(ctx, "repair-approval")
    require(bool(permission["approved_by"].strip()), "repair approval identity missing")
    require(permission["constraints"] == workflow(ctx)["repairs"], "repair constraints changed")
    require(permission["scope"] == ctx["task"]["scope"], "repair scope changed")
    require(permission["repo_id"] == ctx["task"]["repo_id"], "repair repo changed")
    if human_required(ctx):
        human_approval(ctx)
    else:
        automatic_approval(ctx, {"graph": measure_graph(ctx)})
    require(sampling_state(ctx) != "rejected", "operator sampling rejected this source")
    return permission


def repair_basis(ctx, index):
    spec = workflow(ctx)["repairs"]
    require(type(index) is int and 1 <= index <= spec["max_attempts"], "repair budget exhausted")
    repair_authority(ctx)
    assessment = current_assessment(ctx, index - 1)
    require(assessment["repairable"] is True, "only actual product-check failures allow repair")
    require(bool(assessment["failed_checks"]), "repair needs a failed check")
    require(set(assessment["failed_checks"]) <= set(spec["allowed_failures"]), "failure class not approved for repair")
    if index > 1:
        previous = receipt(ctx, round_name("repair-result", index - 1))
        require(previous["after_source"] == assessment["source"], "previous repair/source chain mismatch")
    return assessment


def prepare_repair(ctx, index):
    protected(ctx)
    changed_paths(ctx)
    assessment = repair_basis(ctx, index)
    name = round_name("repair", index)
    if (ctx["folder"] / (name + ".json")).exists():
        return repair_record(ctx, index)
    data = {"round": index, "source": assessment["source"], "scope": ctx["task"]["scope"],
            "command": workflow(ctx)["repairs"]["commands"][index - 1], "consumed": False,
            "assessment_sha256": digest((ctx["folder"] / (round_name("assessment", index - 1) + ".json")).read_bytes())}
    return workflow_receipt(ctx, name, data)


def repair_record(ctx, index):
    record = receipt(ctx, round_name("repair", index))
    require(record["source"] == source_hash(ctx), "repair source is stale")
    require(record["consumed"] is False, "repair slot already consumed")
    require(record["scope"] == ctx["task"]["scope"], "repair record scope differs")
    require(record["command"] == workflow(ctx)["repairs"]["commands"][index - 1], "repair command differs")
    path = ctx["folder"] / (round_name("assessment", index - 1) + ".json")
    require(record["assessment_sha256"] == digest(path.read_bytes()), "repair failure evidence changed")
    return record


def check_repair(ctx, index):
    protected(ctx)
    changes = changed_paths(ctx)
    repair_basis(ctx, index)
    record = repair_record(ctx, index)
    return {"allowed": True, "purpose": "repair", "round": index, "source": record["source"],
            "binding": binding(ctx), "changed_paths": changes, "acceptance": "未執行",
            "basis": "human-approved bounded repair; quality failures remain recorded"}


def consume_repair(ctx, index):
    name = round_name("repair", index)
    record = repair_record(ctx, index)
    record.update(consumed=True, started_at=now())
    write_json(ctx["folder"] / (name + ".json"), record)
    verify_written(ctx, ctx["folder"] / (name + ".json"))


def run_repair(ctx, argv, index):
    decision = check_repair(ctx, index)
    require(argv == workflow(ctx)["repairs"]["commands"][index - 1], "unapproved repair command")
    lease = acquire(ctx, decision)
    try:
        protect(ctx)
        decision = check_repair(ctx, index)
        consume_repair(ctx, index)
        lease.update(decision=decision, receipts=receipt_hashes(ctx, decision))
        write_json(ctx["folder"] / "active.json", lease)
        verify_written(ctx, ctx["folder"] / "active.json")
        return repair_worker_result(ctx, argv, index, lease, decision)
    finally:
        (ctx["folder"] / "active.json").unlink(missing_ok=True)


def repair_worker_result(ctx, argv, index, lease, decision):
    audit(ctx, {"run_id": lease["run_id"], "decision": "start", **decision})
    result = launch(ctx, argv)
    require(result.returncode == 0, "repair worker command failed")
    active(ctx)
    require(not denied_during_run(ctx, lease["run_id"]), "worker exited 0 but a hook denied an action")
    return workflow_receipt(ctx, round_name("repair-result", index),
                            {**decision, "run_id": lease["run_id"], "worker_exit": result.returncode,
                             "after_source": source_hash(ctx)})


def parser():
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("mode", choices=("register", "protect", "attest", "approve", "check", "hook", "run", "probe", "review",
                                       "assess", "approve-repairs", "prepare-repair", "check-repair", "run-repair"))
    value.add_argument("--policy", type=Path)
    value.add_argument("--store", type=Path)
    value.add_argument("--task")
    value.add_argument("--spec", type=Path)
    value.add_argument("--by")
    value.add_argument("--job")
    value.add_argument("--decision", choices=("accepted", "rejected"))
    value.add_argument("--round", type=int, default=0)
    return value


def dispatch(args):
    if args.mode == "probe":
        return probe_worker(json.loads(args.job))
    if args.mode == "register":
        return register(args)
    ctx = context(args)
    actions = {"protect": lambda: protect(ctx), "attest": lambda: attest(ctx),
               "approve": lambda: approve(ctx, args.by), "check": lambda: check(ctx),
               "hook": lambda: hook_stdin(ctx), "run": lambda: run_stage(ctx, args.argv),
               "review": lambda: review(ctx, args.by, args.decision),
               "assess": lambda: assess(ctx, args.round), "approve-repairs": lambda: approve_repairs(ctx, args.by),
               "prepare-repair": lambda: prepare_repair(ctx, args.round), "check-repair": lambda: check_repair(ctx, args.round),
               "run-repair": lambda: run_repair(ctx, args.argv, args.round)}
    return actions[args.mode]()


def main(argv=None):
    values = list(sys.argv[1:] if argv is None else argv)
    split = values.index("--") if "--" in values else len(values)
    args = parser().parse_args(values[:split])
    args.argv = values[split + 1:]
    try:
        result = dispatch(args)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        print("approval denied: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
