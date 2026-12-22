package com.pitgpt.galaxy.ui

import com.pitgpt.galaxy.data.remote.LilaModelSelection
import com.pitgpt.galaxy.data.remote.LilaTurnResult
import org.json.JSONObject
import java.util.UUID

/** An attempt stores only the key and hashes of its original route and lesson scope, never its text or credentials. */
internal class CorePendingRoute private constructor(val key:String,private val routeTag:String?,private val lessonTag:String?) {
    fun encode():String = JSONObject().put("v",2).put("key",key).put("route",routeTag ?: JSONObject.NULL).put("lesson",lessonTag ?: JSONObject.NULL).toString()

    fun mayResend(current:LilaModelSelection?,lessonScope:String?=null):Boolean = routeTag!=null && routeTag==tag(current) && lessonTag!=null && lessonTag==lesson(lessonScope)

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
        private fun lesson(scope:String?):String=scope?.let{coreDigest("core-lesson-v1\u0000$it")} ?: NO_LESSON
        private fun validKey(value:String):Boolean = runCatching{UUID.fromString(value).toString()==value}.getOrDefault(false)
        private fun tag(selection:LilaModelSelection?):String =
            selection?.let{coreDigest("core-route-v1\u0000${it.providerId}\u0000${it.modelId}")} ?: DEFAULT

        fun create(key:String,selection:LilaModelSelection?,lessonScope:String?=null):CorePendingRoute {
            require(validKey(key))
            return CorePendingRoute(key,tag(selection),lesson(lessonScope))
        }

        fun decode(value:String):CorePendingRoute? {
            // Previous releases persisted only the UUID. Never resend one under
            // an inferred route; the original server receipt may still be read.
            if(validKey(value)) return CorePendingRoute(value,null,null)
            return runCatching {
                val json=JSONObject(value)
                val key=json.getString("key")
                val route=json.getString("route")
                val version=json.getInt("v")
                val lessonTag=if(version==1) NO_LESSON else json.getString("lesson")
                if(version !in 1..2 || !validKey(key) ||
                    (route!=DEFAULT && !Regex("[0-9a-f]{64}").matches(route)) ||
                    (lessonTag!=NO_LESSON && !Regex("[0-9a-f]{64}").matches(lessonTag))) null
                else CorePendingRoute(key,route,lessonTag)
            }.getOrNull()
        }
    }
}
