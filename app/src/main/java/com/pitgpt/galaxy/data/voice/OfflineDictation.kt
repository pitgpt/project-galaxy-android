package com.pitgpt.galaxy.data.voice

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.UUID

/** Final result is accepted only from the active one-shot session. */
class DictationSessionFence {
    private var active:String?=null
    fun begin():String=UUID.randomUUID().toString().also{active=it}
    fun isCurrent(id:String)=active==id
    fun complete(id:String,text:String?):String? {
        if(active!=id)return null
        active=null
        return text?.trim()?.takeIf{it.isNotBlank()}
    }
    fun cancel(){active=null}
}

fun appendDictation(existing:String,recognised:String,maxLength:Int=12000):String? {
    require(maxLength>=1)
    val part=recognised.trim()
    if(part.isEmpty())return existing
    val separator=if(existing.isEmpty()||existing.last().isWhitespace())"" else " "
    val combined=existing+separator+part
    return combined.takeIf{it.length<=maxLength}
}

/** Uses only Android's on-device recognizer. An unavailable language/model is an error,
 * not a reason to fall back to a network speech service. No automatic chat send. */
class OfflineDictation(context:Context,private val isCurrentOwner:()->Boolean,
                      private val onTranscript:(String)->Unit) {
    private val appContext=context.applicationContext
    private val fence=DictationSessionFence()
    private var recognizer:SpeechRecognizer?=null
    private var closed=false
    var finishing:Boolean by mutableStateOf(false)
        private set
    var active:Boolean by mutableStateOf(false)
        private set
    var status:String? by mutableStateOf(null)
        private set
    fun available():Boolean = Build.VERSION.SDK_INT>=Build.VERSION_CODES.S &&
        runCatching{SpeechRecognizer.isOnDeviceRecognitionAvailable(appContext)}.getOrDefault(false)
    fun start() {
        if(closed||!isCurrentOwner()||active)return
        if(!available()){status="На устройстве нет локального распознавания речи. Используй текстовый ввод.";return}
        if(appContext.checkSelfPermission(Manifest.permission.RECORD_AUDIO)!=PackageManager.PERMISSION_GRANTED){
            status="Для диктовки нужно разрешить микрофон.";return
        }
        val id=fence.begin()
        try{
            val speech=SpeechRecognizer.createOnDeviceSpeechRecognizer(appContext)
            recognizer=speech
            speech.setRecognitionListener(object:RecognitionListener {
                override fun onReadyForSpeech(params:Bundle?){if(fence.isCurrent(id))status="Слушаю локально…"}
                override fun onBeginningOfSpeech(){if(fence.isCurrent(id))status="Слушаю локально…"}
                override fun onRmsChanged(rmsdB:Float){}
                override fun onBufferReceived(buffer:ByteArray?){}
                override fun onEndOfSpeech(){if(fence.isCurrent(id))status="Распознаю…"}
                override fun onError(error:Int){
                    if(!fence.isCurrent(id))return
                    cancel()
                    status=when(error){
                        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS->"Нет доступа к микрофону."
                        SpeechRecognizer.ERROR_NO_MATCH,SpeechRecognizer.ERROR_SPEECH_TIMEOUT->"Речь не распознана. Черновик сохранён."
                        else->"Локальное распознавание недоступно. Черновик сохранён."
                    }
                }
                override fun onResults(results:Bundle?){
                    if(!fence.isCurrent(id))return
                    val text=fence.complete(id,results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull())
                    release()
                    active=false;finishing=false
                    if(!closed&&isCurrentOwner()&&text!=null){status=null;onTranscript(text)}
                    else if(!closed&&isCurrentOwner())status="Речь не распознана. Черновик сохранён."
                }
                override fun onPartialResults(partialResults:Bundle?){}
                override fun onEvent(eventType:Int,params:Bundle?){}
            })
            val intent=Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL,RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE,"ru-RU")
                .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE,true)
                .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS,false)
                .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS,1)
            active=true;finishing=false;status="Подготовка локальной диктовки…"
            speech.startListening(intent)
        }catch(_:Exception){cancel();status="Не удалось начать локальную диктовку. Черновик сохранён."}
    }
    fun finish(){
        if(!active||finishing)return
        finishing=true;status="Распознаю…"
        try{recognizer?.stopListening()}catch(_:Exception){cancel();status="Не удалось завершить диктовку."}
    }
    fun permissionDenied(){status="Микрофон не разрешён. Текстовый ввод доступен."}
    fun cancel(){
        fence.cancel();active=false;finishing=false;status=null
        runCatching{recognizer?.cancel()};release()
    }
    private fun release(){runCatching{recognizer?.destroy()};recognizer=null}
    fun close(){closed=true;cancel()}
}
