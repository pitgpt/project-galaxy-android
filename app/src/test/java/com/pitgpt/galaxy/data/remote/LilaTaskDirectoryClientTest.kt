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
    @Test fun taskConversationBindingComesFromCoreAndDoesNotGuessLegacyRows()=runBlocking{
        val chat="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        val older=summary().put("task_id","11111111-2222-4333-8444-666666666666")
        val page=JSONObject().put("tasks",JSONArray().put(summary().put("conversation_id",chat)).put(older))
            .put("next_cursor",JSONObject.NULL)
        val detail=detail().also{it.getJSONObject("goal").put("conversation_id",chat)}
        val client=LilaTaskDirectoryClient(FakeApi(listOf(page,detail)))
        val rows=client.list().tasks
        assertEquals(chat,rows.first().conversationId)
        assertNull(rows.last().conversationId)
        assertEquals(chat,client.detail(id).summary.conversationId)
    }
    @Test fun refreshSelectedTaskUsesOnlyReadAndRejectsRollbackOrUnchangedRevisionMutation()=runBlocking{
        val original=detail().put("state","running")
        val revised=detail().put("revision",4).put("state","completed").put("error_code",JSONObject.NULL)
        val api=FakeApi(listOf(original,revised,original,detail().put("revision",4).put("state","cancelled")))
        val client=LilaTaskDirectoryClient(api)
        val before=client.detail(id)
        assertTrue(client.canMonitor(before.summary))
        val after=client.refreshDetail(before)
        assertEquals("completed",after.summary.state);assertFalse(client.canMonitor(after.summary))
        expectError{client.refreshDetail(after)}
        expectError{client.refreshDetail(after)}
        assertEquals(List(4){"/v1/lila/tasks/$id"},api.paths)
    }
    @Test fun rejectsWrongIdAndUnexpectedState()=runBlocking {
        val wrong=detail().put("task_id","11111111-2222-4333-8444-666666666666")
        expectError{LilaTaskDirectoryClient(FakeApi(listOf(wrong))).detail(id)}
        val invalid=summary().put("state","success_by_guess")
        expectError{LilaTaskDirectoryClient(FakeApi(listOf(JSONObject().put("tasks",JSONArray().put(invalid)).put("next_cursor",JSONObject.NULL)))).list()}
    }
    @Test fun cancelRequiresExplicitConfirmationAndExactRevision()=runBlocking {
        val response=detail().put("state","cancelled").put("revision",4).put("error_code",JSONObject.NULL)
        val api=CancelApi(response)
        val client=LilaTaskDirectoryClient(api)
        val task=LilaTaskSummary(id,3,2,"running","Fixture task","A1",0,1,"step-a",null)
        expectError{client.cancel(task,confirmed=false)}
        assertEquals(0,api.count)
        val result=client.cancel(task,confirmed=true)
        assertEquals("cancelled",result.summary.state)
        assertEquals(1,api.count)
        expectError{client.cancel(result.summary,confirmed=true)}
        assertEquals(1,api.count)
    }
    private class CancelApi(private val response:JSONObject):LilaImageApiTransport {
        var count=0
        override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
            count++;assertEquals("POST",method);assertTrue(path.endsWith("/cancel"));assertEquals(3L,body!!.getLong("revision"));return response
        }
        override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
            throw AssertionError("unexpected binary call")
    }
    @Test fun A0CreationUsesOneExplicitIdempotentPlanOnlyRequest()=runBlocking {
        val chat="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        val response=detail().put("state","created").put("revision",1)
            .put("plan",JSONObject.NULL).put("error_code",JSONObject.NULL)
        val goal=response.getJSONObject("goal")
        goal.put("objective","Fixture task").put("autonomy","A0").put("conversation_id",chat)
            .put("workspace_id",JSONObject.NULL).put("evidence",JSONArray()).put("remember_verified_outcome",false)
        val api=CreateApi(response)
        val client=LilaTaskDirectoryClient(api)
        val draft=LilaPlanOnlyDraft("Fixture task","Fixture result","Known outcome",chat,
            "bbbbbbbb-1111-4222-8333-cccccccccccc")
        expectError{client.createPlanOnly(draft,confirmed=false)}
        assertEquals(0,api.count)
        val created=client.createPlanOnly(draft,confirmed=true)
        assertEquals("A0",created.summary.autonomy)
        assertEquals("created",created.summary.state)
        assertEquals(1,api.count)
    }
    @Test fun executableCreationUsesAvailableOwnerOptionsAndExplicitIdempotentA1Only()=runBlocking {
        val chat="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        val key="bbbbbbbb-1111-4222-8333-cccccccccccc"
        val response=detail().put("state","created").put("revision",1)
            .put("plan",JSONObject.NULL).put("error_code",JSONObject.NULL)
        val evidence=JSONObject().put("path","fixtures/test.txt").put("check","sha256")
            .put("expected_sha256","a".repeat(64)).put("expected_git_commit",JSONObject.NULL)
        response.getJSONObject("goal").put("conversation_id",chat).put("workspace_id","fixture")
            .put("remember_verified_outcome",false).put("evidence",JSONArray().put(evidence))
        var calls=0
        val api=object:LilaImageApiTransport{
            override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject{
                calls++
                if(calls==1){
                    assertEquals("GET",method);assertEquals("/v1/lila/tasks/execution-options",path)
                    return JSONObject().put("workspaces",JSONArray().put("fixture")).put("checks",JSONArray().put("sha256").put("created_empty_file").put("exit_zero"))
                }
                assertEquals("POST",method);assertEquals("/v1/lila/tasks",path)
                assertEquals(key,idempotencyKey);assertEquals("A1",body!!.getString("autonomy"))
                assertEquals("fixture",body.getString("workspace_id"))
                assertEquals(evidence.toString(),body.getJSONArray("evidence").getJSONObject(0).toString())
                assertFalse(body.getBoolean("remember_verified_outcome"))
                assertFalse(body.has("approval"));assertFalse(body.has("grant"))
                return response
            }
            override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
                throw AssertionError("unexpected binary call")
        }
        val client=LilaTaskDirectoryClient(api)
        val options=client.executionOptions()
        assertEquals(listOf("sha256"),options.checks)
        val draft=LilaExecutableDraft("Fixture task","Fixture result","Known outcome",chat,"fixture",
            "fixtures/test.txt","sha256","a".repeat(64),null,key)
        expectError{client.createExecutable(draft,options,false)}
        expectError{client.createExecutable(draft.copy(path="../secret"),options,true)}
        expectError{client.createExecutable(draft.copy(workspaceId="other"),options,true)}
        expectError{client.createExecutable(draft.copy(check="created_empty_file",expectedSha256=null),
            LilaTaskExecutionOptions(listOf("fixture"),listOf("created_empty_file")),true)}
        expectError{client.createExecutable(draft.copy(check="exit_zero",expectedSha256=null),
            LilaTaskExecutionOptions(listOf("fixture"),listOf("exit_zero")),true)}
        assertEquals(1,calls)
        assertEquals("A1",client.createExecutable(draft,options,true).summary.autonomy)
        assertEquals(2,calls)
    }
    @Test fun executableA2CreationExposesSideEffectOnlyInA2AndNeverApprovesPlan()=runBlocking{
        val chat="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        val key="bbbbbbbb-1111-4222-8333-cccccccccccc"
        val evidence=JSONObject().put("path","new.txt").put("check","created_empty_file")
            .put("expected_sha256",JSONObject.NULL).put("expected_git_commit",JSONObject.NULL)
        val reply=detail().put("state","created").put("revision",1)
            .put("plan",JSONObject.NULL).put("error_code",JSONObject.NULL)
        reply.getJSONObject("goal").put("autonomy","A2").put("conversation_id",chat).put("workspace_id","fixture")
            .put("remember_verified_outcome",true).put("evidence",JSONArray().put(evidence))
        var calls=0
        val api=object:LilaImageApiTransport{
            override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject{
                calls++
                if(calls==1){
                    assertEquals("GET",method);assertEquals("/v1/lila/tasks/execution-options?autonomy=A2",path)
                    return JSONObject().put("workspaces",JSONArray().put("fixture")).put("checks",JSONArray().put("created_empty_file"))
                }
                assertEquals("POST",method);assertEquals("/v1/lila/tasks",path)
                assertEquals(key,idempotencyKey);assertEquals("A2",body!!.getString("autonomy"))
                assertEquals(evidence.toString(),body.getJSONArray("evidence").getJSONObject(0).toString())
                assertFalse(body.has("grant"));assertFalse(body.has("approval"));assertTrue(body.getBoolean("remember_verified_outcome"))
                return reply
            }
            override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
                throw AssertionError("unexpected binary call")
        }
        val client=LilaTaskDirectoryClient(api)
        val options=client.executionOptions("A2")
        val draft=LilaExecutableDraft("Fixture task","Fixture result","Known outcome",chat,"fixture",
            "new.txt","created_empty_file",null,null,key,"A2",rememberVerifiedOutcome=true)
        expectError{client.createExecutable(draft,options,false)}
        expectError{client.createExecutable(draft.copy(autonomy="A1"),options,true)}
        expectError{client.createExecutable(draft.copy(path="."),options,true)}
        assertEquals(1,calls)
        assertEquals("A2",client.createExecutable(draft,options,true).summary.autonomy)
        assertEquals(2,calls)
    }
    @Test fun executablePlanRetainsOrderAndExactMultipleEvidenceCriteria()=runBlocking{
        val chat="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee";val key="bbbbbbbb-1111-4222-8333-cccccccccccc"
        val first=JSONObject().put("path","notes.txt").put("check","sha256").put("expected_sha256","a".repeat(64)).put("expected_git_commit",JSONObject.NULL)
        val second=JSONObject().put("path","other.txt").put("check","regular_file").put("expected_sha256",JSONObject.NULL).put("expected_git_commit",JSONObject.NULL)
        val evidence=JSONArray().put(first).put(second)
        val response=detail().put("state","created").put("revision",1).put("plan",JSONObject.NULL).put("error_code",JSONObject.NULL)
        response.getJSONObject("goal").put("conversation_id",chat).put("workspace_id","fixture")
            .put("acceptance",JSONArray().put("Known outcome").put("Other exists"))
            .put("remember_verified_outcome",false).put("evidence",evidence)
        var calls=0
        val api=object:LilaImageApiTransport{
            override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject{
                calls++;assertEquals("POST",method);assertEquals(key,idempotencyKey)
                assertEquals(evidence.toString(),body!!.getJSONArray("evidence").toString())
                assertEquals("Other exists",body.getJSONArray("acceptance").getString(1))
                return response
            }
            override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
                throw AssertionError()
        }
        val client=LilaTaskDirectoryClient(api)
        val options=LilaTaskExecutionOptions(listOf("fixture"),listOf("sha256","regular_file"))
        val extra=LilaExecutableCriterion("Other exists","other.txt","regular_file",null,null)
        val draft=LilaExecutableDraft("Fixture task","Fixture result","Known outcome",chat,"fixture",
            "notes.txt","sha256","a".repeat(64),null,key,additionalCriteria=listOf(extra))
        expectError{client.createExecutable(draft.copy(additionalCriteria=listOf(extra,extra)),options,true)}
        expectError{client.createExecutable(draft.copy(additionalCriteria=listOf(extra.copy(path="../secret"))),options,true)}
        assertEquals(0,calls)
        assertEquals(listOf("Known outcome","Other exists"),client.createExecutable(draft,options,true).acceptance)
        assertEquals(1,calls)
    }
    private class CreateApi(private val response:JSONObject):LilaImageApiTransport {
        var count=0
        override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
            count++;assertEquals("POST",method);assertEquals("/v1/lila/tasks",path)
            assertEquals("bbbbbbbb-1111-4222-8333-cccccccccccc",idempotencyKey)
            assertEquals("A0",body!!.getString("autonomy"))
            assertTrue(body.isNull("workspace_id"))
            assertEquals(0,body.getJSONArray("evidence").length())
            assertFalse(body.getBoolean("remember_verified_outcome"))
            assertEquals("Fixture task",body.getString("objective"))
            return response
        }
        override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
            throw AssertionError("unexpected binary call")
    }
    @Test fun eventJournalIsOwnerTaskBoundAndPreservesOrderedRevisions()=runBlocking {
        fun event(revision:Int,state:String)=JSONObject().put("revision",revision).put("recorded_at_ms",10)
            .put("state",state).put("checkpoint_count",0).put("active_step",JSONObject.NULL).put("error_code",JSONObject.NULL)
        val api=FakeApi(listOf(JSONObject().put("task_id",id).put("events",JSONArray().put(event(1,"created")))
            .put("next_after",1),JSONObject().put("task_id",id).put("events",JSONArray().put(event(2,"cancelled")))
            .put("next_after",JSONObject.NULL)))
        val client=LilaTaskDirectoryClient(api)
        val page=client.events(id)
        assertEquals(1L,page.events.single().revision)
        assertEquals(1L,page.nextAfter)
        val next=client.events(id,after=1)
        assertEquals("cancelled",next.events.single().state)
        assertNull(next.nextAfter)
        assertEquals(listOf("/v1/lila/tasks/$id/event-directory?after=0&limit=25",
            "/v1/lila/tasks/$id/event-directory?after=1&limit=25"),api.paths)
        val duplicate=JSONObject().put("task_id",id).put("events",JSONArray().put(event(1,"created")).put(event(1,"created")))
            .put("next_after",JSONObject.NULL)
        expectError{LilaTaskDirectoryClient(FakeApi(listOf(duplicate))).events(id)}
    }
    private fun reviewResponse(sourceRevision:Int=3,reflect:Boolean=true):JSONObject {
        val exp="11111111-2222-4333-8444-777777777777"
        val experience=JSONObject().put("protocol_version",1).put("experience_id",exp)
            .put("source_id",id).put("source_revision",sourceRevision).put("identity_revision",2)
            .put("recorded_at_ms",10).put("state","outcome_unknown").put("assessment","inconclusive")
            .put("checks",JSONArray().put(JSONObject().put("criterion_index",0).put("check","sha256")
                .put("assessment","not_observed")))
        val reflection=JSONObject().put("protocol_version",1).put("experience_id",exp).put("status","completed")
            .put("findings",JSONArray().put("missing_verification").put("cause_unconfirmed"))
            .put("mismatch_criteria",JSONArray()).put("recorded_at_ms",11)
        return JSONObject().put("experience",experience).put("reflection",if(reflect)reflection else JSONObject.NULL)
    }
    @Test fun exactTaskReviewReadsEvidenceAndNeverClaimsUnknownAsVerified()=runBlocking{
        val task=LilaTaskSummary(id,3,2,"outcome_unknown","fixture","A1",0,1,null,"ambiguous_effect")
        val api=FakeApi(listOf(reviewResponse(reflect=false),reviewResponse()))
        val client=LilaTaskDirectoryClient(api)
        assertNull(client.review(task).reflection)
        val review=client.review(task)
        assertEquals("inconclusive",review.assessment)
        assertEquals("not_observed",review.checks.single().assessment)
        assertEquals(listOf("missing_verification","cause_unconfirmed"),review.reflection?.findings)
        assertEquals(List(2){"/v1/lila/experiences/tasks/$id/3"},api.paths)
        expectError{LilaTaskDirectoryClient(FakeApi(listOf(reviewResponse(sourceRevision=4)))).review(task)}
        val invalid=reviewResponse()
        invalid.getJSONObject("experience").put("assessment","verified")
        expectError{LilaTaskDirectoryClient(FakeApi(listOf(invalid))).review(task)}
    }
    @Test fun executablePlanReviewExposesExactPlanThenPostsOnlyExplicitBoundApproval()=runBlocking{
        val candidate=detail().put("state","awaiting_approval").put("error_code",JSONObject.NULL).put("project_image_id",JSONObject.NULL)
        val goal=candidate.getJSONObject("goal")
        goal.put("protocol_version",1).put("constraints",JSONArray()).put("dependencies",JSONArray())
            .put("workspace_id","fixture").put("conversation_id",JSONObject.NULL).put("remember_verified_outcome",false)
            .put("priority",0).put("budget",JSONObject().put("steps",8).put("seconds",120).put("tokens",2048).put("output_bytes",32768))
            .put("evidence",JSONArray().put(JSONObject().put("path","notes.txt").put("check","sha256")
                .put("expected_sha256",JSONObject.NULL).put("expected_git_commit",JSONObject.NULL)))
        val digest="a".repeat(64)
        val plan=candidate.getJSONObject("plan").put("protocol_version",1).put("plan_id","aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
            .put("revision",1).put("digest",digest).put("planning_lesson",JSONObject.NULL).put("recovery_generation",JSONObject.NULL)
        plan.getJSONArray("steps").getJSONObject(0).put("tool_id","workspace.read").put("tool_version",1)
            .put("arguments",JSONObject().put("path","notes.txt")).put("dependencies",JSONArray())
            .put("timeout_seconds",5).put("retry_limit",0)
        val queued=JSONObject(candidate.toString()).put("revision",4).put("state","queued")
        var calls=0
        val api=object:LilaImageApiTransport{
            override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
                calls++
                if(method=="GET"){assertEquals("/v1/lila/tasks/$id",path);assertNull(body);return candidate}
                assertEquals("POST",method);assertEquals("/v1/lila/tasks/$id/approvals",path)
                assertEquals(3L,body!!.getLong("revision"));assertEquals(digest,body.getString("digest"))
                assertEquals("approve",body.getString("decision"));assertEquals(120,body.getInt("ttl_seconds"))
                return queued
            }
            override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse=throw AssertionError()
        }
        val client=LilaTaskDirectoryClient(api)
        val review=client.reviewExecutablePlan(id)
        assertEquals(digest,review.digest);assertTrue(review.steps.single().contains("notes.txt"))
        assertTrue(review.goalJson.contains("expected_sha256"));assertTrue(review.planJson.contains("workspace.read"))
        expectError{client.approveReviewedPlan(review,false)}
        assertEquals(1,calls)
        val approved=client.approveReviewedPlan(review,true)
        assertEquals("queued",approved.summary.state);assertEquals(4L,approved.summary.revision)
        assertEquals(2,calls)
        val incomplete=JSONObject(candidate.toString())
        incomplete.getJSONObject("plan").getJSONArray("steps").getJSONObject(0).remove("arguments")
        expectError{LilaTaskDirectoryClient(FakeApi(listOf(incomplete))).reviewExecutablePlan(id)}
    }
    @Test fun replanRequiresCurrentRevisionAndExplicitIntentWithoutGrant()=runBlocking{
        val raw=detail().put("state","failed").put("error_code","planner")
        val response=JSONObject(raw.toString()).put("revision",4).put("state","planning")
            .put("error_code",JSONObject.NULL).put("plan",JSONObject.NULL)
        var calls=0
        val api=object:LilaImageApiTransport{
            override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject{
                calls++
                if(method=="GET")return raw
                assertEquals("POST",method);assertEquals("/v1/lila/tasks/$id/replan",path)
                assertEquals(setOf("revision"),body!!.keys().asSequence().toSet())
                assertEquals(3L,body.getLong("revision"))
                return response
            }
            override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
                throw AssertionError()
        }
        val client=LilaTaskDirectoryClient(api)
        val before=client.detail(id)
        expectError{client.replan(before,false)}
        expectError{client.replan(before.copy(summary=before.summary.copy(state="outcome_unknown")),true)}
        assertEquals(1,calls)
        val revised=client.replan(before,true)
        assertEquals("planning",revised.summary.state)
        assertEquals(0,revised.summary.checkpointCount)
        assertEquals(2,calls)
    }
    @Test fun revokePauseAndResumeRequireExactOwnerDecisionAndDoNotClaimUnknownSuccess()=runBlocking{
        val raw=detail().put("state","running")
        val response=JSONObject(raw.toString()).put("revision",4).put("state","outcome_unknown")
        val summary=LilaTaskSummary(id,3,2,"running","Fixture task","A1",0,1,null,"ambiguous_effect")
        val review=LilaReviewedTaskPlan(summary,"aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",1,"a".repeat(64),"fixture",null,
            raw.getJSONObject("goal").toString(2),raw.getJSONObject("plan").toString(2),listOf("read"),false)
        val paths=mutableListOf<String>()
        val api=object:LilaImageApiTransport{
            override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
                paths.add(path)
                if(method=="GET")return raw
                assertEquals("POST",method);assertEquals(3L,body!!.getLong("revision"))
                if(path.endsWith("/approvals")){assertEquals("revoke",body.getString("decision"));assertEquals("a".repeat(64),body.getString("digest"))}
                return response
            }
            override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse=throw AssertionError()
        }
        val client=LilaTaskDirectoryClient(api)
        expectError{client.reviewPlanDecision(review,"reject",true)}
        expectError{client.reviewPlanDecision(review,"revoke",false)}
        assertTrue(paths.isEmpty())
        assertEquals("outcome_unknown",client.reviewPlanDecision(review,"revoke",true).summary.state)
        val current=client.detail(id)
        expectError{client.control(current,"resume",true)}
        expectError{client.control(current,"pause",false)}
        assertEquals("outcome_unknown",client.control(current,"pause",true).summary.state)
        assertEquals(listOf("/v1/lila/tasks/$id/approvals","/v1/lila/tasks/$id","/v1/lila/tasks/$id/pause"),paths)
        val paused=current.copy(summary=current.summary.copy(state="paused"))
        val resumeApi=object:LilaImageApiTransport{
            override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
                assertEquals("/v1/lila/tasks/$id/resume",path);assertEquals(3L,body!!.getLong("revision"))
                return JSONObject(response.toString()).put("state","awaiting_approval")
            }
            override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse=throw AssertionError()
        }
        assertEquals("awaiting_approval",LilaTaskDirectoryClient(resumeApi).control(paused,"resume",true).summary.state)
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
