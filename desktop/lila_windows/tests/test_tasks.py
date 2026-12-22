import json
import unittest
from uuid import UUID

from desktop.lila_windows.client import ConnectionSettings, LilaApiError, LilaClient
from desktop.lila_windows import task_window
from desktop.lila_windows.tests.test_client import FakeResponse, fake_local_identity


TASK_ID = "c8335719-0f96-492c-8e55-e2cdc2c2e8c1"
DIGEST = "1" * 64


class TaskClientTests(unittest.TestCase):
    def test_exact_task_reflection_read_is_owner_bound_and_inconclusive(self):
        from desktop.lila_windows.client import AuthSession
        task={"task_id":TASK_ID,"revision":3,"identity_revision":2,"state":"outcome_unknown"}
        ident=str(UUID(int=4))
        outcome={"experience":{"source_id":TASK_ID,"source_revision":3,"identity_revision":2,"state":"outcome_unknown",
                   "protocol_version":1,"experience_id":ident,"assessment":"inconclusive","checks":[]},
                 "reflection":{"experience_id":ident,"protocol_version":1,"status":"completed",
                               "findings":["missing_verification","cause_unconfirmed"],"mismatch_criteria":[]}}
        calls=[]
        def opener(request,timeout):
            calls.append(request)
            return FakeResponse(json.dumps(outcome).encode())
        client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
        client.session=AuthSession("test-token","owner-a")
        self.assertEqual(client.read_task_review(task),outcome)
        self.assertEqual(calls[0].selector,f"/v1/lila/experiences/tasks/{TASK_ID}/3")
        self.assertEqual(calls[0].method,"GET")
        self.assertEqual(calls[0].get_header("Authorization"),"Bearer test-token")
        outcome["experience"]["assessment"]="verified"
        with self.assertRaises(LilaApiError):client.read_task_review(task)

    def test_chat_correction_and_lesson_controls_use_authenticated_core(self):
        requests = []
        evidence = str(UUID(int=4))
        scope = "project-notes"

        def open_request(request, timeout):
            requests.append(request)
            route = request.selector
            if "/client-session?" in route:
                return fake_local_identity()
            if route.endswith("/providers"):
                return FakeResponse(b'{"providers":[]}')
            if route.endswith("/chat-feedback"):
                return FakeResponse(json.dumps({"experience_id": evidence}).encode())
            status, revision = ("deactivated", 3) if "/deactivate" in route else (
                ("validated", 2) if route.endswith("/confirm") else ("candidate", 1)
            )
            return FakeResponse(json.dumps({"scope": scope, "status": status, "revision": revision}).encode())

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=open_request)
        client.connect_local("lila_" + "Z" * 43)
        candidate = client.propose_chat_lesson_from_correction("chat", 2, 3, scope, "single_line")
        self.assertEqual(candidate["status"], "candidate")
        self.assertEqual(client.get_chat_lesson(scope), candidate)
        self.assertEqual(client.confirm_chat_lesson(scope, 1, "single_line")["status"], "validated")
        self.assertEqual(client.deactivate_chat_lesson(scope, 2)["status"], "deactivated")
        self.assertEqual(json.loads(requests[1].data), {
            "conversation_id": "chat", "assistant_sequence": 2, "correction_sequence": 3, "verdict": "correction",
        })
        self.assertEqual(json.loads(requests[2].data), {"experience_id": evidence, "response_format": "single_line"})
        self.assertTrue(requests[-1].selector.endswith("/chat-lessons/project-notes/deactivate?revision=2"))
        self.assertTrue(all(entry.get_header("Authorization") for entry in requests))

    def test_select_open_and_revoke_report_lesson_use_authenticated_core(self):
        requests = []
        review_id = str(UUID(int=2))
        workspace = "repo"
        commit = "a" * 40

        def open_request(request, timeout):
            requests.append(request)
            route = request.selector
            if "/client-session?" in route:
                return fake_local_identity()
            if route.endswith("/providers"):
                return FakeResponse(b'{"providers":[]}')
            response = {"review_id": review_id, "assessment": "correct_revision",
                        "request": {"workspace_id": workspace, "requested_commit": commit}}
            if "/lessons/" in route:
                response = {"lesson_id": str(UUID(int=3)), "workspace_id": workspace,
                            "revision": 2 if "/deactivate" in route else 1,
                            "status": "deactivated" if "/deactivate" in route else "validated"}
            return FakeResponse(json.dumps(response).encode())

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=open_request)
        client.connect_local("lila_" + "Z" * 43)
        review = client.select_project_report(workspace, [TASK_ID], commit)
        self.assertEqual(client.get_project_report_review(review_id), review)
        self.assertEqual(client.get_project_report_lesson(workspace)["revision"], 1)
        self.assertEqual(client.deactivate_project_report_lesson(workspace, 1)["status"], "deactivated")
        self.assertEqual(json.loads(requests[1].data), {
            "workspace_id": workspace, "task_ids": [TASK_ID], "requested_commit": commit,
        })
        self.assertTrue(requests[-1].selector.endswith("/lessons/repo/deactivate?revision=1"))
        self.assertTrue(all(entry.get_header("Authorization") for entry in requests))

    def test_exact_git_head_and_file_hash_use_distinct_owner_criteria(self):
        commit = "a" * 40
        self.assertEqual(task_window._expected_evidence("git_head", commit), {"expected_git_commit": commit})
        self.assertEqual(task_window._expected_evidence("project_tests", commit), {"expected_git_commit": commit})
        self.assertEqual(task_window._expected_evidence("sha256", DIGEST), {"expected_sha256": DIGEST})
        self.assertEqual(task_window._expected_evidence("git_head", ""), {})
        self.assertIn(commit, task_window._expectation_lines({
            "evidence": [{"path": ".", "check": "git_head", "expected_git_commit": commit}],
        })[0])
        for check, value in (("git_head", DIGEST), ("sha256", commit), ("git_status", commit)):
            with self.assertRaises(ValueError):
                task_window._expected_evidence(check, value)

    def test_create_and_authorize_use_same_authenticated_core(self):
        requests = []
        goal = {"objective": "Inspect the fixture", "workspace_id": "fixture",
                "conversation_id": str(UUID(int=4))}
        snapshot = {"task_id": TASK_ID, "revision": 2, "state": "awaiting_approval",
                    "goal": dict(goal), "plan": {"digest": DIGEST, "revision": 1, "steps": [
                        {"id": "inspect", "tool_id": "workspace.read", "tool_version": 1,
                         "verification": "sha256", "timeout_seconds": 5,
                         "arguments": {"path": "fixture.txt"}}
                    ]}}

        def open_request(request, timeout):
            requests.append(request)
            route = request.selector
            if "/client-session?" in route:
                return fake_local_identity()
            data = {"providers": []} if route.endswith("/providers") else (
                [snapshot] if "/events?" in route else snapshot
            )
            return FakeResponse(json.dumps(data).encode())

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=open_request)
        token = "lila_" + "Z" * 43
        client.connect_local(token)
        key = str(UUID(int=1))
        self.assertEqual(client.create_task(goal, key), snapshot)
        client.review_task(TASK_ID, 2, DIGEST, "approve")
        self.assertEqual(client.list_task_events(TASK_ID, after=1), [snapshot])
        self.assertEqual(requests[1].get_header("Idempotency-key"), key)
        self.assertEqual(requests[2].get_header("Authorization"), f"Bearer {token}")
        self.assertEqual(json.loads(requests[2].data), {
            "revision": 2, "digest": DIGEST, "decision": "approve", "ttl_seconds": 120,
        })
        self.assertTrue(requests[2].selector.endswith(f"/{TASK_ID}/approvals"))

    def test_create_rejects_response_for_another_chat_without_resending(self):
        requests = []
        goal = {"objective": "Inspect the fixture", "workspace_id": "fixture",
                "conversation_id": str(UUID(int=4))}

        def open_request(request, timeout):
            if "/client-session?" in request.selector:
                return fake_local_identity()
            if request.selector.endswith("/providers"):
                return FakeResponse(b'{"providers":[]}')
            requests.append(request)
            reply = {"task_id": TASK_ID, "revision": 1, "state": "created",
                     "goal": dict(goal, conversation_id=str(UUID(int=5)))}
            return FakeResponse(json.dumps(reply).encode())

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=open_request)
        client.connect_local("lila_" + "Z" * 43)
        key = str(UUID(int=1))
        with self.assertRaises(LilaApiError):
            client.create_task(goal, key)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].get_header("Idempotency-key"), key)

    def test_rejects_mismatched_response_task(self):
        def open_request(request, timeout):
            if "/client-session?" in request.selector:
                return fake_local_identity()
            data = {"providers": []} if request.selector.endswith("/providers") else {
                "task_id": str(UUID(int=1)), "revision": 1, "state": "created",
            }
            return FakeResponse(json.dumps(data).encode())

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=open_request)
        client.connect_local("lila_" + "Z" * 43)
        with self.assertRaises(LilaApiError):
            client.get_task(TASK_ID)
