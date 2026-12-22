package com.pitgpt.galaxy.data.remote

import org.json.JSONObject

interface LilaImageApiTransport {
    suspend fun requestJson(method: String, path: String, body: JSONObject? = null, idempotencyKey: String? = null,
        maxResponseBytes: Int = 128 * 1024, maxRequestBytes: Int = 2 * 1024 * 1024): JSONObject
    suspend fun requestBinary(path: String, maxResponseBytes: Int, expectedContentType: String): LilaBinaryResponse
}

data class LilaBinaryResponse(val contentType: String, val bytes: ByteArray) {
    override fun toString(): String = "LilaBinaryResponse(contentType=$contentType, bytes=${bytes.size})"
}
