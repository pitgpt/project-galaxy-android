from __future__ import annotations

import hashlib
import io
import json
import unittest
import urllib.error

from desktop.lila_windows.client import (
    AuthSession,
    ConnectionSettings,
    LilaApiError,
    LilaClient,
    iter_sse_events,
    owner_partition_key,
    stable_conversation_id,
)


class FakeResponse:
    def __init__(self, body: bytes):
        self._body = io.BytesIO(body)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def read(self, size=-1):
        return self._body.read(size)

    def __iter__(self):
        return iter(self._body.readline, b"")

    def close(self):
        self._body.close()


def fake_local_identity(owner="local-owner"):
    return FakeResponse(json.dumps({"owner_id":owner,"character_id":"galaxy.default",
        "conversation_id":stable_conversation_id(owner)}).encode())


class ClientTests(unittest.TestCase):
    def settings(self):
        return ConnectionSettings(
            "https://core.example/api",
            "https://project.supabase.co",
            "sb_publishable_public-test-key",
        )

    def test_connection_settings_accept_https_and_localhost_http_only(self):
        local = ConnectionSettings(
            "http://localhost:8000",
            "https://project.supabase.co",
            "sb_publishable_key",
        ).validated()
        self.assertEqual(local.core_url, "http://localhost:8000")
        for value in (
            "http://core.example",
            "https://user:pass@core.example",
            "https://core.example?token=leak",
            "https://core.example.invalid",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ConnectionSettings(value, "https://project.supabase.co", "sb_publishable_key").validated()
        with self.assertRaises(ValueError):
            ConnectionSettings("https://core.example", "https://project.supabase.co", "sb_secret_never").validated()

    def test_conversation_identity_matches_android_owner_partition_contract(self):
        user_id = "9f4bca15-aec6-4e31-b0df-8a3c2d66f9b1"
        expected_owner = hashlib.sha256(user_id.encode()).digest()[:16].hex()
        self.assertEqual(owner_partition_key(user_id), expected_owner)
        first = stable_conversation_id(user_id)
        self.assertEqual(first, "2db9536b-ef3b-5041-ab28-cbde17de972a")
        self.assertEqual(first, stable_conversation_id(user_id))
        self.assertNotEqual(first, stable_conversation_id("another-owner"))
        self.assertEqual(first[14], "5")
        self.assertIn(first[19], "89ab")

    def test_local_token_auth_and_model_discovery(self):
        token = "lila_" + "A" * 43
        calls = []

        def opener(request, timeout):
            self.assertEqual(request.get_header("Authorization"), f"Bearer {token}")
            calls.append(request.full_url)
            if "/client-session?" in request.full_url:
                return fake_local_identity()
            return FakeResponse(b'{"provider_id":"lm-studio","models":[{"id":"qwen"}]}')

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client.connect_local(token)
        self.assertNotIn(token, repr(client.session))
        self.assertEqual(client.list_local_models(), [
            {"provider_id": "lm-studio", "provider_type": "local", "model_id": "qwen"},
        ])
        self.assertEqual(len(calls), 2)
        with self.assertRaises(ValueError):
            LilaClient(ConnectionSettings("https://remote.example"))

    def test_local_model_is_in_stream_request(self):
        import uuid

        def opener(request, timeout):
            self.assertEqual(json.loads(request.data)["model_id"], "qwen")
            return FakeResponse(
                b'event: completed\ndata: {"response":{"conversation_id":"desktop","text":"Ready"}}\n\n'
            )

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client.session = AuthSession("test-token", "local-owner")
        result = client.stream_turn("desktop", "Hello", str(uuid.uuid4()), lambda _: None, model_id="qwen")
        self.assertEqual(result["text"], "Ready")

    def test_retry_queries_owner_scoped_turn_status_without_sending_a_turn(self):
        def opener(request, timeout):
            self.assertEqual(request.method, "GET")
            self.assertTrue(request.full_url.endswith("/conversations/desktop/turns/key"))
            self.assertEqual(request.get_header("Authorization"), "Bearer token")
            return FakeResponse(b'{"conversation_id":"desktop","status":"completed"}')

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client.session = AuthSession("token", "local-owner")
        self.assertEqual(client.get_turn_status("desktop", "key"), "completed")

        def missing(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 404, "Missing", {}, io.BytesIO(b"{}"))

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=missing)
        client.session = AuthSession("token", "local-owner")
        self.assertEqual(client.get_turn_status("desktop", "key"), "missing")

    def test_login_keeps_access_token_out_of_session_repr(self):
        token = "temporary-access-token"

        def opener(request, timeout):
            self.assertEqual(timeout, 30)
            self.assertTrue(request.full_url.endswith("/auth/v1/token?grant_type=password"))
            self.assertEqual(request.get_header("Apikey"), "sb_publishable_public-test-key")
            self.assertEqual(json.loads(request.data), {"email": "person@example.com", "password": "secret"})
            return FakeResponse(json.dumps({"access_token": token, "user": {"id": "owner-1"}}).encode())

        client = LilaClient(self.settings(), opener=opener)
        session = client.login(" person@example.com ", "secret")
        self.assertEqual(session, AuthSession(token, "owner-1"))
        self.assertNotIn(token, repr(session))

    def test_stream_posts_auth_and_idempotency_then_emits_deltas_and_completion(self):
        token = "session-token"
        conversation_id = stable_conversation_id("owner-1")
        key = "0c6a22d1-1f12-4ca2-8b48-29ae56bc3d87"
        body = (
            b"event: delta\r\ndata: {\"text\":\"Hello \"}\r\n\r\n"
            + b"event: delta\ndata: {\"text\":\"world\"}\n\n"
            + b"event: completed\ndata: {\"response\":{\"conversation_id\":\""
            + conversation_id.encode()
            + b"\",\"text\":\"Hello world\"}}\n\n"
        )
        captured = {}

        def opener(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse(body)

        client = LilaClient(self.settings(), opener=opener)
        client.session = AuthSession(token, "owner-1")
        deltas = []
        result = client.stream_turn(conversation_id, "Hi", key, deltas.append)
        request = captured["request"]
        self.assertEqual(captured["timeout"], 130)
        self.assertEqual(request.get_header("Authorization"), f"Bearer {token}")
        self.assertEqual(request.get_header("Idempotency-key"), key)
        self.assertEqual(json.loads(request.data), {"conversation_id": conversation_id, "message": "Hi"})
        self.assertEqual(deltas, ["Hello ", "world"])
        self.assertEqual(result["text"], "Hello world")
        client.stream_turn(conversation_id, "Hi", key, deltas.append, report_review_id=key, lesson_scope="updates")
        self.assertEqual(json.loads(captured["request"].data)["report_review_id"], key)
        self.assertEqual(json.loads(captured["request"].data)["lesson_scope"], "updates")

    def test_route_disclosure_checks_actual_fallback_from_core_receipt_and_history(self):
        from desktop.lila_windows.client import present_core_route
        row={"provider_id":"backup","model_id":"model-b","fallback_used":True,
             "fallback_from_provider_id":"primary","fallback_from_model_id":"model-a",
             "fallback_reason":"primary_connection_unavailable"}
        label,notice=present_core_route(row)
        self.assertEqual(label,"backup · model-b")
        self.assertIn("primary · model-a",notice)
        self.assertIn("нет соединения",notice)
        self.assertEqual(present_core_route({"content":"legacy"}),(None,None))
        self.assertNotIn(chr(10),present_core_route({"provider_id":"p","model_id":"bad"+chr(10)+"label"})[0])
        with self.assertRaises(LilaApiError):present_core_route({**row,"fallback_from_provider_id":"backup"})
        with self.assertRaises(LilaApiError):present_core_route({**row,"fallback_used":False})

    def test_sse_rejects_malformed_json_and_oversized_lines(self):
        with self.assertRaises(LilaApiError):
            list(iter_sse_events(FakeResponse(b"event: delta\ndata: {bad}\n\n")))
        with self.assertRaises(LilaApiError):
            list(iter_sse_events(FakeResponse(b"x" * (262_144 + 1) + b"\n")))

    def test_memory_search_filter_kind_layer_validity_rejects_outside_window(self):
        client=LilaClient(self.settings());client.session=AuthSession("session-token","owner-1")
        calls=[]
        data={"memories":[{"memory_id":"memory","content":"fixture","state":"active",
                           "metadata":{"kind":"fact","layer":"semantic","valid_from_ms":100,"valid_until_ms":200}}]}
        def opener(request,timeout):
            calls.append(request)
            return FakeResponse(json.dumps(data).encode())
        client._opener=opener
        self.assertEqual(len(client.search_memories("tea",state="active",kind="fact",layer="semantic",valid_at_ms=150)),1)
        self.assertIn("kind=fact&layer=semantic&valid_at_ms=150",calls[0].selector)
        with self.assertRaises(LilaApiError):client.search_memories("tea",kind="fact",layer="semantic",valid_at_ms=200)

    def test_memory_dispute_resolution_posts_both_exact_revision_tokens(self):
        client=LilaClient(self.settings());client.session=AuthSession("session-token","owner-1")
        calls=[]
        def opener(request,timeout):
            calls.append(request)
            return FakeResponse(b'{"kept":{"memory_id":"first","state":"active"},"superseded":{"memory_id":"second","state":"superseded"}}')
        client._opener=opener
        with self.assertRaises(ValueError):client.resolve_memory_dispute("first","second","a"*64,"b"*64)
        self.assertEqual(calls,[])
        result=client.resolve_memory_dispute("first","second","a"*64,"b"*64,confirmed=True)
        self.assertEqual(result["kept"]["state"],"active")
        self.assertTrue(calls[0].selector.endswith("/v1/lila/memory/resolve-dispute"))
        self.assertEqual(json.loads(calls[0].data),{"keep_memory_id":"first","reject_memory_id":"second","keep_edit_token":"a"*64,"reject_edit_token":"b"*64})

    def test_guarded_forget_posts_exact_revision_only_after_confirmation(self):
        client=LilaClient(self.settings());client.session=AuthSession("session-token","owner-1")
        calls=[]
        def opener(request,timeout):
            calls.append(request)
            return FakeResponse(b'{"memory_id":"memory-a","deleted":true}')
        client._opener=opener
        with self.assertRaises(ValueError):client.forget_guarded_memory("memory-a","a"*64)
        self.assertEqual(calls,[])
        client.forget_guarded_memory("memory-a","a"*64,confirmed=True)
        self.assertEqual(calls[0].method,"POST")
        self.assertTrue(calls[0].selector.endswith("/memory-a/forget"))
        self.assertEqual(json.loads(calls[0].data),{"edit_token":"a"*64})
        self.assertEqual(calls[0].get_header("Authorization"),"Bearer session-token")

    def test_verified_task_memory_source_is_exact_authenticated_read(self):
        client=LilaClient(self.settings()); client.session=AuthSession("session-token","owner-1")
        task="11111111-2222-4333-8444-555555555555"
        record={"memory_id":f"agent-outcome-{task}","metadata":{"origin":"core_verified_task",
            "kind":"observation","layer":"episodic","task_evidence":{"task_id":task,"task_revision":7}}}
        def result(rev,assessment):
            return {"experience":{"source_id":task,"source_revision":rev,"protocol_version":1,
                "state":"completed","assessment":assessment,"checks":[{"criterion_index":0,"assessment":"satisfied"}]}}
        replies=[result(7,"verified"),result(6,"verified"),result(7,"inconclusive")]
        calls=[]
        def opener(request,timeout):
            calls.append(request)
            return FakeResponse(json.dumps(replies.pop(0)).encode())
        client._opener=opener
        self.assertEqual(client.verify_memory_task_source(record),{"task_id":task,"revision":7,"criteria":1})
        with self.assertRaises(LilaApiError):client.verify_memory_task_source(record)
        with self.assertRaises(LilaApiError):client.verify_memory_task_source(record)
        self.assertIsNone(client.verify_memory_task_source({"memory_id":"ordinary"}))
        self.assertEqual(len(calls),3)
        self.assertTrue(all(c.method=="GET" and c.get_header("Authorization")=="Bearer session-token"
            and c.selector.endswith(f"/experiences/tasks/{task}/7") for c in calls))

    def test_memory_search_is_owner_authenticated_and_delete_encodes_identifier(self):
        client = LilaClient(self.settings())
        client.session = AuthSession("session-token", "owner-1")
        captured = []
        replies = [
            {"memories": [{"memory_id": "memory / 1", "content": "Shared preference"}]},
            {"memory_id": "memory / 1", "deleted": True},
        ]

        def opener(request, timeout):
            captured.append(request)
            return FakeResponse(json.dumps(replies.pop(0)).encode())

        client._opener = opener
        self.assertEqual(client.search_memories(" coffee & tea "), [{"memory_id": "memory / 1", "content": "Shared preference"}])
        self.assertEqual(captured[0].get_header("Authorization"), "Bearer session-token")
        self.assertIn("query=coffee+%26+tea", captured[0].full_url)
        self.assertTrue(client.delete_memory("memory / 1"))
        self.assertTrue(captured[1].full_url.endswith("/v1/lila/memories/memory%20%2F%201"))
        self.assertEqual(captured[1].get_method(), "DELETE")


    def test_memory_inspection_and_controls_use_authenticated_core_routes(self):
        requests = []

        def opener(request, timeout):
            requests.append(request)
            path = request.full_url
            if "/client-session?" in path:
                return fake_local_identity()
            if "/search?" in path:
                body = {"memories": [{"memory_id": "record", "content": "Text", "state": "archived"}]}
            elif path.endswith("/evidence"):
                body = {"evidence": [{"conversation_id": "source", "message": {"sequence": 1, "content": "Original"}}]}
            elif path.endswith("/revisions"):
                body = {"revisions": [{"memory_id": "record", "content": "Old wording"}]}
            elif path.endswith("/state"):
                body = {"memory_id": "record", "content": "Text", "state": "active"}
            else:
                body = {"memory_id": "record", "saved": True}
            return FakeResponse(json.dumps(body).encode())

        client = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client.connect_local("lila_" + "T" * 43)
        requests.clear()
        self.assertEqual(client.search_memories("text", state="archived")[0]["state"], "archived")
        self.assertEqual(client.get_memory_evidence("record")[0]["message"]["content"], "Original")
        self.assertEqual(client.get_memory_revisions("record")[0]["content"], "Old wording")
        client.set_memory_state("record", "active")
        client.save_memory_content("record", "Updated wording")
        self.assertEqual([req.get_method() for req in requests], ["GET", "GET", "GET", "PUT", "PUT"])
        self.assertIn("state=archived", requests[0].full_url)
        self.assertEqual(json.loads(requests[3].data), {"state": "active"})
        self.assertEqual(json.loads(requests[4].data), {"content": "Updated wording"})


if __name__ == "__main__":
    unittest.main()
