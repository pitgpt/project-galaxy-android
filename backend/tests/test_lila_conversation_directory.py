"""Owner-scoped recent chat directory derived from existing committed receipts."""
from uuid import uuid4
from contextlib import closing
import sqlite3

import httpx
from test_lila_provider_registry import auth, create_payload, make_client, make_provider_http_client_factory


def test_directory_lists_only_owners_committed_chats_without_model_or_plaintext(tmp_path):
    outbound=[]
    async def handler(request):
        outbound.append(request)
        if request.method=="GET":
            return httpx.Response(200,json={"data":[{"id":"model-a"}]})
        return httpx.Response(200,json={"choices":[{"message":{"content":"private-synthetic-reply"}}]})
    client,store=make_client(tmp_path,provider_http_client_factory=make_provider_http_client_factory(handler,[]))
    def select(owner,chat):
        assert client.put(f"/v1/lila/conversations/{chat}/model",headers=auth(owner),
            json={"provider_id":"cloud-main","model_id":"model-a"}).status_code==200
    def send(owner,chat):
        assert client.post("/v1/lila/turns",headers={**auth(owner),"Idempotency-Key":str(uuid4())},
            json={"conversation_id":chat,"message":"private-synthetic-user-message"}).status_code==200
    with client:
        for owner in ("a","b"):
            assert client.post("/v1/lila/providers",headers=auth(owner),json=create_payload()).status_code==200
        select("a","chat-one");send("a","chat-one");send("a","chat-one")
        select("a","chat-two");send("a","chat-two")
        select("a","empty-chat")
        select("b","other-owner-chat");send("b","other-owner-chat")
        select("b","chat-one");send("b","chat-one")
        before=len(outbound)
        response=client.get("/v1/lila/conversations?limit=1",headers=auth())
        assert response.status_code==200,response.text
        first=response.json()
        assert len(first["conversations"])==1 and first["next_offset"]==1
        second=client.get("/v1/lila/conversations?limit=1&offset=1",headers=auth()).json()
        assert second["next_offset"] is None
        assert {first["conversations"][0]["conversation_id"],second["conversations"][0]["conversation_id"]}=={"chat-one","chat-two"}
        assert first["conversations"][0]["last_activity_epoch_millis"]>=second["conversations"][0]["last_activity_epoch_millis"]
        assert set(first["conversations"][0])=={"conversation_id","last_activity_epoch_millis"}
        assert "private-synthetic" not in response.text and "provider-secret" not in response.text
        b=client.get("/v1/lila/conversations",headers=auth("b"))
        assert {x["conversation_id"] for x in b.json()["conversations"]}=={"other-owner-chat","chat-one"}
        assert client.get("/v1/lila/conversations").status_code==401
        assert client.get("/v1/lila/conversations?limit=51",headers=auth()).status_code==422
        assert client.get("/v1/lila/conversations?offset=-1",headers=auth()).status_code==422
        # Invalid encrypted receipts never leak text or fabricate an ID, and
        # corrupt data for one owner cannot prevent another owner listing chats.
        with closing(sqlite3.connect(tmp_path/"lila.sqlite3")) as conn:
            conn.execute("UPDATE lila_turn_requests SET response_ciphertext=zeroblob(length(response_ciphertext)) "
                         "WHERE owner_key=? AND state='completed'",(store._owner_key("owner-a"),))
            conn.commit()
        bad=client.get("/v1/lila/conversations",headers=auth("a"))
        assert bad.status_code==503 and "private-synthetic" not in bad.text
        other=client.get("/v1/lila/conversations",headers=auth("b"))
        assert other.status_code==200
        assert {x["conversation_id"] for x in other.json()["conversations"]}=={"other-owner-chat","chat-one"}
        assert len(outbound)==before
