"""Desktop image history is read from the same authenticated Core conversation."""
import hashlib
import io
import json
import unittest
from uuid import uuid4

from desktop.lila_windows.client import AuthSession, ConnectionSettings, LilaApiError, LilaClient

# Valid 1 x 1 PNG, used only as a binary fixture.
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082")

class Response(io.BytesIO):
    def __init__(self, value, mime="application/json"):
        super().__init__(value)
        self.headers = {"Content-Type": mime}


class ImageClientTests(unittest.TestCase):
    def setUp(self):
        self.job_id = str(uuid4())
        self.job = {
            "job_id": self.job_id, "conversation_id": "chat-a",
            "state": "completed", "prompt": "A forest",
            "asset": {"mime_type": "image/png", "width": 1, "height": 1,
                      "byte_size": len(PNG), "sha256": hashlib.sha256(PNG).hexdigest()},
        }
        self.calls = []
        self.page = {"conversation_id": "chat-a", "jobs": [self.job], "next_cursor": None}
        self.asset = PNG
        self.mime = "image/png"

        def opener(request, timeout):
            self.calls.append(request)
            if request.full_url.endswith("/asset"):
                return Response(self.asset, self.mime)
            return Response(json.dumps(self.page).encode())

        self.client = LilaClient(ConnectionSettings("http://127.0.0.1:8000"), opener=opener)
        self.client.session = AuthSession("fixture", "owner-a")

    def test_reads_authenticated_conversation_image_history_and_verified_png(self):
        result = self.client.get_image_history("chat-a")
        self.assertEqual(result["jobs"], [self.job])
        self.assertEqual(self.client.get_image_asset(self.job), PNG)
        self.assertIn("conversation_id=chat-a", self.calls[0].full_url)
        self.assertTrue(self.calls[1].full_url.endswith(f"/{self.job_id}/asset"))
        self.assertTrue(all(r.get_header("Authorization") == "Bearer fixture" for r in self.calls))

    def test_rejects_cross_conversation_or_duplicate_job_in_history(self):
        self.job["conversation_id"] = "chat-b"
        with self.assertRaises(LilaApiError):
            self.client.get_image_history("chat-a")
        self.job["conversation_id"] = "chat-a"
        self.page["jobs"] = [self.job, self.job]
        with self.assertRaises(LilaApiError):
            self.client.get_image_history("chat-a")

    def test_rejects_wrong_image_hash_or_type(self):
        self.asset = PNG[:-1] + b"\x00"
        with self.assertRaises(LilaApiError):
            self.client.get_image_asset(self.job)
        self.asset = PNG
        self.mime = "text/html"
        with self.assertRaises(LilaApiError):
            self.client.get_image_asset(self.job)


def test_export_verified_png_never_overwrites_or_writes_bad_digest(tmp_path):
    import pytest
    from desktop.lila_windows.image_window import export_verified_png
    target=tmp_path/"fixture.png"
    digest=hashlib.sha256(PNG).hexdigest()
    with pytest.raises(ValueError):export_verified_png(target,PNG,"0"*64)
    assert not target.exists()
    export_verified_png(target,PNG,digest)
    assert target.read_bytes()==PNG
    with pytest.raises(FileExistsError):export_verified_png(target,PNG,digest)
    assert target.read_bytes()==PNG


def test_desktop_viewer_fit_is_bounded_and_original_dimensions_are_preserved():
    import pytest
    from desktop.lila_windows.image_window import preview_subsample
    assert preview_subsample(1024,768)==3
    assert preview_subsample(480,240)==1
    assert preview_subsample(1,1)==1
    for size in ((0,1),(8192,8192),(True,1)):
        with pytest.raises(ValueError):preview_subsample(*size)


def test_timeline_focus_keeps_fresh_job_and_rejects_another_conversation():
    import pytest
    from desktop.lila_windows.image_window import focused_image_job
    job_id=str(uuid4())
    snapshot={"job_id":job_id,"conversation_id":"chat-a","state":"queued"}
    current={**snapshot,"state":"completed"}
    assert focused_image_job("chat-a",snapshot,{job_id:current})==current
    assert focused_image_job("chat-a",snapshot,{})==snapshot
    with pytest.raises(ValueError):focused_image_job("chat-b",snapshot,{})
    with pytest.raises(ValueError):focused_image_job("chat-a",{**snapshot,"job_id":"bad"},{})


