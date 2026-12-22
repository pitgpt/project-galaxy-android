package com.pitgpt.galaxy.data.remote

import org.json.JSONObject
import java.net.URLEncoder
import java.util.UUID

data class LilaMemoryTaskEvidence(val taskId:String,val taskRevision:Long)
data class LilaSharedMemoryRecord(val id:String,val content:String,val state:String,
                                  val kind:String?,val layer:String?,val relatedIds:List<String> = emptyList(),
                                  val validFrom:Long?=null,val validUntil:Long?=null,val confidence:Double?=null,
                                  val taskEvidence:LilaMemoryTaskEvidence?=null) {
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
    private val kinds=setOf("fact","hypothesis","preference","instruction","observation")
    private val layers=setOf("working","episodic","semantic","autobiographical","procedural","index","archival")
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
        fun optional(key:String):String?=if(meta==null||!meta.has(key)||meta.isNull(key))null else meta.opt(key) as? String ?: invalid()
        fun epoch(key:String):Long?=if(meta==null||!meta.has(key)||meta.isNull(key))null else
            (when(val value=meta.opt(key)){is Int->value.toLong();is Long->value;else->invalid()}).also{if(it<0)invalid()}
        val kind=optional("kind");val layer=optional("layer")
        if(kind!=null&&kind !in kinds||layer!=null&&layer !in layers)invalid()
        val from=epoch("valid_from_ms");val until=epoch("valid_until_ms")
        if(from!=null&&until!=null&&from>=until)invalid()
        val confidence=if(meta==null||!meta.has("confidence")||meta.isNull("confidence"))null
            else (meta.opt("confidence") as? Number ?: invalid()).toDouble().also{if(!it.isFinite()||it !in 0.0..1.0)invalid()}
        val rawLinks=json.optJSONArray("related_memory_ids")
        if(rawLinks==null&&json.has("related_memory_ids")&&!json.isNull("related_memory_ids"))invalid()
        if(rawLinks!=null&&rawLinks.length()>32)invalid()
        val links=rawLinks?.let{values->(0 until values.length()).map{idx->identifier(values.opt(idx) as? String ?: invalid())}}.orEmpty()
        if(id in links||links.distinct().size!=links.size)invalid()
        val origin=optional("origin")
        val evidence=meta?.optJSONObject("task_evidence")
        if(meta!=null&&meta.has("task_evidence")&&!meta.isNull("task_evidence")&&evidence==null)invalid()
        if((origin=="core_verified_task")!=(evidence!=null))invalid()
        val taskEvidence=evidence?.let{
            val task=it.opt("task_id") as? String ?: invalid()
            val revision=when(val value=it.opt("task_revision")){is Int->value.toLong();is Long->value;else->invalid()}
            if(!runCatching{UUID.fromString(task).toString()==task}.getOrDefault(false)||revision<1||
                id!="agent-outcome-$task"||kind!="observation"||layer!="episodic")invalid()
            LilaMemoryTaskEvidence(task,revision)
        }
        return LilaSharedMemoryRecord(id,content,state,kind,layer,links,from,until,confidence,taskEvidence)
    }
    suspend fun search(query:String,state:String="active",kind:String?=null,layer:String?=null,validAt:Long?=null):List<LilaSharedMemoryRecord> {
        require(query.trim().length in 1..512 && state in states &&(kind==null||kind in kinds)&&(layer==null||layer in layers)&&(validAt==null||validAt>=0))
        val filters=(kind?.let{"&kind=$it"} ?: "")+(layer?.let{"&layer=$it"} ?: "")+(validAt?.let{"&valid_at_ms=$it"} ?: "")
        val payload=api.requestJson("GET","/v1/lila/memories/search?query=${encoded(query.trim())}&limit=20&state=$state$filters",
            maxResponseBytes=384*1024)
        val rows=payload.optJSONArray("memories") ?: invalid()
        if(rows.length()>20) invalid()
        val result=(0 until rows.length()).map{record(rows.optJSONObject(it) ?: invalid())}
        if(result.any{it.state!=state || (kind!=null&&it.kind!=kind)||(layer!=null&&it.layer!=layer)||
            (validAt!=null&&(it.validFrom?.let{from->validAt<from}==true||it.validUntil?.let{until->validAt>=until}==true))}
            || result.map{it.id}.toSet().size!=result.size) invalid()
        return result
    }
    suspend fun get(id:String)=record(api.requestJson("GET",path(id),maxResponseBytes=65536),id)
    suspend fun verifyTaskMemorySource(memory:LilaSharedMemoryRecord):Int{
        val source=memory.taskEvidence ?: invalid()
        if(memory.id!="agent-outcome-${source.taskId}"||source.taskRevision<1||
            !runCatching{UUID.fromString(source.taskId).toString()==source.taskId}.getOrDefault(false))invalid()
        val response=api.requestJson("GET","/v1/lila/experiences/tasks/${source.taskId}/${source.taskRevision}",maxResponseBytes=128*1024)
        val experience=response.optJSONObject("experience") ?: invalid()
        val revision=when(val value=experience.opt("source_revision")){is Int->value.toLong();is Long->value;else->invalid()}
        if(experience.opt("source_id")!=source.taskId||revision!=source.taskRevision||
            experience.opt("protocol_version")!=1||experience.opt("state")!="completed"||
            experience.opt("assessment")!="verified")invalid()
        val checks=experience.optJSONArray("checks") ?: invalid()
        if(checks.length() !in 1..8)invalid()
        val indices=mutableSetOf<Int>()
        for(i in 0 until checks.length()){
            val row=checks.optJSONObject(i) ?: invalid()
            val index=row.opt("criterion_index") as? Int ?: invalid()
            if(index !in 0..7||!indices.add(index)||row.opt("assessment")!="satisfied")invalid()
        }
        return checks.length()
    }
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
    suspend fun resolveDispute(keep:LilaSharedMemoryEdit,reject:LilaSharedMemoryEdit,confirmed:Boolean):Pair<LilaSharedMemoryRecord,LilaSharedMemoryRecord> {
        if(!confirmed||keep.record.id==reject.record.id||keep.record.state!="disputed"||reject.record.state!="disputed"||
            reject.record.id !in keep.record.relatedIds||keep.record.id !in reject.record.relatedIds||
            !tokenPattern.matches(keep.token)||!tokenPattern.matches(reject.token))invalid()
        val body=JSONObject().put("keep_memory_id",keep.record.id).put("reject_memory_id",reject.record.id)
            .put("keep_edit_token",keep.token).put("reject_edit_token",reject.token)
        val reply=api.requestJson("POST","/v1/lila/memory/resolve-dispute",body,maxResponseBytes=128*1024)
        val kept=record(reply.optJSONObject("kept") ?: invalid(),keep.record.id)
        val rejected=record(reply.optJSONObject("superseded") ?: invalid(),reject.record.id)
        if(kept!=keep.record.copy(state="active")||rejected!=reject.record.copy(state="superseded"))invalid()
        return kept to rejected
    }
    suspend fun forget(edit:LilaSharedMemoryEdit,confirmed:Boolean) {
        if(!confirmed||!tokenPattern.matches(edit.token))invalid()
        val response=api.requestJson("POST",path(edit.record.id)+"/forget",
            JSONObject().put("edit_token",edit.token),maxResponseBytes=4096)
        if(response.opt("memory_id")!=edit.record.id||response.opt("deleted")!=true)invalid()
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
