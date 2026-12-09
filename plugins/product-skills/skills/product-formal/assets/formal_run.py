#!/usr/bin/env python3
"""Run TLC (TLA+) or Lean inside a locally built container with the network switched off.

Python 3.9 syntax; standard library only. It never installs anything on its own and never downloads while checking.
  formal_run.py plan {tla,lean} [--manifest FILE]
  formal_run.py build {tla,lean} --yes-download [--manifest FILE] [--dockerfile FILE] [--docker BIN]
  formal_run.py tla --root DIR --spec FILE [--cfg FILE] [--image NAME] [--workers N] [--timeout SEC] [--check-deadlock] [--json]
  formal_run.py lean --root DIR --file FILE [--image NAME] [--timeout SEC] [--json]
`plan` prints what a build would download (name, source, size, sha256) and the image names, from the manifest; it runs nothing.
`build` is the only step that downloads. It refuses unless --yes-download is given, and the caller passes that flag only after the
user has agreed to the plan. `tla` and `lean` run with `--network none`, mount --root read-only, and write TLC's working files
inside the container, so the project is never changed. An image that is not built stops the run with the plan; it is never built here.
Verdicts: no_error (TLC found no violation inside the model and bounds), violation (with the shortest path as numbered steps),
proved, unproven (Lean finished but the file uses `sorry`, which is not a proof), failed (Lean reported an error), tool_error.
Exit 0: no_error or proved. Exit 2: violation, unproven or failed. Exit 1: tool error. Exit 3: image not built. Exit 4: docker not
found. Exit 5: timeout. Exit 6: build refused because --yes-download was not given.
"""
import argparse
import json
import platform
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tlc_trace_to_steps as trace  # noqa: E402

HERE = Path(__file__).resolve().parent
DEFAULT_MANIFEST = HERE / "formal-toolchain.json"
DEFAULT_DOCKERFILE = HERE / "formal.dockerfile"
TLC = ["java", "-XX:+UseParallelGC", "-cp", "/opt/tla/tla2tools.jar", "tlc2.TLC", "-nowarning", "-metadir", "/tmp/tlc-states"]
OUTPUT_TAIL = 40


