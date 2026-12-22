package com.pitgpt.galaxy.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.pitgpt.galaxy.data.auth.LocalCoreAuth
import com.pitgpt.galaxy.data.remote.GalaxyAccessTokenProvider
import com.pitgpt.galaxy.data.remote.GalaxyApiException
import com.pitgpt.galaxy.data.remote.HttpLilaProviderCatalog
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

/** Explicit separate Preview: only the authenticated Core chat, not unscoped legacy local conversations. */
@Composable
internal fun LocalCoreAuthGate(auth:LocalCoreAuth) {
    val principal by auth.principal.collectAsState()
    var token by remember { mutableStateOf("") }
    var rememberToken by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(true) }
    var error by remember { mutableStateOf<String?>(null) }
    val scope=rememberCoroutineScope()
    LaunchedEffect(auth) {
        try{auth.restore()}
        catch(cancelled:CancellationException){throw cancelled}
        catch(_:Exception){error="Не удалось подтвердить сохранённый локальный вход. Введи токен снова."}
        finally{busy=false}
    }
    val owner=principal
    if(owner!=null) {
        key(owner.ownerId) {
            var screen by remember { mutableStateOf("home") }
            val tokenProvider=remember(auth,owner.ownerId){GalaxyAccessTokenProvider{auth.accessTokenFor(owner.ownerId)}}
            val catalog=remember(tokenProvider){HttpLilaProviderCatalog(auth.trustedOrigin,tokenProvider)}
            val conversationId=coreConversationId(owner.ownerId,"galaxy.default")
            when(screen) {
                "chat" -> CoreTextConversation("Лила","galaxy.default",owner.ownerId,tokenProvider,
                    isCurrentOwner={auth.principal.value?.ownerId==owner.ownerId},onBack={screen="home"})
                "providers" -> {
                    var verified by remember{mutableStateOf(false)}
                    var verifyError by remember{mutableStateOf<String?>(null)}
                    var retry by remember{mutableStateOf(0)}
                    LaunchedEffect(catalog,retry) {
                        verified=false;verifyError=null
                        try{catalog.verifyClientSession(owner.ownerId,"galaxy.default",conversationId);verified=true}
                        catch(cancelled:CancellationException){throw cancelled}
                        catch(_:Exception){verifyError="Core не подтвердил учётную запись."}
                    }
                    if(verified) LilaProviderSettingsScreen(catalog,conversationId,onBack={screen="home"},onModelSelected={})
                    else Column(Modifier.fillMaxSize().padding(24.dp),verticalArrangement=Arrangement.spacedBy(12.dp)){
                        Text(verifyError?:"Сверяю учётную запись Core…")
                        if(verifyError!=null) Button(onClick={retry++}){Text("Повторить")}
                        TextButton(onClick={screen="home"}){Text("Назад")}
                    }
                }
                else -> Column(Modifier.fillMaxSize().padding(24.dp),verticalArrangement=Arrangement.spacedBy(12.dp)){
                    Text("Galaxy Local Core Preview",style=MaterialTheme.typography.headlineSmall)
                    Text("Core: ${auth.trustedOrigin}")
                    Text("Владелец: ${owner.ownerId}")
                    Text("История принадлежит тому же Core. Локальная неподтверждённая переписка не используется.")
                    Button(onClick={screen="chat"},modifier=Modifier.fillMaxWidth()){Text("ДИАЛОГ С LILA CORE")}
                    Button(onClick={screen="providers"},modifier=Modifier.fillMaxWidth()){Text("ПРОВАЙДЕРЫ И МОДЕЛИ")}
                    TextButton(onClick={scope.launch{
                        try{auth.signOut();token="";error=null}
                        catch(_:Exception){error="Локальный вход закрыт, но удалить сохранённый токен не удалось."}
                    }}){Text("ВЫЙТИ")}
                }
            }
        }
        return
    }
    Column(Modifier.fillMaxSize().padding(24.dp),verticalArrangement=Arrangement.spacedBy(12.dp)) {
        Text("Вход в локальный Lila Core",style=MaterialTheme.typography.headlineSmall)
        Text("Токен будет отправлен только на заранее настроенный HTTPS-адрес: ${auth.trustedOrigin}")
        Text("Это отдельный Preview. Supabase для входа не требуется.")
        if(!auth.isConfigured) Text("В этой сборке тестовый адрес. Для входа нужна сборка с доверенным HTTPS Core.",color=MaterialTheme.colorScheme.error)
        if(busy) CircularProgressIndicator()
        OutlinedTextField(token,{if(it.length<=128)token=it},label={Text("Локальный токен Core")},
            singleLine=true,visualTransformation=PasswordVisualTransformation(),
            keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Password),
            enabled=auth.isConfigured && !busy,modifier=Modifier.fillMaxWidth())
        Row(verticalAlignment=Alignment.CenterVertically){
            Checkbox(rememberToken,{rememberToken=it},enabled=auth.isConfigured && !busy)
            Text("Сохранить на этом устройстве (Android Keystore)")
        }
        Button(enabled=auth.isConfigured && !busy && token.isNotBlank(),onClick={
            busy=true;error=null
            val candidate=token;token=""
            scope.launch {
                try{auth.signIn(candidate,rememberToken)}
                catch(cancelled:CancellationException){throw cancelled}
                catch(_:Exception){error="Вход не подтверждён. Проверь токен и доступность Core."}
                finally{busy=false}
            }
        },modifier=Modifier.fillMaxWidth()){Text("ВОЙТИ В CORE")}
        error?.let{Text(it,color=MaterialTheme.colorScheme.error)}
    }
}
