package com.pitgpt.galaxy.ui

internal fun shouldAutoSpeakNewReply(
    enabled: Boolean,
    foreground: Boolean,
    ownerCurrent: Boolean,
    freshRequest: Boolean,
    firstPresentation: Boolean,
): Boolean = enabled && foreground && ownerCurrent && freshRequest && firstPresentation
