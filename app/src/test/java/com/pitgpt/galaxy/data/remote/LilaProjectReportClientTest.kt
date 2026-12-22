package com.pitgpt.galaxy.data.remote

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class LilaProjectReportClientTest {
    private val id="00000000-0000-0000-0000-000000000001"
    private val other="00000000-0000-0000-0000-000000000002"
    private val commit="a".repeat(40)
    private fun response()=JSONObject().put("protocol_version",1).put("review_id",id)
        .put("request",JSONObject().put("workspace_id","project").put("requested_commit",commit))
        .put("assessment","correct_revision").put("observed_commit",commit)

    @Test fun lookupIsReadOnlyAndAcceptsOnlyTheExactCoherentReport()=runBlocking{
        val api=Fake(response())
        val client=LilaProjectReportClient(api)
        val report=client.read(id)
        assertEquals(id,report.id)
        assertEquals(commit,report.observedCommit)
        assertEquals(listOf("GET /v1/lila/experiences/test-receipts/reviews/$id"),api.calls)
        api.reply=response().put("review_id",other)
        reject{client.read(id)}
        api.reply=response().put("observed_commit","b".repeat(40))
        reject{client.read(id)}
        val before=api.calls.size
        reject{client.read("../$id")}
        assertEquals(before,api.calls.size)
    }

    @Test fun recordsOnlyTheSelectedTaskRevisionAndStepAfterConfirmation()=runBlocking{
        val evidence=LilaTaskReportEvidence("project",other,7,"checks",commit)
        val task=LilaTaskDetail(
            LilaTaskSummary(other,7,1,"completed","Fixture","A2",1,1,null,null),
            emptyList(),emptyList(),listOf(LilaTaskStep("checks","verified","project_tests")),
            listOf(LilaTaskCheckpoint("checks","process",0,"d".repeat(64),commit)),workspaceId="project")
        assertEquals(evidence,task.reportEvidence())
        assertNull(task.copy(summary=task.summary.copy(state="running")).reportEvidence())
        assertNull(task.copy(checkpoints=listOf(task.checkpoints.single().copy(exitCode=1))).reportEvidence())
        val selected=JSONObject().put("task_id",other).put("step_id","checks")
        val response=response().put("request",response().getJSONObject("request")
            .put("task_ids",org.json.JSONArray().put(other)).put("selected",selected))
            .put("sources",org.json.JSONArray().put(JSONObject().put("task_id",other).put("revision",7)))
        val api=Fake(response,allowPost=true)
        val client=LilaProjectReportClient(api)
        reject{client.record(evidence,false)}
        assertTrue(api.calls.isEmpty())
        assertEquals(id,client.record(evidence,true).id)
        assertEquals(listOf("POST /v1/lila/experiences/test-receipts/reviews"),api.calls)
        assertEquals(commit,api.sent.single().getString("requested_commit"))
        assertEquals("checks",api.sent.single().getJSONObject("selected").getString("step_id"))
        api.reply=JSONObject(response.toString()).put("sources",
            org.json.JSONArray().put(JSONObject().put("task_id",other).put("revision",8)))
        reject{client.record(evidence,true)}
    }

    private suspend fun reject(block:suspend ()->Unit){
        try{block();fail("unverified report accepted")}catch(_:GalaxyApiException){}
    }
    private class Fake(var reply:JSONObject,val allowPost:Boolean=false):LilaImageApiTransport {
        val calls=mutableListOf<String>()
        val sent=mutableListOf<JSONObject>()
        override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject{
            if(method=="POST" && allowPost) sent.add(checkNotNull(body)) else assertNull(body)
            assertNull(idempotencyKey)
            calls.add("$method $path")
            return reply
        }
        override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
            throw AssertionError("Unexpected binary request")
    }
}
