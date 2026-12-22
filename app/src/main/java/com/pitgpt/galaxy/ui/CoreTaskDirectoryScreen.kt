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

/** Task state belongs to Core. This client cannot approve or execute any task. */
@Composable
internal fun CoreTaskDirectoryScreen(client:LilaTaskDirectoryClient,isCurrentOwner:()->Boolean,onBack:()->Unit){
    val scope=rememberCoroutineScope()
    var tasks by remember{mutableStateOf<List<LilaTaskSummary>>(emptyList())}
    var next by remember{mutableStateOf<String?>(null)}
    var detail by remember{mutableStateOf<LilaTaskDetail?>(null)}
    var busy by remember{mutableStateOf(false)}
    var status by remember{mutableStateOf("Загружаю задачи Core.")}
    val labels=mapOf("created" to "Создана","planning" to "Планирование","planned" to "План готов",
        "awaiting_approval" to "Ожидает решения владельца","queued" to "В очереди","running" to "Выполняется",
        "paused" to "На паузе","verifying" to "Проверка результата","completed" to "Завершена",
        "failed" to "Ошибка","cancelled" to "Отменена","interrupted" to "Прервана","outcome_unknown" to "Результат не установлен")
    fun safe(value:String)=buildString{
        value.forEach{if(it.isISOControl()||it.category==CharCategory.FORMAT)append("\\u"+it.code.toString(16).padStart(4,'0')) else append(it)}
    }
    fun run(action:suspend ()->Unit){
        if(busy||!isCurrentOwner())return
        busy=true
        scope.launch{
            try{action()}
            catch(c:CancellationException){throw c}
            catch(_:Exception){if(isCurrentOwner())status="Core не подтвердил состояние. Обнови список."}
            finally{busy=false}
        }
    }
    fun refresh(more:Boolean=false){run{
        val page=client.list(if(more)next else null)
        if(isCurrentOwner()){
            tasks=if(more)(tasks+page.tasks).distinctBy{it.id} else page.tasks
            next=page.nextCursor;detail=null
            status="Задач загружено: ${tasks.size}"
        }
    }}
    LaunchedEffect(Unit){refresh()}
    Surface(Modifier.fillMaxSize()){
        Column(Modifier.fillMaxSize().padding(16.dp),verticalArrangement=Arrangement.spacedBy(8.dp)){
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween){
                TextButton(onClick=onBack,enabled=!busy){Text("‹ НАЗАД")}
                TextButton(onClick={refresh()},enabled=!busy){Text("ОБНОВИТЬ")}
            }
            Text("ЗАДАЧИ LILA CORE",style=MaterialTheme.typography.titleLarge)
            Text("Просмотр задач, плана и зафиксированных результатов; выполнение остаётся в Core.",style=MaterialTheme.typography.bodySmall)
            Text(status,style=MaterialTheme.typography.bodySmall)
            if(busy)LinearProgressIndicator(Modifier.fillMaxWidth())
            if(!isCurrentOwner())return@Column
            LazyColumn(Modifier.weight(1f),verticalArrangement=Arrangement.spacedBy(8.dp)){
                items(tasks,key={it.id}){task->
                    OutlinedButton(onClick={run{
                        val result=client.detail(task.id)
                        if(isCurrentOwner()){detail=result;status="Актуальная ревизия ${result.summary.revision}"}
                    }},enabled=!busy,modifier=Modifier.fillMaxWidth()){
                        Column(Modifier.fillMaxWidth()){
                            Text(safe(task.objective))
                            Text(labels.getValue(task.state)+" · ${task.autonomy}",style=MaterialTheme.typography.bodySmall)
                            Text("Свидетельства: ${task.checkpointCount}/${task.planSteps}",style=MaterialTheme.typography.bodySmall)
                        }
                    }
                }
                if(next!=null)item{TextButton(onClick={refresh(true)},enabled=!busy){Text("ЕЩЁ ЗАДАЧИ")}}
                val result=detail
                if(result!=null)item{
                    HorizontalDivider()
                    Text(safe(result.summary.objective),style=MaterialTheme.typography.titleMedium)
                    Text(labels.getValue(result.summary.state))
                    Text("Версия задачи ${result.summary.revision}, идентичность ${result.summary.identityRevision}")
                    result.summary.errorCode?.let{Text("Причина: "+safe(it),color=MaterialTheme.colorScheme.error)}
                    if(result.summary.state=="outcome_unknown")Text("Core не подтвердил исход. Не считать задачу выполненной.")
                    Text("Результаты",style=MaterialTheme.typography.titleMedium)
                    result.deliverables.forEach{Text("• "+safe(it))}
                    Text("Критерии приёмки",style=MaterialTheme.typography.titleMedium)
                    result.acceptance.forEach{Text("• "+safe(it))}
                    Text("План и свидетельства",style=MaterialTheme.typography.titleMedium)
                    result.steps.forEach{step->
                        Text(safe(step.expectedResult)+" · "+safe(step.verification))
                        val checkpoint=result.checkpoints.find{it.stepId==step.id}
                        if(checkpoint==null)Text("Свидетельство отсутствует",style=MaterialTheme.typography.bodySmall)
                        else{
                            Text("Зафиксировано: "+safe(checkpoint.kind),style=MaterialTheme.typography.bodySmall)
                            checkpoint.exitCode?.let{Text("Код выхода: $it")}
                            checkpoint.sha256?.let{Text("SHA-256: $it",style=MaterialTheme.typography.bodySmall)}
                            checkpoint.gitCommit?.let{Text("Коммит: $it",style=MaterialTheme.typography.bodySmall)}
                        }
                    }
                }
            }
        }
    }
}
