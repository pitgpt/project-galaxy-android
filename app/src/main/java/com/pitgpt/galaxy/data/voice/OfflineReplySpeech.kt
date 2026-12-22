package com.pitgpt.galaxy.data.voice

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.speech.tts.Voice
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.UUID

data class OfflineVoiceOption(val name:String,val languageTag:String,val networkRequired:Boolean,
                              val installed:Boolean,val quality:Int,val latency:Int)

fun chooseOfflineRussianVoice(voices:List<OfflineVoiceOption>):OfflineVoiceOption? =
    voices.filter{it.installed&&!it.networkRequired&&it.languageTag.substringBefore("-").equals("ru",true)}
        .sortedWith(compareByDescending<OfflineVoiceOption>{it.languageTag.equals("ru-RU",true)}
            .thenByDescending{it.quality}.thenBy{it.latency}.thenBy{it.name}).firstOrNull()

/** Preserve the complete committed reply, respecting UTF-16 boundaries and TTS length limits. */
fun splitReplyForSpeech(text:String,maxLength:Int):List<String>{
    require(maxLength>=2)
    if(text.isEmpty())return emptyList()
    val result=mutableListOf<String>()
    var start=0
    while(start<text.length){
        var end=minOf(start+maxLength,text.length)
        if(end<text.length){
            if(text[end-1].isHighSurrogate()&&text[end].isLowSurrogate())end--
            val cut=(end-1 downTo (start+maxLength/2)).firstOrNull{text[it].isWhitespace()}
            if(cut!=null)end=cut+1
        }
        check(end>start)
        result.add(text.substring(start,end));start=end
    }
    return result
}

/** A playback owns exactly its own IDs, including late callbacks after a stop. */
class ReplySpeechStateMachine {
    private val pending=mutableSetOf<String>()
    val isActive:Boolean get()=pending.isNotEmpty()
    fun start(chunks:Int):List<String>{
        require(chunks>0)
        pending.clear()
        val prefix=UUID.randomUUID().toString()
        return List(chunks){"$prefix-$it"}.also{pending.addAll(it)}
    }
    fun contains(id:String)=id in pending
    fun finished(id:String):Boolean {
        if(!pending.remove(id))return false
        return pending.isEmpty()
    }
    fun stop(){pending.clear()}
}

/**
 * Explicit playback only. Select an installed embedded Russian voice; no network
 * voice fallback, no chat submission, no audio file persisted. The installed
 * OS TTS engine is still the user's configured service.
 */
class OfflineReplySpeech(context:Context,private val isCurrentOwner:()->Boolean) {
    private val appContext=context.applicationContext
    private val main=Handler(Looper.getMainLooper())
    private var engine:TextToSpeech?=null
    private var initialized=false
    private var initFailed=false
    private var closed=false
    private val tokens=ReplySpeechStateMachine()
    private class Pending(val id:String,val text:String)
    private var request:Pending?=null
    var playingId:String? by mutableStateOf(null)
        private set
    var status:String? by mutableStateOf(null)
        private set

    fun play(id:String,content:String){
        if(closed||!isCurrentOwner()||content.isBlank())return
        if(playingId==id){stop();return}
        stop()
        request=Pending(id,content);playingId=id;status="Подготовка локальной озвучки…"
        if(initialized){startPending();return}
        if(initFailed){fail("Локальная озвучка Android недоступна.");return}
        if(engine==null){
            try{
                engine=TextToSpeech(appContext){result->
                    main.post{
                        if(closed)return@post
                        if(result!=TextToSpeech.SUCCESS){initFailed=true;fail("Локальная озвучка Android недоступна.")}
                        else{
                            initialized=true
                            engine?.setOnUtteranceProgressListener(object:UtteranceProgressListener(){
                                override fun onStart(utteranceId:String){
                                    main.post{if(!closed&&tokens.contains(utteranceId)&&isCurrentOwner())status="Локальная озвучка…"}
                                }
                                override fun onDone(utteranceId:String){
                                    main.post{if(!closed&&tokens.finished(utteranceId)){playingId=null;status=null}}
                                }
                                override fun onError(utteranceId:String){
                                    main.post{if(!closed&&tokens.contains(utteranceId))fail("Озвучка завершилась ошибкой.")}
                                }
                            })
                            startPending()
                        }
                    }
                }
            }catch(_:Exception){initFailed=true;fail("Локальная озвучка Android недоступна.")}
        }
    }

    private fun startPending(){
        val pending=request ?: return
        val tts=engine ?: return
        if(closed||!isCurrentOwner()){stop();return}
        try{
            val voices=tts.voices.orEmpty()
            fun option(v:Voice)=OfflineVoiceOption(v.name,v.locale.toLanguageTag(),v.isNetworkConnectionRequired,
                TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED !in v.features.orEmpty(),v.quality,v.latency)
            val chosen=chooseOfflineRussianVoice(voices.map{option(it)})
            val voice=chosen?.let{wanted->voices.singleOrNull{it.name==wanted.name}}
            if(voice==null){fail("Нет установленного русского офлайн-голоса Android. Сетевой голос не использую.");return}
            if(tts.setVoice(voice)!=TextToSpeech.SUCCESS || tts.voice?.name!=voice.name || tts.voice?.isNetworkConnectionRequired!=false){
                fail("Не удалось выбрать локальный голос. Сетевой голос не используется.");return
            }
            val chunks=splitReplyForSpeech(pending.text,minOf(TextToSpeech.getMaxSpeechInputLength(),4000))
            val ids=tokens.start(chunks.size)
            request=null
            for((index,chunk) in chunks.withIndex()){
                if(closed||!isCurrentOwner()){stop();return}
                val result=tts.speak(chunk,if(index==0)TextToSpeech.QUEUE_FLUSH else TextToSpeech.QUEUE_ADD,null,ids[index])
                if(result!=TextToSpeech.SUCCESS){fail("Не удалось запустить локальную озвучку.");return}
            }
        }catch(_:Exception){fail("Не удалось запустить локальную озвучку.")}
    }
    private fun fail(message:String){stop();status=message}
    fun stop(){
        request=null;tokens.stop();playingId=null;status=null
        runCatching{engine?.stop()}
    }
    fun close(){closed=true;stop();runCatching{engine?.shutdown()};engine=null}
}
