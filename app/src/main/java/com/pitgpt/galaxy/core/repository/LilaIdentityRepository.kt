package com.pitgpt.galaxy.core.repository

import com.pitgpt.galaxy.core.model.LilaIdentitySnapshot

/** Authenticated read-only projection of the identity owned by Lila Core. */
interface LilaIdentityRepository {
    suspend fun getPrimaryIdentity(): LilaIdentitySnapshot
}
