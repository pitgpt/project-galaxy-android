package com.pitgpt.galaxy.ui

import org.junit.Assert.*
import org.junit.Test

class GeneratedImageViewerTest {
    @Test fun zoomAndPanRemainBoundedInTheFittedViewport() {
        val max=nextImageViewport(ImageViewport(),20f,10000f,-10000f,1000f,800f,1000f,500f)
        assertEquals(5f,max.zoom,0.001f)
        assertEquals(2000f,max.x,0.001f)
        assertEquals(-850f,max.y,0.001f)
        val reset=nextImageViewport(max,0.01f,10f,20f,1000f,800f,1000f,500f)
        assertEquals(ImageViewport(),reset)
    }

    @Test fun invalidGestureDoesNotPoisonViewportState() {
        assertEquals(ImageViewport(),nextImageViewport(ImageViewport(),Float.NaN,Float.POSITIVE_INFINITY,0f,10f,10f,10f,10f))
    }
}