class ImageWindowScopeTests(unittest.TestCase):
    def test_scope_accepts_only_original_session_and_navigation(self):
        from desktop.lila_windows.image_window import ImageHistoryScope
        from types import SimpleNamespace
        session = AuthSession("fixture", "owner-a")
        client = SimpleNamespace(session=session)
        scope = ImageHistoryScope(client, session, "chat-a", 3)
        self.assertTrue(scope.matches(client, "chat-a", 3))
        self.assertFalse(scope.matches(client, "chat-b", 3))
        self.assertFalse(scope.matches(client, "chat-a", 4))
        client.session = AuthSession("new-fixture", "owner-a")
        self.assertFalse(scope.matches(client, "chat-a", 3))


class ImageSubmissionTests(unittest.TestCase):
    def test_cancel_only_confirmed_queued_job_in_original_conversation(self):
        job_id=str(uuid4())
        queued={"job_id":job_id,"conversation_id":"chat-a","state":"queued","prompt":"fixture",
                "negative_prompt":"","width":1024,"height":1024,"seed":None}
        replies=[{**queued,"state":"cancelled"},{**queued,"state":"queued"},{**queued,"state":"cancelled","conversation_id":"chat-b"}]
        calls=[]
        def opener(request,timeout):
            calls.append(request)
            return Response(json.dumps(replies.pop(0)).encode())
        client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
        client.session=AuthSession("fixture","owner-a")
        with self.assertRaises(ValueError):client.cancel_queued_image("chat-a",queued,confirmed=False)
        with self.assertRaises(ValueError):client.cancel_queued_image("chat-a",{**queued,"state":"running"},confirmed=True)
        with self.assertRaises(LilaApiError):client.cancel_queued_image("chat-b",queued,confirmed=True)
        self.assertEqual(calls,[])
        self.assertEqual(client.cancel_queued_image("chat-a",queued,confirmed=True)["state"],"cancelled")
        with self.assertRaises(LilaApiError):client.cancel_queued_image("chat-a",queued,confirmed=True)
        with self.assertRaises(LilaApiError):client.cancel_queued_image("chat-a",queued,confirmed=True)
        self.assertTrue(all(c.method=="POST" and c.full_url.endswith(f"/images/{job_id}/cancel") and
                            c.get_header("Authorization")=="Bearer fixture" for c in calls))

    def test_custom_image_parameters_bound_exact_request_and_receipt(self):
        from desktop.lila_windows.image_window import make_image_draft
        key=str(uuid4());job_id=str(uuid4())
        draft=make_image_draft("chat-a","portrait","noise","1024","1536","42",key)
        response={"job_id":job_id,"conversation_id":"chat-a","state":"queued","prompt":"portrait",
            "negative_prompt":"noise","width":1024,"height":1536,"seed":42}
        calls=[]
        def opener(request,timeout):
            calls.append(request)
            return Response(json.dumps(response).encode())
        client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
        client.session=AuthSession("fixture","owner-a")
        result=client.submit_image("chat-a",draft.prompt,draft.key,negative_prompt=draft.negative_prompt,width=draft.width,height=draft.height,seed=draft.seed)
        self.assertTrue(draft.matches(result))
        self.assertEqual(json.loads(calls[0].data),{k:response[k] for k in ("conversation_id","prompt","negative_prompt","width","height","seed")})
        self.assertEqual(calls[0].get_header("Idempotency-key"),key)
        self.assertFalse(draft.matches({**response,"seed":43}))
        auto=make_image_draft("chat-a","portrait","","1024","1536","",key)
        self.assertEqual(auto.seed,int.from_bytes(hashlib.sha256(key.encode()).digest()[:4],"big"))
        with self.assertRaises(ValueError):make_image_draft("chat-a","portrait","","2049","1536","",key)
        with self.assertRaises(ValueError):make_image_draft("chat-a","portrait","","1024","1536","4294967296",key)
        response["seed"]=43
        with self.assertRaises(LilaApiError):client.submit_image("chat-a",draft.prompt,draft.key,negative_prompt=draft.negative_prompt,width=draft.width,height=draft.height,seed=draft.seed)

    def test_submit_with_same_key_and_status_cannot_change_conversation(self):
        job_id = str(uuid4())
        key = str(uuid4())
        response = {"job_id": job_id, "conversation_id": "chat-a", "state": "queued",
                    "prompt": "The forest", "negative_prompt":"", "width":1024,"height":1024}
        calls=[]
        def opener(request, timeout):
            calls.append(request)
            return Response(json.dumps(response).encode())
        client = LilaClient(ConnectionSettings("http://127.0.0.1:8000"), opener=opener)
        client.session = AuthSession("fixture", "owner-a")
        first = client.submit_image("chat-a", "The forest", key)
        second = client.submit_image("chat-a", "The forest", key)
        self.assertEqual(first["job_id"], second["job_id"])
        self.assertEqual([r.get_header("Idempotency-key") for r in calls],[key,key])
        self.assertEqual(client.get_image_job("chat-a",job_id)["job_id"],job_id)
        response["conversation_id"]="chat-b"
        with self.assertRaises(LilaApiError):
            client.get_image_job("chat-a",job_id)


