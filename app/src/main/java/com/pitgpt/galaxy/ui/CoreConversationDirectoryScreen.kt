package com.pitgpt.galaxy.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.pitgpt.galaxy.data.remote.GalaxyApiException
import com.pitgpt.galaxy.data.remote.HttpLilaProviderCatalog
import com.pitgpt.galaxy.data.remote.LilaConversationDirectoryEntry
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import java.text.DateFormat
import java.util.Date
import java.util.UUID

internal fun isCoreChatId(value:String):Boolean =
    runCatching { UUID.fromString(value).toString()==value }.getOrDefault(false)

@Composable
internal fun CoreConversationDirectoryScreen(catalog:HttpLilaProviderCatalog,mainId:String,
    isCurrentOwner:()->Boolean,onOpen:(String)->Unit,onNew:()->Unit,onBack:()->Unit) {
    val scope=rememberCoroutineScope()
    var entries by remember { mutableStateOf<List<LilaConversationDirectoryEntry>>(emptyList()) }
    var nextOffset by remember { mutableStateOf<Int?>(0) }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var imageChats by remember { mutableStateOf(false) }
    fun load(reset:Boolean=false,images:Boolean=imageChats) {
        if(loading || !isCurrentOwner()) return
        val pageOffset=if(reset) 0 else nextOffset ?: return
        loading=true;error=null
        scope.launch {
            try {
                val page=catalog.listConversations(offset=pageOffset,imageChats=images)
                if(!isCurrentOwner()) return@launch
                entries=((if(reset) emptyList() else entries)+page.conversations)
                    .filter { isCoreChatId(it.conversationId) && it.conversationId!=mainId }
                    .distinctBy{it.conversationId}
                nextOffset=page.nextOffset
            } catch(cancelled:CancellationException){throw cancelled}
            catch(failure:GalaxyApiException){if(isCurrentOwner()) error=failure.message}
            finally{loading=false}
        }
    }
    LaunchedEffect(catalog,mainId){load(reset=true)}
    Surface(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize().padding(16.dp),verticalArrangement=Arrangement.spacedBy(8.dp)) {
            Row(Modifier.fillMaxWidth()) {
                TextButton(onClick=onBack){Text("‹ НАЗАД")}
                Spacer(Modifier.weight(1f))
                TextButton(onClick={if(isCurrentOwner()) onNew()}){Text("НОВЫЙ ЧАТ")}
            }
            Text("ДИАЛОГИ LILA CORE",style=MaterialTheme.typography.titleLarge)
            Button(onClick={if(isCurrentOwner()) onOpen(mainId)},modifier=Modifier.fillMaxWidth()){Text("ОСНОВНОЙ ЧАТ")}
            Row(horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                FilterChip(selected=!imageChats,onClick={if(!loading && imageChats){imageChats=false;entries=emptyList();nextOffset=0;load(reset=true,images=false)}},label={Text("ТЕКСТ")},enabled=!loading)
                FilterChip(selected=imageChats,onClick={if(!loading && !imageChats){imageChats=true;entries=emptyList();nextOffset=0;load(reset=true,images=true)}},label={Text("ИЗОБРАЖЕНИЯ")},enabled=!loading)
            }
            Text(if(imageChats) "Недавние диалоги с заданиями изображений." else "Недавние диалоги с сохранёнными текстовыми ответами.",style=MaterialTheme.typography.bodySmall)
            if(error!=null) {
                Text(error.orEmpty(),color=MaterialTheme.colorScheme.error)
                TextButton(onClick={load(reset=true)},enabled=!loading){Text("ОБНОВИТЬ")}
            }
            LazyColumn(Modifier.weight(1f)) {
                items(entries,key={it.conversationId}) { row ->
                    TextButton(onClick={if(isCurrentOwner()) onOpen(row.conversationId)},modifier=Modifier.fillMaxWidth()) {
                        Column(Modifier.fillMaxWidth()) {
                            Text("Чат "+row.conversationId.take(12))
                            Text(DateFormat.getDateTimeInstance().format(Date(row.lastActivityEpochMillis)),
                                style=MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
            if(loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            else if(nextOffset!=null) TextButton(onClick={load()}){Text("ЕЩЁ")}
        }
    }
}
