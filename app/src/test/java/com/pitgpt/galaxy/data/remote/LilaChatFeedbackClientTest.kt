package com.pitgpt.galaxy.data.remote

import com.pitgpt.galaxy.core.model.ConversationMessage
import com.pitgpt.galaxy.core.model.MessageRole
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class LilaChatFeedbackClientTest {
    private val chat="11111111-2222-4333-8444-555555555555"
    private val evidence="11111111-2222-4333-8444-666666666666"
    private val identity="11111111-2222-4333-8444-777777777777"
    private fun message(id:String,role:MessageRole=MessageRole.CHARACTER)=ConversationMessage(id,"character",role,"fixture",0)
    @Test fun onlyExactCommittedAssistantSequenceIsEligible(){
        assertEquals(2L,committedAssistantSequence(message("core-2")))
        for(id in listOf("request:assistant","core-1","core-02","core-+2","core-999999999999999999999"))assertNull(committedAssistantSequence(message(id)))
        assertNull(committedAssistantSequence(message("core-2",MessageRole.USER)))
    }
    @Test fun correctionIsLaterCommittedUserMessageAndReceiptMatchesBothSequences()=runBlocking{
        val answer=message("core-2")
        val correction=message("core-3",MessageRole.USER)
        assertEquals(3L,committedCorrectionSequence(answer,correction))
        assertNull(committedCorrectionSequence(answer,message("core-1",MessageRole.USER)))
        assertNull(committedCorrectionSequence(answer,message("core-3",MessageRole.CHARACTER)))
        assertNull(committedCorrectionSequence(answer,message("local:user",MessageRole.USER)))
        var calls=0
        val fake=object:LilaImageApiTransport{
            override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
                calls++;assertEquals("POST",method);assertEquals("/v1/lila/experiences/chat-feedback",path)
                assertEquals(2L,body!!.getLong("assistant_sequence"));assertEquals(3L,body.getLong("correction_sequence"))
                assertEquals("correction",body.getString("verdict"));assertFalse(body.has("content"))
                return JSONObject().put("conversation_id",chat).put("assistant_sequence",2).put("verdict","correction")
                    .put("correction_sequence",3).put("protocol_version",1).put("feedback_identity_revision",1)
                    .put("recorded_at_ms",10).put("experience_id",evidence).put("identity_id",identity)
            }
            override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse=throw AssertionError()
        }
        val client=LilaChatFeedbackClient(fake)
        try{client.recordCorrection(chat,answer,correction,false);fail("unconfirmed correction")}catch(_:GalaxyApiException){}
        assertEquals(0,calls)
        client.recordCorrection(chat,answer,correction,true)
        assertEquals(1,calls)
    }
    private fun api(revisionMessage:Long=2)=object:LilaImageApiTransport{
        var calls=0
        override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
            calls++;assertEquals("POST",method);assertEquals("/v1/lila/experiences/chat-feedback",path)
            assertEquals(chat,body!!.getString("conversation_id"));assertEquals(2L,body.getLong("assistant_sequence"))
            assertEquals("helpful",body.getString("verdict"));assertFalse(body.has("content"))
            return JSONObject().put("conversation_id",chat).put("assistant_sequence",revisionMessage).put("verdict","helpful")
                .put("correction_sequence",JSONObject.NULL).put("protocol_version",1).put("feedback_identity_revision",1)
                .put("recorded_at_ms",10).put("experience_id",evidence).put("identity_id",identity)
        }
        override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse=throw AssertionError()
    }
    @Test fun ownerGesturePostsOnlySourceAndVerdictAndValidatesReceipt()=runBlocking{
        val fake=api();val client=LilaChatFeedbackClient(fake)
        try{client.record(chat,message("core-2"),true,false);fail("unconfirmed feedback")}catch(_:GalaxyApiException){}
        try{client.record(chat,message("request:assistant"),true,true);fail("uncommitted source")}catch(_:GalaxyApiException){}
        client.record(chat,message("core-2"),true,true)
        try{LilaChatFeedbackClient(api(4)).record(chat,message("core-2"),true,true);fail("wrong source accepted")}catch(_:GalaxyApiException){}
    }
}
