package com.pitgpt.galaxy.data.remote

import org.json.JSONObject
import org.json.JSONArray
import java.net.URLEncoder
import java.util.UUID

/** Core owns identity. This is a bounded, read-only snapshot, not an editable local persona. */
data class LilaIdentityRecord(val id:String,val revision:Long,val kind:String,val title:String,
                              val status:String?,val details:List<String>) {
    override fun toString()="LilaIdentityRecord(kind=$kind,revision=$revision)"
}
data class LilaCoreIdentitySnapshot(val identityId:String,val revision:Long,val source:String,
    val displayName:String,val tone:String,val attributes:Map<String,List<String>>,
    val records:List<LilaIdentityRecord>,val provider:String?,val model:String?,val availability:String) {
    override fun toString()="LilaCoreIdentitySnapshot(revision=$revision,records=${records.size})"
}
data class LilaIdentityProposal(val id:String,val revision:Long,val expectedRevision:Long,
    val attributes:Map<String,List<String>>,val origin:String,val rationale:String,val significance:String,
    val lifetime:String,val status:String,val evidenceCount:Int) {
    override fun toString()="LilaIdentityProposal(revision=$revision,status=$status)"
}
data class LilaIdentityProposalPage(val proposals:List<LilaIdentityProposal>,val nextAfter:String?)
class LilaCoreIdentityClient(private val api:LilaImageApiTransport) {
    private val fields=linkedMapOf("characteristics" to 12,"interaction_preferences" to 12,
        "behavioral_principles" to 12,"communication_style" to 8,"relationship_context" to 8,"dispositions" to 8)
    private val proposalId=Regex("proposal-[a-f0-9]{32}")
    private val continuityId=Regex("[a-zA-Z0-9._-]{1,80}")
    private fun invalid():Nothing=throw GalaxyApiException(null,"Core вернул некорректный снимок идентичности.")
    private fun required(json:JSONObject,key:String,max:Int):String {
        val value=json.opt(key) as? String ?: invalid()
        if(value.isBlank() || value.length>max || value.any{it=='\u0000'}) invalid()
        return value
    }
    private fun optional(json:JSONObject,key:String,max:Int):String? =
        if(!json.has(key) || json.isNull(key)) null else required(json,key,max)
    private fun version(json:JSONObject):Long {
        val n=json.opt("revision")
        return when(n){is Int->n.toLong();is Long->n;else->invalid()}.also{if(it<1)invalid()}
    }
    private fun fieldList(json:JSONObject,key:String,limit:Int,max:Int):List<String>{
        val values=json.optJSONArray(key) ?: invalid()
        if(values.length()>limit) invalid()
        return (0 until values.length()).map{idx->
            val value=values.opt(idx) as? String ?: invalid()
            if(value.isBlank() || value.length>max) invalid()
            value
        }
    }
    private fun record(json:JSONObject):LilaIdentityRecord{
        val id=required(json,"record_id",80)
        if(!Regex("[a-zA-Z0-9._-]+").matches(id))invalid()
        val value=json.optJSONObject("value") ?: invalid()
        val kind=required(value,"kind",40)
        val title:String
        val status:String?
        val details:List<String>
        when(kind){
            "self_model_fact"->{
                title=required(value,"statement",1000)
                status=required(value,"status",40)
                if(status !in setOf("owner_reported","hypothesis","evidence_backed","unknown"))invalid()
                details=listOf(required(value,"domain",40))
            }
            "goal"->{
                title=required(value,"title",1000);status=required(value,"status",40)
                if(status !in setOf("proposed","active","paused","blocked","completed","cancelled"))invalid()
                details=listOfNotNull(required(value,"scope",1000),optional(value,"progress",1000),optional(value,"change_reason",1000))
            }
            "decision"->{
                title=required(value,"choice",1000);status=null
                details=listOfNotNull(required(value,"context",1000),optional(value,"result",1000),optional(value,"lesson",1000))
            }
            "checkpoint"->{
                title=optional(value,"focus",1000) ?: "Точка продолжения";status=null
                details=listOfNotNull(optional(value,"uncertainty",1000))
            }
            else->invalid()
        }
        return LilaIdentityRecord(id,version(json),kind,title,status,details)
    }
    suspend fun read(conversationId:String):LilaCoreIdentitySnapshot {
        require(conversationId.isNotBlank() && conversationId.length<=128 && conversationId.none{it.isISOControl()})
        val encoded=URLEncoder.encode(conversationId,"UTF-8").replace("+","%20")
        val response=api.requestJson("GET","/v1/lila/self-model?conversation_id=$encoded",maxResponseBytes=2*1024*1024)
        val identity=response.optJSONObject("identity") ?: invalid()
        val id=required(identity,"identity_id",36)
        if(runCatching{UUID.fromString(id).toString()==id}.getOrDefault(false).not()) invalid()
        val source=required(identity,"source",40)
        if(source !in setOf("core_initialization","owner"))invalid()
        val attribute=identity.optJSONObject("attributes") ?: invalid()
        val attributes=parseAttributes(attribute)
        val profile=response.optJSONObject("character_profile") ?: invalid()
        val runtime=response.optJSONObject("runtime") ?: invalid()
        val availability=required(runtime,"model_availability",40)
        if(availability!="unverified")invalid()
        val rows=response.optJSONArray("records") ?: invalid()
        if(rows.length()>49)invalid()
        val records=(0 until rows.length()).map{record(rows.optJSONObject(it) ?: invalid())}
        if(records.map{it.id}.toSet().size!=records.size)invalid()
        return LilaCoreIdentitySnapshot(id,version(identity),source,required(profile,"display_name",64),
            required(profile,"tone",40),attributes,records,optional(runtime,"selected_provider_id",64),
            optional(runtime,"selected_model_id",256),availability)
    }
    private fun parseAttributes(json:JSONObject):Map<String,List<String>> {
        if(json.keys().asSequence().toSet()!=fields.keys)invalid()
        return fields.mapValues{(key,limit)->fieldList(json,key,limit,240)}
    }
    private fun proposal(json:JSONObject):LilaIdentityProposal {
        val id=required(json,"record_id",80)
        if(!proposalId.matches(id))invalid()
        val value=json.optJSONObject("value") ?: invalid()
        if(value.opt("kind")!="identity_proposal")invalid()
        val expected=value.opt("expected_identity_revision")
        val expectedRevision=when(expected){is Int->expected.toLong();is Long->expected;else->invalid()}
        if(expectedRevision<1)invalid()
        val origin=required(value,"origin",40);val status=required(value,"status",40)
        val significance=required(value,"significance",40);val lifetime=required(value,"lifetime",40)
        if(origin !in setOf("owner","model_hypothesis") || status !in setOf("pending","accepted","rejected")
            || significance !in setOf("minor","material") || lifetime !in setOf("temporary","persistent"))invalid()
        val evidence=value.optJSONArray("evidence") ?: invalid()
        if(evidence.length()>8)invalid()
        return LilaIdentityProposal(id,version(json),expectedRevision,parseAttributes(value.optJSONObject("attributes") ?: invalid()),
            origin,required(value,"rationale",1000),significance,lifetime,status,evidence.length())
    }
    suspend fun proposals(after:String?=null):LilaIdentityProposalPage {
        if(after!=null && !continuityId.matches(after))invalid()
        val path="/v1/lila/identity/proposals?limit=25"+(after?.let{"&after="+URLEncoder.encode(it,"UTF-8")} ?: "")
        val json=api.requestJson("GET",path,maxResponseBytes=3*1024*1024)
        val rows=json.optJSONArray("proposals") ?: invalid()
        if(rows.length()>25 || !json.has("next_after"))invalid()
        val next=optional(json,"next_after",80)
        if(next!=null && (!continuityId.matches(next) || next==after))invalid()
        val result=(0 until rows.length()).map{proposal(rows.optJSONObject(it) ?: invalid())}
        if(result.map{it.id}.toSet().size!=result.size)invalid()
        return LilaIdentityProposalPage(result,next)
    }
    suspend fun getProposal(id:String):LilaIdentityProposal {
        if(!proposalId.matches(id))invalid()
        val row=proposal(api.requestJson("GET","/v1/lila/continuity/state/$id",maxResponseBytes=256*1024))
        if(row.id!=id)invalid()
        return row
    }
    suspend fun proposeStyle(current:LilaCoreIdentitySnapshot,newLine:String):LilaIdentityProposal {
        val line=newLine.trim()
        val styles=current.attributes["communication_style"] ?: invalid()
        if(line.length !in 1..240 || line.any{it.isISOControl() || it.category==CharCategory.FORMAT} || line in styles || styles.size>=8)invalid()
        val attrs=current.attributes.toMutableMap().also{it["communication_style"]=styles+line}
        val obj=JSONObject()
        attrs.forEach{(field,values)->obj.put(field,JSONArray(values))}
        val response=proposal(api.requestJson("POST","/v1/lila/identity/proposals",
            JSONObject().put("expected_identity_revision",current.revision).put("attributes",obj)
                .put("origin","owner").put("rationale","Предложение владельца из Android")
                .put("significance","minor").put("lifetime","persistent").put("evidence",JSONArray()),
            maxResponseBytes=256*1024))
        if(response.revision!=1L || response.expectedRevision!=current.revision || response.status!="pending"
            || response.attributes!=attrs || !canAcceptStyle(response,current))invalid()
        return response
    }
    /** Only the narrowly scoped owner style addition can be applied here.
     * Other proposals remain visible but require full evidence review elsewhere. */
    fun canAcceptStyle(proposal:LilaIdentityProposal,current:LilaCoreIdentitySnapshot):Boolean {
        if(proposal.status!="pending" || proposal.expectedRevision!=current.revision
            || proposal.origin!="owner" || proposal.significance!="minor" || proposal.lifetime!="persistent"
            || proposal.evidenceCount!=0 || proposal.attributes.keys!=current.attributes.keys)return false
        if(proposal.attributes.any{(k,v)->k!="communication_style" && current.attributes[k]!=v})return false
        val old=current.attributes["communication_style"] ?: return false
        val new=proposal.attributes["communication_style"] ?: return false
        return new.size==old.size+1 && new.take(old.size)==old && new.last() !in old && new.last().none{it.isISOControl() || it.category==CharCategory.FORMAT}
    }
    suspend fun reviewStyle(proposal:LilaIdentityProposal,current:LilaCoreIdentitySnapshot,
                            accept:Boolean,confirmed:Boolean):LilaIdentityProposal {
        if(!confirmed || proposal.status!="pending" || !proposalId.matches(proposal.id)
            || (accept && !canAcceptStyle(proposal,current)))invalid()
        val result=this.proposal(api.requestJson("POST","/v1/lila/identity/proposals/${proposal.id}/review",
            JSONObject().put("accept",accept),maxResponseBytes=256*1024))
        val expected=if(accept)"accepted" else "rejected"
        if(result!=proposal.copy(revision=proposal.revision+1,status=expected))invalid()
        return result
    }

}
