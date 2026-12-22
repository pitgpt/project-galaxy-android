package com.pitgpt.galaxy.data.remote

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

@RunWith(RobolectricTestRunner::class)
class LilaCoreIdentityClientTest {
    private fun snapshot()=JSONObject().put("identity",JSONObject()
        .put("identity_id","11111111-2222-4333-8444-555555555555").put("revision",2)
        .put("source","owner").put("attributes",JSONObject()
            .put("characteristics",JSONArray().put("fixture characteristic"))
            .put("interaction_preferences",JSONArray()).put("behavioral_principles",JSONArray())
            .put("communication_style",JSONArray().put("warm"))
            .put("relationship_context",JSONArray()).put("dispositions",JSONArray())))
        .put("character_profile",JSONObject().put("display_name","Lila").put("tone","warm"))
        .put("records",JSONArray().put(JSONObject().put("record_id","goal-1").put("revision",1)
            .put("value",JSONObject().put("kind","goal").put("title","Complete fixture").put("scope","Test only").put("status","active")))
            .put(JSONObject().put("record_id","fact-1").put("revision",1)
            .put("value",JSONObject().put("kind","self_model_fact").put("statement","Unverified fixture")
                .put("status","hypothesis").put("domain","skill"))))
        .put("runtime",JSONObject().put("model_availability","unverified"))
    @Test fun readsAuthoritativeSnapshotWithoutMutatingOrPromotingHypotheses()=runBlocking {
        val api=FakeApi(snapshot())
        val result=LilaCoreIdentityClient(api).read("chat a")
        assertEquals("/v1/lila/self-model?conversation_id=chat%20a",api.path)
        assertEquals(2L,result.revision)
        assertEquals("Lila",result.displayName)
        assertEquals(listOf("warm"),result.attributes["communication_style"])
        assertEquals("hypothesis",result.records.single{it.id=="fact-1"}.status)
        assertEquals("unverified",result.availability)
        assertFalse(result.toString().contains("fixture characteristic"))
    }
    @Test fun rejectsUnknownRecordKindAndMalformedIdentity()=runBlocking {
        val bad=snapshot()
        bad.getJSONObject("identity").put("revision",0)
        expectError{LilaCoreIdentityClient(FakeApi(bad)).read("chat")}
        val badKind=snapshot()
        badKind.getJSONArray("records").getJSONObject(0).getJSONObject("value").put("kind","unknown")
        expectError{LilaCoreIdentityClient(FakeApi(badKind)).read("chat")}
    }
    private fun proposal(status:String="pending",revision:Int=1):JSONObject {
        val attrs=snapshot().getJSONObject("identity").getJSONObject("attributes")
        attrs.getJSONArray("communication_style").put("new style")
        return JSONObject().put("record_id","proposal-"+"a".repeat(32)).put("revision",revision)
            .put("value",JSONObject().put("kind","identity_proposal").put("expected_identity_revision",2)
                .put("attributes",attrs).put("origin","owner").put("rationale","Fixture proposal")
                .put("significance","minor").put("lifetime","persistent").put("status",status)
                .put("evidence",JSONArray()))
    }
    @Test fun listAndStyleProposalRequireExplicitReviewAndPreserveOtherAttributes()=runBlocking {
        val transport=RecordingApi(listOf(JSONObject().put("proposals",JSONArray().put(proposal()))
            .put("next_after",JSONObject.NULL),snapshot(),proposal(),proposal("accepted",2)))
        val client=LilaCoreIdentityClient(transport)
        val listed=client.proposals().proposals.single()
        assertEquals("pending",listed.status)
        val current=client.read("chat")
        val created=client.proposeStyle(current,"new style")
        assertEquals("pending",created.status)
        assertTrue(client.canAcceptStyle(created,current))
        val response=client.reviewStyle(created,current,accept=true,confirmed=true)
        assertEquals("accepted",response.status)
        assertEquals(listOf("GET","GET","POST","POST"),transport.methods)
        val attrs=transport.bodies[2]!!.getJSONObject("attributes")
        assertEquals("fixture characteristic",attrs.getJSONArray("characteristics").getString(0))
        assertEquals("new style",attrs.getJSONArray("communication_style").getString(1))
        assertEquals(true,transport.bodies[3]!!.getBoolean("accept"))
    }
    @Test fun rejectsReviewOfStaleOrUnconfirmedProposalWithoutRequest()=runBlocking {
        val transport=RecordingApi(listOf(JSONObject().put("proposals",JSONArray().put(proposal()))
            .put("next_after",JSONObject.NULL),snapshot()))
        val client=LilaCoreIdentityClient(transport)
        val row=client.proposals().proposals.single()
        val current=client.read("chat")
        assertFalse(client.canAcceptStyle(row,current.copy(revision=3)))
        expectError{client.reviewStyle(row,current.copy(revision=3),accept=true,confirmed=true)}
        expectError{client.reviewStyle(row,current,accept=true,confirmed=false)}
        assertEquals(listOf("GET","GET"),transport.methods)
    }
    private class RecordingApi(responses:List<JSONObject>):LilaImageApiTransport {
        private val remaining=java.util.ArrayDeque(responses)
        val methods=mutableListOf<String>()
        val bodies=mutableListOf<JSONObject?>()
        override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
            methods.add(method);bodies.add(body);return remaining.removeFirst()
        }
        override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
            throw AssertionError("unexpected binary call")
    }
    private suspend fun expectError(block:suspend ()->Unit){
        try{block()}catch(_:GalaxyApiException){return};fail("invalid snapshot accepted")
    }
    private class FakeApi(private val payload:JSONObject):LilaImageApiTransport {
        var path=""
        override suspend fun requestJson(method:String,path:String,body:JSONObject?,idempotencyKey:String?,maxResponseBytes:Int,maxRequestBytes:Int):JSONObject {
            assertEquals("GET",method);assertNull(body);this.path=path;return payload
        }
        override suspend fun requestBinary(path:String,maxResponseBytes:Int,expectedContentType:String):LilaBinaryResponse =
            throw AssertionError("unexpected binary call")
    }
}
