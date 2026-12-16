
import asyncio, sys, os, subprocess, tempfile, traceback

sys.path.insert(0, r"C:\\Users\\ZHOZHOBA\\.codex\\worktrees\\aba5\\Galaxy-Research")
sys.path.insert(0, r"C:\\Users\\ZHOZHOBA\\.codex\\worktrees\\aba5\\Galaxy-Research\\backend")
sys.path.insert(0, r"C:\\Users\\ZHOZHOBA\\.codex\\worktrees\\aba5\\Galaxy-Research\\backend\\tests")
os.chdir(r"C:\\Users\\ZHOZHOBA\\.codex\\worktrees\\aba5\\Galaxy-Research\\backend\\tests")

from test_lila_memory_process_restart import _run_process1, _process2_logic

handoff_path = tempfile.mktemp(suffix=".json")
print("handoff_path:", handoff_path)

_run_process1(handoff_path)
print("Process 1 done")

# Now run the subprocess code
code = f"""
import asyncio, sys, os
sys.path.insert(0, r"C:\\\\Users\\\\ZHOZHOBA\\\\.codex\\\\worktrees\\\\aba5\\\\Galaxy-Research")
sys.path.insert(0, r"C:\\\\Users\\\\ZHOZHOBA\\\\.codex\\\\worktrees\\\\aba5\\\\Galaxy-Research\\\\backend")
sys.path.insert(0, r"C:\\\\Users\\\\ZHOZHOBA\\\\.codex\\\\worktrees\\\\aba5\\\\Galaxy-Research\\\\backend\\\\tests")
os.chdir(r"C:\\\\Users\\\\ZHOZHOBA\\\\.codex\\\\worktrees\\\\aba5\\\\Galaxy-Research\\\\backend\\\\tests")
from test_lila_memory_process_restart import _process2_logic
import traceback
try:
    result = asyncio.run(_process2_logic(r"{handoff_path}", False))
    print(result)
except Exception as e:
    traceback.print_exc()
"""

result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
print("returncode:", result.returncode)
print("stdout:", result.stdout)
print("stderr:", result.stderr)

os.unlink(handoff_path)
