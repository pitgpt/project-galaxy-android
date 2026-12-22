package com.pitgpt.galaxy.data.auth

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Ciphertext is bound to the configured HTTPS origin. It contains no owner or token in preferences. */
internal class LocalCoreTokenCipher(private val origin: String) {
    fun encrypt(token: String,key: SecretKey): ByteArray {
        val clear=token.toByteArray(Charsets.UTF_8)
        return try {
            val cipher=Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE,key)
            cipher.updateAAD(origin.toByteArray(Charsets.UTF_8))
            cipher.iv+cipher.doFinal(clear)
        } finally { clear.fill(0) }
    }
    fun decrypt(payload:ByteArray,key:SecretKey):String {
        require(payload.size in 29..4096)
        val cipher=Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE,key,GCMParameterSpec(128,payload.copyOfRange(0,12)))
        cipher.updateAAD(origin.toByteArray(Charsets.UTF_8))
        val clear=cipher.doFinal(payload.copyOfRange(12,payload.size))
        return try {clear.toString(Charsets.UTF_8)}finally{clear.fill(0)}
    }
}

class KeystoreLocalCoreTokenStore(context: Context,origin:String):LocalCoreTokenStore {
    private val preferences=context.applicationContext.getSharedPreferences("galaxy_local_core_auth",Context.MODE_PRIVATE)
    private val crypto=LocalCoreTokenCipher(origin)
    private fun keyStore()=KeyStore.getInstance("AndroidKeyStore").apply{load(null)}
    private fun loadKey():SecretKey?=keyStore().getKey(ALIAS,null) as? SecretKey
    private fun getOrCreate():SecretKey {
        loadKey()?.let{return it}
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(ALIAS,KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true).build())
        }.generateKey()
    }
    override suspend fun save(token:String) {
        val payload=crypto.encrypt(token,getOrCreate())
        try{check(preferences.edit().putString("token_v1",Base64.encodeToString(payload,Base64.NO_WRAP)).commit())}
        finally{payload.fill(0)}
    }
    override suspend fun load():String? {
        val stored=preferences.getString("token_v1",null) ?: return null
        return try {
            require(stored.length<=8192)
            val payload=Base64.decode(stored,Base64.NO_WRAP)
            try{crypto.decrypt(payload,requireNotNull(loadKey()))}finally{payload.fill(0)}
        } catch (_:Exception){clear();null}
    }
    override suspend fun clear() {check(preferences.edit().remove("token_v1").commit())}
    private companion object{const val ALIAS="galaxy_local_core_token_aes_v1"}
}