def test_receipt_checks_exact_key_using_get_only():
    key, job_id = str(uuid4()), str(uuid4())
    calls = []
    def opener(request, timeout):
        calls.append(request)
        return Response(json.dumps({"job_id":job_id,"conversation_id":"chat-a","state":"prepared"}).encode())
    client = LilaClient(ConnectionSettings("http://127.0.0.1:8000"), opener=opener)
    client.session = AuthSession("fixture", "owner-a")
    assert client.lookup_image_request("chat-a",key)["state"] == "prepared"
    assert len(calls) == 1 and calls[0].method == "GET"
    assert calls[0].get_header("Idempotency-key") == key
    assert "/v1/lila/image-requests?conversation_id=chat-a" in calls[0].full_url


def test_provider_config_can_be_read_saved_and_probed_without_returning_secrets():
    calls=[]
    responses=iter([
        {"provider_id":"comfyui","configured":True,"base_url":"http://127.0.0.1:8188","workflow":{"workflow_id":"fixture"},"has_bearer_token":True},
        {"provider_id":"comfyui","configured":True,"workflow_id":"fixture","has_bearer_token":True},
        {"provider_id":"comfyui","connection_reachable":True,"workflow_id":"fixture","available_checkpoints":[]},
    ])
    def opener(request, timeout):
        calls.append(request)
        return Response(json.dumps(next(responses)).encode())
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    client.session=AuthSession("fixture", "owner-a")
    config=client.get_image_provider_config()
    assert config["has_bearer_token"] is True
    client.save_image_provider_config("http://127.0.0.1:8188",config["workflow"])
    assert "bearer_token" not in json.loads(calls[1].data)
    assert client.probe_image_provider()["connection_reachable"] is True
    assert [r.method for r in calls]==["GET","PUT","POST"]
    assert calls[-1].full_url.endswith("/comfyui/test")


def test_desktop_sdxl_template_rejects_non_relative_checkpoint():
    import pytest
    from desktop.lila_windows.image_provider_window import sdxl_config
    for name in ("/a.safetensors", "../a.safetensors", r"C:\models\a.safetensors", "C:/a.safetensors"):
        with pytest.raises(ValueError):
            sdxl_config(name)
    template=sdxl_config("models/sdxl.safetensors")
    assert template["workflow_id"]=="lila.sdxl.v1"
    assert json.loads(template["workflow_json"])["4"]["inputs"]["ckpt_name"]=="models/sdxl.safetensors"

def test_client_identity_confirms_server_owner_and_expected_main_conversation():
    from desktop.lila_windows.client import stable_conversation_id
    owner="owner-a"
    conversation=stable_conversation_id(owner)
    calls=[]
    def opener(request, timeout):
        calls.append(request)
        return Response(json.dumps({"owner_id":owner,"character_id":"galaxy.default","conversation_id":conversation}).encode())
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    client.session=AuthSession("fixture",owner)
    identity=client.get_client_identity()
    assert identity["owner_id"]==owner and identity["conversation_id"]==conversation
    assert calls[0].method=="GET"
    assert calls[0].get_header("Authorization")=="Bearer fixture"


