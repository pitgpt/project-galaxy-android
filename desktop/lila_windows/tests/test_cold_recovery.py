import io
import json
from dataclasses import replace
from urllib.error import HTTPError
from uuid import uuid4

import pytest

from desktop.lila_windows.client import AuthSession, ConnectionSettings, LilaClient
from desktop.lila_windows.cold_recovery import RecoveryAttempt, RecoveryScope, check_saved_response
from desktop.lila_windows.route_draft_slots import Scope


def stand(variant):
    origin = "http://127.0.0.1:18800"
    scope = RecoveryScope(origin, str(uuid4()), "normal", "owner", "chat", "provider", "model")
    attempt = RecoveryAttempt(scope, str(uuid4()))
    fields = {k: getattr(scope, k) for k in ("store", "generation", "owner", "chat", "provider", "model")}
    reply = {"scope": fields.copy(), "conversation_id": "chat", "idempotency_key": attempt.key,
             "status": "completed", "response": {"conversation_id": "chat", "provider_id": "provider",
                                                  "model_id": "model", "text": "точный исходный ответ"}}
    wire = []

    def opener(req, timeout):
        path = req.full_url.removeprefix(origin)
        wire.append((req.method, path))
        assert req.method == "GET"
        if path.endswith("/recovery-context"):
            return io.BytesIO(json.dumps({**fields, **({"generation": str(uuid4())}
                                                       if variant == "restored" else {})}).encode())
        assert path.endswith(f"/recovery/{attempt.key}")
        if variant == "missing":
            raise HTTPError(req.full_url, 404, "not found", {}, None)
        if variant == "wrong-owner":
            reply["scope"]["owner"] = "other"
        if variant == "wrong-model":
            reply["response"]["model_id"] = "other"
        if variant == "pending":
            reply.update(status="pending", response=None)
            reply["scope"].update(provider=None, model=None)
        return io.BytesIO(json.dumps(reply).encode())

    client = LilaClient(ConnectionSettings(origin), opener=opener)
    client.session = AuthSession("fixture", "local-owner")
    return client, attempt, wire


@pytest.mark.parametrize(("variant", "expected", "reads"), [
    ("completed", "completed", 2), ("missing", "unknown", 2),
    ("restored", "unknown", 1), ("wrong-owner", "unknown", 2),
    ("wrong-model", "unknown", 2), ("pending", "pending", 2),
])
def test_cold_recovery_only_reads_scoped_receipt(variant, expected, reads):
    client, attempt, wire = stand(variant)
    view = Scope(4, "chat")
    outcome = check_saved_response(client, view, attempt)
    assert outcome.status == expected
    assert outcome.text_for(client, view, attempt) == (
        "точный исходный ответ" if expected == "completed" else None
    )
    assert wire == [
        ("GET", "/v1/lila/conversations/chat/recovery-context"),
        ("GET", f"/v1/lila/conversations/chat/recovery/{attempt.key}"),
    ][:reads]


def test_cold_recovery_drops_late_result_after_scope_or_session_change():
    client, attempt, wire = stand("completed")
    view = Scope(4, "chat")
    outcome = check_saved_response(client, view, attempt)
    assert outcome.text_for(client, view, attempt) == "точный исходный ответ"
    assert outcome.text_for(client, Scope(5, "chat"), attempt) is None
    assert outcome.text_for(client, view, replace(attempt, key=str(uuid4()))) is None
    client.session = AuthSession("fixture", "local-owner")
    assert outcome.text_for(client, view, attempt) is None
    assert len(wire) == 2


def test_cold_recovery_does_not_read_when_view_or_origin_does_not_match():
    client, attempt, wire = stand("completed")
    assert check_saved_response(client, Scope(4, "other"), attempt).status == "unknown"
    other_origin = replace(attempt, scope=replace(attempt.scope, origin="http://localhost:18801"))
    assert check_saved_response(client, Scope(4, "chat"), other_origin).status == "unknown"
    assert not wire


def test_explicit_desktop_callback_presents_only_confirmed_past_response():
    import queue
    from unittest.mock import patch

    from desktop.lila_windows.app import LilaDesktopApp

    client, attempt, wire = stand("completed")
    shown, status, transcript = [], [], ["точный исходный ответ"]
    app = object.__new__(LilaDesktopApp)
    app.events = queue.Queue()
    app.client, app.conversation_id, app.navigation_generation = client, "chat", 4
    app.operation_busy, app.pending, app.navigation_history_ready = False, None, True
    app._cold_saved_attempt = lambda: attempt
    app._busy = lambda *value: status.append(value)
    app._transcript = lambda _speaker, content: transcript.append(content)
    app._show_cold_preview = lambda text: shown.__setitem__(slice(None), [text])
    app._clear_cold_preview = shown.clear
    app.root = type("Root", (), {"after": lambda *args: None})()

    class InlineThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            self.target()

    with patch("desktop.lila_windows.app.threading.Thread", InlineThread):
        app._retry_previous_launch()
        assert shown == []
        app._drain_events()
        assert shown == ["точный исходный ответ"]
        assert transcript == ["точный исходный ответ"]
        app._retry_previous_launch()
        app._drain_events()
        assert shown == ["точный исходный ответ"]
        assert transcript == ["точный исходный ответ"]
        app._retry_previous_launch()
        app.navigation_generation += 1
        app._drain_events()
    assert shown == []
    assert [method for method, _ in wire] == ["GET"] * 6
    assert status[-1][0] is False


def test_tk_button_is_opt_in_and_displays_confirmed_text():
    import time
    import tkinter as tk
    from unittest.mock import patch

    from desktop.lila_windows.app import LilaDesktopApp

    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")
    root.withdraw()
    try:
        client, attempt, wire = stand("completed")
        with patch.object(LilaDesktopApp, "_connect_saved_token"):
            normal = LilaDesktopApp(root)
            assert normal.previous_launch_button is None
            window = tk.Toplevel(root)
            window.withdraw()
            opt_in = LilaDesktopApp(window, cold_saved_attempt=lambda: attempt)
            opt_in.client, opt_in.conversation_id = client, "chat"
            opt_in._busy(False, "Готово")
            assert str(opt_in.previous_launch_button["state"]) == "normal"
            for _ in range(2):
                opt_in.previous_launch_button.invoke()
                deadline = time.monotonic() + 4
                while opt_in.operation_busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.01)
                assert not opt_in.operation_busy
                assert opt_in._cold_preview_text.get("1.0", "end").strip() == "точный исходный ответ"
                assert "точный исходный ответ" not in opt_in.transcript.get("1.0", "end")
            opt_in._clear_screen()
            assert opt_in._cold_preview_text.get("1.0", "end").strip() == ""
            assert [method for method, _ in wire] == ["GET"] * 4
    finally:
        root.destroy()
