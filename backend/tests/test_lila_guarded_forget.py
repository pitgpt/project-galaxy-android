"""Exact owner-selected forgetting uses the existing exclusion and revocation path."""
import asyncio
from fastapi.testclient import TestClient
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.main import create_app
from test_lila_core_api import FakeAuthenticator, FakeHttpClient, make_settings

def test_forget_requires_current_edit_token_preserves_history_and_blocks_recall(tmp_path):
    store=SqliteLilaStore(tmp_path/"core.sqlite3",b"f"*32)
    async def seed():
        await store.append_turn(principal_id="user-a",conversation_id="fixture",user_message="I prefer observatories.",
                                assistant_message="Understood.")
        return await store.search_relevant_memories(principal_id="user-a",query="observatories",limit=8)
    memory=next(item for item in asyncio.run(seed()) if item.metadata and item.metadata.evidence)
    app=create_app(settings=make_settings(),authenticator=FakeAuthenticator(),http_client=FakeHttpClient(),lila_store=store)
    owner={"Authorization":"Bearer user-a-token"};other={"Authorization":"Bearer user-b-token"}
    base=f"/v1/lila/memories/{memory.memory_id}"
    with TestClient(app) as client:
        before=client.get(base+"/edit",headers=owner).json()
        stale=before["edit_token"]
        edit=client.put(base+"/edit",headers=owner,json={"content":"I prefer telescopes.","edit_token":stale})
        assert edit.status_code==200
        exact=edit.json()["edit_token"]
        assert exact!=stale
        assert client.post(base+"/forget",headers=owner,json={"edit_token":stale}).status_code==409
        assert client.get(base,headers=owner).status_code==200
        assert client.post(base+"/forget",headers=other,json={"edit_token":exact}).status_code==409
        assert client.get(base,headers=owner).status_code==200
        result=client.post(base+"/forget",headers=owner,json={"edit_token":exact})
        assert result.status_code==200 and result.json()=={"memory_id":memory.memory_id,"deleted":True}
        assert client.get(base,headers=owner).status_code==404
        assert "observatories" in client.get("/v1/lila/conversations/fixture/messages",headers=owner).text
        assert memory.memory_id not in client.get("/v1/lila/memories/search",headers=owner,params={"query":"observatories"}).text
        assert memory.memory_id not in client.get("/v1/lila/memories/search",headers=owner,params={"query":"telescopes"}).text
        assert client.get(base+"/edit",headers=owner).status_code==404
