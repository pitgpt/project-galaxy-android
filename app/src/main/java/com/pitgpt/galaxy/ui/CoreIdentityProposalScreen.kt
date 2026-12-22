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

/** Explicit owner proposal and two-stage review. Opening the screen performs GET only. */
@Composable
internal fun CoreIdentityProposalScreen(client:LilaCoreIdentityClient,conversationId:String,
                                      isCurrentOwner:()->Boolean,onBack:()->Unit) {
    val scope=rememberCoroutineScope()
    var current by remember(conversationId){mutableStateOf<LilaCoreIdentitySnapshot?>(null)}
    var proposals by remember(conversationId){mutableStateOf<List<LilaIdentityProposal>>(emptyList())}
    var next by remember(conversationId){mutableStateOf<String?>(null)}
    var selected by remember(conversationId){mutableStateOf<LilaIdentityProposal?>(null)}
    var draft by remember(conversationId){mutableStateOf("")}
    var confirm by remember(conversationId){mutableStateOf<Pair<LilaIdentityProposal,Boolean>?>(null)}
    var busy by remember(conversationId){mutableStateOf(false)}
    var creationUnconfirmed by remember(conversationId){mutableStateOf(false)}
    var notice by remember(conversationId){mutableStateOf("Здесь предложения не меняют личность сами по себе.")}
    val sectionNames=mapOf("characteristics" to "Характер","interaction_preferences" to "Предпочтения",
        "behavioral_principles" to "Принципы","communication_style" to "Стиль",
        "relationship_context" to "Контекст отношений","dispositions" to "Склонности")
    val statuses=mapOf("pending" to "Ожидает решения","accepted" to "Принято","rejected" to "Отклонено")
    fun safe(value:String)=buildString{
        value.forEach{c->if(c.isISOControl()||c.category==CharCategory.FORMAT)append("\\u"+c.code.toString(16).padStart(4,'0')) else append(c)}
    }
    fun run(action:suspend ()->Unit){
        if(busy || !isCurrentOwner())return
        busy=true
        scope.launch{
            try{action()}
            catch(cancelled:CancellationException){throw cancelled}
            catch(error:GalaxyApiException){
                if(isCurrentOwner())notice=if(error.httpStatus==409) "Данные Core изменились. Обнови список; ничего не применяется повторно."
                    else "Core не подтвердил операцию. Обнови список перед повтором."
            }
            catch(_:Exception){if(isCurrentOwner())notice="Не удалось связаться с Core. Обнови список."}
            finally{busy=false}
        }
    }
    suspend fun refresh(first:Boolean=true){
        val fresh=client.read(conversationId)
        val page=client.proposals(if(first)null else next)
        if(isCurrentOwner()){
            current=fresh
            proposals=if(first)page.proposals else (proposals+page.proposals).distinctBy{it.id}
            next=page.nextAfter
            selected=null
            notice=if(creationUnconfirmed) "Сохранение прежнего предложения не подтверждено. Проверь список; повтор в этом окне блокирован." else if(proposals.isEmpty() && next!=null)"На этой странице предложений нет; есть следующая."
                else "Предложений загружено: ${proposals.size}"
        }
    }
    LaunchedEffect(conversationId){run{refresh()}}
    Surface(Modifier.fillMaxSize()){
        Column(Modifier.fillMaxSize().padding(16.dp),verticalArrangement=Arrangement.spacedBy(8.dp)){
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween){
                TextButton(onClick=onBack,enabled=!busy){Text("‹ НАЗАД")}
                TextButton(onClick={run{refresh()}},enabled=!busy){Text("ОБНОВИТЬ")}
            }
            Text("ПРЕДЛОЖЕНИЯ ЛИЧНОСТИ",style=MaterialTheme.typography.titleLarge)
            Text(notice,style=MaterialTheme.typography.bodySmall)
            if(busy)LinearProgressIndicator(Modifier.fillMaxWidth())
            if(!isCurrentOwner())return@Column
            val snapshot=current
            LazyColumn(Modifier.weight(1f),verticalArrangement=Arrangement.spacedBy(10.dp)){
                if(snapshot!=null)item{
                    Text("Текущая версия Core: ${snapshot.revision}")
                    Text("Добавить строку стиля общения",style=MaterialTheme.typography.titleMedium)
                    snapshot.attributes["communication_style"].orEmpty().forEach{Text("• "+safe(it))}
                    OutlinedTextField(draft,{if(it.length<=240)draft=it},label={Text("Новая строка стиля")},
                        modifier=Modifier.fillMaxWidth(),enabled=!busy,maxLines=3)
                    OutlinedButton(onClick={run{
                        creationUnconfirmed=true
                        val result=client.proposeStyle(snapshot,draft)
                        if(isCurrentOwner()){
                            creationUnconfirmed=false;draft="";selected=result;proposals=(listOf(result)+proposals).distinctBy{it.id}
                            notice="Предложение создано, личность не изменена. Проверь и прими отдельным решением."
                        }
                    }},enabled=!busy&&!creationUnconfirmed&&draft.trim().isNotBlank()&&draft.trim() !in snapshot.attributes["communication_style"].orEmpty()&&draft.none{it.isISOControl()||it.category==CharCategory.FORMAT}&&snapshot.attributes["communication_style"].orEmpty().size<8){
                        Text("СОЗДАТЬ ПРЕДЛОЖЕНИЕ")
                    }
                }
                items(proposals,key={it.id}){row->
                    OutlinedButton(onClick={run{
                        val fresh=client.getProposal(row.id)
                        val identity=client.read(conversationId)
                        if(isCurrentOwner()){selected=fresh;current=identity}
                    }},enabled=!busy,modifier=Modifier.fillMaxWidth()){
                        Column(Modifier.fillMaxWidth()){
                            Text(statuses.getValue(row.status))
                            Text(safe(row.rationale),style=MaterialTheme.typography.bodySmall)
                        }
                    }
                }
                if(next!=null)item{
                    TextButton(onClick={run{refresh(first=false)}},enabled=!busy){Text("СЛЕДУЮЩАЯ СТРАНИЦА")}
                }
                val record=selected
                if(record!=null && snapshot!=null)item{
                    HorizontalDivider()
                    Text("Рассмотрение предложения",style=MaterialTheme.typography.titleMedium)
                    Text(statuses.getValue(record.status)+" · "+if(record.origin=="owner")"От владельца" else "Гипотеза модели")
                    Text(safe(record.rationale))
                    Text("Версия основания: ${record.expectedRevision}; текущая: ${snapshot.revision}")
                    Text("Источников: ${record.evidenceCount}. "+if(record.lifetime=="persistent")"Постоянное" else "Временное")
                    val changed=record.attributes.filter{(key,value)->snapshot.attributes[key]!=value}
                    changed.forEach{(key,value)->
                        Text(sectionNames.getValue(key),style=MaterialTheme.typography.titleMedium)
                        Text("Сейчас: "+snapshot.attributes[key].orEmpty().joinToString(" · "){safe(it)}.ifBlank{"—"})
                        Text("Предлагается: "+value.joinToString(" · "){safe(it)}.ifBlank{"—"})
                    }
                    if(changed.isEmpty())Text("Других изменений нет.")
                    if(record.status=="pending"){
                        val allowed=client.canAcceptStyle(record,snapshot)
                        if(!allowed)Text("Для применения нужна полная проверка в Desktop либо актуальная версия.",style=MaterialTheme.typography.bodySmall)
                        Row{
                            TextButton(onClick={confirm=record to false},enabled=!busy){Text("ОТКЛОНИТЬ")}
                            Button(onClick={confirm=record to true},enabled=!busy&&allowed){Text("ПРИНЯТЬ СТИЛЬ")}
                        }
                    }
                }
            }
        }
        val decision=confirm
        if(decision!=null && isCurrentOwner()){
            AlertDialog(onDismissRequest={confirm=null},
                title={Text(if(decision.second)"Применить изменение стиля?" else "Отклонить предложение?")},
                text={Text(if(decision.second)"Core сохранит новую версию. Предыдущая версия останется в истории."
                           else "Это не изменит текущую личность.")},
                dismissButton={TextButton(onClick={confirm=null}){Text("ОТМЕНА")}},
                confirmButton={Button(onClick={
                    confirm=null
                    run{
                        val fresh=client.getProposal(decision.first.id)
                        val identity=client.read(conversationId)
                        if(!isCurrentOwner())return@run
                        if(fresh!=decision.first || (decision.second && !client.canAcceptStyle(fresh,identity))){
                            selected=fresh;current=identity;notice="Предложение или версия изменились. Проверь заново."
                            return@run
                        }
                        val reviewed=client.reviewStyle(fresh,identity,accept=decision.second,confirmed=true)
                        val updated=client.read(conversationId)
                        if(isCurrentOwner()){
                            selected=reviewed;current=updated
                            proposals=proposals.map{if(it.id==reviewed.id)reviewed else it}
                            notice=if(decision.second)"Core подтвердил новую версию ${updated.revision}." else "Core подтвердил отклонение."
                        }
                    }
                },enabled=!busy){Text("ПОДТВЕРДИТЬ")}})
        }
    }
}
