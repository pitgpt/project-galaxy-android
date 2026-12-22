package com.pitgpt.galaxy.data.remote

import org.json.JSONObject
import java.net.URLEncoder

data class LilaSharedMemoryRecord(val id:String,val content:String,val state:String,
                                  val kind:String?,val layer:String?) {
    override fun toString()="LilaSharedMemoryRecord(id=$id,state=$state)"
}
class LilaSharedMemoryEdit(val record:LilaSharedMemoryRecord,val token:String) {
    override fun toString()="LilaSharedMemoryEdit(recordId=${record.id})"
}
data class LilaSharedMemoryEvidence(val conversationId:String,val sequence:Long,val content:String) {
    override fun toString()="LilaSharedMemoryEvidence(conversationId=$conversationId,sequence=$sequence)"
}
data class LilaSharedMemoryProposal(val firstId:String,val secondId:String,val reason:String,val similarity:Double)

/** Owner-bound transport; no secondary memory store, credentials or automatic mutations. */
class LilaSharedMemoryClient(private val api:LilaImageApiTransport) {
    private val states=setOf("active","disputed","superseded","archived")
    private val tokenPattern=Regex("[0-9a-f]{64}")
    private fun invalid():Nothing=throw GalaxyApiException(null,"Core вернул некорректные данные общей памяти.")
    private fun encoded(value:String)=URLEncoder.encode(value,"UTF-8").replace("+","%20")
    private fun identifier(value:String):String {
        if(value.length !in 1..128 || value.isBlank() || value.any{it.isISOControl()}) invalid()
        return value
    }
    private fun path(id:String)="/v1/lila/memories/"+encoded(identifier(id))
    private fun record(json:JSONObject,expected:String?=null):LilaSharedMemoryRecord {
        val id=identifier(json.opt("memory_id") as? String ?: invalid())
        if(expected!=null && id!=expected) invalid()
        val content=json.opt("content") as? String ?: invalid()
        if(content.isBlank() || content.length>4000) invalid()
        val state=json.optString("state","active")
        if(state !in states) invalid()
        val meta=json.optJSONObject("metadata")
        val kind=meta?.optString("kind")?.takeIf{it.isNotBlank()}
        val layer=meta?.optString("layer")?.takeIf{it.isNotBlank() && it!="null"}
        return LilaSharedMemoryRecord(id,content,state,kind,layer)
    }
    suspend fun search(query:String,state:String="active"):List<LilaSharedMemoryRecord> {
        require(query.trim().length in 1..512 && state in states)
        val payload=api.requestJson("GET","/v1/lila/memories/search?query=${encoded(query.trim())}&limit=20&state=$state",
            maxResponseBytes=384*1024)
        val rows=payload.optJSONArray("memories") ?: invalid()
        if(rows.length()>20) invalid()
        val result=(0 until rows.length()).map{record(rows.optJSONObject(it) ?: invalid())}
        if(result.any{it.state!=state} || result.map{it.id}.toSet().size!=result.size) invalid()
        return result
    }
    suspend fun get(id:String)=record(api.requestJson("GET",path(id),maxResponseBytes=65536),id)
    suspend fun editState(id:String):LilaSharedMemoryEdit {
        val payload=api.requestJson("GET",path(id)+"/edit",maxResponseBytes=65536)
        val token=payload.opt("edit_token") as? String ?: invalid()
        if(!tokenPattern.matches(token)) invalid()
        return LilaSharedMemoryEdit(record(payload.optJSONObject("memory") ?: invalid(),id),token)
    }
    suspend fun saveEdit(edit:LilaSharedMemoryEdit,content:String):String {
        require(content.isNotBlank() && content.length<=4000 && tokenPattern.matches(edit.token))
        val response=api.requestJson("PUT",path(edit.record.id)+"/edit",
            JSONObject().put("content",content).put("edit_token",edit.token),maxResponseBytes=4096)
        val token=response.opt("edit_token") as? String ?: invalid()
        if(response.opt("memory_id")!=edit.record.id || !tokenPattern.matches(token)) invalid()
        return token
    }
    suspend fun setState(id:String,state:String):LilaSharedMemoryRecord {
        require(state in setOf("active","archived"))
        val result=record(api.requestJson("PUT",path(id)+"/state",JSONObject().put("state",state),maxResponseBytes=65536),id)
        if(result.state!=state) invalid()
        return result
    }
    suspend fun evidence(id:String):List<LilaSharedMemoryEvidence> {
        val payload=api.requestJson("GET",path(id)+"/evidence",maxResponseBytes=512*1024)
        val rows=payload.optJSONArray("evidence") ?: invalid()
        if(rows.length()>32) invalid()
        return (0 until rows.length()).map { index ->
            val row=rows.optJSONObject(index) ?: invalid()
            val message=row.optJSONObject("message") ?: invalid()
            val conversation=identifier(row.opt("conversation_id") as? String ?: invalid())
            val sequence=message.optLong("sequence",-1)
            val text=message.opt("content") as? String ?: invalid()
            if(sequence<1 || text.isBlank() || text.length>12000) invalid()
            LilaSharedMemoryEvidence(conversation,sequence,text)
        }
    }
    suspend fun revisions(id:String):List<LilaSharedMemoryRecord> {
        val rows=api.requestJson("GET",path(id)+"/revisions",maxResponseBytes=768*1024).optJSONArray("revisions") ?: invalid()
        if(rows.length()>100) invalid()
        return (0 until rows.length()).map{record(rows.optJSONObject(it) ?: invalid(),id)}
    }
    suspend fun proposals():List<LilaSharedMemoryProposal> {
        val payload=api.requestJson("GET","/v1/lila/memory/consolidation/proposals",maxResponseBytes=65536)
        val count=payload.opt("candidate_count") as? Int ?: invalid()
        val rows=payload.optJSONArray("proposals") ?: invalid()
        if(count !in 0..128 || rows.length()>32 || payload.opt("truncated") !is Boolean) invalid()
        val seen=mutableSetOf<Pair<String,String>>()
        val fields=setOf("first_memory_id","second_memory_id","kind","layer","similarity","reason","requires_review","mutation_applied")
        return (0 until rows.length()).map{
            val row=rows.optJSONObject(it) ?: invalid()
            if(row.keys().asSequence().toSet()!=fields || row.opt("requires_review")!=true || row.opt("mutation_applied")!=false) invalid()
            val first=identifier(row.opt("first_memory_id") as? String ?: invalid())
            val second=identifier(row.opt("second_memory_id") as? String ?: invalid())
            val score=(row.opt("similarity") as? Number)?.toDouble() ?: invalid()
            val reason=row.opt("reason") as? String ?: invalid()
            if(first>=second || !seen.add(first to second) || !score.isFinite() || score !in -1.0..1.0 ||
                reason !in setOf("exact_text_duplicate","semantic_overlap")) invalid()
            LilaSharedMemoryProposal(first,second,reason,score)
        }
    }
}
