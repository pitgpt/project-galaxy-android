package com.pitgpt.galaxy.data.remote

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class LilaTaskDirectoryClientTest {
    private val id="11111111-2222-4333-8444-555555555555"
    private fun summary()=JSONObject().put("task_id",id).put("revision",3).put("identity_revision",2)
        .put("recorded_at_ms",10).put("state","outcome_unknown").put("objective","Fixture task")
        .put("autonomy","A1").put("checkpoint_count",0).put("plan_steps",1)
        .put("active_step",JSONObject.NULL).put("error_code","ambiguous_effect")
    private fun detail()=JSONObject().put("task_id",id).put("revision",3).put("identity_revision",2)
        .put("recorded_at_ms",10).put("state","outcome_unknown")
        .put("goal",JSONObject().put("objective","Fixture task").put("autonomy","A1")
            .put("deliverables",JSONArray().put("Fixture result")).put("acceptance",JSONArray().put("Known outcome")))
        .put("plan",JSONObject().put("steps",JSONArray().put(JSONObject().put("id","step-a").put("expected_result","Inspect fixture").put("verification","sha256"))))
        .put("checkpoints",JSONArray()).put("active_step",JSONObject.NULL).put("error_code","ambiguous_effect")
    @Test fun listAndDetailsAreReadOnlyAndUnknownOutcomeIsNotSuccess()=runBlocking {
        val api=FakeApi(listOf(JSONObject().put("tasks",JSONArray().put(summary())).put("next_cursor",JSONObject.NULL),detail()))
        val client=LilaTaskDirectoryClient(api)
        val listed=client.list().tasks.single()
        assertEquals("outcome_unknown",listed.state)
        assertEquals(0,listed.checkpointCount)
        val result=client.detail(listed.id)
        assertEquals("ambiguous_effect",result.summary.errorCode)
        assertEquals("Known outcome",result.acceptance.single())
        assertEquals(listOf("/v1/lila/tasks/directory?limit=25","/v1/lila/tasks/$id"),api.paths)
        assertFalse(result.toString().contains("Fixture task"))
    }
    @Test fun rejectsWrongIdAndUnexpectedState()=runBlocking {
        val wrong=detail().put("task_id","11111111-2222-4333-8444-666666666666")
        expectError{LilaTaskDirectoryClient(FakeApi(listOf(wrong))).detail(id)}
        val invalid=summary().put("state","success_by_guess")
        expectError{LilaTaskDirectoryClient(FakeApi(listOf(JSONObject().put("tasks",JSONArray().put(invalid)).put("next_cursor",JSONObject.NULL)))).list()}
    }
    private suspend fun expectError(block:suspend ()->Unit){
        try{block()}catch(_:GalaxyApiException){return};fail("invalid result accepted")
    }
    private class FakeApi(responses:List<JSONObject>):LilaImageApiTransport {
        private val remaining=java.util.ArrayDeque(responses)
        val paths=mutableListOf<String>()
        override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
            assertEquals("GET",method);assertNull(body);paths.add(path);return remaining.removeFirst()
        }
        override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
            throw AssertionError("unexpected binary call")
    }
}
