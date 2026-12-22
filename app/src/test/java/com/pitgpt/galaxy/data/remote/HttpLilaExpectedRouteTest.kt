package com.pitgpt.galaxy.data.remote

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID

@RunWith(RobolectricTestRunner::class)
class HttpLilaExpectedRouteTest {
    private val chat = UUID.randomUUID().toString()
    private val key = UUID.randomUUID().toString()
    private val model = LilaModelSelection("cloud-a","model-x")

    @Test fun exactRouteIsSentWithOriginalKeyAndConfirmed() = runBlocking {
        val calls=mutableListOf<Fake>()
        val client=client(calls,200,reply("cloud-a","model-x"))
        val result=client.sendTurn(chat,"hello",key,expectedRoute=model)
        assertEquals("model-x",result.modelId)
        assertEquals(listOf("GET","POST"),calls.map{it.requestMethod})
        val request=JSONObject(calls[1].body.toString("UTF-8"))
        assertEquals("cloud-a",request.getJSONObject("expected_route").getString("provider_id"))
        assertEquals("model-x",request.getJSONObject("expected_route").getString("model_id"))
        assertEquals(key,calls[1].headers["Idempotency-Key"])
        assertFalse(request.has("model_id"))
        assertTrue(calls.all{it.disconnected && !it.instanceFollowRedirects})
    }

    @Test fun missingRouteCapabilityNeverPosts() = runBlocking {
        val calls=mutableListOf<Fake>()
        val client=client(calls,200,reply("cloud-a","model-x"),capability=404)
        val error=expectError{client.sendTurn(chat,"hello",key,expectedRoute=model)}
        assertTrue(error.requestNotSent)
        assertEquals(listOf("GET"),calls.map{it.requestMethod})
    }

    @Test fun differentCompletedRouteIsNotPresentedEvenThroughReceipt() = runBlocking {
        val calls=mutableListOf<Fake>()
        val wrong=reply("cloud-b","model-y")
        val client=client(calls,200,wrong,receipt=JSONObject().put("conversation_id",chat).put("status","completed").put("response",JSONObject(wrong)).toString())
        expectError{client.sendTurn(chat,"hello",key,expectedRoute=model)}
        assertEquals(1,calls.count{it.requestMethod=="POST"})
        assertTrue(calls.any{it.url.path.endsWith("/turns/$key")})
    }

    @Test fun explicitRouteMismatchIsReportedWithoutResending() = runBlocking {
        val calls=mutableListOf<Fake>()
        val client=client(calls,409,"{}",routeMismatch=true)
        val error=expectError{client.sendTurn(chat,"hello",key,expectedRoute=model)}
        assertEquals(409,error.httpStatus)
        assertTrue(error.routeMismatch)
        assertTrue(error.requestNotSent)
        assertEquals(listOf("GET","POST"), calls.map{it.requestMethod})
    }

    @Test fun explicitReportIsBoundToOriginalTurnAndAbsentUnlessSelected()=runBlocking{
        val calls=mutableListOf<Fake>()
        val client=client(calls,200,reply("cloud-a","model-x"))
        val report="00000000-0000-0000-0000-000000000001"
        val error=expectError{client.sendTurn(chat,"hello",key,reportReviewId="../$report")}
        assertTrue(error.requestNotSent)
        assertTrue(calls.isEmpty())
        client.sendTurn(chat,"hello",key,expectedRoute=model,reportReviewId=report)
        val post=calls.single{it.requestMethod=="POST"}
        assertEquals(report,JSONObject(post.body.toString("UTF-8")).getString("report_review_id"))
        assertEquals(key,post.headers["Idempotency-Key"])
        calls.clear()
        client.sendTurn(chat,"no report",UUID.randomUUID().toString(), expectedRoute=model)
        assertFalse(JSONObject(calls.single{it.requestMethod=="POST"}.body.toString("UTF-8")).has("report_review_id"))
    }

    private fun reply(provider:String,model:String)=JSONObject().put("conversation_id",chat)
        .put("text","answer").put("provider_id",provider).put("model_id",model).toString()

    private fun client(calls:MutableList<Fake>, status:Int, response:String, capability:Int=200,
                       receipt:String="{}",routeMismatch:Boolean=false)=HttpLilaTurnProvider(
        "https://core.example.test",GalaxyAccessTokenProvider{"token"},connectionFactory={url->
            val result=when {
                url.path.endsWith("turn-route-capabilities")->Fake(url,capability,"{\"expected_owner_route\":\"v1\"}")
                url.path.endsWith("/turns/$key")->Fake(url,200,receipt)
                else -> Fake(url,status,response,if(routeMismatch) mapOf("X-Lila-Route-Mismatch" to "true") else emptyMap())
            }
            calls.add(result);result
        })

    private suspend fun expectError(block:suspend ()->Unit):GalaxyApiException {
        try{block()}catch(error:GalaxyApiException){return error}
        throw AssertionError("Expected GalaxyApiException")
    }

    private class Fake(url:URL,private val status:Int,private val payload:String,private val responseHeaders:Map<String,String> = emptyMap()):HttpURLConnection(url) {
        val body=ByteArrayOutputStream()
        val headers=mutableMapOf<String,String>()
        var disconnected=false
        override fun connect()=Unit
        override fun disconnect(){disconnected=true}
        override fun usingProxy()=false
        override fun getOutputStream()=body
        override fun getInputStream()=ByteArrayInputStream(payload.toByteArray())
        override fun getResponseCode()=status
        override fun getHeaderField(name:String)=responseHeaders[name]
        override fun setRequestProperty(key:String,value:String){headers[key]=value}
    }
}