def test_private_core_ca_cannot_be_used_for_cleartext_remote_or_key_file(tmp_path):
    import pytest
    bad=tmp_path/"not-a-certificate.pem"
    bad.write_text("-----BEGIN PRIVATE KEY-----\nfixture\n-----END PRIVATE KEY-----")
    for settings in (
        ConnectionSettings("http://127.0.0.1:8000",local_ca_file=str(bad)),
        ConnectionSettings("https://remote.example","https://fixture.supabase.co","sb_publishable_fixture",local_ca_file=str(bad)),
    ):
        with pytest.raises(ValueError):settings.validated()
    with pytest.raises(ValueError):
        LilaClient(ConnectionSettings("https://127.0.0.1:8000",local_ca_file=str(bad)))


if __name__ == "__main__":
    unittest.main()


def test_text_provider_manager_crud_probe_and_explicit_selection():
    summary={"provider_id":"fixture","provider_type":"local","model_id":"model-a","capabilities":["chat"],"timeout_seconds":30.0,"enabled":True,"has_api_key":True}
    probe={"provider_id":"fixture","configured_model_id":"model-a","connection_reachable":True,"model_discovery_supported":True,"configured_model_available":True,"model_ids":["model-a","model-b"],"chat_completion_verified":False}
    replies=iter([{"providers":[summary]},summary,summary,probe,{"deleted":True}])
    calls=[]
    def opener(request,timeout):
        calls.append(request)
        return Response(json.dumps(next(replies)).encode())
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    client.session=AuthSession("fixture","owner-a")
    assert client.list_provider_settings()==[summary]
    client.save_text_provider("fixture","local","http://127.0.0.1:11434/v1","model-a",api_key="test-key",create=True)
    client.save_text_provider("fixture","local","http://127.0.0.1:11434/v1","model-a",create=False)
    assert client.probe_text_provider("fixture")["model_ids"]==["model-a","model-b"]
    client.delete_text_provider("fixture")
    assert [r.method for r in calls]==["GET","POST","PUT","POST","DELETE"]
    assert json.loads(calls[1].data)["api_key"]=="test-key"
    assert "api_key" not in json.loads(calls[2].data)
    assert all(r.get_header("Authorization")=="Bearer fixture" for r in calls)


def test_text_provider_selection_needs_exact_chat_and_route():
    import pytest
    value={"selected":True,"conversation_id":"chat-a","provider_id":"fixture","model_id":"model-a"}
    calls=[]
    def opener(request,timeout):
        calls.append(request)
        return Response(json.dumps(value).encode())
    client=LilaClient(ConnectionSettings("http://127.0.0.1:8000"),opener=opener)
    client.session=AuthSession("fixture","owner-a")
    assert client.select_text_provider_for_chat("chat-a","fixture","model-a")==value
    assert calls[-1].method=="PUT"
    value["model_id"]="unexpected-model"
    with pytest.raises(LilaApiError):
        client.select_text_provider_for_chat("chat-a","fixture","model-a")


def test_local_owner_managed_route_does_not_send_operator_model_override():
    from types import SimpleNamespace
    from desktop.lila_windows.app import LilaDesktopApp
    from desktop.lila_windows.route_draft_slots import Slots
    class Var:
        def __init__(self,value): self.value=value
        def get(self): return self.value
        def set(self,value): self.value=value
    provider={"provider_id":"cloud-fixture","provider_type":"cloud","model_id":"model-a"}
    app=object.__new__(LilaDesktopApp)
    app.client=SimpleNamespace(settings=ConnectionSettings("http://127.0.0.1:8000"))
    app._managed_local_catalog=True
    app.operation_busy=False
    app.conversation_id="conversation-a"
    app.navigation_generation=1
    app.navigation_history_ready=True
    app.pending=None
    app.route_slots=Slots()
    app.message=Var("hello")
    app.status=Var("")
    app.model_choice=Var("cloud-fixture — cloud — model-a")
    app.providers=[provider]
    app.history=[]
    app.report_review_id=None
    app.lesson_scope=None
    app._clear_report_attachment=lambda:None
    app._clear_lesson_scope=lambda:None
    app._transcript=lambda *_:None
    called=[]
    app._submit_pending=lambda:called.append(app.pending)
    assert app._strict_enabled()
    app._send()
    assert len(called)==1 and called[0][2] is None
    assert app.route_slots.pending.route==("cloud-fixture","model-a")
