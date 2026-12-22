package com.pitgpt.galaxy.data.remote

import com.pitgpt.galaxy.core.model.ConversationMessage
import com.pitgpt.galaxy.core.model.MessageRole
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class LilaChatLessonClientTest {
    private val chat="11111111-2222-4333-8444-555555555555"
    private val evidence="11111111-2222-4333-8444-666666666666"
    private val identity="11111111-2222-4333-8444-777777777777"
    private val lesson="11111111-2222-4333-8444-888888888888"
    private val scope="project-notes"
    private fun lessonResponse(revision:Int,status:String)=JSONObject().put("scope",scope).put("lesson_id",lesson)
        .put("revision",revision).put("status",status).put("recorded_at_ms",10)
        .put("approved_format",if(status=="validated")"single_line" else JSONObject.NULL)
        .put("evidence",JSONArray().put(JSONObject().put("experience_id",evidence).put("response_format","single_line")))
    private fun correctionResponse()=JSONObject().put("conversation_id",chat).put("assistant_sequence",2).put("verdict","correction")
        .put("correction_sequence",3).put("protocol_version",1).put("feedback_identity_revision",1)
        .put("recorded_at_ms",10).put("experience_id",evidence).put("identity_id",identity)
    private class Api(responses:List<JSONObject>):LilaImageApiTransport {
        private val remaining=java.util.ArrayDeque(responses)
        val calls=mutableListOf<Triple<String,String,JSONObject?>>()
        override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
            calls.add(Triple(method,path,body));return remaining.removeFirst()
        }
        override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse=throw AssertionError()
    }
    private suspend fun expectError(action:suspend ()->Unit){try{action();fail("invalid operation accepted")}catch(_:GalaxyApiException){}}
    @Test fun correctionCandidateConfirmationAndRevocationAreExplicitSeparateActions()=runBlocking{
        val api=Api(listOf(correctionResponse(),lessonResponse(1,"candidate"),lessonResponse(2,"validated"),lessonResponse(3,"deactivated")))
        val client=LilaChatLessonClient(api)
        val answer=ConversationMessage("core-2","c",MessageRole.CHARACTER,"First line.\nSecond line.",0)
        val correction=ConversationMessage("core-3","c",MessageRole.USER,"fixture",1)
        expectError{client.propose(scope,"single_line",chat,answer,correction,false)}
        expectError{client.propose(scope,"single_line",chat,answer.copy(content="already one line"),correction,true)}
        assertTrue(api.calls.isEmpty())
        val candidate=client.propose(scope,"single_line",chat,answer,correction,true)
        assertEquals("candidate",candidate.status)
        assertEquals(2,api.calls.size)
        assertEquals("/v1/lila/experiences/chat-feedback",api.calls[0].second)
        assertEquals(evidence,api.calls[1].third!!.getString("experience_id"))
        expectError{client.confirm(candidate,"bullet_list",true)}
        expectError{client.confirm(candidate,"single_line",false)}
        assertEquals(2,api.calls.size)
        val confirmed=client.confirm(candidate,"single_line",true)
        assertEquals(2L,confirmed.revision)
        assertEquals(1L,api.calls[2].third!!.getLong("revision"))
        val revoked=client.deactivate(confirmed,true)
        assertEquals("deactivated",revoked.status)
        assertTrue(api.calls.last().second.endsWith("/deactivate?revision=2"))
    }
    @Test fun wrongScopeOrUnexpectedTransitionIsRejected()=runBlocking{
        val mismatch=lessonResponse(1,"candidate").put("scope","wrong")
        expectError{LilaChatLessonClient(Api(listOf(mismatch))).read(scope)}
        val api=Api(listOf(lessonResponse(1,"candidate"),lessonResponse(4,"validated")))
        val client=LilaChatLessonClient(api)
        val candidate=client.read(scope)
        expectError{client.confirm(candidate,"single_line",true)}
        assertEquals("GET",api.calls.first().first)
    }
}
