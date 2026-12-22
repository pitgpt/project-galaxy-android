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

@Composable
internal fun CoreIdentityScreen(client:LilaCoreIdentityClient,conversationId:String,
                                isCurrentOwner:()->Boolean,onBack:()->Unit) {
    var snapshot by remember(conversationId){mutableStateOf<LilaCoreIdentitySnapshot?>(null)}
    var error by remember(conversationId){mutableStateOf<String?>(null)}
    var loading by remember(conversationId){mutableStateOf(true)}
    var refresh by remember(conversationId){mutableStateOf(0)}
    var showProposals by remember(conversationId){mutableStateOf(false)}
    LaunchedEffect(conversationId,refresh){
        snapshot=null;error=null;loading=true
        try{
            if(isCurrentOwner()){
                val result=client.read(conversationId)
                if(isCurrentOwner())snapshot=result
            }
        }catch(cancelled:CancellationException){throw cancelled}
        catch(_:Exception){if(isCurrentOwner())error="Не удалось загрузить идентичность из Core."}
        finally{loading=false}
    }
    if(showProposals){
        CoreIdentityProposalScreen(client,conversationId,isCurrentOwner,onBack={showProposals=false;refresh++})
        return
    }
    val sections=mapOf("characteristics" to "Характер","interaction_preferences" to "Предпочтения",
        "behavioral_principles" to "Принципы","communication_style" to "Стиль общения",
        "relationship_context" to "Контекст отношений","dispositions" to "Склонности")
    val kinds=mapOf("self_model_fact" to "Самомодель","goal" to "Цель",
        "decision" to "Решение","checkpoint" to "Точка продолжения")
    val statuses=mapOf("owner_reported" to "Сообщено владельцем","hypothesis" to "Гипотеза",
        "evidence_backed" to "Подтверждено доказательствами","unknown" to "Не установлено",
        "proposed" to "Предложено","active" to "Активно","paused" to "Приостановлено",
        "blocked" to "Заблокировано","completed" to "Завершено","cancelled" to "Отменено")
    Surface(Modifier.fillMaxSize()){
        Column(Modifier.fillMaxSize().padding(16.dp),verticalArrangement=Arrangement.spacedBy(8.dp)){
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween){
                TextButton(onClick=onBack){Text("‹ НАЗАД")}
                TextButton(onClick={refresh++},enabled=!loading&&isCurrentOwner()){Text("ОБНОВИТЬ")}
            }
            Text("ИДЕНТИЧНОСТЬ LILA CORE",style=MaterialTheme.typography.titleLarge)
            Text("Общая идентичность Android и Desktop. Просмотр не изменяет данные.",
                style=MaterialTheme.typography.bodySmall)
            TextButton(onClick={showProposals=true},enabled=!loading&&snapshot!=null&&isCurrentOwner()){Text("ПРЕДЛОЖЕНИЯ ЛИЧНОСТИ")}
            if(loading)LinearProgressIndicator(Modifier.fillMaxWidth())
            error?.let{Text(it,color=MaterialTheme.colorScheme.error)}
            val current=snapshot
            if(current!=null && isCurrentOwner())LazyColumn(Modifier.weight(1f),verticalArrangement=Arrangement.spacedBy(8.dp)){
                item {
                    Text(current.displayName,style=MaterialTheme.typography.headlineSmall)
                    Text("Версия ${current.revision} · ${if(current.source=="owner")"владелец" else "инициализация Core"}")
                    Text("Модель: "+listOfNotNull(current.provider,current.model).joinToString(" / ").ifBlank{"Не выбрана"})
                    Text("Доступность модели здесь не проверялась.",style=MaterialTheme.typography.bodySmall)
                }
                current.attributes.forEach{(field,values)->if(values.isNotEmpty())item{
                    Text(sections.getValue(field),style=MaterialTheme.typography.titleMedium)
                    values.forEach{Text("• $it")}
                }}
                item{
                    HorizontalDivider()
                    Text("Состояние и самомодель",style=MaterialTheme.typography.titleMedium)
                    Text("Ограниченный снимок текущего контекста Core, не полный архив.",style=MaterialTheme.typography.bodySmall)
                    if(current.records.isEmpty())Text("Записей пока нет.")
                }
                items(current.records,key={it.id}){record->
                    Card(Modifier.fillMaxWidth()){
                        Column(Modifier.padding(12.dp)){
                            Text(kinds.getValue(record.kind),style=MaterialTheme.typography.labelMedium)
                            Text(record.title)
                            record.status?.let{Text(statuses.getValue(it),style=MaterialTheme.typography.bodySmall)}
                            Text("Версия ${record.revision}",style=MaterialTheme.typography.bodySmall)
                            record.details.forEach{Text(it,style=MaterialTheme.typography.bodySmall)}
                        }
                    }
                }
            }
        }
    }
}
