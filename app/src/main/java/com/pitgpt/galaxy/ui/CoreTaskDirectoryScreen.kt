package com.pitgpt.galaxy.ui

import com.pitgpt.galaxy.data.remote.LilaTaskReportEvidence
import com.pitgpt.galaxy.data.remote.reportEvidence
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import android.content.Context
import java.util.UUID
import androidx.compose.ui.unit.dp
import com.pitgpt.galaxy.data.remote.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.coroutines.delay
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle

private data class CriterionEditor(val id:String=UUID.randomUUID().toString(),val acceptance:String="",
                                   val path:String=".",val check:String="",val expected:String=""){
    fun criterion():LilaExecutableCriterion=LilaExecutableCriterion(acceptance.trim(),path.trim(),check,
        expected.trim().takeIf{it.isNotEmpty()&&check=="sha256"},
        expected.trim().takeIf{it.isNotEmpty()&&check in setOf("git_head","project_build","project_tests")})
}

/** Task state belongs to Core. This client cannot approve or execute any task. */
@Composable
internal fun CoreTaskDirectoryScreen(client:LilaTaskDirectoryClient,ownerId:String,conversationId:String,
                                    isCurrentOwner:()->Boolean,onBack:()->Unit,
                                    onProjectReport:((LilaTaskReportEvidence)->Unit)?=null){
    val appContext=LocalContext.current.applicationContext
    val attempts=remember(appContext){appContext.getSharedPreferences("galaxy_core_plan_attempts",Context.MODE_PRIVATE)}
    var showCreate by remember{mutableStateOf(false)}
    var objective by remember{mutableStateOf("")}
    var deliverable by remember{mutableStateOf("")}
    var acceptance by remember{mutableStateOf("")}
    var pendingDraft by remember{mutableStateOf<LilaPlanOnlyDraft?>(null)}
    fun fingerprint(draft:LilaPlanOnlyDraft)=coreDigest(listOf(ownerId,draft.conversationId,draft.objective,
        draft.deliverable,draft.acceptance).joinToString(""){ "${it.length}:$it" })

    var a1Options by remember{mutableStateOf<LilaTaskExecutionOptions?>(null)}
    var showA1 by remember{mutableStateOf(false)}
    var a1Objective by remember{mutableStateOf("")}
    var a1Deliverable by remember{mutableStateOf("")}
    var a1Acceptance by remember{mutableStateOf("")}
    var workspace by remember{mutableStateOf("")}
    var check by remember{mutableStateOf("")}
    var path by remember{mutableStateOf(".")}
    var expected by remember{mutableStateOf("")}
    var pendingA1 by remember{mutableStateOf<LilaExecutableDraft?>(null)}
    var a1Error by remember{mutableStateOf<String?>(null)}
    var a2Acknowledged by remember{mutableStateOf(false)}
    var rememberOutcome by remember{mutableStateOf(false)}
    var extraCriteria by remember{mutableStateOf<List<CriterionEditor>>(emptyList())}
    fun fingerprintA1(draft:LilaExecutableDraft):String{
        val fields=listOf(ownerId,draft.autonomy,draft.conversationId,draft.objective,draft.deliverable,draft.acceptance,
            draft.workspaceId,draft.path,draft.check,draft.expectedSha256.orEmpty(),draft.expectedGitCommit.orEmpty())
        val optIn=if(draft.rememberVerifiedOutcome)listOf("remember_verified_outcome") else emptyList()
        val extras=if(draft.additionalCriteria.isEmpty())emptyList() else listOf("additional_criteria",draft.additionalCriteria.size.toString())+
            draft.additionalCriteria.flatMap{listOf(it.acceptance,it.path,it.check,it.expectedSha256.orEmpty(),it.expectedGitCommit.orEmpty())}
        return coreDigest((fields+optIn+extras).joinToString(""){ "${it.length}:$it" })
    }

    val scope=rememberCoroutineScope()
    var tasks by remember{mutableStateOf<List<LilaTaskSummary>>(emptyList())}
    var currentOnly by remember(conversationId){mutableStateOf(false)}
    var next by remember{mutableStateOf<String?>(null)}
    var detail by remember{mutableStateOf<LilaTaskDetail?>(null)}
    var monitor by remember{mutableStateOf(false)}
    val lifecycle=LocalLifecycleOwner.current.lifecycle
    var eventRows by remember{mutableStateOf<List<LilaTaskEvent>?>(null)}
    var nextEvent by remember{mutableStateOf<Long?>(null)}
    var taskReview by remember{mutableStateOf<LilaTaskReview?>(null)}
    fun clearEvents(){eventRows=null;nextEvent=null;taskReview=null}
    var busy by remember{mutableStateOf(false)}
    var cancelRequested by remember{mutableStateOf<LilaTaskSummary?>(null)}
    var reviewedPlan by remember{mutableStateOf<LilaReviewedTaskPlan?>(null)}
    var approvalUnknown by remember{mutableStateOf<Set<String>>(emptySet())}
    var reviewChecked by remember{mutableStateOf(false)}
    var controlRequested by remember{mutableStateOf<Pair<LilaTaskDetail,String>?>(null)}
    var cancelUnconfirmed by remember{mutableStateOf<Set<String>>(emptySet())}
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
            next=page.nextCursor;detail=null;monitor=false;clearEvents();approvalUnknown=emptySet();reviewedPlan=null
            status="Задач загружено: ${tasks.size}"
        }
    }}
    fun refreshSelected(previous:LilaTaskDetail){
        run{
            val updated=client.refreshDetail(previous)
            if(isCurrentOwner()&&detail==previous){
                detail=updated
                tasks=tasks.map{if(it.id==updated.summary.id)updated.summary else it}
                if(updated.summary.revision!=previous.summary.revision){
                    clearEvents();reviewedPlan=null;reviewChecked=false
                }
                if(!client.canMonitor(updated.summary))monitor=false
                status="Состояние получено из Core: ${labels.getValue(updated.summary.state)} · версия ${updated.summary.revision}"
            }
        }
    }
    val canReadAutomatically=monitor&&detail?.let{client.canMonitor(it.summary)}==true
    val currentMonitor by rememberUpdatedState(newValue={
        val selected=detail
        if(monitor&&selected!=null&&client.canMonitor(selected.summary)&&!busy&&!showCreate&&!showA1&&
            reviewedPlan==null&&cancelRequested==null&&controlRequested==null&&
            selected.summary.id !in approvalUnknown&&selected.summary.id !in cancelUnconfirmed&&isCurrentOwner()){
            refreshSelected(selected)
        }
    })
    LaunchedEffect(canReadAutomatically,lifecycle,detail?.summary?.id){
        if(canReadAutomatically){
            lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED){
                while(true){delay(10000);currentMonitor()}
            }
        }
    }
    LaunchedEffect(Unit){refresh()}
    Surface(Modifier.fillMaxSize()){
        Column(Modifier.fillMaxSize().padding(16.dp),verticalArrangement=Arrangement.spacedBy(8.dp)){
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween){
                TextButton(onClick=onBack,enabled=!busy){Text("‹ НАЗАД")}
                TextButton(onClick={refresh()},enabled=!busy){Text("ОБНОВИТЬ")}
            }
            Text("ЗАДАЧИ LILA CORE",style=MaterialTheme.typography.titleLarge)
            OutlinedButton(onClick={showCreate=true},enabled=!busy&&isCurrentOwner()){Text("НОВАЯ ЗАДАЧА · ПЛАН A0")}
            fun openExecutable(mode:String){
                if(pendingA1?.autonomy==mode){showA1=true;return}
                if(pendingA1!=null)return
                run{
                    val options=client.executionOptions(mode)
                    if(isCurrentOwner()){
                        a1Options=options
                        workspace=workspace.takeIf{it in options.workspaces} ?: options.workspaces.firstOrNull().orEmpty()
                        check=check.takeIf{it in options.checks} ?: options.checks.firstOrNull().orEmpty()
                        expected="";a2Acknowledged=false;rememberOutcome=false;showA1=true;a1Error=null
                        status=if(options.workspaces.isEmpty()||options.checks.isEmpty())"Нет доступных областей или проверок $mode." else "Core сообщил доступные области и проверки $mode."
                    }
                }
            }
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)){
                OutlinedButton(onClick={openExecutable("A1")},enabled=!busy&&isCurrentOwner()&&(pendingA1==null||pendingA1?.autonomy=="A1")){
                    Text("НОВАЯ · A1")
                }
                OutlinedButton(onClick={openExecutable("A2")},enabled=!busy&&isCurrentOwner()&&(pendingA1==null||pendingA1?.autonomy=="A2")){
                    Text("НОВАЯ · A2")
                }
            }
            Text("Просмотр задач и явные решения владельца; выполнение остаётся в Core.",style=MaterialTheme.typography.bodySmall)
            Row(verticalAlignment=androidx.compose.ui.Alignment.CenterVertically){
                Checkbox(checked=currentOnly,onCheckedChange={currentOnly=it;detail=null;monitor=false;clearEvents()},enabled=!busy)
                Text("Только задачи этой беседы (из загруженных)")
            }
            Text(status,style=MaterialTheme.typography.bodySmall)
            if(busy)LinearProgressIndicator(Modifier.fillMaxWidth())
            if(!isCurrentOwner())return@Column
            LazyColumn(Modifier.weight(1f),verticalArrangement=Arrangement.spacedBy(8.dp)){
                val visible=if(currentOnly)tasks.filter{it.conversationId==conversationId} else tasks
                if(currentOnly&&visible.isEmpty())item{
                    Text(if(next!=null)"На загруженных страницах задач этой беседы нет. Нажми «Ещё задачи»."
                        else "Связанных с этой беседой задач не найдено.")
                }
                items(visible,key={it.id}){task->
                    OutlinedButton(onClick={run{
                        val result=client.detail(task.id)
                        if(isCurrentOwner()){detail=result;monitor=false;clearEvents();status="Актуальная ревизия ${result.summary.revision}"}
                    }},enabled=!busy,modifier=Modifier.fillMaxWidth()){
                        Column(Modifier.fillMaxWidth()){
                            Text(safe(task.objective))
                            Text(labels.getValue(task.state)+" · ${task.autonomy}",style=MaterialTheme.typography.bodySmall)
                            Text(when(task.conversationId){conversationId->"Эта беседа";null->"Связь с беседой не указана";else->"Другая беседа"},style=MaterialTheme.typography.bodySmall)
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
                    TextButton(onClick={refreshSelected(result)},enabled=!busy){Text("ОБНОВИТЬ ЭТУ ЗАДАЧУ")}
                    if(client.canMonitor(result.summary)){
                        Row(verticalAlignment=androidx.compose.ui.Alignment.CenterVertically){
                            Checkbox(checked=monitor,onCheckedChange={monitor=it},enabled=!busy)
                            Text("Обновлять состояние каждые 10 с, пока экран открыт")
                        }
                    }
                    result.summary.errorCode?.let{Text("Причина: "+safe(it),color=MaterialTheme.colorScheme.error)}
                    if(result.summary.state=="outcome_unknown")Text("Core не подтвердил исход. Не считать задачу выполненной.")
                    Text("Результаты",style=MaterialTheme.typography.titleMedium)
                    result.deliverables.forEach{Text("• "+safe(it))}
                    result.reportEvidence()?.let{proof->
                        if(onProjectReport!=null) OutlinedButton(onClick={
                            if(isCurrentOwner() && detail?.summary==result.summary)onProjectReport(proof)
                        },enabled=!busy){Text("ПРОВЕРКА ПРОЕКТА ПО ЗАДАЧЕ")}
                    }
                    Text("Критерии приёмки",style=MaterialTheme.typography.titleMedium)
                    result.acceptance.forEach{Text("• "+safe(it))}
                    if(client.canReviewExecutablePlan(result.summary)||client.canRevokePlan(result.summary)){
                        OutlinedButton(onClick={run{
                            val current=client.reviewExecutablePlan(result.summary.id)
                            if(isCurrentOwner()&&detail?.summary?.id==current.task.id){
                                if(current.task!=result.summary){detail=client.detail(current.task.id);clearEvents();status="Задача изменилась. Открой актуальный план."}
                                else {reviewedPlan=current;reviewChecked=false;status="Загружен полный план и его точная ревизия."}
                            }
                        }},enabled=!busy&&result.summary.id !in approvalUnknown){Text(if(client.canReviewExecutablePlan(result.summary))"ПРОСМОТРЕТЬ ПЛАН A1/A2" else "ПРОСМОТРЕТЬ ПЛАН / ОТОЗВАТЬ")}
                        if(result.summary.id in approvalUnknown)Text("Итог одобрения не подтверждён. Обнови список; повтор автоматически не отправляется.")
                    }
                    if(client.canPause(result.summary)||client.canResume(result.summary)){
                        val action=if(client.canPause(result.summary))"pause" else "resume"
                        OutlinedButton(onClick={controlRequested=result to action},enabled=!busy&&result.summary.id !in approvalUnknown){
                            Text(if(action=="pause")"ПАУЗА" else "ВОЗОБНОВИТЬ")
                        }
                    }
                    if(client.canReplan(result.summary)){
                        OutlinedButton(onClick={controlRequested=result to "replan"},enabled=!busy&&result.summary.id !in approvalUnknown){
                            Text("ПЕРЕСОСТАВИТЬ ПЛАН")
                        }
                    }
                    if(client.canCancel(result.summary)){
                        OutlinedButton(onClick={cancelRequested=result.summary},enabled=!busy&&result.summary.id !in cancelUnconfirmed){Text("ОТМЕНИТЬ ЗАДАЧУ")}
                        if(result.summary.id in cancelUnconfirmed)Text("Итог отмены не подтверждён: обнови состояние перед повтором.")
                    }
                    OutlinedButton(onClick={run{
                        val page=client.events(result.summary.id)
                        if(isCurrentOwner()&&detail?.summary?.id==result.summary.id){
                            eventRows=page.events;nextEvent=page.nextAfter
                        }
                    }},enabled=!busy){Text("ЖУРНАЛ СОБЫТИЙ")}
                    eventRows?.let{events->
                        if(events.isEmpty())Text("Событий нет.")
                        events.forEach{event->
                            Text("#${event.revision} · "+labels.getValue(event.state))
                            Text(java.text.DateFormat.getDateTimeInstance().format(java.util.Date(event.recordedAt)),style=MaterialTheme.typography.bodySmall)
                            Text("Свидетельства: ${event.checkpointCount}",style=MaterialTheme.typography.bodySmall)
                            event.activeStep?.let{Text("Шаг: "+safe(it),style=MaterialTheme.typography.bodySmall)}
                            event.errorCode?.let{Text("Причина: "+safe(it),style=MaterialTheme.typography.bodySmall)}
                        }
                        if(nextEvent!=null)TextButton(onClick={run{
                            val page=client.events(result.summary.id,nextEvent ?: return@run)
                            if(isCurrentOwner()&&detail?.summary?.id==result.summary.id){
                                eventRows=(eventRows.orEmpty()+page.events).distinctBy{it.revision};nextEvent=page.nextAfter
                            }
                        }},enabled=!busy){Text("ЕЩЁ СОБЫТИЯ")}
                    }
                    if(client.canReadReview(result.summary)){
                        OutlinedButton(onClick={run{
                            val review=client.review(result.summary)
                            if(isCurrentOwner()&&detail?.summary==result.summary)taskReview=review
                        }},enabled=!busy){Text("ОПЫТ И РЕФЛЕКСИЯ")}
                        taskReview?.let{review->
                            Text("Ревизия опыта: ${review.sourceRevision}")
                            Text(when(review.assessment){"verified"->"Результат подтверждён"
                                "discrepancy"->"Обнаружено расхождение";else->"Недостаточно свидетельств"})
                            review.checks.forEach{check->
                                Text("Критерий ${check.criterionIndex+1} · "+safe(check.check)+": "+
                                    when(check.assessment){"satisfied"->"подтверждён";"mismatch"->"расхождение";else->"не наблюдался"})
                            }
                            val reflection=review.reflection
                            when{
                                reflection==null->Text("Рефлексия ещё не зарегистрирована.")
                                reflection.status=="cancelled"->Text("Рефлексия отменена.")
                                else->reflection.findings.forEach{finding->Text(when(finding){
                                    "verified_outcome"->"Итог проверен по свидетельствам"
                                    "criterion_mismatch"->"Критерий не совпал с наблюдением"
                                    "missing_verification"->"Не хватает проверки результата"
                                    else->"Причина не установлена"
                                })}
                            }
                        }
                    }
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
            if(showCreate && isCurrentOwner()) AlertDialog(
                onDismissRequest={if(!busy)showCreate=false},
                title={Text("Новая задача A0")},
                text={Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(8.dp)){
                    Text("Только план. Core может использовать настроенную модель для планирования; инструменты и разрешения не выдаются.")
                    pendingDraft?.let{Text("Исход отправки не подтверждён. Повторится тот же запрос с прежним ключом.")}
                    OutlinedTextField(objective,{if(it.length<=2048)objective=it},label={Text("Цель")},
                        enabled=!busy&&pendingDraft==null,maxLines=4,modifier=Modifier.fillMaxWidth())
                    OutlinedTextField(deliverable,{if(it.length<=512)deliverable=it},label={Text("Ожидаемый результат")},
                        enabled=!busy&&pendingDraft==null,maxLines=3,modifier=Modifier.fillMaxWidth())
                    OutlinedTextField(acceptance,{if(it.length<=512)acceptance=it},label={Text("Критерий готовности плана")},
                        enabled=!busy&&pendingDraft==null,maxLines=3,modifier=Modifier.fillMaxWidth())
                }},
                dismissButton={TextButton(onClick={showCreate=false},enabled=!busy){Text("НАЗАД")}},
                confirmButton={Button(onClick={
                    run send@{
                        val draft=pendingDraft ?: kotlin.run {
                            val provisional=LilaPlanOnlyDraft(objective.trim(),deliverable.trim(),acceptance.trim(),conversationId,UUID.randomUUID().toString())
                            val key=fingerprint(provisional)
                            val retained=attempts.getString(key,null)
                            val exact=if(retained==null)provisional else provisional.copy(requestKey=retained)
                            if(retained==null&&!attempts.edit().putString(key,exact.requestKey).commit()){
                                status="Не удалось безопасно сохранить ключ запроса; ничего не отправлено.";return@send
                            }
                            exact
                        }
                        pendingDraft=draft
                        val created=client.createPlanOnly(draft,confirmed=true)
                        if(isCurrentOwner()){
                            attempts.edit().remove(fingerprint(draft)).commit()
                            pendingDraft=null;objective="";deliverable="";acceptance="";showCreate=false
                            detail=created;clearEvents();tasks=(listOf(created.summary)+tasks).distinctBy{it.id}
                            status="Core подтвердил создание задачи ${created.summary.revision}. Режим A0."
                        }
                    }
                },enabled=!busy&&(pendingDraft!=null||(objective.isNotBlank()&&deliverable.isNotBlank()&&acceptance.isNotBlank()))){
                    Text(if(pendingDraft==null)"СОЗДАТЬ ПЛАН" else "ПОВТОРИТЬ ИСХОДНЫЙ")
                }})
            val options=a1Options
            if(showA1&&options!=null&&isCurrentOwner()){
                val editable=!busy&&pendingA1==null
                val mode=options.autonomy
                val projectCheck=check in setOf("project_build","project_tests")
                val gitCheck=check=="git_head"||projectCheck
                AlertDialog(onDismissRequest={if(!busy)showA1=false},
                    title={Text("Новая задача $mode")},
                    text={Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(8.dp)){
                        if(mode=="A1")Text("A1: только проверки чтением. Core может использовать настроенную модель для плана; исполнение требует отдельного решения владельца.")
                        else{
                            Text("A2: Core может предложить создание файла, проверку Python или изолированную сборку/тесты, если они настроены. Это только план, не разрешение на выполнение.")
                            Row(verticalAlignment=androidx.compose.ui.Alignment.CenterVertically){
                                Checkbox(checked=a2Acknowledged,onCheckedChange={a2Acknowledged=it},enabled=editable)
                                Text("Понимаю, что A2 может предложить действия с рабочей областью. Одобрю отдельно после просмотра.")
                            }
                        }
                        if(pendingA1!=null)Text("Исход отправки не подтверждён. Повторится тот же запрос с прежним ключом.")
                        a1Error?.let{Text(it,color=MaterialTheme.colorScheme.error)}
                        OutlinedTextField(a1Objective,{if(it.length<=2048)a1Objective=it},label={Text("Цель")},enabled=editable,maxLines=4)
                        OutlinedTextField(a1Deliverable,{if(it.length<=512)a1Deliverable=it},label={Text("Ожидаемый результат")},enabled=editable,maxLines=3)
                        OutlinedTextField(a1Acceptance,{if(it.length<=512)a1Acceptance=it},label={Text("Критерий результата")},enabled=editable,maxLines=3)
                        Text("Область из списка Core")
                        var wsOpen by remember{mutableStateOf(false)}
                        Box{
                            OutlinedButton(onClick={wsOpen=true},enabled=editable&&options.workspaces.isNotEmpty()){Text(workspace.ifBlank{"Нет доступных областей"})}
                            DropdownMenu(expanded=wsOpen,onDismissRequest={wsOpen=false}){
                                options.workspaces.forEach{item->DropdownMenuItem(text={Text(item)},onClick={workspace=item;wsOpen=false})}
                            }
                        }
                        Text("Проверка результата")
                        var checkOpen by remember{mutableStateOf(false)}
                        Box{
                            OutlinedButton(onClick={checkOpen=true},enabled=editable&&options.checks.isNotEmpty()){Text(check.ifBlank{"Нет доступных проверок"})}
                            DropdownMenu(expanded=checkOpen,onDismissRequest={checkOpen=false}){
                                options.checks.forEach{item->DropdownMenuItem(text={Text(item)},onClick={check=item;expected="";checkOpen=false})}
                            }
                        }
                        OutlinedTextField(path,{if(it.length<=240)path=it},label={Text("Относительный путь ( . = корень )")},enabled=editable,singleLine=true)
                        if(check=="sha256"||gitCheck)OutlinedTextField(expected,{if(it.length<=64)expected=it},
                            label={Text(if(check=="sha256")"Ожидаемый SHA-256 (необязательно)" else if(projectCheck)"Точный Git commit" else "Ожидаемый Git commit (необязательно)")},
                            enabled=editable,singleLine=true)
                        extraCriteria.forEachIndexed{index,row->
                            key(row.id){
                                fun update(next:CriterionEditor){extraCriteria=extraCriteria.map{if(it.id==next.id)next else it}}
                                HorizontalDivider()
                                Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween){
                                    Text("Доп. критерий ${index+2}",style=MaterialTheme.typography.titleSmall)
                                    TextButton(onClick={extraCriteria=extraCriteria.filterNot{it.id==row.id}},enabled=editable){Text("УБРАТЬ")}
                                }
                                OutlinedTextField(row.acceptance,{if(it.length<=512)update(row.copy(acceptance=it))},
                                    label={Text("Критерий результата")},enabled=editable,maxLines=2)
                                var open by remember{mutableStateOf(false)}
                                Box{
                                    OutlinedButton(onClick={open=true},enabled=editable&&options.checks.isNotEmpty()){
                                        Text(row.check.ifBlank{"Выбрать проверку"})
                                    }
                                    DropdownMenu(expanded=open,onDismissRequest={open=false}){
                                        options.checks.forEach{item->DropdownMenuItem(text={Text(item)},onClick={update(row.copy(check=item,expected=""));open=false})}
                                    }
                                }
                                OutlinedTextField(row.path,{if(it.length<=240)update(row.copy(path=it))},
                                    label={Text("Относительный путь")},enabled=editable,singleLine=true)
                                if(row.check in setOf("sha256","git_head","project_build","project_tests"))
                                    OutlinedTextField(row.expected,{if(it.length<=64)update(row.copy(expected=it))},
                                        label={Text(if(row.check=="sha256")"Ожидаемый SHA-256" else "Ожидаемый Git commit")},enabled=editable,singleLine=true)
                            }
                        }
                        TextButton(onClick={extraCriteria=extraCriteria+CriterionEditor(check=options.checks.firstOrNull().orEmpty())},
                            enabled=editable&&extraCriteria.size<7&&options.checks.isNotEmpty()){Text("ДОБАВИТЬ КРИТЕРИЙ (${extraCriteria.size+1}/8)")}
                        Row(verticalAlignment=androidx.compose.ui.Alignment.CenterVertically){
                            Checkbox(checked=rememberOutcome,onCheckedChange={rememberOutcome=it},enabled=editable)
                            Text("Сохранить в памяти Core только проверенный итог. Core запишет краткое свидетельство выполненных шагов; неудачу как факт не сохранит.")
                        }
                    }},
                    dismissButton={TextButton(onClick={showA1=false},enabled=!busy){Text("НАЗАД")}},
                    confirmButton={Button(onClick={
                        run send@{
                            val draft=pendingA1 ?: kotlin.run{
                                val provisional=LilaExecutableDraft(a1Objective.trim(),a1Deliverable.trim(),a1Acceptance.trim(),conversationId,
                                    workspace,path.trim(),check,expected.trim().takeIf{it.isNotEmpty()&&check=="sha256"},
                                    expected.trim().takeIf{it.isNotEmpty()&&gitCheck},UUID.randomUUID().toString(),mode,rememberOutcome,extraCriteria.map{it.criterion()})
                                if(!client.validExecutableDraft(provisional,options)){
                                    a1Error="Проверь все критерии, относительные пути и отпечатки. Повтор одинаковой проверки и разные Git commit проекта не разрешены. Запрос не отправлен.";return@send
                                }
                                a1Error=null
                                val key=fingerprintA1(provisional)
                                val retained=attempts.getString(key,null)
                                val exact=if(retained==null)provisional else provisional.copy(requestKey=retained)
                                if(retained==null&&!attempts.edit().putString(key,exact.requestKey).commit()){
                                    a1Error="Не удалось безопасно сохранить ключ запроса; ничего не отправлено.";return@send
                                }
                                exact
                            }
                            pendingA1=draft
                            val created=client.createExecutable(draft,options,confirmed=true)
                            if(isCurrentOwner()){
                                attempts.edit().remove(fingerprintA1(draft)).commit()
                                pendingA1=null;showA1=false;a1Error=null;rememberOutcome=false;extraCriteria=emptyList();a1Objective="";a1Deliverable="";a1Acceptance="";path=".";expected=""
                                detail=created;clearEvents();tasks=(listOf(created.summary)+tasks).distinctBy{it.id}
                                status="Core подтвердил задачу $mode. Открой актуальный план для отдельного решения."
                            }
                        }
                    },enabled=!busy&&(pendingA1!=null||(a1Objective.isNotBlank()&&a1Deliverable.isNotBlank()&&a1Acceptance.isNotBlank()&&
                        workspace in options.workspaces&&check in options.checks&&path.isNotBlank()&&(mode=="A1"||a2Acknowledged)))){
                        Text(if(pendingA1==null)"СОЗДАТЬ ПЛАН $mode (НЕ ЗАПУСКАТЬ)" else "ПОВТОРИТЬ ИСХОДНЫЙ")
                    }})
            }
            val reviewed=reviewedPlan
            fun submitReviewDecision(decision:String){
                if(reviewed!=null&&reviewChecked&&isCurrentOwner()){
                    reviewedPlan=null;reviewChecked=false
                    run{
                        approvalUnknown=approvalUnknown+reviewed.task.id
                        val accepted=if(decision=="approve")client.approveReviewedPlan(reviewed,confirmed=true)
                            else client.reviewPlanDecision(reviewed,decision,confirmed=true)
                        if(isCurrentOwner()){
                            approvalUnknown=approvalUnknown-reviewed.task.id
                            detail=accepted;clearEvents();tasks=tasks.map{if(it.id==accepted.summary.id)accepted.summary else it}
                            status=when(accepted.summary.state){
                                "outcome_unknown"->"Core не установил исход уже начатого действия. Не считать его отменённым."
                                "awaiting_approval"->"Разрешение отозвано. Для продолжения потребуется новое решение."
                                "cancelled"->"План отклонён, задача отменена."
                                else->"Core подтвердил постановку одобренного плана в очередь. Результат ещё не проверен."
                            }
                        }
                    }
                }
            }
            if(reviewed!=null&&isCurrentOwner())AlertDialog(onDismissRequest={if(!busy){reviewedPlan=null;reviewChecked=false}},
                title={Text("Полный план Core · ${reviewed.task.autonomy}")},
                text={Column(Modifier.heightIn(max=450.dp).verticalScroll(rememberScrollState()),
                    verticalArrangement=Arrangement.spacedBy(8.dp)){
                    Text("Точная ревизия задачи: ${reviewed.task.revision}; плана: ${reviewed.planRevision}")
                    Text("Рабочая область: "+safe(reviewed.workspace))
                    Text("Отпечаток: "+reviewed.digest)
                    reviewed.projectImage?.let{Text("Изолированный образ: "+safe(it))}
                    Text(if(client.canReviewExecutablePlan(reviewed.task))"Core проверит собственную политику. Одобрение разрешит только перечисленные шаги на 120 секунд."
                        else "Можно отозвать разрешение. Если действие уже произошло, Core может отметить исход как неопределённый.")
                    if(reviewed.touchesWorkspace)Text("В плане есть создание файла в разрешённой области.",color=MaterialTheme.colorScheme.error)
                    reviewed.steps.forEach{Text(safe(it))}
                    fun displayExact(text:String)=buildString{
                        text.forEach{if(it!='\n'&&(it.isISOControl()||it.category==CharCategory.FORMAT))append("\\u"+it.code.toString(16).padStart(4,'0'))else append(it)}
                    }
                    Text("Полная цель и критерии",style=MaterialTheme.typography.titleSmall)
                    Text(displayExact(reviewed.goalJson),style=MaterialTheme.typography.bodySmall)
                    Text("Полный план",style=MaterialTheme.typography.titleSmall)
                    Text(displayExact(reviewed.planJson),style=MaterialTheme.typography.bodySmall)
                    Row{
                        Checkbox(checked=reviewChecked,onCheckedChange={reviewChecked=it},enabled=!busy)
                        Text("Я просмотрел точный план, область и критерии.")
                    }
                }},
                dismissButton={Column{
                    TextButton(onClick={reviewedPlan=null;reviewChecked=false},enabled=!busy){Text("НАЗАД")}
                    if(client.canReviewExecutablePlan(reviewed.task))TextButton(onClick={submitReviewDecision("reject")},enabled=reviewChecked&&!busy){Text("ОТКЛОНИТЬ ПЛАН")}
                }},
                confirmButton={Button(onClick={submitReviewDecision(if(client.canReviewExecutablePlan(reviewed.task))"approve" else "revoke")},
                    enabled=reviewChecked&&!busy){Text(if(client.canReviewExecutablePlan(reviewed.task))"ОДОБРИТЬ НА 120 С" else "ОТОЗВАТЬ РАЗРЕШЕНИЕ")}})
            controlRequested?.let{(task,action)->
                if(isCurrentOwner())AlertDialog(onDismissRequest={if(!busy)controlRequested=null},
                    title={Text(when(action){"pause"->"Приостановить задачу?";"replan"->"Пересоставить план?";else->"Возобновить задачу?"})},
                    text={Text(safe(task.summary.objective)+"\nРевизия ${task.summary.revision} · "+
                        when(action){
                            "pause"->"Уже начатое действие может иметь неизвестный исход."
                            "replan"->"Core проверит, что повторное планирование допустимо, и при необходимости обратится к модели. Старое разрешение не сохраняется; новый план потребуется отдельно одобрить."
                            else->"Core проверит действующее разрешение; новое автоматически не выдаётся."
                        })},
                    dismissButton={TextButton(onClick={controlRequested=null},enabled=!busy){Text("НАЗАД")}},
                    confirmButton={Button(onClick={
                        controlRequested=null
                        run{
                            approvalUnknown=approvalUnknown+task.summary.id
                            val updated=if(action=="replan")client.replan(task,true)else client.control(task,action,true)
                            if(isCurrentOwner()){
                                approvalUnknown=approvalUnknown-task.summary.id
                                detail=updated;clearEvents();tasks=tasks.map{if(it.id==updated.summary.id)updated.summary else it}
                                status=when(updated.summary.state){"outcome_unknown"->"Исход не установлен; выполнение не считать завершённым."
                                    "paused"->"Core подтвердил паузу."
                                    "planning"->"Core подтвердил перепланирование; исполнение не разрешено."
                                    "awaiting_approval"->"Для продолжения потребуется новое разрешение."
                                    else->"Core подтвердил возврат в очередь."}
                            }
                        }
                    },enabled=!busy){Text("ПОДТВЕРДИТЬ")}})
            }
            val requested=cancelRequested
            if(requested!=null) AlertDialog(onDismissRequest={cancelRequested=null},
                title={Text("Отменить задачу?")},
                text={Text("Core проверит актуальную ревизию. Если действие уже произошло, исход может остаться неопределённым.")},
                dismissButton={TextButton(onClick={cancelRequested=null}){Text("НАЗАД")}},
                confirmButton={Button(onClick={
                    cancelRequested=null
                    run{
                        val fresh=client.detail(requested.id)
                        if(!isCurrentOwner())return@run
                        if(fresh.summary!=requested||!client.canCancel(fresh.summary)){
                            detail=fresh;status="Задача изменилась. Проверь актуальное состояние."
                            return@run
                        }
                        cancelUnconfirmed=cancelUnconfirmed+requested.id
                        val cancelled=client.cancel(fresh.summary,confirmed=true)
                        if(isCurrentOwner()){
                            cancelUnconfirmed=cancelUnconfirmed-requested.id
                            detail=cancelled;clearEvents();tasks=tasks.map{if(it.id==requested.id)cancelled.summary else it}
                            status=if(cancelled.summary.state=="cancelled")"Core подтвердил отмену."
                                   else "Исход действия не установлен; не считаю задачу отменённой или выполненной."
                        }
                    }
                },enabled=!busy){Text("ПОДТВЕРДИТЬ ОТМЕНУ")}})
        }
    }
}
