package com.pitgpt.galaxy.data.remote

import com.pitgpt.galaxy.core.model.ConversationMessage
import org.json.JSONObject
import java.util.UUID

internal data class LilaLessonEvidence(val experienceId:String,val format:String)
internal data class LilaChatLesson(val id:String,val scope:String,val revision:Long,val status:String,
                                  val approvedFormat:String?,val evidence:List<LilaLessonEvidence>)
internal fun lessonFormatMatches(text:String,format:String):Boolean {
    val lines=text.lines().map{it.trim()}.filter{it.isNotBlank()}
    return when(format){"single_line"->lines.size==1;"bullet_list"->lines.size>=2&&lines.all{it.startsWith("- ")||it.startsWith("* ")};else->false}
}
internal class LilaChatLessonClient(private val api:LilaImageApiTransport) {
    private val feedback=LilaChatFeedbackClient(api)
    private val formats=setOf("single_line","bullet_list")
    private fun invalid():Nothing=throw GalaxyApiException(null,"Core не подтвердил точный урок или его ревизию.")
    private fun path(scope:String):String {
        if(!Regex("[a-zA-Z0-9._-]{1,96}").matches(scope))invalid()
        return "/v1/lila/experiences/chat-lessons/$scope"
    }
    private fun parse(json:JSONObject,scope:String):LilaChatLesson {
        fun id(j:JSONObject,key:String):String {
            val value=j.opt(key) as? String ?: invalid()
            if(!runCatching{UUID.fromString(value).toString()==value}.getOrDefault(false))invalid()
            return value
        }
        fun long(key:String)=when(val v=json.opt(key)){is Int->v.toLong();is Long->v;else->invalid()}
        fun format(j:JSONObject,key:String):String=(j.opt(key) as? String ?: invalid()).also{if(it !in formats)invalid()}
        if(json.opt("scope")!=scope||long("recorded_at_ms")<0)invalid()
        val revision=long("revision");if(revision<1)invalid()
        val status=json.opt("status") as? String ?: invalid()
        if(status !in setOf("candidate","validated","disputed","deactivated"))invalid()
        if(!json.has("approved_format"))invalid()
        val approved=if(json.isNull("approved_format"))null else format(json,"approved_format")
        if((status=="validated")!=(approved!=null))invalid()
        val rows=json.optJSONArray("evidence") ?: invalid()
        if(rows.length() !in 1..16)invalid()
        val evidence=(0 until rows.length()).map{idx->
            val row=rows.optJSONObject(idx) ?: invalid()
            LilaLessonEvidence(id(row,"experience_id"),format(row,"response_format"))
        }
        if(evidence.map{it.experienceId}.distinct().size!=evidence.size||approved!=null&&evidence.none{it.format==approved})invalid()
        return LilaChatLesson(id(json,"lesson_id"),scope,revision,status,approved,evidence)
    }
    suspend fun read(scope:String):LilaChatLesson=parse(api.requestJson("GET",path(scope),maxResponseBytes=32768),scope)
    suspend fun propose(scope:String,format:String,conversation:String,answer:ConversationMessage,
                        correction:ConversationMessage,confirmed:Boolean):LilaChatLesson {
        val route=path(scope)
        if(!confirmed||format !in formats||lessonFormatMatches(answer.content,format))invalid()
        val evidence=feedback.recordCorrection(conversation,answer,correction,confirmed=true)
        val result=parse(api.requestJson("POST","$route/evidence",
            JSONObject().put("experience_id",evidence).put("response_format",format),maxResponseBytes=32768),scope)
        if(result.evidence.none{it.experienceId==evidence&&it.format==format})invalid()
        return result
    }
    suspend fun confirm(existing:LilaChatLesson,format:String,confirmed:Boolean):LilaChatLesson {
        if(!confirmed||existing.status !in setOf("candidate","disputed")||existing.evidence.none{it.format==format})invalid()
        val result=parse(api.requestJson("POST",path(existing.scope)+"/confirm",
            JSONObject().put("revision",existing.revision).put("response_format",format),maxResponseBytes=32768),existing.scope)
        if(result.id!=existing.id||result.revision!=existing.revision+1||result.status!="validated"||
            result.approvedFormat!=format||result.evidence!=existing.evidence)invalid()
        return result
    }
    suspend fun deactivate(existing:LilaChatLesson,confirmed:Boolean):LilaChatLesson {
        if(!confirmed||existing.status=="deactivated")invalid()
        val result=parse(api.requestJson("POST",path(existing.scope)+"/deactivate?revision=${existing.revision}",
            maxResponseBytes=32768),existing.scope)
        if(result.id!=existing.id||result.revision!=existing.revision+1||result.status!="deactivated"||
            result.evidence!=existing.evidence)invalid()
        return result
    }
}
