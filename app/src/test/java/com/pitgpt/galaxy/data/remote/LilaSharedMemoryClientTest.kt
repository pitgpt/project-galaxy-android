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
