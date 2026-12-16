"""Windows Desktop acceptance against a disposable authenticated Core server."""

import asyncio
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
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.main import create_app
from test_lila_core_api import make_settings
from test_lila_core_configured_local_provider_e2e import loopback_only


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
def test_windows_desktop_reviews_and_verifies_a_real_task(tmp_path, monkeypatch, loopback_only):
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

            tasks.reports_button.invoke()
            review_window = tasks.report_dialog
            expected_commit = "1234567890abcdef1234567890abcdef12345678"
            review_window.commit.set(expected_commit)
            review_window._select()
            _wait(lambda: review_window.review is not None, 10, pump=root.update,
                  description="report review in Desktop")
            assert review_window.review["assessment"] == "no_eligible"
            assert "Подходящего проверенного отчёта нет" in review_window.details.get("1.0", "end")
            review_window.attach_button.invoke()
            assert app.report_review_id == review_window.review["review_id"]
            app.message.set("Using only the historical test report review, reply with the exact requested commit hash.")
            app.send_button.invoke()
            _wait(lambda: (not app.operation_busy and app.last_answer) or errors, 45,
                  pump=root.update, description="ordinary Desktop chat")
            assert not errors and expected_commit in app.last_answer
            history = app.client.get_history(app.conversation_id)
            assert history[-1]["role"] == "assistant" and history[-1]["content"] == app.last_answer

            store = SqliteLilaStore(tmp_path / "core.sqlite3", b"m" * 32)
            for prompt, answer in (
                ("Fixture progress?", "First line.\nSecond line."),
                ("Please use one line in this scope.", "Understood."),
            ):
                asyncio.run(store.append_turn(
                    principal_id="desktop-fixture", conversation_id=app.conversation_id,
                    user_message=prompt, assistant_message=answer,
                ))
            lessons_history = app.client.get_history(app.conversation_id)
            first_answer, correction = lessons_history[-3]["sequence"], lessons_history[-2]["sequence"]
            tasks.chat_lessons_button.invoke()
            lessons = tasks.chat_lesson_dialog
            _wait(lambda: lessons.answers and not tasks._busy, 10, pump=root.update,
                  description="chat corrections in staged Desktop")
            lessons.scope.set("fixture-updates")
            lessons.answer_box.set(next(label for label, sequence in lessons.answers.items() if sequence == first_answer))
            lessons.correction_box.set(next(
                label for label, sequence in lessons.corrections.items() if sequence == correction
            ))
            lessons.create_button.invoke()
            _wait(lambda: lessons.lesson and lessons.lesson["status"] == "candidate", 10,
                  pump=root.update, description="recorded lesson candidate")
            lessons.confirm_button.invoke()
            _wait(lambda: lessons.lesson["status"] == "validated", 10, pump=root.update,
                  description="owner-approved chat lesson")
            lessons.attach_button.invoke()
            assert app.lesson_scope == "fixture-updates"
            app.message.set("Reply with a short greeting.")
            app.send_button.invoke()
            _wait(lambda: (not app.operation_busy and "урок, ревизия" in app.status.get()) or errors, 45,
                  pump=root.update, description="persisted chat lesson observation")
            assert not errors
            last_sequence = app.client.get_history(app.conversation_id)[-1]["sequence"]
            observation = asyncio.run(store.get_chat_lesson_observation(
                "desktop-fixture", app.conversation_id, last_sequence,
            ))
            assert observation and observation.revision == lessons.lesson["revision"]
            second_model = os.getenv("LILA_AGENT_LIVE_SECOND_MODEL")
            if second_model:
                assert second_model != MODEL
                assert app.client.get_history(app.conversation_id)[-1]["model_id"] == MODEL
                provider = next(item for item in app.providers if item["model_id"] == second_model)
                app.model_choice.set(desktop._provider_label(provider))
                app._select_model()
                lessons.attach_button.invoke()
                assert app.lesson_scope == "fixture-updates"
                app.message.set("Reply with a short farewell.")
                app.send_button.invoke()
                _wait(lambda: (not app.operation_busy and "урок, ревизия" in app.status.get()) or errors, 90,
                      pump=root.update, description="same lesson after switching the Desktop model")
                assert not errors
                second_reply = app.client.get_history(app.conversation_id)[-1]
                assert second_reply["sequence"] > last_sequence and second_reply["model_id"] == second_model
                switched = asyncio.run(store.get_chat_lesson_observation(
                    "desktop-fixture", app.conversation_id, second_reply["sequence"],
                ))
                assert switched and (switched.lesson_id, switched.revision) == (observation.lesson_id, observation.revision)
            lessons.revoke_button.invoke()
            _wait(lambda: lessons.lesson["status"] == "deactivated", 10, pump=root.update,
                  description="revoked Desktop chat lesson")
            assert str(lessons.attach_button["state"]) == "disabled"
        finally:
            if root is not None:
                root.destroy()
                app = tasks = dialog = windows = review_window = lessons = root = None
                gc.collect()
            server.should_exit = True
            thread.join(timeout=10)
    assert not thread.is_alive()
