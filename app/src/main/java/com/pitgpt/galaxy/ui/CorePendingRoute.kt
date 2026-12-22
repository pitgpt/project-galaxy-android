package com.pitgpt.galaxy.ui

import com.pitgpt.galaxy.data.remote.LilaModelSelection
import com.pitgpt.galaxy.data.remote.LilaTurnResult
import org.json.JSONObject
import java.util.UUID

/** An attempt stores only the key and hash of its original route, never its text or credentials. */
internal class CorePendingRoute private constructor(val key:String,private val routeTag:String?) {
    fun encode():String = JSONObject().put("v",1).put("key",key).put("route",routeTag ?: JSONObject.NULL).toString()

    fun mayResend(current:LilaModelSelection?):Boolean = routeTag!=null && routeTag==tag(current)

    fun confirms(result:LilaTurnResult):Boolean {
        if(routeTag==null || routeTag==DEFAULT) return true
        val provider=result.providerId ?: return false
        val model=result.modelId ?: return false
        return !result.fallbackUsed && routeTag==tag(LilaModelSelection(provider,model))
    }

    companion object {
        private const val DEFAULT="default"
        private fun validKey(value:String):Boolean = runCatching{UUID.fromString(value).toString()==value}.getOrDefault(false)
        private fun tag(selection:LilaModelSelection?):String =
            selection?.let{coreDigest("core-route-v1\u0000${it.providerId}\u0000${it.modelId}")} ?: DEFAULT

        fun create(key:String,selection:LilaModelSelection?):CorePendingRoute {
            require(validKey(key))
            return CorePendingRoute(key,tag(selection))
        }

        fun decode(value:String):CorePendingRoute? {
            // Previous releases persisted only the UUID. Never resend one under
            // an inferred route; the original server receipt may still be read.
            if(validKey(value)) return CorePendingRoute(value,null)
            return runCatching {
                val json=JSONObject(value)
                val key=json.getString("key")
                val route=json.getString("route")
                if(json.getInt("v")!=1 || !validKey(key) ||
                    (route!=DEFAULT && !Regex("[0-9a-f]{64}").matches(route))) null
                else CorePendingRoute(key,route)
            }.getOrNull()
        }
    }
}
