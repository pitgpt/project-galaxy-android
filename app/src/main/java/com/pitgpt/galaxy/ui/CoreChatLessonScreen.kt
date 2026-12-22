package com.pitgpt.galaxy.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.pitgpt.galaxy.core.model.ConversationMessage
import com.pitgpt.galaxy.data.remote.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

@Composable
internal fun CoreChatLessonScreen(client:LilaChatLessonClient,conversationId:String,
    messages:List<ConversationMessage>,isCurrentOwner:()->Boolean,onBack:()->Unit,onAttach:(LilaChatLesson)->Unit){
    val coroutine=rememberCoroutineScope()
    var scope by remember{mutableStateOf("")}
    var format by remember{mutableStateOf("single_line")}
    var answer by remember{mutableStateOf<ConversationMessage?>(null)}
    var correction by remember{mutableStateOf<ConversationMessage?>(null)}
    var lesson by remember{mutableStateOf<LilaChatLesson?>(null)}
    var pending by remember{mutableStateOf(false)}
    var status by remember{mutableStateOf("Выбери узкую область и подтверждённое исправление.")}
    var choiceDialog by remember{mutableStateOf<String?>(null)}
    var confirmAction by remember{mutableStateOf<String?>(null)}
    val answers=messages.filter{committedAssistantSequence(it)!=null}
    val corrections=answer?.let{a->messages.filter{committedCorrectionSequence(a,it)!=null}}.orEmpty()
    val validScope=Regex("[a-zA-Z0-9._-]{1,96}").matches(scope)
    fun run(action:suspend ()->LilaChatLesson){
        if(pending||!isCurrentOwner())return
        pending=true
        coroutine.launch{
            try{val result=action();if(isCurrentOwner()){lesson=result;status="Core подтвердил ревизию ${result.revision}."}}
            catch(cancelled:CancellationException){throw cancelled}
            catch(error:GalaxyApiException){if(isCurrentOwner()){lesson=null;status=if(error.httpStatus==404)"Урок или источник не найден." else "Core не подтвердил действие. Сначала обнови урок."}}
            finally{pending=false}
        }
    }
    Surface(Modifier.fillMaxSize()){
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),verticalArrangement=Arrangement.spacedBy(8.dp)){
            TextButton(onClick=onBack,enabled=!pending){Text("‹ НАЗАД")}
            Text("УРОКИ ИЗ ИСПРАВЛЕНИЙ",style=MaterialTheme.typography.titleLarge)
            Text("Узкая подсказка о формате ответа. Передаётся только допустимому локальному контексту Core. Не изменяет личность, правила или веса модели.")
            OutlinedTextField(scope,{if(it.length<=96){scope=it;lesson=null}},label={Text("Название области (латиница)")},enabled=!pending,modifier=Modifier.fillMaxWidth())
            Row(horizontalArrangement=Arrangement.spacedBy(8.dp)){
                FilterChip(selected=format=="single_line",onClick={format="single_line"},label={Text("Одна строка")},enabled=!pending)
                FilterChip(selected=format=="bullet_list",onClick={format="bullet_list"},label={Text("Список")},enabled=!pending)
            }
            TextButton(onClick={choiceDialog="answer"},enabled=!pending&&answers.isNotEmpty()){
                Text(answer?.let{"Ответ: "+it.content.take(90)} ?: "ВЫБРАТЬ СОХРАНЁННЫЙ ОТВЕТ")
            }
            TextButton(onClick={choiceDialog="correction"},enabled=!pending&&corrections.isNotEmpty()){
                Text(correction?.let{"Исправление: "+it.content.take(90)} ?: "ВЫБРАТЬ ПОСЛЕДУЮЩЕЕ ИСПРАВЛЕНИЕ")
            }
            if(answer?.let{lessonFormatMatches(it.content,format)}==true)Text("Ответ уже соблюдает выбранный формат; выбери пример расхождения.")
            Row(horizontalArrangement=Arrangement.spacedBy(8.dp)){
                OutlinedButton(onClick={run{client.read(scope)}},enabled=validScope&&!pending){Text("ОТКРЫТЬ УРОК")}
                Button(onClick={confirmAction="propose"},enabled=validScope&&!pending&&answer?.let{!lessonFormatMatches(it.content,format)}==true&&correction in corrections){Text("ПРЕДЛОЖИТЬ")}
            }
            Text(status)
            if(pending)LinearProgressIndicator(Modifier.fillMaxWidth())
            val current=lesson
            if(current!=null&&current.scope==scope&&isCurrentOwner()){
                HorizontalDivider()
                Text("Ревизия ${current.revision} · "+when(current.status){
                    "candidate"->"кандидат";"validated"->"подтверждён";"disputed"->"есть противоречие";else->"отозван"})
                Text("Источников: ${current.evidence.size}")
                current.evidence.forEach{Text("• "+(if(it.format=="single_line")"одна строка" else "список")+" · "+it.experienceId.take(12))}
                current.approvedFormat?.let{Text("Подтверждённый формат: "+if(it=="single_line")"одна строка" else "список")}
                if(current.status in setOf("candidate","disputed"))Button(onClick={confirmAction="confirm"},
                    enabled=!pending&&current.evidence.any{it.format==format}){Text("ПОДТВЕРДИТЬ ФОРМАТ")}
                if(current.status=="validated")Button(onClick={if(isCurrentOwner())onAttach(current)},enabled=!pending){
                    Text("В СЛЕДУЮЩЕЕ СООБЩЕНИЕ")
                }
                if(current.status!="deactivated")OutlinedButton(onClick={confirmAction="revoke"},enabled=!pending){Text("ОТОЗВАТЬ УРОК")}
            }
            val choosing=choiceDialog
            if(choosing!=null&&isCurrentOwner())AlertDialog(onDismissRequest={choiceDialog=null},title={Text("Выбери сообщение")},
                text={Column(Modifier.heightIn(max=300.dp).verticalScroll(rememberScrollState())){
                    (if(choosing=="answer")answers else corrections).forEach{item->
                        TextButton(onClick={if(choosing=="answer"){answer=item;correction=null}else correction=item;choiceDialog=null}){
                            Text(item.id.removePrefix("core-")+" · "+item.content.take(300))
                        }
                    }
                }},confirmButton={TextButton(onClick={choiceDialog=null}){Text("ЗАКРЫТЬ")}})
            val action=confirmAction
            if(action!=null&&isCurrentOwner())AlertDialog(onDismissRequest={confirmAction=null},
                title={Text(when(action){"propose"->"Сохранить кандидата?";"confirm"->"Подтвердить точный формат?";else->"Отозвать урок?"})},
                text={Text("Область: $scope · "+(current?.let{"ревизия ${it.revision} · "} ?: "")+
                    if(action=="revoke")"Урок больше не будет применяться." else if(format=="single_line")"Одна строка" else "Маркированный список")},
                dismissButton={TextButton(onClick={confirmAction=null}){Text("НАЗАД")}},
                confirmButton={Button(onClick={
                    confirmAction=null
                    when(action){
                        "propose"->{val a=answer;val c=correction;if(a!=null&&c!=null)run{client.propose(scope,format,conversationId,a,c,true)}}
                        "confirm"->{if(current!=null)run{client.confirm(current,format,true)}}
                        "revoke"->{if(current!=null)run{client.deactivate(current,true)}}
                    }
                },enabled=!pending){Text("ПОДТВЕРДИТЬ")}})
        }
    }
}
