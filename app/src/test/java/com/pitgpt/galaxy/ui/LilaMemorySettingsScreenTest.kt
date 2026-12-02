package com.pitgpt.galaxy.ui

import com.pitgpt.galaxy.data.remote.LilaMemoryBackfillBatch
import com.pitgpt.galaxy.data.remote.LilaMemoryBackfillBatchState
import com.pitgpt.galaxy.data.remote.LilaMemoryBackfillState
import com.pitgpt.galaxy.data.remote.LilaMemoryBackfillStatus
import org.junit.Assert.assertEquals
import org.junit.Test

class LilaMemorySettingsScreenTest {
    @Test
    fun confirmedDeleteShowsSuccessOnlyWhenCoreDeletedTheMemory() {
        assertEquals("Воспоминание удалено.", lilaMemoryDeleteNotice(true))
    }

    @Test
    fun missingOrInaccessibleMemoryDoesNotShowFalseSuccess() {
        assertEquals(
            "Запись уже отсутствует или недоступна.",
            lilaMemoryDeleteNotice(false)
        )
    }

    @Test
    fun backfillStatesHaveExplicitUserFacingLabels() {
        assertEquals(
            "ЕЩЁ НЕ ЗАПУЩЕНО",
            lilaMemoryBackfillStatusLabel(
                LilaMemoryBackfillStatus(LilaMemoryBackfillState.NOT_STARTED, 0, 12, 0)
            )
        )
        assertEquals(
            "СЕЙЧАС ВЫПОЛНЯЕТСЯ",
            lilaMemoryBackfillStatusLabel(
                LilaMemoryBackfillStatus(LilaMemoryBackfillState.BUSY, 16, 8, 1_700_000_000_000L)
            )
        )
        assertEquals(
            "ИНДЕКСАЦИЯ ЗАВЕРШЕНА",
            lilaMemoryBackfillStatusLabel(
                LilaMemoryBackfillStatus(LilaMemoryBackfillState.COMPLETE, 24, 0, 1_700_000_000_000L)
            )
        )
    }

    @Test
    fun batchNoticeReportsCountsWithoutExposingProviderDetails() {
        val notice = lilaMemoryBackfillBatchNotice(
            LilaMemoryBackfillBatch(
                state = LilaMemoryBackfillBatchState.PROGRESSED,
                scannedCount = 16,
                embeddedCount = 14,
                skippedCount = 2,
                complete = false
            )
        )

        assertEquals(
            "Пакет обработан: проверено 16, создано embeddings 14, пропущено 2.",
            notice
        )
    }
}
