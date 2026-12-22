"""Run the RC28 Windows offline Desktop acceptance cases in independent processes."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

CASES = {
    "test_avatar.py": 3,
    "test_chat_navigation.py": 16,
    "test_client.py": 15,
    "test_conversation_directory_client.py": 6,
    "test_conversation_timeline.py": 3,
    "test_image_client.py": 18,
    "test_cold_recovery.py": 10,
    "test_lesson_applied_marker.py": 16,
    "test_report_window.py": 3,
    "test_speech_done_identity.py": 4,
    "test_auto_reply_speech.py": 2,
    "test_task_notifications.py": 7,
    "test_tasks.py": 7,
    "test_turn_recovery_wire.py": 2,
}
NODE = re.compile(r"^(?P<file>test_[A-Za-z0-9_]+\.py)::[^\s]+$")
PASS = re.compile(r"^1 passed in [0-9.]+s$")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deps", type=Path, help="Pre-staged pytest dependencies for an offline workstation")
    parser.add_argument("--output", type=Path, help="Fresh report directory outside the checkout")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("this gate requires native Windows Tk")
    tests = Path(__file__).resolve().parent
    repo = tests.parents[2]
    output = args.output.resolve() if args.output else Path(tempfile.mkdtemp(prefix="rc28-desktop-"))
    if output.is_relative_to(repo):
        parser.error("test output must be outside the checkout")
    if args.output:
        output.mkdir()
    deps = args.deps.resolve(strict=True) if args.deps else None
    if deps and not (deps / "pytest/__init__.py").is_file():
        parser.error("pytest is not present in the dependency folder")
    exe = Path(sys.executable).resolve()
    child_path = os.pathsep.join(str(p) for p in (repo, repo / "backend", deps) if p is not None)
    clean = {k: v for k, v in os.environ.items()
             if k.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "SYSTEMDRIVE"}}
    clean.update(PYTHONPATH=child_path, PYTHONNOUSERSITE="1", PYTHONUTF8="1",
                 PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    tcl, tk = exe.parent / "tcl/tcl8.6", exe.parent / "tcl/tk8.6"
    if (tcl / "init.tcl").is_file() and (tk / "tk.tcl").is_file():
        clean.update(TCL_LIBRARY=str(tcl), TK_LIBRARY=str(tk))
    base = [str(exe), "-s", "-B", "-m", "pytest", "-q", "-rs", "--color=no",
            "-p", "no:cacheprovider", "--tb=line"]

    def run(label, *extra):
        box = output / label
        box.mkdir()
        isolated_env = {**clean, **{k: str(box) for k in
                        ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")}}
        try:
            p = subprocess.run([*base, *extra], cwd=tests, env=isolated_env,
                               text=True, encoding="utf-8", errors="replace", timeout=15,
                               capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            return 124, []
        (box / "stdout.txt").write_text(p.stdout, encoding="utf-8")
        (box / "stderr.txt").write_text(p.stderr, encoding="utf-8")
        return p.returncode, p.stdout.splitlines()

    selected = []
    for i, (name, count) in enumerate(CASES.items()):
        rc, lines = run(f"collect-{i:02}", "--collect-only", name)
        nodes = [s for s in lines if (m := NODE.fullmatch(s)) and m.group("file") == name]
        if rc or len(nodes) != count or len(set(nodes)) != count:
            raise SystemExit(f"Unexpected collection for {name}: exit={rc}, count={len(nodes)}")
        selected.extend(nodes)
    start = time.monotonic()
    passed = 0
    for i, node in enumerate(selected):
        if time.monotonic() - start > 240:
            print("Overall test time limit reached.", flush=True)
            break
        rc, lines = run(f"test-{i:02}", node)
        if rc == 0 and sum(bool(PASS.fullmatch(line)) for line in lines) == 1:
            passed += 1
        else:
            print(f"NOT PASS: {node} (exit={rc})", flush=True)
            print("\n".join(lines[-5:]), flush=True)
    print(f"RC28 Desktop offline: {passed}/{len(selected)} passed; live voice excluded.", flush=True)
    return int(passed != len(selected))


if __name__ == "__main__":
    raise SystemExit(main())
