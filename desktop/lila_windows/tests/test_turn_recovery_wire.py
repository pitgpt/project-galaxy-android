import json
import queue
from unittest.mock import patch
from uuid import uuid4

from desktop.lila_windows.app import LilaDesktopApp
from desktop.lila_windows.client import AuthSession, ConnectionSettings, LilaClient


def test_recover_completed_turn_uses_only_status_and_history_gets():
    """A cached POST could hide an unwanted resend from the model-call counter."""
    cid, key = "test-conversation", str(uuid4())
    base = "http://127.0.0.1:18766/v1/lila"
    status_url = f"{base}/conversations/{cid}/turns/{key}"
    history_url = f"{base}/conversations/{cid}/messages?limit=20"
    history = [{"role": "assistant", "content": "Saved response from A"}]
    wire = []

    class Response:
        def __init__(self, value):
            self.body = json.dumps(value).encode()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self, _size=-1):
            return self.body

    def opener(request, timeout):
        wire.append((request.method, request.full_url, request.get_header("Idempotency-key")))
        if request.full_url == status_url:
            return Response({"conversation_id": cid, "status": "completed",
                             "response": {"conversation_id": cid, "text": "Saved response from A"}})
        if request.full_url == history_url:
            return Response({"conversation_id": cid, "messages": history})
        if request.method == "POST" and request.full_url == f"{base}/turns":
            return Response({"text": "Saved response from A"})
        raise AssertionError(f"Unexpected request: {request.method} {request.full_url}")

    class InlineThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            self.target()

    app = object.__new__(LilaDesktopApp)
    app.client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
    app.client.session = AuthSession("fixture-token", "fixture-owner")
    app.conversation_id = cid
    app.operation_busy = False
    app.pending = ("Original request", key, None, None, None, 0)
    app.pending_model_selection = None
    app.navigation_model_sync = False
    app.events = queue.Queue()
    app._busy = lambda *_args: None

    with patch("desktop.lila_windows.app.threading.Thread", InlineThread):
        app._retry()

    assert wire == [("GET", status_url, None), ("GET", history_url, None)], wire
    assert app.events.get_nowait() == (
        "turn_complete", None, history, 0, ("Original request", "Saved response from A")
    )
    assert app.events.empty()



def test_missing_turn_receipt_checks_status_without_resending():
    from urllib.error import HTTPError

    cid, key = "test-conversation", str(uuid4())
    base = "http://127.0.0.1:18766"
    status_url = f"{base}/v1/lila/conversations/{cid}/turns/{key}"
    wire = []

    def opener(request, timeout):
        wire.append((request.method, request.full_url))
        if request.method == "GET" and request.full_url == status_url:
            raise HTTPError(request.full_url, 404, "not found", {}, None)
        raise AssertionError("Unexpected write from the status check")

    class InlineThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            self.target()

    app = object.__new__(LilaDesktopApp)
    app.client = LilaClient(ConnectionSettings(base), opener=opener)
    app.client.session = AuthSession("fixture-token", "fixture-owner")
    app.conversation_id = cid
    app.operation_busy = False
    app.pending = ("Original request", key, "original-model", None, None, 0)
    original_pending = app.pending
    app.pending_model_selection = ("original-provider", "original-model")
    app.navigation_model_sync = False
    app.events = queue.Queue()
    app._busy = lambda *_args: None

    with patch("desktop.lila_windows.app.threading.Thread", InlineThread):
        app._retry()

    assert wire == [("GET", status_url)], wire
    assert app.events.get_nowait() == ("turn_outcome_unknown", key)
    assert app.events.empty()
    assert app.pending is original_pending
