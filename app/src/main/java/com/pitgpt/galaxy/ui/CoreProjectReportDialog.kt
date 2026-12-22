package com.pitgpt.galaxy.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.unit.dp
import com.pitgpt.galaxy.data.remote.GalaxyApiException
import com.pitgpt.galaxy.data.remote.LilaProjectReport
import com.pitgpt.galaxy.data.remote.LilaProjectReportClient
import com.pitgpt.galaxy.data.remote.isCoreReportReviewId
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

@Composable
internal fun CoreProjectReportDialog(
    client:LilaProjectReportClient,
    isCurrent:()->Boolean,
    onAttach:(LilaProjectReport)->Unit,
    onDismiss:()->Unit,
    taskEvidence:com.pitgpt.galaxy.data.remote.LilaTaskReportEvidence?=null,
    createFromTask:(suspend ()->LilaProjectReport)?=null,
) {
    val scope=rememberCoroutineScope()
    val current by rememberUpdatedState(isCurrent)
    var input by remember{mutableStateOf("")}
    var review by remember{mutableStateOf<LilaProjectReport?>(null)}
    var error by remember{mutableStateOf<String?>(null)}
    var loading by remember{mutableStateOf(false)}
    var createAttempted by remember{mutableStateOf(false)}
    val exact=review?.takeIf{it.id==input.trim()}
    AlertDialog(
        onDismissRequest=onDismiss,
        title={Text("Проверка проекта из Core")},
        text={
            Column(verticalArrangement=Arrangement.spacedBy(8.dp)){
                if(taskEvidence!=null && createFromTask!=null){
                    Text("Завершённая задача · ревизия ${taskEvidence.revision} · ${taskEvidence.workspace}")
                    Text("Коммит: ${taskEvidence.commit}")
                    Text("Core сохранит проверку имеющегося результата. Тесты не запускаются.")
                    TextButton(onClick={
                        if(current() && !loading && !createAttempted && review==null){
                            loading=true
                            createAttempted=true
                            error=null
                            scope.launch{
                                try{
                                    val found=createFromTask()
                                    if(current()){input=found.id;review=found}
                                }catch(cancelled:CancellationException){throw cancelled}
                                catch(_:Exception){if(current())error="Core не подтвердил исходную ревизию. Обнови задачу перед повтором."}
                                finally{loading=false}
                            }
                        }
                    },enabled=!loading&&!createAttempted&&review==null){Text("СОХРАНИТЬ ПРОВЕРКУ")}
                }else Text("Скопируй ID из окна проверки проекта в Desktop.")
                OutlinedTextField(
                    value=input,
                    onValueChange={input=it.take(80);review=null;error=null},
                    enabled=!loading,
                    label={Text("ID проверки")},
                    singleLine=true,
                )
                TextButton(onClick={
                    val id=input.trim()
                    if(current() && isCoreReportReviewId(id) && !loading){
                        loading=true
                        error=null
                        review=null
                        scope.launch{
                            try{
                                val found=client.read(id)
                                if(current() && input.trim()==id) review=found
                            }catch(cancelled:CancellationException){throw cancelled}
                            catch(failure:GalaxyApiException){
                                if(current()) error=if(failure.httpStatus==404) "Эта проверка не найдена в твоём Core."
                                    else "Core не подтвердил проверку. Ничего не прикреплено."
                            }catch(_:Exception){
                                if(current())error="Не удалось загрузить проверку. Ничего не прикреплено."
                            }finally{loading=false}
                        }
                    }
                },enabled=!loading && isCoreReportReviewId(input.trim())){Text(if(loading)"ЧИТАЮ CORE…" else "ПОСМОТРЕТЬ")}
                error?.let{Text(it)}
                exact?.let{
                    Text("Проект: ${it.workspace}")
                    Text("Нужный коммит: ${it.requestedCommit}")
                    it.observedCommit?.let{commit->Text("Коммит отчёта: $commit")}
                    Text(it.assessmentLabel)
                    Text("При отправке сводка проверки может быть передана выбранной модели. История не меняется.")
                }
            }
        },
        confirmButton={TextButton(onClick={if(exact!=null&&current())onAttach(exact)},enabled=exact!=null&&!loading){Text("ПРИКРЕПИТЬ")}},
        dismissButton={TextButton(onClick=onDismiss){Text("ЗАКРЫТЬ")}},
    )
}
