"""Windows Desktop acceptance against a disposable authenticated Core server."""

import gc
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
from threading import Thread
import time
from contextlib import closing
from dataclasses import replace

import pytest
import uvicorn

from galaxy_backend.local_auth import LocalTokenStore
from galaxy_backend.main import create_app
from test_lila_core_api import make_settings


MODEL = os.getenv("LILA_AGENT_LIVE_MODEL")


def _wait(predicate, seconds, *, pump=lambda: None, description):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        pump()
        if predicate():
            return
        time.sleep(0.04)
    pytest.fail(f"Timed out while waiting for {description}")


@pytest.mark.skipif(os.name != "nt" or not MODEL, reason="Requires Windows Tk and a real loopback Lila model")
def test_windows_desktop_reviews_and_verifies_a_real_task(tmp_path, monkeypatch):
    import tkinter as tk

    source = Path(__file__).resolve().parents[2] / "desktop" / "lila_windows"
    package_root = tmp_path / "desktop-release"
    staged = package_root / "desktop" / "lila_windows"
    staged.mkdir(parents=True)
    for path in source.glob("*.py"):
        shutil.copy2(path, staged)
    monkeypatch.syspath_prepend(str(package_root))
    from desktop.lila_windows import app as desktop

    assert Path(desktop.__file__).resolve().is_relative_to(staged)
    monkeypatch.setattr(desktop, "load_desktop_token", lambda: None)
    prompts, errors = [], []
    monkeypatch.setattr(desktop.messagebox, "askyesno", lambda title, message, **kwargs: not prompts.append(message))
    monkeypatch.setattr(desktop.messagebox, "showerror", lambda title, message, **kwargs: errors.append(message))

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    fixture = b"synthetic release fixture\n"
    (workspace / "README.md").write_bytes(fixture)
    sha256 = hashlib.sha256(fixture).hexdigest()
    auth_path = tmp_path / "auth.sqlite3"
    _, token = LocalTokenStore(auth_path).issue("desktop-fixture", ttl_seconds=300, new_database=True)
    settings = replace(
        make_settings(), lila_database_path=str(tmp_path / "core.sqlite3"), lila_storage_encryption_key=b"m" * 32,
        lila_local_auth_database_path=str(auth_path), lila_provider_base_url="http://127.0.0.1:1234/v1",
        lila_provider_model_id=MODEL, lila_local_reasoning_off_model_id=MODEL,
        lila_agent_workspaces_json=json.dumps({"desktop-fixture": {"fixtures": str(workspace)}}),
    )
    with closing(socket.socket()) as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(create_app(settings=settings), lifespan="on", access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        root = None
        try:
            _wait(lambda: server.started, 10, description="disposable Core startup")
            root = tk.Tk()
            root.withdraw()
            app = desktop.LilaDesktopApp(root)
            app.core_url.set(f"http://127.0.0.1:{listener.getsockname()[1]}")
            app.local_token.set(token)
            app.connect_button.invoke()
            _wait(lambda: (app.client is not None and not app.operation_busy) or errors, 15,
                  pump=root.update, description="authenticated Desktop connection")
            assert not errors

            app.tasks_button.invoke()
            tasks = app.tasks_window
            _wait(lambda: tasks.workspaces is not None and not tasks._busy, 10,
                  pump=root.update, description="owner workspace list")
            assert tasks.workspaces == ["fixtures"]
            tasks.create_button.invoke()
            dialog = tasks.dialog
            dialog.objective.set("First list the workspace root with workspace.inspect, then checksum README.md with workspace.read.")
            dialog.deliverable.set("Directory listing and README.md fingerprint")
            dialog.rows[0][0].set(".")
            dialog.add_button.invoke()
            dialog.rows[1][0].set("README.md")
            dialog.rows[1][1].set("Контрольная сумма SHA-256")
            dialog.rows[1][2].set(sha256)
            dialog.remember.set(True)
            dialog.submit_button.invoke()

            def at(*states):
                return tasks.selected and tasks.selected["state"] in states and not tasks._busy

            _wait(lambda: at("awaiting_approval", "failed"), 60, pump=root.update, description="live plan")
            assert tasks.selected["state"] == "awaiting_approval", tasks.details.get("1.0", "end")
            digest = tasks.selected["plan"]["digest"]
            assert not tasks.selected["checkpoints"]
            tasks.action_buttons["approve"].invoke()
            _wait(lambda: at("completed", "failed"), 30, pump=root.update, description="verified results")
            assert tasks.selected["state"] == "completed", tasks.details.get("1.0", "end")
            assert len(prompts) == 1 and digest in prompts[0] and "README.md" in prompts[0]
            assert sha256 in tasks.details.get("1.0", "end")
            task_id = tasks.selected["task_id"]
            assert [item["observation"]["kind"] for item in tasks.selected["checkpoints"]] == ["directory", "file"]

            tasks.events_button.invoke()
            _wait(lambda: not tasks._busy, 10, pump=root.update, description="task event log")
            windows = [window for window in tasks.winfo_children() if isinstance(window, tk.Toplevel)]
            assert any(window.title() == "Журнал задачи" for window in windows)
            tasks.destroy()
            app.tasks_button.invoke()
            tasks = app.tasks_window
            _wait(lambda: tasks.selected_id == task_id and not tasks._busy, 10,
                  pump=root.update, description="task restored after reopening Desktop panel")
            assert at("completed")

            app.message.set("Reply with a short greeting.")
            app.send_button.invoke()
            _wait(lambda: (not app.operation_busy and app.last_answer) or errors, 45,
                  pump=root.update, description="ordinary Desktop chat")
            assert not errors and app.last_answer
            history = app.client.get_history(app.conversation_id)
            assert history[-1]["role"] == "assistant" and history[-1]["content"] == app.last_answer
        finally:
            if root is not None:
                root.destroy()
                app = tasks = dialog = windows = root = None
                gc.collect()
            server.should_exit = True
            thread.join(timeout=10)
    assert not thread.is_alive()
