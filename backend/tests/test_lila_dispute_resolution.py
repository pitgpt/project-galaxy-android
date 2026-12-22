"""Owner-reviewed resolution is atomic and does not erase the rejected memory."""
import asyncio
from fastapi.testclient import TestClient
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from galaxy_backend.lila_core.memory import MemorySnippet
from galaxy_backend.main import create_app
from test_lila_core_api import FakeAuthenticator, FakeHttpClient, make_settings

def test_resolve_linked_dispute_atomically_requires_both_exact_revisions(tmp_path):
    store=SqliteLilaStore(tmp_path/"core.sqlite3",b"d"*32)
    async def seed():
        await store.save_memory(principal_id="user-a",memory=MemorySnippet(memory_id="first",content="I prefer tea.",
            state="disputed"))
        await store.save_memory(principal_id="user-a",memory=MemorySnippet(memory_id="second",content="I dislike tea.",
            state="disputed",related_memory_ids=("first",)))
        await store.save_memory(principal_id="user-a",memory=MemorySnippet(memory_id="first",content="I prefer tea.",
            state="disputed",related_memory_ids=("second",)))
        await store.save_memory(principal_id="user-a",memory=MemorySnippet(memory_id="third",content="I dislike coffee.",state="disputed",related_memory_ids=("first",)))
    asyncio.run(seed())
    app=create_app(settings=make_settings(),authenticator=FakeAuthenticator(),http_client=FakeHttpClient(),lila_store=store)
    owner={"Authorization":"Bearer user-a-token"};other={"Authorization":"Bearer user-b-token"}
    base="/v1/lila/memories/"
    with TestClient(app) as client:
        def edit(id):return client.get(base+id+"/edit",headers=owner).json()
        first=edit("first");second=edit("second")
        request={"keep_memory_id":"first","reject_memory_id":"second",
                 "keep_edit_token":first["edit_token"],"reject_edit_token":second["edit_token"]}
        path="/v1/lila/memory/resolve-dispute"
        unlinked={**request,"reject_memory_id":"third","reject_edit_token":edit("third")["edit_token"]}
        assert client.post(path,headers=owner,json=unlinked).status_code==409
        assert edit("first")==first
        assert client.put(base+"second/edit",headers=owner,json={"content":"I dislike black tea.","edit_token":second["edit_token"]}).status_code==200
        assert client.post(path,headers=owner,json=request).status_code==409
        assert edit("first")==first
        assert edit("second")["memory"]["state"]=="disputed"
        request["reject_edit_token"]=edit("second")["edit_token"]
        assert client.post(path,headers=other,json=request).status_code==409
        assert edit("first")==first
        resolved=client.post(path,headers=owner,json=request)
        assert resolved.status_code==200
        data=resolved.json()
        assert data["kept"]["memory_id"]=="first" and data["kept"]["state"]=="active"
        assert data["superseded"]["memory_id"]=="second" and data["superseded"]["state"]=="superseded"
        assert client.post(path,headers=owner,json=request).status_code==409
        assert edit("first")["memory"]["content"]=="I prefer tea."
        assert edit("second")["memory"]["content"]=="I dislike black tea."
        assert client.get(base+"first/revisions",headers=owner).json()["revisions"][0]["state"]=="disputed"
        assert client.get(base+"second/revisions",headers=owner).json()["revisions"][0]["state"]=="disputed"
        results=client.get(base+"search",headers=owner,params={"query":"tea","state":"active"}).json()["memories"]
        assert {r["memory_id"] for r in results}=={"first"}
