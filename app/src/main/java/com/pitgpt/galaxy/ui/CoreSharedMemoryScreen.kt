package com.pitgpt.galaxy.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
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
    val kinds=linkedMapOf("" to "Все типы","fact" to "Факт","hypothesis" to "Гипотеза","preference" to "Предпочтение","instruction" to "Инструкция","observation" to "Наблюдение")
    val layers=linkedMapOf("" to "Все слои","working" to "Рабочий","episodic" to "Эпизодический","semantic" to "Семантический","autobiographical" to "Автобиографический","procedural" to "Процедурный","index" to "Индекс","archival" to "Архивный")
    var kind by remember{mutableStateOf("")}
    var layer by remember{mutableStateOf("")}
    var chooseKind by remember{mutableStateOf(false)}
    var chooseLayer by remember{mutableStateOf(false)}
    var date by remember{mutableStateOf("")}

    var records by remember { mutableStateOf<List<LilaSharedMemoryRecord>>(emptyList()) }
    var proposals by remember { mutableStateOf<List<LilaSharedMemoryProposal>>(emptyList()) }
    var reviewing by remember { mutableStateOf(false) }
    var selected by remember { mutableStateOf<LilaSharedMemoryRecord?>(null) }
    var sources by remember { mutableStateOf<List<LilaSharedMemoryEvidence>?>(null) }
    var revisions by remember { mutableStateOf<List<LilaSharedMemoryRecord>?>(null) }
    var verifiedTaskSource by remember(selected){mutableStateOf<Int?>(null)}
    var editing by remember { mutableStateOf<LilaSharedMemoryEdit?>(null) }
    var draft by remember { mutableStateOf("") }
    var stateConfirm by remember { mutableStateOf<LilaSharedMemoryRecord?>(null) }
    var forgetting by remember{mutableStateOf<LilaSharedMemoryEdit?>(null)}
    var dispute by remember{mutableStateOf<Pair<LilaSharedMemoryEdit,LilaSharedMemoryEdit>?>(null)}
    var keepFirst by remember{mutableStateOf<Boolean?>(null)}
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
    fun resetDetail(){selected=null;sources=null;revisions=null;editing=null;forgetting=null;dispute=null;keepFirst=null}
    fun search(){
        val text=query.trim();val filter=state
        if(text.isBlank()) return
        val validAt=if(date.isBlank())null else runCatching{
            java.time.LocalDate.parse(date.trim()).atStartOfDay(java.time.ZoneId.systemDefault()).toInstant().toEpochMilli()
        }.getOrNull()
        if(date.isNotBlank()&&(validAt==null||validAt<0)){status="Введи дату ГГГГ-ММ-ДД после 1970.";return}
        val selectedKind=kind.takeIf{it.isNotEmpty()};val selectedLayer=layer.takeIf{it.isNotEmpty()}
        run {
            val result=client.search(text,filter,selectedKind,selectedLayer,validAt)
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
            OutlinedTextField(query,{if(it.length<=512)query=it},label={Text("Поиск по памяти Core")},singleLine=true,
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
            Row(horizontalArrangement=Arrangement.spacedBy(8.dp)){
                Box{
                    TextButton(onClick={chooseKind=true},enabled=!busy){Text(kinds.getValue(kind))}
                    DropdownMenu(expanded=chooseKind,onDismissRequest={chooseKind=false}){
                        kinds.forEach{(key,value)->DropdownMenuItem(text={Text(value)},onClick={kind=key;chooseKind=false})}
                    }
                }
                Box{
                    TextButton(onClick={chooseLayer=true},enabled=!busy){Text(layers.getValue(layer))}
                    DropdownMenu(expanded=chooseLayer,onDismissRequest={chooseLayer=false}){
                        layers.forEach{(key,value)->DropdownMenuItem(text={Text(value)},onClick={layer=key;chooseLayer=false})}
                    }
                }
            }
            OutlinedTextField(date,{if(it.length<=10)date=it},label={Text("Действовало на дату (ГГГГ-ММ-ДД)")},
                supportingText={Text("Пусто: сейчас. Дата: полночь местного времени.")},singleLine=true,enabled=!busy,modifier=Modifier.fillMaxWidth())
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
                        fun stamp(value:Long?)=value?.let{java.text.DateFormat.getDateTimeInstance().format(java.util.Date(it))} ?: "без границы"
                        Text("Срок: ${stamp(record.validFrom)} — ${stamp(record.validUntil)} (конец не включён)",style=MaterialTheme.typography.bodySmall)
                        record.confidence?.let{Text("Оценка уверенности Core: ${(it*100).toInt()}%",style=MaterialTheme.typography.bodySmall)}
                        record.taskEvidence?.let{source->
                            Text("Источник: результат задачи Core ${source.taskId.take(8)} · ревизия ${source.taskRevision}",style=MaterialTheme.typography.bodySmall)
                            TextButton(onClick={run{
                                verifiedTaskSource=null
                                val count=client.verifyTaskMemorySource(record)
                                if(isCurrentOwner()&&selected==record)verifiedTaskSource=count
                            }},enabled=!busy){Text("ПРОВЕРИТЬ ИСТОЧНИК ЗАДАЧИ")}
                            verifiedTaskSource?.let{count->
                                Text("Core подтвердил $count критериев связанной задачи. Это не проверка последующих правок текста записи.",style=MaterialTheme.typography.bodySmall)
                            }
                        }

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
                    if(record.state=="disputed"&&record.relatedIds.isNotEmpty()){
                        item{Text("Связанные спорные записи",style=MaterialTheme.typography.titleSmall)}
                        items(record.relatedIds,key={"related:"+it}){related->
                            TextButton(onClick={run{
                                val first=client.editState(record.id)
                                val second=client.editState(related)
                                if(isCurrentOwner()&&selected?.id==record.id){
                                    if(first.record.state=="disputed"&&second.record.state=="disputed"&&
                                        second.record.id in first.record.relatedIds&&first.record.id in second.record.relatedIds){
                                        dispute=first to second;keepFirst=null
                                    }else status="Связь или статус изменились. Обнови воспоминания."
                                }
                            }},enabled=!busy){Text("СРАВНИТЬ "+related.take(14))}
                        }
                    }
                    item{
                        TextButton(onClick={run{
                            val current=client.editState(record.id)
                            if(isCurrentOwner()&&selected?.id==record.id)forgetting=current
                        }},enabled=!busy&&isCurrentOwner()){
                            Text("ЗАБЫТЬ ВОСПОМИНАНИЕ",color=MaterialTheme.colorScheme.error)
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
        dispute?.let{pair->
            if(isCurrentOwner())AlertDialog(onDismissRequest={if(!busy){dispute=null;keepFirst=null}},
                title={Text("Какое воспоминание верно?")},
                text={Column(Modifier.heightIn(max=400.dp).verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(8.dp)){
                    Text("Выбранная запись станет активной. Вторая останется в истории версий как заменённая. Другие записи не меняются.")
                    OutlinedButton(onClick={keepFirst=true},enabled=!busy){Text((if(keepFirst==true)"✓ " else "")+pair.first.record.content)}
                    OutlinedButton(onClick={keepFirst=false},enabled=!busy){Text((if(keepFirst==false)"✓ " else "")+pair.second.record.content)}
                }},
                dismissButton={TextButton(onClick={dispute=null;keepFirst=null},enabled=!busy){Text("ОСТАВИТЬ СПОР")}},
                confirmButton={Button(onClick={
                    val choose=keepFirst
                    if(choose!=null)run{
                        try{
                            val (kept,rejected)=if(choose)client.resolveDispute(pair.first,pair.second,true)
                                else client.resolveDispute(pair.second,pair.first,true)
                            if(isCurrentOwner()){
                                records=records.filter{it.id!=kept.id&&it.id!=rejected.id};resetDetail()
                                status="Core подтвердил: выбранная запись активна, вторая заменена. Обе сохранены в истории."
                            }
                        }catch(cancelled:CancellationException){throw cancelled}
                        catch(error:Exception){if(isCurrentOwner()){dispute=null;keepFirst=null;status="Решение не подтверждено. Обнови обе записи."}}
                    }
                },enabled=!busy&&keepFirst!=null){Text("ПОДТВЕРДИТЬ ВЫБОР")}})
        }
        forgetting?.let{review->
            if(isCurrentOwner())AlertDialog(onDismissRequest={if(!busy)forgetting=null},title={Text("Забыть эту запись без возможности отмены?")},
                text={Column(verticalArrangement=Arrangement.spacedBy(8.dp)){
                    Text(review.record.content)
                    Text("Core удалит запись из памяти и исключит источники её версий из будущего воспроизведения. Это может затронуть связанные записи с тем же источником. Исходная переписка останется в истории.")
                    Text("Удаление будет выполнено, только если текущая версия не изменилась.",style=MaterialTheme.typography.bodySmall)
                }},
                dismissButton={TextButton(onClick={forgetting=null},enabled=!busy){Text("ОСТАВИТЬ")}},
                confirmButton={Button(onClick={run{
                    try{
                        client.forget(review,confirmed=true)
                        if(isCurrentOwner()){
                            records=records.filter{it.id!=review.record.id};proposals=emptyList()
                            resetDetail();status="Core подтвердил удаление из памяти и исключение источников."
                        }
                    }catch(cancelled:CancellationException){throw cancelled}
                    catch(error:Exception){if(isCurrentOwner()){
                        forgetting=null
                        // A lost response cannot be treated as failure or retried with a different token.
                        status="Удаление не подтверждено. Обнови поиск и проверь состояние записи."
                    }}
                }},enabled=!busy&&isCurrentOwner()){Text("ЗАБЫТЬ")}})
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
