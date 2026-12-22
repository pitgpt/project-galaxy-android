package com.pitgpt.galaxy.data.remote

import com.pitgpt.galaxy.core.model.ConversationMessage
import com.pitgpt.galaxy.core.model.MessageRole
import org.json.JSONObject
import java.util.UUID

/** Only a committed Core sequence can be used as evidence; never infer it from local position. */
internal fun committedMessageSequence(message:ConversationMessage):Long? {
    if(!message.id.startsWith("core-"))return null
    val sequence=message.id.removePrefix("core-").toLongOrNull() ?: return null
    return sequence.takeIf{it>=1 && message.id=="core-$it"}
}
internal fun committedAssistantSequence(message:ConversationMessage):Long? =
    if(message.role==MessageRole.CHARACTER)committedMessageSequence(message)?.takeIf{it>=2} else null
internal fun committedCorrectionSequence(assistant:ConversationMessage,correction:ConversationMessage):Long? {
    val source=committedAssistantSequence(assistant) ?: return null
    if(correction.role!=MessageRole.USER)return null
    return committedMessageSequence(correction)?.takeIf{it>source}
}
internal class LilaChatFeedbackClient(private val api:LilaImageApiTransport) {
    suspend fun record(conversationId:String,message:ConversationMessage,helpful:Boolean,confirmed:Boolean) =
        send(conversationId,message,if(helpful)"helpful" else "unhelpful",null,confirmed)
    suspend fun recordCorrection(conversationId:String,assistant:ConversationMessage,correction:ConversationMessage,confirmed:Boolean):String {
        val sequence=committedCorrectionSequence(assistant,correction) ?: throw GalaxyApiException(null,"Выбери более позднее сохранённое сообщение пользователя.")
        return send(conversationId,assistant,"correction",sequence,confirmed)
    }
    private suspend fun send(conversationId:String,message:ConversationMessage,verdict:String,correction:Long?,confirmed:Boolean):String {
        fun invalid():Nothing=throw GalaxyApiException(null,"Core не подтвердил запись обратной связи.")
        if(!confirmed||runCatching{UUID.fromString(conversationId).toString()==conversationId}.getOrDefault(false).not())invalid()
        val sequence=committedAssistantSequence(message) ?: invalid()
        val body=JSONObject().put("conversation_id",conversationId).put("assistant_sequence",sequence).put("verdict",verdict)
        if(correction!=null)body.put("correction_sequence",correction)
        val reply=api.requestJson("POST","/v1/lila/experiences/chat-feedback",body,maxResponseBytes=32768)
        fun number(key:String):Long=when(val value=reply.opt(key)){is Int->value.toLong();is Long->value;else->invalid()}
        fun canonical(key:String)=runCatching{val v=reply.opt(key) as String;UUID.fromString(v).toString()==v}.getOrDefault(false)
        if(reply.opt("conversation_id")!=conversationId||number("assistant_sequence")!=sequence||reply.opt("verdict")!=verdict||
            number("protocol_version")!=1L||number("feedback_identity_revision")<1||number("recorded_at_ms")<0||
            !reply.has("correction_sequence")||(if(correction==null)!reply.isNull("correction_sequence") else number("correction_sequence")!=correction)||!canonical("experience_id")||!canonical("identity_id"))invalid()
        return reply.getString("experience_id")
    }
}
