package com.pitgpt.galaxy.data.remote

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import java.util.ArrayDeque

@RunWith(RobolectricTestRunner::class)
class LilaSharedMemoryClientTest {
    private val marker="a".repeat(64)
    private fun record(id:String="memory-a",text:String="fixture")=JSONObject()
        .put("memory_id",id).put("content",text).put("state","active")
        .put("metadata",JSONObject().put("kind","fact").put("layer","semantic"))

    @Test fun searchesAndGuardedEditPreservesExactRecordAndRevision()=runBlocking {
        val api=FakeApi(listOf(JSONObject().put("memories",JSONArray().put(record())),
            JSONObject().put("memory",record()).put("edit_token",marker),
            JSONObject().put("memory_id","memory-a").put("edit_token","b".repeat(64))))
        val client=LilaSharedMemoryClient(api)
        assertEquals("memory-a",client.search("cobalt glass","active").single().id)
        val edit=client.editState("memory-a")
        assertEquals(marker,edit.token)
        assertFalse(edit.toString().contains(marker))
        assertEquals("b".repeat(64),client.saveEdit(edit,"revised text"))
        assertEquals(listOf("GET","GET","PUT"),api.calls.map{it.method})
        assertTrue(api.calls[0].path.contains("query=cobalt%20glass"))
        assertEquals(marker,api.calls[2].body!!.getString("edit_token"))
        assertEquals("revised text",api.calls[2].body!!.getString("content"))
        assertFalse(api.calls[2].body!!.has("memory_id"))
    }

    @Test fun consolidationReviewRejectsMutationAndLoadsOnlyRequestedOwnerRecord()=runBlocking {
        val pair=JSONObject().put("first_memory_id","memory-a").put("second_memory_id","memory-b")
            .put("kind","fact").put("layer","semantic").put("similarity",1.0)
            .put("reason","exact_text_duplicate").put("requires_review",true).put("mutation_applied",false)
        val good=JSONObject().put("candidate_count",2).put("truncated",false).put("proposals",JSONArray().put(pair))
        val bad=JSONObject(good.toString()).also{it.getJSONArray("proposals").getJSONObject(0).put("mutation_applied",true)}
        val api=FakeApi(listOf(good,record("other"),bad))
        val client=LilaSharedMemoryClient(api)
        assertEquals("memory-b",client.proposals().single().secondId)
        expectError{client.get("memory-a")}
        expectError{client.proposals()}
        assertTrue(api.calls.all{it.method=="GET"})
    }

    @Test fun archiveRequiresConfirmedRecordStateAndCannotSubstituteId()=runBlocking {
        val api=FakeApi(listOf(record("memory-a").put("state","archived"),record("other").put("state","archived")))
        val client=LilaSharedMemoryClient(api)
        assertEquals("archived",client.setState("memory-a","archived").state)
        expectError{client.setState("memory-a","archived")}
        assertEquals("archived",api.calls[0].body!!.getString("state"))
    }

