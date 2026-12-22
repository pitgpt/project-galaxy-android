"""Portable #147 review-only memory consolidation on the current encrypted store."""
import asyncio
import time

from galaxy_backend.lila_core.memory import MemoryMetadata,MemorySnippet
from test_lila_provider_registry import auth,make_client


def memory(identifier,content,*,kind="fact",layer="semantic",subject="fixture",state="active",**metadata):
    return MemorySnippet(memory_id=identifier,content=content,state=state,
        metadata=MemoryMetadata(kind=kind,subject=subject,layer=layer,confidence=1,observed_at_ms=1,**metadata))


def test_review_only_api_lists_exact_duplicates_without_owner_leak_or_mutation(tmp_path):
    client,store=make_client(tmp_path)
    a=memory("a","Private cobalt glass.")
    b=memory("b","private cobalt glass")
    rejected=memory("c","private cobalt glass",state="disputed")
    future=memory("future","private cobalt glass",valid_from_ms=int(time.time()*1000)+60_000)
    other=memory("owner-b","private cobalt glass")
    async def setup():
        for item in (a,b,rejected,future):
            await store.save_memory(principal_id="owner-a",memory=item)
        await store.save_memory(principal_id="owner-b",memory=other)
    asyncio.run(setup())
    with client:
        response=client.get("/v1/lila/memory/consolidation/proposals",headers=auth())
        assert response.status_code==200,response.text
        proposals=response.json()["proposals"]
        assert [(r["first_memory_id"],r["second_memory_id"],r["reason"]) for r in proposals]==[("a","b","exact_text_duplicate")]
        assert proposals[0]["requires_review"] is True and proposals[0]["mutation_applied"] is False
        assert "Private cobalt" not in response.text and "owner-b" not in response.text
        assert response.headers["cache-control"]=="no-store"
        assert client.get("/v1/lila/memory/consolidation/proposals",headers=auth("b")).json()["proposals"]==[]
        assert client.get("/v1/lila/memory/consolidation/proposals").status_code==401
        assert client.get("/v1/lila/memory/consolidation/proposals?min_similarity=nan",headers=auth()).status_code==422
    assert asyncio.run(store.get_memory(principal_id="owner-a",memory_id="a"))==a
    assert asyncio.run(store.get_memory(principal_id="owner-a",memory_id="b"))==b


def test_cache_only_semantic_review_uses_matching_profile_and_excludes_conflicting_kind(tmp_path):
    _,store=make_client(tmp_path)
    a=memory("a","The cup is cobalt.")
    b=memory("b","The vessel is blue.")
    c=memory("c","Prefer a different cup",kind="preference")
    d=memory("d","Different subject",subject="other")
    async def exercise():
        for record in (a,b,c,d):
            await store.save_memory(principal_id="owner-a",memory=record)
        await store.save_cached_memory_vectors(principal_id="owner-a",cache_namespace="fixture-profile",
            populated=((a,(1.,0.)),(b,(.999,.01)),(c,(1.,0.)),(d,(1.,0.))))
        plan=await store.propose_memory_consolidation(principal_id="owner-a",cache_namespace="fixture-profile")
        assert [(x.first_memory_id,x.second_memory_id,x.reason) for x in plan.proposals]==[("a","b","semantic_overlap")]
        absent=await store.propose_memory_consolidation(principal_id="owner-a",cache_namespace="other-profile")
        assert absent.proposals==()
        assert await store.get_memory(principal_id="owner-a",memory_id="b")==b
    asyncio.run(exercise())
