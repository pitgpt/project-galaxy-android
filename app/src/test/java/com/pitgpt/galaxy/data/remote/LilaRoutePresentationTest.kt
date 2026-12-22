package com.pitgpt.galaxy.data.remote

import org.junit.Assert.*
import org.junit.Test

class LilaRoutePresentationTest {
    @Test fun liveReceiptAndPersistedHistoryDiscloseSameActualAndFallbackRoute(){
        val live=LilaTurnResult("fixture","reply","backup","model-b",true,"primary","model-a","primary_connection_unavailable")
        val history=LilaHistoryMessage(2,"assistant","reply",1,"backup","model-b",true,"primary","model-a","primary_connection_unavailable")
        assertEquals(live.routePresentation,history.routePresentation)
        assertEquals("backup · model-b",live.routePresentation?.actual)
        assertTrue(live.routePresentation!!.fallbackNotice!!.contains("primary · model-a"))
        assertTrue(live.routePresentation!!.fallbackNotice!!.contains("нет соединения"))
        assertNull(LilaHistoryMessage(1,"user","hello",1).routePresentation)
        assertNull(LilaHistoryMessage(2,"assistant","old",1).routePresentation)
        assertNull(live.copy(fallbackUsed=false,fallbackFromProviderId=null,fallbackFromModelId=null,fallbackReason=null).routePresentation?.fallbackNotice)
        assertFalse(live.copy(modelId="unsafe\nname").routePresentation!!.actual.contains('\n'))
    }
}