def load_manifest(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data.get("targets"), dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def target_of(manifest, name):
    return (manifest or {}).get("targets", {}).get(name)


def machine_arch():
    """arm64 or amd64 for this machine; the build downloads only the file for the architecture it runs on."""
    return {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(platform.machine().lower(), platform.machine().lower())


def plan_text(name, entry):
    arch = machine_arch()
    lines = ["目標 %s：映像 %s，約 %s MB（這台機器的架構是 %s，只列會下載的）。" % (name, entry.get("image", "?"), entry.get("approx_total_mb", "?"), arch),
             "建置時會從網路下載下面的東西；建好之後所有檢查都用 --network none 離線跑："]
    for item in [d for d in entry.get("downloads", []) if d.get("arch") in (None, arch)]:
        size = item.get("size_bytes")
        lines.append("- %s：%s，%s，sha256 %s" % (item.get("name", "?"), item.get("url", "?"),
                                             ("%.1f MB" % (size / 1e6)) if isinstance(size, (int, float)) else "大小未知",
                                             item.get("sha256", "未固定")))
    lines.append("需要使用者同意後，才用 build %s --yes-download 建置。" % name)
    return "\n".join(lines)


def run(cmd, timeout=None):
    """(returncode, combined output, timed_out)."""
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return done.returncode, (done.stdout or "") + (done.stderr or ""), False
    except subprocess.TimeoutExpired as problem:
        text = problem.stdout.decode("utf-8", "replace") if isinstance(problem.stdout, bytes) else (problem.stdout or "")
        return 124, text, True


def image_exists(docker, image):
    code, _, _ = run([docker, "image", "inspect", image])
    return code == 0


def inside(root, name):
    """The file as a path relative to root, or None when it escapes root or does not exist."""
    path = (root / name).resolve()
    try:
        relative = path.relative_to(root.resolve())
    except ValueError:
        return None
    return str(relative) if path.is_file() else None


def container_command(docker, image, root, inner, name):
    return [docker, "run", "--rm", "--network", "none", "--name", name, "-v", "%s:/work:ro" % root, "-w", "/work", image] + inner


def image_for(args, target):
    """--image if given, else the image the manifest names for this target, else a `latest` tag."""
    entry = target_of(load_manifest(args.manifest), target)
    return args.image or (entry or {}).get("image") or "product-formal-%s:latest" % target


def execute(args, target, image, inner):
    """Run `inner` in the container; (verdict dict, output) or an exit code for the caller to return."""
    docker = shutil.which(args.docker) or (args.docker if Path(args.docker).is_file() else None)
    if docker is None:
        return None, "docker not found: %s" % args.docker, 4
    if not image_exists(docker, image):
        manifest = target_of(load_manifest(args.manifest), target)
        hint = plan_text(target, manifest) if manifest else "no manifest at %s" % args.manifest
        return None, "image %s is not built. Nothing was downloaded.\n%s" % (image, hint), 3
    name = "formal-%s" % uuid.uuid4().hex[:8]
    code, output, timed_out = run(container_command(docker, image, Path(args.root).resolve(), inner, name), args.timeout)
    if timed_out:
        run([docker, "kill", name])
        return None, "timed out after %s seconds" % args.timeout, 5
    return (code, output), output, None


def summarise_tla(output):
    result = trace.analyse(output)
    kind = result["verdict"]["kind"]
    if kind == "ok":
        status, exit_code = "no_error", 0
    elif kind in ("invariant", "action_property", "temporal", "deadlock"):
        status, exit_code = "violation", 2
    else:
        status, exit_code = "tool_error", 1
    return status, exit_code, result


def finish(args, report, exit_code):
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(report.get("text") or report["status"])
    return exit_code


def command_tla(args):
    root = Path(args.root)
    spec, cfg = inside(root, args.spec), (inside(root, args.cfg) if args.cfg else "")
    if spec is None or cfg is None:
        return finish(args, {"status": "tool_error", "text": "spec or cfg is missing or outside --root"}, 1)
    inner = TLC + ["-workers", str(args.workers)] + ([] if args.check_deadlock else ["-deadlock"]) + (["-config", cfg] if cfg else []) + [spec]
    image = image_for(args, "tla")
    ran, output, failure = execute(args, "tla", image, inner)
    if ran is None:
        status = {3: "image_missing", 4: "docker_missing", 5: "timeout"}[failure]
        return finish(args, {"target": "tla", "status": status, "text": output}, failure)
    status, exit_code, result = summarise_tla(output)
    text = trace.render(result) if status != "tool_error" else "TLC 沒有給出可辨識的結果。輸出最後幾行：\n" + "\n".join(output.splitlines()[-OUTPUT_TAIL:])
    report = {"target": "tla", "status": status, "image": image, "command": inner, "verdict": result["verdict"],
              "distinct_states": result["distinct_states"], "steps": result["steps"], "ending": result["ending"], "text": text}
    return finish(args, report, exit_code)


def command_lean(args):
    root = Path(args.root)
    source = inside(root, args.file)
    if source is None:
        return finish(args, {"status": "tool_error", "text": "file is missing or outside --root"}, 1)
    inner = ["lean", source]
    image = image_for(args, "lean")
    ran, output, failure = execute(args, "lean", image, inner)
    if ran is None:
        status = {3: "image_missing", 4: "docker_missing", 5: "timeout"}[failure]
        return finish(args, {"target": "lean", "status": status, "text": output}, failure)
    code, _ = ran
    uses_sorry = "sorry" in output
    if code == 0 and not uses_sorry:
        status, exit_code, text = "proved", 0, "Lean 檢查通過，沒有使用 sorry。這證明的是檔案裡寫的模型與定理，不是真實程式碼。"
    elif code == 0:
        status, exit_code, text = "unproven", 2, "Lean 沒有報錯，但檔案使用了 sorry：那一段沒有被證明。\n" + output
    else:
        status, exit_code, text = "failed", 2, "Lean 回報錯誤：\n" + "\n".join(output.splitlines()[-OUTPUT_TAIL:])
    return finish(args, {"target": "lean", "status": status, "image": image, "command": inner, "text": text}, exit_code)


def command_plan(args):
    entry = target_of(load_manifest(args.manifest), args.name)
    if entry is None:
        print("no entry for %s in manifest %s" % (args.name, args.manifest))
        return 1
    print(plan_text(args.name, entry))
    return 0


def command_build(args):
    if not args.yes_download:
        print("refused: building downloads files. Show the plan first (plan %s) and pass --yes-download only after the user agrees." % args.name)
        return 6
    entry = target_of(load_manifest(args.manifest), args.name)
    docker = shutil.which(args.docker) or (args.docker if Path(args.docker).is_file() else None)
    if entry is None:
        print("no entry for %s in manifest %s" % (args.name, args.manifest))
        return 1
    if docker is None:
        print("docker not found: %s" % args.docker)
        return 4
    code, output, _ = run([docker, "build", "--target", args.name, "-t", entry["image"], "-f", str(args.dockerfile), str(Path(args.dockerfile).parent)])
    print("\n".join(output.splitlines()[-OUTPUT_TAIL:]))
    return 0 if code == 0 else 1


def parser():
    top = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--docker", default="docker")
    common.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    sub = top.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", parents=[common])
    plan.add_argument("name", choices=("tla", "lean"))
    build = sub.add_parser("build", parents=[common])
    build.add_argument("name", choices=("tla", "lean"))
    build.add_argument("--yes-download", action="store_true")
    build.add_argument("--dockerfile", default=str(DEFAULT_DOCKERFILE))
    tla = sub.add_parser("tla", parents=[common])
    tla.add_argument("--root", required=True)
    tla.add_argument("--spec", required=True)
    tla.add_argument("--cfg", default="")
    tla.add_argument("--image", default="")
    tla.add_argument("--workers", default="auto")
    tla.add_argument("--timeout", type=int, default=600)
    tla.add_argument("--check-deadlock", action="store_true")
    tla.add_argument("--json", action="store_true")
    lean = sub.add_parser("lean", parents=[common])
    lean.add_argument("--root", required=True)
    lean.add_argument("--file", required=True)
    lean.add_argument("--image", default="")
    lean.add_argument("--timeout", type=int, default=600)
    lean.add_argument("--json", action="store_true")
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    return {"plan": command_plan, "build": command_build, "tla": command_tla, "lean": command_lean}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
