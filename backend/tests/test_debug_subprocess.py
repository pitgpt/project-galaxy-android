
import asyncio, sys, os, subprocess, tempfile

sys.path.insert(0, r"C:\\Users\\ZHOZHOBA\\.codex\\worktrees\\aba5\\Galaxy-Research")
sys.path.insert(0, r"C:\\Users\\ZHOZHOBA\\.codex\\worktrees\\aba5\\Galaxy-Research\\backend")
sys.path.insert(0, r"C:\\Users\\ZHOZHOBA\\.codex\\worktrees\\aba5\\Galaxy-Research\\backend\\tests")
os.chdir(r"C:\\Users\\ZHOZHOBA\\.codex\\worktrees\\aba5\\Galaxy-Research\\backend\\tests")

from test_lila_memory_live_restart import _run_process1_live, _process2_live_logic

handoff_path = tempfile.mktemp(suffix=".json")
print("handoff:", handoff_path)
_run_process1_live(handoff_path)
print("Process 1 done")

# Now run the subprocess 2 code directly
code = f"""
import asyncio, sys, os
sys.path.insert(0, r"C:\\\\Users\\\\ZHOZHOBA\\\\.codex\\\\worktrees\\\\aba5\\\\Galaxy-Research")
sys.path.insert(0, r"C:\\\\Users\\\\ZHOZHOBA\\\\.codex\\\\worktrees\\\\aba5\\\\Galaxy-Research\\\\backend")
sys.path.insert(0, r"C:\\\\Users\\\\ZHOZHOBA\\\\.codex\\\\worktrees\\\\aba5\\\Galaxy-Research\\\\backend\\\\tests")
os.chdir(r"C:\\\\Users\\\\ZHOZHOBA\\\\.codex\\\\worktrees\\\\aba5\\\\Galaxy-Research\\\\backend\\\\tests")
from test_lila_memory_live_restart import _process2_live_logic
result = asyncio.run(_process2_live_logic(r"{handoff_path}", True))
print(result)
"""

result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=180)
print("returncode:", result.returncode)
print("stdout:", result.stdout[:500])
print("stderr:", result.stderr[:500])

os.unlink(handoff_path)