    @Test fun forgettingRequiresExplicitExactRevisionAndConfirmedResponse()=runBlocking{
        val api=FakeApi(listOf(JSONObject().put("memory",record()).put("edit_token",marker),
            JSONObject().put("memory_id","memory-a").put("deleted",true),
            JSONObject().put("memory_id","other").put("deleted",true)))
        val client=LilaSharedMemoryClient(api);val edit=client.editState("memory-a")
        expectError{client.forget(edit,false)}
        assertEquals(1,api.calls.size)
        client.forget(edit,true)
        assertEquals("POST",api.calls[1].method)
        assertEquals("/v1/lila/memories/memory-a/forget",api.calls[1].path)
        assertEquals(marker,api.calls[1].body!!.getString("edit_token"))
        expectError{client.forget(edit,true)}
    }
    @Test fun resolvesOnlyMutuallyLinkedDisputedExactRecordsAfterExplicitSelection()=runBlocking{
        val a=record("first","first value").put("state","disputed").put("related_memory_ids",JSONArray().put("second"))
        val b=record("second","second value").put("state","disputed").put("related_memory_ids",JSONArray().put("first"))
        val api=FakeApi(listOf(JSONObject().put("memory",a).put("edit_token",marker),
            JSONObject().put("memory",b).put("edit_token","b".repeat(64)),
            JSONObject().put("kept",JSONObject(a.toString()).put("state","active"))
                .put("superseded",JSONObject(b.toString()).put("state","superseded"))))
        val client=LilaSharedMemoryClient(api)
        val first=client.editState("first");val second=client.editState("second")
        expectError{client.resolveDispute(first,second,false)}
        assertEquals(2,api.calls.size)
        val result=client.resolveDispute(first,second,true)
        assertEquals("active",result.first.state);assertEquals("superseded",result.second.state)
        assertEquals("/v1/lila/memory/resolve-dispute",api.calls[2].path)
        assertEquals(marker,api.calls[2].body!!.getString("keep_edit_token"))
        assertEquals("b".repeat(64),api.calls[2].body!!.getString("reject_edit_token"))
    }
    @Test fun filtersKindLayerValidityAndRejectsMismatchedReturnedRecords()=runBlocking{
        val value=record().also{it.getJSONObject("metadata").put("valid_from_ms",100).put("valid_until_ms",200).put("confidence",0.9)}
        val responses=listOf(JSONObject().put("memories",JSONArray().put(value)),JSONObject().put("memories",JSONArray().put(value)))
        val api=FakeApi(responses);val client=LilaSharedMemoryClient(api)
        val found=client.search("tea","active","fact","semantic",150).single()
        assertEquals(100L,found.validFrom);assertEquals(200L,found.validUntil)
        assertTrue(api.calls[0].path.endsWith("&kind=fact&layer=semantic&valid_at_ms=150"))
        expectError{client.search("tea","active","fact","semantic",200)}
    }
    @Test fun verifiedTaskMemoryReadsExactSourceRevisionAndRejectsMismatchedReceipt()=runBlocking{
        val task="11111111-2222-4333-8444-555555555555"
        val id="agent-outcome-$task"
        val value=record(id).also{it.getJSONObject("metadata").put("kind","observation").put("layer","episodic")
            .put("origin","core_verified_task").put("task_evidence",JSONObject().put("task_id",task).put("task_revision",7))}
        fun experience(revision:Int,assessment:String)=JSONObject().put("experience",JSONObject()
            .put("protocol_version",1).put("source_id",task).put("source_revision",revision)
            .put("state","completed").put("assessment",assessment).put("checks",JSONArray().put(JSONObject()
                .put("criterion_index",0).put("check","sha256").put("assessment","satisfied"))))
        val api=FakeApi(listOf(value,experience(7,"verified"),experience(6,"verified"),experience(7,"inconclusive")))
        val client=LilaSharedMemoryClient(api)
        val memory=client.get(id)
        assertEquals(LilaMemoryTaskEvidence(task,7),memory.taskEvidence)
        assertEquals(1,client.verifyTaskMemorySource(memory))
        expectError{client.verifyTaskMemorySource(memory)}
        expectError{client.verifyTaskMemorySource(memory)}
        assertTrue(api.calls.all{it.method=="GET"})
        assertEquals("/v1/lila/experiences/tasks/$task/7",api.calls[1].path)
        val invalid=JSONObject(value.toString()).also{it.getJSONObject("metadata").put("origin",JSONObject.NULL)}
        expectError{LilaSharedMemoryClient(FakeApi(listOf(invalid))).get(id)}
    }
    private suspend fun expectError(block:suspend ()->Unit){
        try{block()}catch(_:GalaxyApiException){return}
        fail("expected safe Core error")
    }
    private data class Call(val method:String,val path:String,val body:JSONObject?)
    private class FakeApi(responses:List<JSONObject>):LilaImageApiTransport {
        private val remaining=ArrayDeque(responses)
        val calls=mutableListOf<Call>()
        override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
            calls.add(Call(method,path,body));return remaining.removeFirst()
        }
        override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
            throw AssertionError("unexpected binary call")
    }
}
