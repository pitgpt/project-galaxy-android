package com.pitgpt.galaxy.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.pitgpt.galaxy.data.remote.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

/** Owner-scoped common memory, not a second store. User chooses every edit/state change. */
@Composable
internal fun CoreSharedMemoryScreen(client:LilaSharedMemoryClient,isCurrentOwner:()->Boolean,onBack:()->Unit) {
    val scope=rememberCoroutineScope()
    var query by remember { mutableStateOf("") }
    val states=linkedMapOf("active" to "Активные","disputed" to "Спорные","superseded" to "Заменённые","archived" to "Архив")
    var state by remember { mutableStateOf("active") }
    var chooseState by remember { mutableStateOf(false) }
    var records by remember { mutableStateOf<List<LilaSharedMemoryRecord>>(emptyList()) }
    var proposals by remember { mutableStateOf<List<LilaSharedMemoryProposal>>(emptyList()) }
    var reviewing by remember { mutableStateOf(false) }
    var selected by remember { mutableStateOf<LilaSharedMemoryRecord?>(null) }
    var sources by remember { mutableStateOf<List<LilaSharedMemoryEvidence>?>(null) }
    var revisions by remember { mutableStateOf<List<LilaSharedMemoryRecord>?>(null) }
    var editing by remember { mutableStateOf<LilaSharedMemoryEdit?>(null) }
    var draft by remember { mutableStateOf("") }
    var stateConfirm by remember { mutableStateOf<LilaSharedMemoryRecord?>(null) }
    var status by remember { mutableStateOf("Ищи воспоминания или проверь совпадения.") }
    var busy by remember { mutableStateOf(false) }

    fun run(action:suspend ()->Unit){
        if(busy || !isCurrentOwner()) return
        busy=true
        scope.launch {
            try{action()}
            catch(cancelled:CancellationException){throw cancelled}
            catch(error:GalaxyApiException){
                if(isCurrentOwner()) status=if(error.httpStatus==409) "Запись изменилась. Открой актуальную версию; черновик сохранён."
                    else error.message.orEmpty()
            }catch(_:Exception){if(isCurrentOwner())status="Не удалось выполнить запрос к общей памяти."}
            finally{busy=false}
        }
    }
    fun resetDetail(){selected=null;sources=null;revisions=null;editing=null}
    fun search(){
        val text=query.trim();val filter=state
        if(text.isBlank()) return
        run {
            val result=client.search(text,filter)
            if(isCurrentOwner()){
                records=result;proposals=emptyList();reviewing=false;resetDetail()
                status="Найдено: ${result.size}"
            }
        }
    }
    fun review(){
        run {
            val result=client.proposals()
            if(isCurrentOwner()){
                proposals=result;records=emptyList();reviewing=true;resetDetail()
                status="Предложений: ${result.size}. Ограниченная выборка; ничего не изменено."
            }
        }
    }
    fun compare(pair:LilaSharedMemoryProposal){
        run {
            val pairRecords=listOf(client.get(pair.firstId),client.get(pair.secondId))
            if(isCurrentOwner()){
                records=pairRecords;reviewing=false;resetDetail()
                status="Сравни две текущие записи и источники. Автоматического объединения нет."
            }
        }
    }
    fun open(record:LilaSharedMemoryRecord){
        run {
            val current=client.get(record.id)
            if(isCurrentOwner()){
                selected=current;sources=null;revisions=null;editing=null
                status="Текущая запись общей памяти."
            }
        }
    }

    Surface(Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize().padding(16.dp),verticalArrangement=Arrangement.spacedBy(8.dp)){
            Row(Modifier.fillMaxWidth()){
                TextButton(onClick=onBack,enabled=!busy){Text("‹ НАЗАД")}
                Spacer(Modifier.weight(1f)); Text("ОБЩАЯ ПАМЯТЬ",style=MaterialTheme.typography.titleMedium)
            }
            OutlinedTextField(query,{query=it},label={Text("Поиск по памяти Core")},singleLine=true,
                modifier=Modifier.fillMaxWidth(),enabled=!busy)
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween){
                Box{
                    TextButton(onClick={chooseState=true},enabled=!busy){Text(states.getValue(state))}
                    DropdownMenu(expanded=chooseState,onDismissRequest={chooseState=false}){
                        states.forEach{(key,value)->DropdownMenuItem(text={Text(value)},onClick={state=key;chooseState=false})}
                    }
                }
                TextButton(onClick={search()},enabled=!busy&&query.isNotBlank()){Text("ИСКАТЬ")}
                TextButton(onClick={review()},enabled=!busy){Text("СОВПАДЕНИЯ")}
            }
            Text(status,style=MaterialTheme.typography.bodySmall)
            if(busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            LazyColumn(Modifier.weight(1f),verticalArrangement=Arrangement.spacedBy(6.dp)){
                if(reviewing) items(proposals,key={it.firstId+"|"+it.secondId}){pair->
                    OutlinedButton(onClick={compare(pair)},enabled=!busy,modifier=Modifier.fillMaxWidth()){
                        Text(if(pair.reason=="exact_text_duplicate") "Сравнить дубликаты" else "Сравнить возможное смысловое совпадение")
                    }
                } else items(records,key={it.id}){record->
                    TextButton(onClick={open(record)},enabled=!busy,modifier=Modifier.fillMaxWidth()){
                        Column(Modifier.fillMaxWidth()){Text(record.content);Text(record.state,style=MaterialTheme.typography.bodySmall)}
                    }
                }
                val record=selected
                if(record!=null){
                    item {
                        HorizontalDivider()
                        Text(record.content,style=MaterialTheme.typography.titleMedium)
                        Text(listOfNotNull(record.kind,record.layer,record.state).joinToString(" · "),style=MaterialTheme.typography.bodySmall)
                        Row(horizontalArrangement=Arrangement.spacedBy(5.dp)){
                            TextButton(onClick={run{
                                val freshSources=client.evidence(record.id)
                                val freshRevisions=client.revisions(record.id)
                                if(isCurrentOwner() && selected?.id==record.id){sources=freshSources;revisions=freshRevisions;status="Источники и предыдущие версии загружены."}
                            }},enabled=!busy){Text("ИСТОЧНИКИ")}
                            TextButton(onClick={run{
                                val value=client.editState(record.id)
                                if(isCurrentOwner() && selected?.id==record.id){editing=value;draft=value.record.content}
                            }},enabled=!busy){Text("ИСПРАВИТЬ")}
                            if(record.state in setOf("active","archived"))
                                TextButton(onClick={stateConfirm=record},enabled=!busy){Text(if(record.state=="archived")"ВОССТАНОВИТЬ" else "В АРХИВ")}
                        }
                    }
                    sources?.let{data->
                        item{Text("Исходные сообщения",style=MaterialTheme.typography.titleSmall)}
                        if(data.isEmpty()) item{Text("Источники не прикреплены.")}
                        items(data){source->Text("Чат ${source.conversationId} · ${source.sequence}\n${source.content}")}
                    }
                    revisions?.let{data->
                        item{Text("Предыдущие версии",style=MaterialTheme.typography.titleSmall)}
                        if(data.isEmpty()) item{Text("Предыдущих версий нет.")}
                        items(data){revision->Text(revision.content)}
                    }
                }
            }
        }
        editing?.let{edit->
            AlertDialog(onDismissRequest={if(!busy)editing=null},title={Text("Исправление воспоминания")},
                text={Column(verticalArrangement=Arrangement.spacedBy(8.dp)){
                    OutlinedTextField(draft,{draft=it},modifier=Modifier.fillMaxWidth(),enabled=!busy,label={Text("Новый текст")},maxLines=8)
                    Text(status,style=MaterialTheme.typography.bodySmall)
                }},
                confirmButton={TextButton(enabled=!busy&&draft.isNotBlank()&&draft.length<=4000,onClick={
                    val value=draft
                    run{
                        client.saveEdit(edit,value)
                        if(isCurrentOwner()){
                            val updated=edit.record.copy(content=value)
                            selected=updated;records=records.map{if(it.id==updated.id)updated else it}
                            editing=null;sources=null;revisions=null;status="Воспоминание исправлено. Предыдущая версия сохранена."
                        }
                    }
                }){Text("СОХРАНИТЬ")}},
                dismissButton={TextButton(onClick={editing=null},enabled=!busy){Text("ОТМЕНА")}})
        }
        stateConfirm?.let{record->
            val target=if(record.state=="archived")"active" else "archived"
            AlertDialog(onDismissRequest={if(!busy)stateConfirm=null},title={Text(if(target=="active")"Вернуть в активную память?" else "Убрать в архив?")},
                text={Text(record.content)},
                confirmButton={TextButton(onClick={
                    run{
                        val current=client.get(record.id)
                        if(current!=record){
                            if(isCurrentOwner()){selected=current;stateConfirm=null;status="Запись изменилась. Проверь актуальный текст."}
                            return@run
                        }
                        val updated=client.setState(record.id,target)
                        if(isCurrentOwner()){
                            selected=updated;records=records.map{if(it.id==updated.id)updated else it};stateConfirm=null
                            sources=null;revisions=null;status=if(target=="active")"Запись возвращена." else "Запись в архиве."
                        }
                    }
                },enabled=!busy){Text("ПОДТВЕРДИТЬ")}},dismissButton={TextButton(onClick={stateConfirm=null},enabled=!busy){Text("ОТМЕНА")}})
        }
    }
}
