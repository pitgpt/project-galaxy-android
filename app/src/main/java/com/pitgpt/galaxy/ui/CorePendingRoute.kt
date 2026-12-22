package com.pitgpt.galaxy.ui

import com.pitgpt.galaxy.data.remote.LilaModelSelection
import com.pitgpt.galaxy.data.remote.LilaTurnResult
import org.json.JSONObject
import java.util.UUID

/** An attempt stores only the key and hashes of its original route, lesson scope, and report selection, never its text or credentials. */
internal class CorePendingRoute private constructor(val key:String,private val routeTag:String?,private val lessonTag:String?,private val reportTag:String?) {
    fun encode():String = JSONObject().put("v",3).put("key",key).put("route",routeTag ?: JSONObject.NULL).put("lesson",lessonTag ?: JSONObject.NULL).put("report",reportTag ?: JSONObject.NULL).toString()

    fun mayResend(current:LilaModelSelection?,lessonScope:String?=null,reportReviewId:String?=null):Boolean =
        routeTag!=null && routeTag==tag(current) && lessonTag!=null && lessonTag==lesson(lessonScope) &&
            reportTag!=null && reportTag==report(reportReviewId)

    fun confirms(result:LilaTurnResult):Boolean {
        if(lessonTag!=null && result.lessonObservation!=null && lessonTag!=lesson(result.lessonObservation.scope))return false
        if(routeTag==null || routeTag==DEFAULT) return true
        val provider=result.providerId ?: return false
        val model=result.modelId ?: return false
        return !result.fallbackUsed && routeTag==tag(LilaModelSelection(provider,model))
    }

    companion object {
        private const val DEFAULT="default"
        private const val NO_LESSON="none"
        private const val NO_REPORT="none"
        private fun report(id:String?):String=id?.let{coreDigest("core-report-v1\u0000$it")} ?: NO_REPORT
        private fun lesson(scope:String?):String=scope?.let{coreDigest("core-lesson-v1\u0000$it")} ?: NO_LESSON
        private fun validKey(value:String):Boolean = runCatching{UUID.fromString(value).toString()==value}.getOrDefault(false)
        private fun tag(selection:LilaModelSelection?):String =
            selection?.let{coreDigest("core-route-v1\u0000${it.providerId}\u0000${it.modelId}")} ?: DEFAULT

        fun create(key:String,selection:LilaModelSelection?,lessonScope:String?=null,reportReviewId:String?=null):CorePendingRoute {
            require(validKey(key) && (reportReviewId==null || validKey(reportReviewId)))
            return CorePendingRoute(key,tag(selection),lesson(lessonScope),report(reportReviewId))
        }

        fun decode(value:String):CorePendingRoute? {
            // Previous releases persisted only the UUID. Never resend one under
            // an inferred route; the original server receipt may still be read.
            if(validKey(value)) return CorePendingRoute(value,null,null,null)
            return runCatching {
                val json=JSONObject(value)
                val key=json.getString("key")
                val route=json.getString("route")
                val version=json.getInt("v")
                val lessonTag=if(version==1) NO_LESSON else json.getString("lesson")
                val reportTag=if(version<=2) NO_REPORT else json.getString("report")
                if(version !in 1..3 || !validKey(key) ||
                    (route!=DEFAULT && !Regex("[0-9a-f]{64}").matches(route)) ||
                    (lessonTag!=NO_LESSON && !Regex("[0-9a-f]{64}").matches(lessonTag)) ||
                    (reportTag!=NO_REPORT && !Regex("[0-9a-f]{64}").matches(reportTag))) null
                else CorePendingRoute(key,route,lessonTag,reportTag)
            }.getOrNull()
        }
    }
}
