import json
import unittest
from uuid import UUID

from desktop.lila_windows.client import ConnectionSettings, LilaApiError, LilaClient
from desktop.lila_windows.tests.test_client import FakeResponse


TASK_ID = "c8335719-0f96-492c-8e55-e2cdc2c2e8c1"
DIGEST = "1" * 64


class TaskClientTests(unittest.TestCase):
    def test_create_and_authorize_use_same_authenticated_core(self):
        requests = []
        snapshot = {"task_id": TASK_ID, "revision": 2, "state": "awaiting_approval", "plan": {"digest": DIGEST}}

        def open_request(request, timeout):
            requests.append(request)
            route = request.selector
            data = {"providers": []} if route.endswith("/providers") else (
                [snapshot] if "/events?" in route else snapshot
            )
            return FakeResponse(json.dumps(data).encode())

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=open_request)
        token = "lila_" + "Z" * 43
        client.connect_local(token)
        key = str(UUID(int=1))
        client.create_task({"objective": "Inspect the fixture"}, key)
        client.review_task(TASK_ID, 2, DIGEST, "approve")
        self.assertEqual(client.list_task_events(TASK_ID, after=1), [snapshot])
        self.assertEqual(requests[1].get_header("Idempotency-key"), key)
        self.assertEqual(requests[2].get_header("Authorization"), f"Bearer {token}")
        self.assertEqual(json.loads(requests[2].data), {
            "revision": 2, "digest": DIGEST, "decision": "approve", "ttl_seconds": 120,
        })
        self.assertTrue(requests[2].selector.endswith(f"/{TASK_ID}/approvals"))

    def test_rejects_mismatched_response_task(self):
        def open_request(request, timeout):
            data = {"providers": []} if request.selector.endswith("/providers") else {
                "task_id": str(UUID(int=1)), "revision": 1, "state": "created",
            }
            return FakeResponse(json.dumps(data).encode())

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=open_request)
        client.connect_local("lila_" + "Z" * 43)
        with self.assertRaises(LilaApiError):
            client.get_task(TASK_ID)
