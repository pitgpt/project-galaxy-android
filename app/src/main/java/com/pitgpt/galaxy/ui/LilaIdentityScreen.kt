package com.pitgpt.galaxy.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.pitgpt.galaxy.core.model.LilaIdentitySnapshot
import com.pitgpt.galaxy.core.repository.LilaIdentityRepository
import kotlinx.coroutines.CancellationException

private val IdentityNight = Color(0xFF080B18)
private val IdentityMuted = Color(0xFF9AA8C5)
private val IdentityIce = Color(0xFFB8D9FF)

/**
 * Read-only presentation of the identity owned by Lila Core.
 *
 * A failed authenticated read is visible and retryable; this screen never
 * substitutes a local CharacterProfile or a bundled persona.
 */
@Composable
internal fun LilaIdentityScreen(
    repository: LilaIdentityRepository,
    onBack: () -> Unit
) {
    var identity by remember(repository) { mutableStateOf<LilaIdentitySnapshot?>(null) }
    var isLoading by remember(repository) { mutableStateOf(true) }
    var error by remember(repository) { mutableStateOf<String?>(null) }
    var retryKey by remember { mutableStateOf(0) }

    LaunchedEffect(repository, retryKey) {
        isLoading = true
        identity = null
        error = null
        try {
            identity = repository.getPrimaryIdentity()
        } catch (cancellation: CancellationException) {
            throw cancellation
        } catch (_: Exception) {
            error = "Не удалось получить каноническую личность из Lila Core. Проверь авторизацию и подключение."
        } finally {
            isLoading = false
        }
    }

    Box(
        Modifier.fillMaxSize().background(
            Brush.verticalGradient(listOf(Color(0xFF111A35), IdentityNight, Color(0xFF100D25)))
        )
    ) {
        Column(
            Modifier.fillMaxSize().padding(horizontal = 18.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(Modifier.fillMaxWidth()) {
                TextButton(onClick = onBack) { Text("‹  НАЗАД", color = IdentityIce) }
                Spacer(Modifier.weight(1f))
                Text(
                    "ЛИЧНОСТЬ ЛИЛЫ",
                    color = Color.White,
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 1.sp
                )
            }

            when {
                isLoading -> Text("ЗАГРУЗКА ИЗ LILA CORE…", color = IdentityMuted, fontSize = 12.sp)
                error != null -> {
                    Text(
                        error.orEmpty(),
                        modifier = Modifier.testTag("lila-identity-error"),
                        color = Color(0xFFFF9B9B),
                        fontSize = 13.sp
                    )
                    Button(
                        onClick = { retryKey += 1 },
                        modifier = Modifier.fillMaxWidth().height(48.dp)
                            .testTag("lila-identity-retry"),
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF6578D8)),
                        shape = RoundedCornerShape(16.dp)
                    ) {
                        Text("ПОВТОРИТЬ", fontWeight = FontWeight.Bold)
                    }
                }
                identity != null -> {
                    val snapshot = requireNotNull(identity)
                    LazyColumn(
                        modifier = Modifier.weight(1f),
                        verticalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        item {
                            Column(
                                Modifier.fillMaxWidth()
                                    .clip(RoundedCornerShape(20.dp))
                                    .background(Color(0xAA18213B))
                                    .padding(18.dp),
                                verticalArrangement = Arrangement.spacedBy(10.dp)
                            ) {
                                Text(
                                    "ЕДИНАЯ КАНОНИЧЕСКАЯ ЛИЧНОСТЬ",
                                    color = IdentityIce,
                                    fontSize = 10.sp,
                                    fontWeight = FontWeight.Bold,
                                    letterSpacing = 1.sp
                                )
                                Text(
                                    snapshot.displayName,
                                    modifier = Modifier.testTag("lila-identity-name"),
                                    color = Color.White,
                                    fontSize = 30.sp,
                                    fontWeight = FontWeight.Light
                                )
                                Text(snapshot.persona, color = Color.White, fontSize = 14.sp, lineHeight = 21.sp)
                                Text("Agent ID: ${snapshot.agentId}", color = IdentityMuted, fontSize = 11.sp)
                                Text(
                                    "Ревизия: ${snapshot.identityRevision.take(12)}…",
                                    modifier = Modifier.testTag("lila-identity-revision"),
                                    color = IdentityMuted,
                                    fontSize = 10.sp
                                )
                                Text(
                                    "Эта идентичность принадлежит Lila Core. Локальные профили Galaxy не подменяют её.",
                                    color = IdentityMuted,
                                    fontSize = 11.sp,
                                    lineHeight = 16.sp
                                )
                            }
                        }
                        item {
                            Text(
                                "ПРИНЦИПЫ ОБЩЕНИЯ",
                                color = IdentityIce,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 1.sp
                            )
                        }
                        items(snapshot.communicationPrinciples) { principle ->
                            Text("•  $principle", color = Color.White, fontSize = 13.sp, lineHeight = 19.sp)
                        }
                        item {
                            Text(
                                "ГРАНИЦЫ БЕЗОПАСНОСТИ",
                                color = IdentityIce,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 1.sp
                            )
                        }
                        items(snapshot.safetyBoundaries) { boundary ->
                            Text("•  $boundary", color = Color.White, fontSize = 13.sp, lineHeight = 19.sp)
                        }
                    }
                }
                else -> Text(
                    "Каноническая личность не получена. Повтори запрос.",
                    color = Color(0xFFFF9B9B),
                    fontSize = 13.sp
                )
            }
        }
    }
}
