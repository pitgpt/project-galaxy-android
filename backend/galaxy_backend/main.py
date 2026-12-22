import asyncio
import json
import logging
import math
import time
import uuid
from dataclasses import replace
from hashlib import sha256
from uuid import UUID
from contextlib import asynccontextmanager, suppress
from pathlib import Path as LocalPath
import sqlite3
from typing import Annotated, Any

import anyio
import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .lila_core.contracts import (
    LilaCharacterProfile,
    ConversationHistoryPage,
    ConversationDirectoryPage,
    IdempotentTurnStatusResponse,
    CoreTurnRequest,
    CoreTurnResponse,
    ProviderModelDiscoveryResponse,
    ProviderCreateRequest,
    ProviderUpdateRequest,
    ProviderSummary,
    ProviderListResponse,
    ProviderDeleteResponse,
    ProviderConnectionTestResponse,
    ProviderChatTestResponse,
    ConversationModelSelectionRequest,
    ConversationModelSelectionResponse,
)
from .lila_core.adapters import ModelProviderConnectionUnavailable
from .lila_core.agent_api import task_router
from .lila_core.experience_api import experience_router
from .lila_core.agent_execution import AgentExecution
from .lila_core.agent_model_planner import AgentModelPlanner
from .lila_core.agent_project import DockerProjectRunner
from .lila_core.agent_runtime import AgentRuntime, workspace_configuration
from .lila_core.context import AssembledContext, ContextAssembler
from .lila_core.continuity import (
    ContinuityConflict, ContinuityRevision, ContinuityTransition,
    IdentityProposalRequest, IdentityProposalReview, RuntimeSelfModel, SelfModelSnapshot,
)
from .lila_core.embeddings import OpenAICompatibleEmbeddingAdapter
from .lila_core.identity import (
    IdentityEdit, IdentityRevision, IdentityRevisionNotFound, IdentityRollback, IdentityVersionConflict,
)
from .lila_core.openai_compatible import (
    ModelProviderConfigurationError,
    ModelProviderUnavailable,
    OpenAICompatibleConfig,
    OpenAICompatibleModelAdapter,
)
from .lila_core.memory import (
    ConversationMessage,
    IdempotencyKeyConflict,
    IdempotentTurnInProgress,
    LilaContinuitySnapshot,
    MemoryId,
    MemoryKind,
    MemoryLayer,
    MemoryMetadata,
    MemorySnippet,
    MemoryState,
    ResolvedMemoryEvidence,
    StoredMemoryRecord,
)
from .lila_core.memory_model_extraction import LocalModelMemoryExtractor
from .lila_core.memory_consolidation import MemoryConsolidationPlan
from .lila_core.provider_registry import validate_provider_endpoint
from .lila_core.provider_egress import create_provider_http_client
from .lila_core.service import CoreTurnService, ModelAdapterContractError
from .lila_core.semantic_retrieval import HybridMemoryReader
from .lila_core.provider_routing import (
    ExpectedRouteMismatch,
    OwnerScopedModelAdapterResolver,
    ProviderSelectionRequired,
    SelectedProviderUnavailable,
    create_provider_model_adapter,
)
from .lila_core.sqlite_store import (
    MemoryEditConflict,
    ProviderAlreadyExists,
    ProviderDisabled,
    ProviderLimitExceeded,
    ProviderNotFound,
    SqliteLilaStore,
)
from redis.asyncio import Redis

from .config import Settings
from .local_auth import LocalTokenStore
from .security import (
    InMemoryLilaTurnRateLimiter,
    InMemoryRateLimiter,
    JwtAuthenticator,
    RedisLilaTurnRateLimiter,
    RedisRateLimiter,
    safety_identifier,
)
from .session_registry import InMemorySessionRegistry, RedisSessionRegistry

logger = logging.getLogger("galaxy.request")

VOICE_ID_ALIASES = {
    "voice.feminine_warm": "coral",
    "voice.feminine_calm": "shimmer",
    "voice.neutral": "alloy",
}


SERVER_INSTRUCTIONS = (
    "You are Galaxy, a helpful conversational AI companion. "
    "Speak naturally, clearly, and respectfully. Follow safety requirements."
)


class CreateSessionRequest(BaseModel):
    character_id: str = Field(min_length=1, max_length=128)
    voice_id: str = Field(min_length=1, max_length=64)


class CreateSessionResponse(BaseModel):
    client_secret: str
    expires_at_epoch_millis: int
    session_id: str


class LilaMemoryContentRequest(BaseModel):
    """Owner-authenticated memory content; the identifier stays in the URL."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=4_000)
    metadata: MemoryMetadata | None = None
    related_memory_ids: tuple[MemoryId, ...] | None = Field(default=None, max_length=32)

    @field_validator("content")
    @classmethod
    def reject_blank_memory(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("memory content must contain non-whitespace characters")
        return value


class LilaMemoryEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=4_000)
    edit_token: str = Field(pattern=r"^[a-f0-9]{64}$")


class LilaMemoryForgetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edit_token: str = Field(pattern=r"^[a-f0-9]{64}$")


class LilaMemoryEditState(BaseModel):
    memory: StoredMemoryRecord
    edit_token: str = Field(pattern=r"^[a-f0-9]{64}$")


class LilaMemoryEditResponse(BaseModel):
    memory_id: str = Field(min_length=1, max_length=128)
    edit_token: str = Field(pattern=r"^[a-f0-9]{64}$")


class LilaMemoryUpsertResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: str = Field(min_length=1, max_length=128)
    saved: bool = True


class LilaMemoryDeleteResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: str = Field(min_length=1, max_length=128)
    deleted: bool


class LilaMemorySearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memories: list[MemorySnippet] = Field(default_factory=list, max_length=20)


class LilaMemoryRevisionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revisions: list[MemorySnippet] = Field(max_length=100)


class LilaMemoryEvidenceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence: list[ResolvedMemoryEvidence] = Field(max_length=32)


class LilaMemoryDisputeRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    keep_memory_id:MemoryId
    reject_memory_id:MemoryId
    keep_edit_token:str=Field(pattern=r"^[a-f0-9]{64}$")
    reject_edit_token:str=Field(pattern=r"^[a-f0-9]{64}$")


class LilaMemoryDisputeResponse(BaseModel):
    kept:MemorySnippet
    superseded:MemorySnippet


class LilaMemoryStateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: MemoryState


def create_app(
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    authenticator: JwtAuthenticator | None = None,
    rate_limiter: Any | None = None,
    session_registry: Any | None = None,
    lila_core_service: CoreTurnService | None = None,
    lila_turn_rate_limiter: Any | None = None,
    lila_history_reader: Any | None = None,
    lila_provider_adapter: OpenAICompatibleModelAdapter | None = None,
    lila_provider_registry: Any | None = None,
    lila_provider_http_client_factory: Any | None = None,
    lila_store: Any | None = None,
    lila_memory_reader: Any | None = None,
    lila_memory_writer: Any | None = None,
    *,
    recovery_installation_id: UUID | None = None,
    lila_image_service: Any | None = None,
    lila_image_read_rate_limiter: Any | None = None,
) -> FastAPI:
    if lila_image_service is not None and (settings is None or settings.environment != "test"):
        raise ValueError("The staged image service requires explicit test settings")
    if lila_image_read_rate_limiter is not None and lila_image_service is None:
        raise ValueError("An image test rate limiter requires an explicit test service")
    if recovery_installation_id is not None and not isinstance(recovery_installation_id, UUID):
        raise TypeError("recovery_installation_id must be a provisioned UUID")
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings or Settings.from_env()
        if app.state.settings.lila_image_generation_enabled and not app.state.settings.lila_storage_is_configured:
            raise RuntimeError("Lila image generation requires encrypted persistent storage")
        app.state.lila_image_service = lila_image_service
        app.state.http_client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0))
        app.state.owns_http_client = http_client is None
        app.state.lila_operator_http_client = app.state.http_client
        local_operator_client = None
        local_memory_client = None
        model_memory_extractor = None
        hybrid_memory_reader = None
        if authenticator is None and app.state.settings.lila_local_auth_database_path:
            local_auth = LocalTokenStore(app.state.settings.lila_local_auth_database_path)
            local_auth.verify_ready()
            app.state.authenticator = local_auth
        else:
            app.state.authenticator = authenticator or JwtAuthenticator(app.state.settings)
        app.state.redis = None

        if rate_limiter is not None:
            app.state.rate_limiter = rate_limiter
        elif app.state.settings.redis_url:
            redis_client = Redis.from_url(
                app.state.settings.redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
                health_check_interval=30,
            )
            try:
                await redis_client.ping()
            except Exception:
                await redis_client.aclose()
                raise RuntimeError("Redis is required for the configured rate limiter but is unavailable")
            app.state.redis = redis_client
            app.state.rate_limiter = RedisRateLimiter(
                redis_client, app.state.settings.per_user_requests_per_minute,
                app.state.settings.per_user_sessions_per_day
            )
            app.state.session_registry = session_registry or RedisSessionRegistry(
                redis_client, app.state.settings.max_active_sessions,
                app.state.settings.session_lease_seconds
            )
        elif app.state.settings.environment == "production":
            raise RuntimeError("Production requires Redis-backed rate limiting")
        else:
            app.state.rate_limiter = InMemoryRateLimiter(
                app.state.settings.per_user_requests_per_minute,
                app.state.settings.per_user_sessions_per_day
            )
            app.state.session_registry = session_registry or InMemorySessionRegistry(
                app.state.settings.max_active_sessions,
                app.state.settings.session_lease_seconds
            )

        if app.state.settings.environment == "production":
            if app.state.redis is None:
                raise RuntimeError("Production requires Redis-backed Lila turn rate limiting")
            app.state.lila_turn_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                app.state.settings.lila_turns_per_minute,
                app.state.settings.lila_turns_per_day,
            )
        elif lila_turn_rate_limiter is not None:
            app.state.lila_turn_rate_limiter = lila_turn_rate_limiter
        elif app.state.redis is not None:
            app.state.lila_turn_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                app.state.settings.lila_turns_per_minute,
                app.state.settings.lila_turns_per_day,
            )
        else:
            app.state.lila_turn_rate_limiter = InMemoryLilaTurnRateLimiter(
                app.state.settings.lila_turns_per_minute,
                app.state.settings.lila_turns_per_day,
            )

        if app.state.redis is not None:
            app.state.lila_turn_result_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis, limit=60, daily_limit=5_000, action="turn result",
            )
        else:
            app.state.lila_turn_result_rate_limiter = InMemoryLilaTurnRateLimiter(
                limit=60, daily_limit=5_000, action="turn result",
            )

        app.state.lila_store = lila_store
        app.state.lila_provider_config = None
        app.state.lila_adapter_resolver = None
        app.state.lila_history_reader = lila_history_reader
        app.state.lila_memory_reader = lila_memory_reader or lila_store
        app.state.lila_memory_writer = lila_memory_writer or lila_store
        app.state.lila_provider_adapter = lila_provider_adapter
        app.state.lila_provider_registry = lila_provider_registry
        if (
            lila_core_service is None
            and app.state.settings.lila_configuration_requested
            and not app.state.settings.lila_storage_is_configured
            and lila_store is None
        ):
            raise RuntimeError("Lila configuration is incomplete: encrypted storage is not configured")
        if (
            lila_core_service is None
            and app.state.settings.lila_provider_configuration_requested
            and not app.state.settings.lila_provider_is_configured
        ):
            raise RuntimeError("Operator Lila provider configuration is incomplete")
        if lila_core_service is not None:
            app.state.lila_core_service = lila_core_service
        elif app.state.settings.lila_storage_is_configured or lila_store is not None:
            extraction_base = app.state.settings.lila_memory_extraction_base_url
            extraction_model = app.state.settings.lila_memory_extraction_model_id
            if bool(extraction_base) != bool(extraction_model):
                raise RuntimeError("Set both LILA_MEMORY_EXTRACTION_BASE_URL and LILA_MEMORY_EXTRACTION_MODEL_ID")
            extraction_config = None
            if extraction_base and extraction_model:
                if not app.state.settings.lila_memory_maintenance_interval_seconds:
                    raise RuntimeError("Local model memory extraction requires background memory maintenance")
                extraction_config = OpenAICompatibleConfig(
                    provider_id="local-memory-extraction", base_url=extraction_base,
                    model_id=extraction_model, timeout_seconds=12,
                    reasoning_off_model_id=app.state.settings.lila_local_reasoning_off_model_id,
                )
                if not extraction_config.permits_retrieved_memory:
                    raise RuntimeError("Lila memory extraction requires a loopback endpoint")
            store = lila_store or SqliteLilaStore(
                app.state.settings.lila_database_path,
                app.state.settings.lila_storage_encryption_key,
                consolidation_min_sources=app.state.settings.lila_memory_consolidation_min_sources,
                model_extraction_enabled=extraction_config is not None,
                revocation_configuration=app.state.settings.lila_revocation_configuration,
            )
            await store.initialize()
            app.state.lila_store = store
            app.state.lila_history_reader = lila_history_reader or store
            app.state.lila_memory_reader = lila_memory_reader or store
            app.state.lila_memory_writer = lila_memory_writer or store
            if app.state.lila_provider_registry is None:
                app.state.lila_provider_registry = store

            default_adapter = lila_provider_adapter
            if app.state.settings.lila_provider_is_configured:
                provider_config = OpenAICompatibleConfig(
                    provider_id=app.state.settings.lila_provider_id,
                    base_url=app.state.settings.lila_provider_base_url,
                    model_id=app.state.settings.lila_provider_model_id,
                    api_key=app.state.settings.lila_provider_api_key,
                    timeout_seconds=app.state.settings.lila_provider_timeout_seconds,
                    system_prompt=app.state.settings.lila_system_prompt,
                    reasoning_off_model_id=app.state.settings.lila_local_reasoning_off_model_id,
                )
                app.state.lila_provider_config = provider_config
                if http_client is None and provider_config.is_local_endpoint:
                    local_operator_client = httpx.AsyncClient(
                        trust_env=False,
                        # Keep system-configured CAs for local HTTPS while
                        # disabling the ambient proxies on this client.
                        verify=httpx.create_ssl_context(verify=True, trust_env=True),
                        follow_redirects=False,
                    )
                    app.state.lila_operator_http_client = local_operator_client
                default_adapter = OpenAICompatibleModelAdapter(
                    app.state.lila_operator_http_client,
                    provider_config,
                )
            app.state.lila_provider_adapter = default_adapter
            adapter_resolver = OwnerScopedModelAdapterResolver(
                registry=app.state.lila_provider_registry,
                selection_store=store,
                default_adapter=default_adapter,
                system_prompt=app.state.settings.lila_system_prompt,
                http_client_factory=app.state.lila_provider_http_client_factory,
            )
            app.state.lila_adapter_resolver = adapter_resolver
            embedding_base = app.state.settings.lila_embedding_base_url
            embedding_model = app.state.settings.lila_embedding_model_id
            app.state.lila_context_memory_reader = store
            if bool(embedding_base) != bool(embedding_model):
                raise RuntimeError("Set both LILA_EMBEDDING_BASE_URL and LILA_EMBEDDING_MODEL_ID")
            if embedding_base and embedding_model:
                embedding_config = OpenAICompatibleConfig(
                    provider_id="local-embeddings", base_url=embedding_base,
                    model_id=embedding_model, timeout_seconds=3,
                )
                if not embedding_config.permits_retrieved_memory:
                    raise RuntimeError("Lila memory embeddings require a loopback endpoint")
                if http_client is None:
                    local_memory_client = httpx.AsyncClient(trust_env=False, follow_redirects=False)
                embedding_adapter = OpenAICompatibleEmbeddingAdapter(
                    http_client or local_memory_client, embedding_config,
                )
                hybrid_memory_reader = HybridMemoryReader(store, embedding_adapter)
                app.state.lila_context_memory_reader = hybrid_memory_reader
            if extraction_config is not None:
                if http_client is None and local_memory_client is None:
                    local_memory_client = httpx.AsyncClient(trust_env=False, follow_redirects=False)
                model_memory_extractor = LocalModelMemoryExtractor(
                    http_client or local_memory_client, extraction_config,
                )
            app.state.lila_core_service = CoreTurnService(
                ContextAssembler(
                    store, app.state.lila_context_memory_reader, self_model_reader=store.load_self_model,
                    report_context_reader=store.get_project_report_context,
                    chat_lesson_reader=store.get_active_chat_lesson,
                    lesson_dispatch_guard=store.model_lesson_dispatch_guard,
                    identity_context_tokens=app.state.settings.lila_identity_context_tokens,
                    memory_context_bytes=app.state.settings.lila_memory_context_bytes,
                    memory_context_tokens=app.state.settings.lila_memory_context_tokens,
                    memory_limit=app.state.settings.lila_memory_retrieval_limit,
                ),
                None,
                store,
                model_adapter_resolver=adapter_resolver,
            )
        elif app.state.settings.environment == "production":
            raise RuntimeError(
                "Production requires encrypted persistent Lila storage"
            )
        else:
            app.state.lila_core_service = None
            app.state.lila_provider_adapter = lila_provider_adapter

        if app.state.settings.lila_image_generation_enabled and lila_image_service is None:
            from .lila_core.image_generation import LilaImageGenerationService
            from .lila_core.image_api import register_image_routes
            image_core_store = app.state.lila_store
            if not isinstance(image_core_store, SqliteLilaStore):
                raise RuntimeError("Lila images require the configured encrypted Core store")
            image_store = await image_core_store.enable_image_storage()
            app.state.lila_image_service = LilaImageGenerationService(image_store)
            if app.state.redis is not None:
                app.state.lila_image_read_rate_limiter = RedisLilaTurnRateLimiter(
                    app.state.redis, limit=60, daily_limit=5_000, action="image reads",
                )
            else:
                app.state.lila_image_read_rate_limiter = InMemoryLilaTurnRateLimiter(
                    limit=60, daily_limit=5_000, action="image reads",
                )
            if not app.state.lila_image_routes_registered:
                register_image_routes(app, current_user)
                app.state.lila_image_routes_registered = True
                app.openapi_schema = None

        agent_worker = None
        agent_config = app.state.settings.lila_agent_workspaces_json
        if agent_config:
            agent_store = app.state.lila_store
            agent_resolver = app.state.lila_adapter_resolver
            if not isinstance(agent_store, SqliteLilaStore) or agent_resolver is None:
                raise RuntimeError("The agent runtime requires the configured Core store and model router")
            stop_file = app.state.settings.lila_agent_stop_file
            image_id = app.state.settings.lila_agent_container_image_id
            agent_execution = AgentExecution(
                agent_store, workspace_configuration(agent_config),
                stop_file=LocalPath(stop_file) if stop_file else None,
                project_runner=DockerProjectRunner(image_id) if image_id else None,
            )
            agent_memory_tokens = app.state.settings.lila_memory_context_tokens
            agent_context = ContextAssembler(
                agent_store, app.state.lila_context_memory_reader, history_limit=0,
                self_model_reader=agent_store.load_self_model,
                identity_context_tokens=app.state.settings.lila_identity_context_tokens,
                memory_limit=min(4, app.state.settings.lila_memory_retrieval_limit),
                memory_context_bytes=min(4096, app.state.settings.lila_memory_context_bytes),
                memory_context_tokens=1024 if agent_memory_tokens is None else min(1024, agent_memory_tokens),
            )
            agent_runtime = AgentRuntime(agent_execution, AgentModelPlanner(
                agent_store, agent_context, agent_resolver, workspace_binding=agent_execution.policy.workspace_binding,
            ))
            app.state.lila_agent_runtime = agent_runtime
            agent_worker = asyncio.create_task(agent_runtime.worker())
        maintenance_stop = asyncio.Event()
        maintenance_task = None
        maintenance_store = app.state.lila_store
        maintenance_interval = app.state.settings.lila_memory_maintenance_interval_seconds
        if isinstance(maintenance_store, SqliteLilaStore) and maintenance_interval > 0:
            maintenance_task = asyncio.create_task(
                maintenance_store.run_memory_maintenance(
                    maintenance_stop, maintenance_interval,
                    archive_after_days=app.state.settings.lila_memory_archive_after_days,
                    archive_max_importance=app.state.settings.lila_memory_archive_max_importance,
                    model_extractor=model_memory_extractor,
                    index_memory=hybrid_memory_reader.backfill_once if hybrid_memory_reader else None,
                )
            )
        try:
            yield
        finally:
            if agent_worker is not None:
                agent_worker.cancel()
                with suppress(asyncio.CancelledError):
                    await agent_worker
            if maintenance_task is not None:
                maintenance_stop.set()
                await maintenance_task
            if local_memory_client is not None:
                await local_memory_client.aclose()
            if local_operator_client is not None:
                await local_operator_client.aclose()
            if app.state.redis is not None:
                await app.state.redis.aclose()
            if app.state.owns_http_client:
                await app.state.http_client.aclose()

    async def service_for_model(request: Request, payload: CoreTurnRequest, user_id: str):
        """Resolve a requested model against the operator-configured provider catalog."""
        service = request.app.state.lila_core_service
        if payload.model_id is None:
            return service
        provider_config = request.app.state.lila_provider_config
        store = request.app.state.lila_store
        if store is None:
            raise HTTPException(status_code=503, detail="Lila model provider is not configured")
        # A per-request model ID is an operator-catalog option. An owner's
        # registry takes precedence and must never route through that default.
        registry = request.app.state.lila_provider_registry
        if (
            await store.get_conversation_model(
                principal_id=user_id, conversation_id=payload.conversation_id,
            ) is not None
            or await registry.list_providers(principal_id=user_id)
        ):
            raise HTTPException(
                status_code=409,
                detail="Use the model selected for this conversation in the provider settings.",
            )
        if provider_config is None:
            raise HTTPException(status_code=503, detail="Lila model provider is not configured")
        operator_client = request.app.state.lila_operator_http_client
        adapter = OpenAICompatibleModelAdapter(operator_client, provider_config)
        try:
            available = await adapter.list_models()
        except ModelProviderConfigurationError as exc:
            raise HTTPException(status_code=502, detail=exc.public_detail) from None
        except Exception:
            raise HTTPException(status_code=503, detail="Lila model catalog is temporarily unavailable", headers={"Retry-After": "5"}) from None
        if payload.model_id not in available:
            raise HTTPException(status_code=422, detail="Selected Lila model is not available in the configured provider catalog")
        selected_config = replace(provider_config, model_id=payload.model_id)
        selected_adapter = OpenAICompatibleModelAdapter(operator_client, selected_config)
        return CoreTurnService(
            ContextAssembler(
                store, request.app.state.lila_context_memory_reader, self_model_reader=store.load_self_model,
                report_context_reader=store.get_project_report_context,
                chat_lesson_reader=store.get_active_chat_lesson,
                lesson_dispatch_guard=store.model_lesson_dispatch_guard,
                identity_context_tokens=request.app.state.settings.lila_identity_context_tokens,
                memory_context_bytes=request.app.state.settings.lila_memory_context_bytes,
                memory_context_tokens=request.app.state.settings.lila_memory_context_tokens,
                memory_limit=request.app.state.settings.lila_memory_retrieval_limit,
            ),
            selected_adapter,
            store,
        )

    async def lookup_selected_turn(
        request: Request,
        payload: CoreTurnRequest,
        user_id: str,
        idempotency_key: UUID | None,
    ) -> CoreTurnResponse | None:
        store: SqliteLilaStore | None = request.app.state.lila_store
        if store is None or payload.model_id is None or idempotency_key is None:
            return None
        return await store.lookup_selected_turn_replay(
            principal_id=user_id,
            conversation_id=payload.conversation_id,
            idempotency_key=str(idempotency_key),
            user_message=payload.message,
            model_id=payload.model_id,
            report_review_id=payload.report_review_id,
            lesson_scope=payload.effective_lesson_scope,
        )

    app = FastAPI(title="Galaxy Backend", version="0.2.0", lifespan=lifespan)
    app.state.lila_core_service = lila_core_service
    app.state.lila_agent_runtime = None
    app.state.lila_store = lila_store
    app.state.lila_history_reader = lila_history_reader
    app.state.lila_memory_reader = lila_memory_reader or lila_store
    app.state.lila_memory_writer = lila_memory_writer or lila_store
    app.state.lila_provider_adapter = lila_provider_adapter
    app.state.lila_provider_registry = lila_provider_registry
    app.state.lila_provider_http_client_factory = (
        lila_provider_http_client_factory or create_provider_http_client
    )

    @app.middleware("http")
    async def request_logging(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID", "").strip()
        if not request_id or len(request_id) > 128 or any(ord(c) < 33 or ord(c) > 126 for c in request_id):
            request_id = uuid.uuid4().hex
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            logger.info(
                "request_complete request_id=%s method=%s path=%s status=%s duration_ms=%s",
                request_id, request.method, request.url.path, status_code,
                round((time.perf_counter() - started) * 1000, 2),
            )

    async def current_user(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> str:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer access token required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return request.app.state.authenticator.authenticate(authorization[7:])

    @app.get("/v1/lila/client-session")
    async def lila_client_session(
        user_id: Annotated[str, Depends(current_user)],
        character_id: str = Query(default="galaxy.default", min_length=1, max_length=128),
    ):
        """Report the authenticated owner and deterministic client conversation.
        No provider is called and there is no state change.
        """
        if not 1 <= len(user_id) <= 128 or "\0" in user_id or "\0" in character_id:
            raise HTTPException(status_code=422, detail="Invalid client session scope")
        partition=sha256(user_id.encode("utf-8")).hexdigest()[:32]
        raw=bytearray(sha256(f"lila-conversation-v1\0{partition}\0{character_id}".encode("utf-8")).digest()[:16])
        raw[6]=(raw[6] & 15) | 80
        raw[8]=(raw[8] & 63) | 128
        return JSONResponse({"owner_id":user_id,"character_id":character_id,
                             "conversation_id":str(UUID(bytes=bytes(raw)))},
                            headers={"Cache-Control":"no-store"})

    # Explicit test injection remains available; normal composition is gated
    # by the opt-in setting after the encrypted store has initialized.
    app.state.lila_image_routes_registered = False
    if lila_image_service is not None:
        from .lila_core.image_api import register_image_routes
        app.state.lila_image_service = lila_image_service
        app.state.lila_image_read_rate_limiter = lila_image_read_rate_limiter or InMemoryLilaTurnRateLimiter(
            limit=60, daily_limit=5_000, action="image reads",
        )
        register_image_routes(app, current_user)
        app.state.lila_image_routes_registered = True

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/ready")
    async def ready(request: Request):
        redis_client = request.app.state.redis
        if redis_client is not None:
            try:
                await redis_client.ping()
            except Exception as exc:
                raise HTTPException(status_code=503, detail="Redis readiness check failed") from exc
        return {"status": "ready"}

    @app.get("/v1/lila/conversations", response_model=ConversationDirectoryPage)
    async def list_lila_conversations(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        limit: int = Query(default=30,ge=1,le=50),
        offset: int = Query(default=0,ge=0,le=10_000),
    ):
        store=request.app.state.lila_store
        if store is None or not hasattr(store,"list_recent_conversations"):
            raise HTTPException(status_code=503,detail="Lila conversation directory is unavailable")
        try:
            await request.app.state.lila_turn_result_rate_limiter.check(user_id)
            entries,following=await store.list_recent_conversations(principal_id=user_id,limit=limit,offset=offset)
            return ConversationDirectoryPage(conversations=entries,next_offset=following)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=503,detail="Lila conversation directory is temporarily unavailable",
                                headers={"Retry-After":"5"}) from None

    @app.get(
        "/v1/lila/conversations/{conversation_id}/messages",
        response_model=ConversationHistoryPage,
    )
    async def get_lila_conversation_history(
        conversation_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        limit: int = Query(default=20, ge=1, le=20),
        before_sequence: int | None = Query(default=None, ge=1),
    ):
        if not conversation_id.strip() or len(conversation_id) > 128:
            raise HTTPException(status_code=422, detail="Conversation ID is invalid")
        reader = request.app.state.lila_history_reader
        if reader is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila conversation history is not configured",
            )
        try:
            messages, next_cursor = await reader.load_conversation_page(
                principal_id=user_id,
                conversation_id=conversation_id,
                limit=limit,
                before_sequence=before_sequence,
            )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Conversation history request is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila conversation history is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        return ConversationHistoryPage(
            conversation_id=conversation_id,
            messages=[message.model_dump() for message in messages],
            next_before_sequence=next_cursor,
        )

    @app.post("/v1/lila/memory/resolve-dispute",response_model=LilaMemoryDisputeResponse,response_model_exclude_none=True)
    async def resolve_lila_memory_dispute(payload:LilaMemoryDisputeRequest,request:Request,
                                          user_id:Annotated[str,Depends(current_user)]):
        writer=await require_lila_memory_component(request,user_id,writer=True)
        resolve=getattr(writer,"resolve_memory_dispute",None)
        if resolve is None:
            raise HTTPException(501,"Guarded memory dispute resolution is unavailable")
        try:
            kept,rejected=await resolve(principal_id=user_id,**payload.model_dump())
        except MemoryEditConflict:
            raise HTTPException(409,"The reviewed memory dispute has changed") from None
        except ValueError:
            raise HTTPException(422,"Invalid memory dispute selection") from None
        except Exception:
            raise HTTPException(503,"Lila memory storage is temporarily unavailable",headers={"Retry-After":"5"}) from None
        return LilaMemoryDisputeResponse(kept=kept,superseded=rejected)

    @app.get("/v1/lila/memory/consolidation/proposals",response_model=MemoryConsolidationPlan)
    async def get_lila_memory_consolidation_proposals(
        request: Request,response: Response,
        user_id: Annotated[str,Depends(current_user)],min_similarity:float=Query(default=.985),
    ):
        if not math.isfinite(min_similarity) or not .95<=min_similarity<=1:
            raise HTTPException(status_code=422,detail="Lila memory consolidation request is invalid")
        store=request.app.state.lila_store
        if store is None or not hasattr(store,"propose_memory_consolidation"):
            raise HTTPException(status_code=503,detail="Lila memory consolidation review is unavailable")
        try:
            await request.app.state.lila_turn_result_rate_limiter.check(user_id)
            reader=request.app.state.lila_context_memory_reader
            namespace=reader.consolidation_cache_namespace if isinstance(reader,HybridMemoryReader) else None
            plan=await store.propose_memory_consolidation(principal_id=user_id,cache_namespace=namespace,
                                                          min_similarity=min_similarity)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=503,detail="Lila memory consolidation review is temporarily unavailable",
                                headers={"Retry-After":"5"}) from None
        response.headers["Cache-Control"]="no-store"
        return plan

    async def require_lila_memory_component(
        request: Request,
        user_id: str,
        *,
        writer: bool,
    ):
        component = (
            request.app.state.lila_memory_writer
            if writer
            else request.app.state.lila_memory_reader
        )
        if component is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory storage is not configured",
            )
        try:
            await request.app.state.lila_turn_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory service is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        return component

    @app.put(
        "/v1/lila/memories/{memory_id}",
        response_model=LilaMemoryUpsertResponse,
    )
    async def upsert_lila_memory(
        memory_id: str,
        payload: LilaMemoryContentRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        writer = await require_lila_memory_component(request, user_id, writer=True)
        try:
            memory = MemorySnippet(
                memory_id=memory_id, content=payload.content, metadata=payload.metadata,
                related_memory_ids=payload.related_memory_ids,
            )
        except ValidationError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory record is invalid",
            ) from None
        try:
            await writer.save_memory(principal_id=user_id, memory=memory)
        except ValueError:
            raise HTTPException(
                status_code=422, detail="Lila memory record or reference is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory storage is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        return LilaMemoryUpsertResponse(memory_id=memory.memory_id, saved=True)

    @app.get(
        "/v1/lila/memories/search",
        response_model=LilaMemorySearchResponse,
        response_model_exclude_none=True,
    )
    async def search_lila_memories(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        query: str = Query(min_length=1, max_length=512),
        limit: int = Query(default=8, ge=1, le=20),
        state: MemoryState | None = None,
        valid_at_ms: int | None = Query(default=None, ge=0),
        kind: MemoryKind | None = None,
        layer: MemoryLayer | None = None,
    ):
        reader = await require_lila_memory_component(request, user_id, writer=False)
        if not query.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory search query is invalid",
            )
        try:
            records = await reader.search_relevant_memories(
                principal_id=user_id,
                query=query,
                limit=limit,
                **({"state": state} if state is not None else {}),
                **({"valid_at_ms": valid_at_ms} if valid_at_ms is not None else {}),
                **({"kind": kind} if kind is not None else {}),
                **({"layer": layer} if layer is not None else {}),
            )
            memories = [MemorySnippet.model_validate(record) for record in records]
            return LilaMemorySearchResponse(memories=memories)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory search is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get(
        "/v1/lila/memories/{memory_id}",
        response_model=StoredMemoryRecord,
        response_model_exclude_none=True,
    )
    async def get_lila_memory(
        memory_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        reader = await require_lila_memory_component(request, user_id, writer=False)
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(status_code=422, detail="Lila memory ID is invalid")
        try:
            record = await reader.get_stored_memory(principal_id=user_id, memory_id=memory_id)
        except Exception:
            raise HTTPException(
                status_code=503, detail="Lila memory record is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if record is None:
            raise HTTPException(status_code=404, detail="Lila memory record was not found")
        return record

    @app.get(
        "/v1/lila/memories/{memory_id}/edit",
        response_model=LilaMemoryEditState,
        response_model_exclude_none=True,
    )
    async def get_lila_memory_edit(
        memory_id: str, request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        writer = await require_lila_memory_component(request, user_id, writer=True)
        load = getattr(writer, "get_memory_edit_state", None)
        if load is None:
            raise HTTPException(status_code=501, detail="Guarded memory edit is unavailable")
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(status_code=422, detail="Lila memory ID is invalid")
        try:
            result = await load(principal_id=user_id, memory_id=memory_id)
        except Exception:
            raise HTTPException(status_code=503, detail="Lila memory record is temporarily unavailable") from None
        if result is None:
            raise HTTPException(status_code=404, detail="Lila memory record was not found")
        memory, token = result
        return LilaMemoryEditState(memory=memory, edit_token=token)

    @app.put(
        "/v1/lila/memories/{memory_id}/edit",
        response_model=LilaMemoryEditResponse,
    )
    async def save_lila_memory_edit(
        memory_id: str, payload: LilaMemoryEditRequest, request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        writer = await require_lila_memory_component(request, user_id, writer=True)
        save = getattr(writer, "update_memory_if_current", None)
        if save is None:
            raise HTTPException(status_code=501, detail="Guarded memory edit is unavailable")
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(status_code=422, detail="Lila memory ID is invalid")
        try:
            token = await save(principal_id=user_id, memory_id=memory_id, content=payload.content,
                               expected_edit_token=payload.edit_token)
        except MemoryEditConflict:
            raise HTTPException(status_code=409, detail="Lila memory changed since the editor opened") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Lila memory edit is invalid") from None
        except Exception:
            raise HTTPException(status_code=503, detail="Lila memory storage is temporarily unavailable") from None
        return LilaMemoryEditResponse(memory_id=memory_id, edit_token=token)

    @app.put(
        "/v1/lila/memories/{memory_id}/state",
        response_model=MemorySnippet,
        response_model_exclude_none=True,
    )
    async def set_lila_memory_state(
        memory_id: str,
        payload: LilaMemoryStateRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        writer = await require_lila_memory_component(request, user_id, writer=True)
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(status_code=422, detail="Lila memory ID is invalid")
        try:
            record = await writer.set_memory_state(
                principal_id=user_id, memory_id=memory_id, state=payload.state
            )
        except Exception:
            raise HTTPException(
                status_code=503, detail="Lila memory state is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if record is None:
            raise HTTPException(status_code=404, detail="Lila memory record was not found")
        return record

    @app.get(
        "/v1/lila/memories/{memory_id}/evidence",
        response_model=LilaMemoryEvidenceResponse,
        response_model_exclude_none=True,
    )
    async def load_lila_memory_evidence(
        memory_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        reader = await require_lila_memory_component(request, user_id, writer=False)
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(status_code=422, detail="Lila memory ID is invalid")
        try:
            evidence = await reader.load_memory_evidence(principal_id=user_id, memory_id=memory_id)
        except Exception:
            raise HTTPException(
                status_code=503, detail="Lila memory evidence is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if evidence is None:
            raise HTTPException(status_code=404, detail="Lila memory record was not found")
        return LilaMemoryEvidenceResponse(evidence=list(evidence))

    @app.get(
        "/v1/lila/memories/{memory_id}/revisions",
        response_model=LilaMemoryRevisionsResponse,
        response_model_exclude_none=True,
    )
    async def load_lila_memory_revisions(
        memory_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        limit: int = Query(default=20, ge=1, le=100),
    ):
        reader = await require_lila_memory_component(request, user_id, writer=False)
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory ID is invalid",
            )
        try:
            records = await reader.load_memory_revisions(
                principal_id=user_id, memory_id=memory_id, limit=limit
            )
            return LilaMemoryRevisionsResponse(revisions=list(records))
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory revisions are temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.post("/v1/lila/memories/{memory_id}/forget",response_model=LilaMemoryDeleteResponse)
    async def forget_lila_memory(memory_id: str,payload:LilaMemoryForgetRequest,request:Request,
                                 user_id:Annotated[str,Depends(current_user)]):
        writer=await require_lila_memory_component(request,user_id,writer=True)
        forget=getattr(writer,"delete_memory_if_current",None)
        if forget is None:
            raise HTTPException(501,"Guarded forgetting is unavailable")
        if not memory_id.strip() or len(memory_id)>128:
            raise HTTPException(422,"Lila memory ID is invalid")
        try:
            deleted=await forget(principal_id=user_id,memory_id=memory_id,expected_edit_token=payload.edit_token)
        except MemoryEditConflict:
            raise HTTPException(409,"Lila memory no longer matches the reviewed revision") from None
        except ValueError:
            raise HTTPException(422,"Lila forgetting request is invalid") from None
        except Exception:
            raise HTTPException(503,"Lila memory storage is temporarily unavailable",headers={"Retry-After":"5"}) from None
        return LilaMemoryDeleteResponse(memory_id=memory_id,deleted=bool(deleted))

    @app.delete(
        "/v1/lila/memories/{memory_id}",
        response_model=LilaMemoryDeleteResponse,
    )
    async def delete_lila_memory(
        memory_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        writer = await require_lila_memory_component(request, user_id, writer=True)
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory identifier is invalid",
            )
        try:
            deleted = await writer.delete_memory(
                principal_id=user_id,
                memory_id=memory_id,
            )
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory storage is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        return LilaMemoryDeleteResponse(memory_id=memory_id, deleted=bool(deleted))

    async def require_lila_provider_registry(request: Request, user_id: str, *, read_only: bool = False):
        registry = request.app.state.lila_provider_registry
        if registry is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider catalog is not configured",
            )
        try:
            # Catalog metadata is needed for reconnecting even when generation is exhausted.
            limiter = (
                request.app.state.lila_turn_result_rate_limiter
                if read_only else request.app.state.lila_turn_rate_limiter
            )
            await limiter.check(user_id)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider catalog is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        return registry

    def provider_summary(record: dict[str, object]) -> ProviderSummary:
        return ProviderSummary(
            provider_id=record["provider_id"],
            provider_type=record["provider_type"],
            model_id=record["model_id"],
            capabilities=record["capabilities"],
            timeout_seconds=record["timeout_seconds"],
            enabled=record["enabled"],
            has_api_key=bool(record.get("api_key")),
        )

    def validated_provider_config(
        *,
        provider_id: str,
        provider_type: str,
        base_url: str,
        model_id: str,
        api_key: str | None,
        timeout_seconds: float,
        capabilities: list[str],
        enabled: bool,
        system_prompt: str,
    ) -> dict[str, object]:
        validate_provider_endpoint(provider_type, base_url)
        # Reuse the adapter's strict URL, identifier, credential and timeout
        # validation without making an outbound request.
        OpenAICompatibleConfig(
            provider_id=provider_id,
            base_url=base_url,
            model_id=model_id,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            system_prompt=system_prompt,
        )
        return {
            "provider_id": provider_id,
            "provider_type": provider_type,
            "base_url": base_url,
            "model_id": model_id,
            "api_key": api_key,
            "timeout_seconds": timeout_seconds,
            "capabilities": capabilities,
            "enabled": enabled,
        }

    @app.get("/v1/lila/providers", response_model=ProviderListResponse)
    async def list_lila_providers(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        registry = await require_lila_provider_registry(request, user_id, read_only=True)
        try:
            records = await registry.list_providers(principal_id=user_id)
            return ProviderListResponse(
                providers=[provider_summary(record) for record in records]
            )
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider catalog is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.post("/v1/lila/providers", response_model=ProviderSummary)
    async def create_lila_provider(
        payload: ProviderCreateRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        registry = await require_lila_provider_registry(request, user_id)
        api_key = payload.api_key.get_secret_value() if payload.api_key is not None else None
        try:
            record = validated_provider_config(
                provider_id=payload.provider_id,
                provider_type=payload.provider_type,
                base_url=payload.base_url,
                model_id=payload.model_id,
                api_key=api_key,
                timeout_seconds=payload.timeout_seconds,
                capabilities=list(payload.capabilities),
                enabled=payload.enabled,
                system_prompt=request.app.state.settings.lila_system_prompt,
            )
            await registry.save_provider(
                principal_id=user_id, provider=record, create_only=True
            )
            return provider_summary(record)
        except ProviderAlreadyExists:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A provider with this identifier already exists",
            ) from None
        except ProviderLimitExceeded:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The provider catalog limit has been reached",
            ) from None
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila provider configuration is invalid",
            ) from None
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider catalog is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.put("/v1/lila/providers/{provider_id}", response_model=ProviderSummary)
    async def update_lila_provider(
        provider_id: str,
        payload: ProviderUpdateRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        registry = await require_lila_provider_registry(request, user_id)
        try:
            existing = await registry.get_provider(
                principal_id=user_id, provider_id=provider_id
            )
            if existing is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Lila provider not found",
                )
            if payload.clear_api_key:
                api_key = None
            elif payload.api_key is not None:
                api_key = payload.api_key.get_secret_value()
            else:
                api_key = existing.get("api_key")
                # A stored provider credential belongs to its original endpoint.
                # Never silently forward it when the owner edits the URL/type.
                if api_key and (
                    existing.get("provider_type") != payload.provider_type
                    or str(existing.get("base_url", "")).rstrip("/") != payload.base_url.rstrip("/")
                ):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Changing the provider endpoint requires replacing or explicitly clearing its API key.",
                    )
            record = validated_provider_config(
                provider_id=provider_id,
                provider_type=payload.provider_type,
                base_url=payload.base_url,
                model_id=payload.model_id,
                api_key=api_key,
                timeout_seconds=payload.timeout_seconds,
                capabilities=list(payload.capabilities),
                enabled=payload.enabled,
                system_prompt=request.app.state.settings.lila_system_prompt,
            )
            await registry.save_provider(
                principal_id=user_id, provider=record, create_only=False
            )
            return provider_summary(record)
        except HTTPException:
            raise
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila provider configuration is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider catalog is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.delete(
        "/v1/lila/providers/{provider_id}",
        response_model=ProviderDeleteResponse,
    )
    async def delete_lila_provider(
        provider_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        registry = await require_lila_provider_registry(request, user_id)
        try:
            deleted = await registry.delete_provider(
                principal_id=user_id, provider_id=provider_id
            )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Provider identifier is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider catalog is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Lila provider not found",
            )
        return ProviderDeleteResponse(deleted=True)


    @app.post(
        "/v1/lila/providers/{provider_id}/probe",
        response_model=ProviderConnectionTestResponse,
    )
    async def probe_lila_registered_provider(
        provider_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        """Probe the provider-native model catalog without generating text.

        OpenAI-compatible endpoints use GET /models; native local Ollama uses
        GET /api/tags. Neither probe calls a generation endpoint.
        """
        registry = await require_lila_provider_registry(request, user_id)
        try:
            record = await registry.get_provider(
                principal_id=user_id,
                provider_id=provider_id,
            )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Provider identifier is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider catalog is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Lila provider not found",
            )
        if not record.get("enabled"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Lila provider is disabled",
            )

        try:
            provider_type = str(record["provider_type"])
            validate_provider_endpoint(provider_type, str(record["base_url"]))
            config = OpenAICompatibleConfig(
                provider_id=str(record["provider_id"]),
                base_url=str(record["base_url"]),
                model_id=str(record["model_id"]),
                api_key=record.get("api_key"),
                timeout_seconds=float(record["timeout_seconds"]),
                system_prompt=request.app.state.settings.lila_system_prompt,
            )
        except (KeyError, TypeError, ValueError):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Stored Lila provider configuration is invalid",
            ) from None

        try:
            client = request.app.state.lila_provider_http_client_factory(
                provider_type,
                float(record["timeout_seconds"]),
            )
            async with client:
                adapter = create_provider_model_adapter(client, provider_type, config)
                model_ids = await adapter.discover_models()
        except ModelProviderConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=exc.public_detail,
            ) from None
        except ModelProviderUnavailable:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila model endpoint is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        except ModelAdapterContractError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Lila model provider returned an invalid model catalog",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider connection test is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        return ProviderConnectionTestResponse(
            provider_id=config.provider_id,
            configured_model_id=config.model_id,
            connection_reachable=True,
            model_discovery_supported=model_ids is not None,
            configured_model_available=(
                config.model_id in model_ids if model_ids is not None else None
            ),
            model_ids=list(model_ids or ()),
            chat_completion_verified=False,
        )

    @app.post(
        "/v1/lila/providers/{provider_id}/test-chat",
        response_model=ProviderChatTestResponse,
    )
    async def test_lila_provider_chat_completion(
        provider_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        """Run an explicit minimal chat generation without adding a conversation turn.

        This operation is generative and may consume provider tokens. It is
        user-triggered, rate-limited, and returns no generated text or provider
        diagnostics. Ambiguous post-send failures are never marked retry-safe.
        """
        registry = await require_lila_provider_registry(request, user_id)
        try:
            record = await registry.get_provider(
                principal_id=user_id,
                provider_id=provider_id,
            )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Provider identifier is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider catalog is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Lila provider not found",
            )
        if not record.get("enabled"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Lila provider is disabled",
            )

        try:
            provider_type = str(record["provider_type"])
            timeout_seconds = float(record["timeout_seconds"])
            config = OpenAICompatibleConfig(
                provider_id=str(record["provider_id"]),
                base_url=str(record["base_url"]),
                model_id=str(record["model_id"]),
                api_key=record.get("api_key"),
                timeout_seconds=timeout_seconds,
                system_prompt=request.app.state.settings.lila_system_prompt,
            )
            validate_provider_endpoint(provider_type, config.base_url)
        except (KeyError, TypeError, ValueError):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Stored Lila provider configuration is invalid",
            ) from None

        context = AssembledContext(
            conversation_id="lila-provider-chat-test",
            messages=(
                ConversationMessage(
                    role="user",
                    content="Reply with exactly: LILA_OK",
                ),
            ),
        )
        try:
            client = request.app.state.lila_provider_http_client_factory(
                provider_type,
                timeout_seconds,
            )
            async with client:
                adapter = create_provider_model_adapter(client, provider_type, config)
                if isinstance(adapter, OpenAICompatibleModelAdapter):
                    result = await adapter.generate_non_streaming(context)
                else:
                    result = await adapter.generate(context)
        except ModelProviderConnectionUnavailable:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider could not be reached before the test request was sent; retry is safe.",
                headers={
                    "Retry-After": "5",
                    "X-Lila-Retry-Safe": "true",
                },
            ) from None
        except ModelProviderConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=exc.public_detail,
            ) from None
        except ModelProviderUnavailable:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider test outcome is unavailable; the provider may have received the request.",
                headers={
                    "Retry-After": "5",
                    "X-Lila-Outcome-Unknown": "true",
                },
            ) from None
        except ModelAdapterContractError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Lila provider returned an unsupported chat-completion response",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider chat test is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        return ProviderChatTestResponse(
            provider_id=result.provider_id or config.provider_id,
            model_id=result.model_id or config.model_id,
            chat_completion_verified=True,
            response_characters=len(result.text),
        )

    @app.get(
        "/v1/lila/conversations/{conversation_id}/model",
        response_model=ConversationModelSelectionResponse,
    )
    async def get_lila_conversation_model(
        conversation_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        await require_lila_provider_registry(request, user_id, read_only=True)
        store = request.app.state.lila_store
        if store is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila conversation model selection is not configured",
            )
        if not conversation_id.strip() or len(conversation_id) > 128:
            raise HTTPException(status_code=422, detail="Conversation ID is invalid")
        try:
            selection = await store.get_conversation_model(
                principal_id=user_id,
                conversation_id=conversation_id,
            )
        except ValueError:
            raise HTTPException(status_code=422, detail="Conversation ID is invalid") from None
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Lila conversation model selection is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if selection is None:
            return ConversationModelSelectionResponse(
                conversation_id=conversation_id,
                selected=False,
            )
        return ConversationModelSelectionResponse(
            conversation_id=conversation_id,
            selected=True,
            provider_id=selection["provider_id"],
            model_id=selection["model_id"],
        )

    @app.put(
        "/v1/lila/conversations/{conversation_id}/model",
        response_model=ConversationModelSelectionResponse,
    )
    async def set_lila_conversation_model(
        conversation_id: str,
        payload: ConversationModelSelectionRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        registry = await require_lila_provider_registry(request, user_id)
        store = request.app.state.lila_store
        if store is None:
            raise HTTPException(
                status_code=503,
                detail="Lila conversation model selection is not configured",
            )
        if not conversation_id.strip() or len(conversation_id) > 128:
            raise HTTPException(status_code=422, detail="Conversation ID is invalid")

        try:
            record = await registry.get_provider(
                principal_id=user_id,
                provider_id=payload.provider_id,
            )
        except ValueError:
            raise HTTPException(status_code=422, detail="Provider identifier is invalid") from None
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Lila provider catalog is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if record is None:
            raise HTTPException(status_code=404, detail="Lila provider not found")
        if not record.get("enabled"):
            raise HTTPException(status_code=409, detail="Lila provider is disabled")

        try:
            provider_type = str(record["provider_type"])
            validate_provider_endpoint(provider_type, str(record["base_url"]))
            config = OpenAICompatibleConfig(
                provider_id=payload.provider_id,
                base_url=str(record["base_url"]),
                model_id=payload.model_id,
                api_key=record.get("api_key"),
                timeout_seconds=float(record["timeout_seconds"]),
                system_prompt=request.app.state.settings.lila_system_prompt,
            )
            client = request.app.state.lila_provider_http_client_factory(
                provider_type,
                float(record["timeout_seconds"]),
            )
            async with client:
                adapter = create_provider_model_adapter(client, provider_type, config)
                discovered_models = await adapter.discover_models()
        except ModelProviderConfigurationError as exc:
            raise HTTPException(status_code=502, detail=exc.public_detail) from None
        except ModelProviderUnavailable:
            raise HTTPException(
                status_code=503,
                detail="Lila model endpoint is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        except ModelAdapterContractError:
            raise HTTPException(
                status_code=502,
                detail="Lila model provider returned an invalid model catalog",
            ) from None
        except (KeyError, TypeError, ValueError):
            raise HTTPException(status_code=422, detail="Stored Lila provider configuration is invalid") from None
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Lila model selection is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        if discovered_models is not None and payload.model_id not in discovered_models:
            raise HTTPException(
                status_code=422,
                detail="The selected model is not available from this provider",
            )
        try:
            await store.set_conversation_model(
                principal_id=user_id,
                conversation_id=conversation_id,
                provider_id=payload.provider_id,
                model_id=payload.model_id,
            )
        except ProviderNotFound:
            raise HTTPException(status_code=404, detail="Lila provider not found") from None
        except ProviderDisabled:
            raise HTTPException(status_code=409, detail="Lila provider is disabled") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Lila model selection is invalid") from None
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Lila model selection is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        return ConversationModelSelectionResponse(
            conversation_id=conversation_id,
            selected=True,
            provider_id=payload.provider_id,
            model_id=payload.model_id,
        )

    @app.post(
        "/v1/lila/provider/probe",
        response_model=ProviderModelDiscoveryResponse,
    )
    async def probe_lila_provider(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        """Probe only the configured /models endpoint; never issue a generation."""
        adapter: OpenAICompatibleModelAdapter | None = request.app.state.lila_provider_adapter
        if adapter is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila model provider is not configured",
            )

        # Reuse the per-user Lila quota to bound outbound discovery requests.
        try:
            await request.app.state.lila_turn_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider discovery is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        try:
            model_ids = await adapter.discover_models()
        except ModelProviderConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=exc.public_detail,
            ) from None
        except ModelProviderUnavailable:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila model endpoint is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        except ModelAdapterContractError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Lila model provider returned an invalid model catalog",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider discovery is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        return ProviderModelDiscoveryResponse(
            provider_id=adapter.provider_id,
            configured_model_id=adapter.model_id,
            models_endpoint_responded=True,
            model_discovery_supported=model_ids is not None,
            model_ids=list(model_ids or ()),
            chat_completion_verified=False,
        )

    @app.get(
        "/v1/lila/conversations/{conversation_id}/turns/{idempotency_key}",
        response_model=IdempotentTurnStatusResponse,
    )
    async def get_lila_turn_result(
        conversation_id: str,
        idempotency_key: UUID,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        """Reconcile a possibly lost turn response without invoking the model again."""
        store = request.app.state.lila_store
        if store is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila turn result storage is not configured",
            )
        if not conversation_id.strip() or len(conversation_id) > 128:
            raise HTTPException(status_code=422, detail="Conversation ID is invalid")
        try:
            await request.app.state.lila_turn_result_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila turn status is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        try:
            turn_status, response = await store.get_idempotent_turn_result(
                principal_id=user_id,
                conversation_id=conversation_id,
                idempotency_key=str(idempotency_key),
            )
        except ValueError:
            raise HTTPException(status_code=422, detail="Lila turn identifier is invalid") from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila turn status is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if turn_status == "not_found":
            raise HTTPException(status_code=404, detail="Lila turn result not found")
        return IdempotentTurnStatusResponse(
            conversation_id=conversation_id,
            status=turn_status,
            response=response,
        )

    if recovery_installation_id is not None:
        async def recovery_budget(request: Request, user_id: str) -> None:
            try:
                await request.app.state.lila_turn_result_rate_limiter.check(user_id)
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(status_code=503, detail="Lila turn status is temporarily unavailable") from None

        @app.get("/v1/lila/conversations/{conversation_id}/recovery-context")
        async def get_lila_recovery_context(
            conversation_id: str,
            request: Request,
            user_id: Annotated[str, Depends(current_user)],
        ):
            """Describe only the configured loopback path, not provider availability."""
            if not conversation_id.strip() or len(conversation_id) > 128:
                raise HTTPException(status_code=422, detail="Conversation ID is invalid")
            await recovery_budget(request, user_id)
            store = request.app.state.lila_store
            registry = request.app.state.lila_provider_registry
            config = request.app.state.lila_provider_config
            unavailable = "Lila recovery context is not confirmed"
            if store is None or registry is None or config is None or not config.is_local_endpoint:
                raise HTTPException(status_code=503, detail=unavailable)
            try:
                has_selection = await store.get_conversation_model(
                    principal_id=user_id, conversation_id=conversation_id,
                ) is not None
                if has_selection or await registry.list_providers(principal_id=user_id):
                    raise HTTPException(status_code=503, detail=unavailable)
                generation = await store.read_bound_recovery_generation(recovery_installation_id)
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(status_code=503, detail=unavailable) from None
            if generation is not None and not isinstance(generation, UUID):
                raise HTTPException(status_code=503, detail=unavailable)
            return JSONResponse({
                "store": str(recovery_installation_id),
                "generation": "normal" if generation is None else str(generation),
                "owner": user_id, "chat": conversation_id,
                "provider": config.provider_id, "model": config.model_id,
            }, headers={"Cache-Control": "no-store"})

        @app.get("/v1/lila/conversations/{conversation_id}/recovery/{idempotency_key}")
        async def get_bound_lila_receipt(
            conversation_id: str,
            idempotency_key: UUID,
            request: Request,
            user_id: Annotated[str, Depends(current_user)],
        ):
            """Opt-in receipt with the scope of the exact SQLite read snapshot."""
            if not conversation_id.strip() or len(conversation_id) > 128:
                raise HTTPException(status_code=422, detail="Conversation ID is invalid")
            read_receipt = getattr(request.app.state.lila_store, "read_recovery_receipt", None)
            if not callable(read_receipt):
                raise HTTPException(status_code=503, detail="Lila turn status is temporarily unavailable")
            await recovery_budget(request, user_id)
            try:
                generation, turn_status, response = await read_receipt(
                    principal_id=user_id, conversation_id=conversation_id,
                    idempotency_key=str(idempotency_key), expected_installation_id=recovery_installation_id,
                )
            except ValueError:
                raise HTTPException(status_code=422, detail="Lila turn identifier is invalid") from None
            except Exception:
                raise HTTPException(status_code=503, detail="Lila turn status is temporarily unavailable") from None
            if turn_status == "not_found":
                raise HTTPException(status_code=404, detail="Lila turn result not found")
            if turn_status == "completed":
                valid = (isinstance(response, CoreTurnResponse) and response.conversation_id == conversation_id
                         and bool(response.provider_id and response.model_id))
            else:
                valid = turn_status == "pending" and response is None
            if not valid or (generation is not None and not isinstance(generation, UUID)):
                raise HTTPException(status_code=503, detail="Lila turn status is temporarily unavailable")
            payload = {
                "scope": {
                    "store": str(recovery_installation_id),
                    "generation": "normal" if generation is None else str(generation),
                    "owner": user_id, "chat": conversation_id,
                    "provider": response.provider_id if response else None,
                    "model": response.model_id if response else None,
                },
                "idempotency_key": str(idempotency_key),
                "conversation_id": conversation_id,
                "status": turn_status,
                "response": response.model_dump(mode="json") if response else None,
            }
            return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    async def require_lila_profile_store(request: Request, user_id: str) -> SqliteLilaStore:
        store = request.app.state.lila_store
        if store is None:
            raise HTTPException(503, "Lila character profile storage is not configured")
        try:
            await request.app.state.lila_turn_result_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "Lila character profile is temporarily unavailable") from None
        return store

    @app.get(
        "/v1/lila/continuity", response_model=LilaContinuitySnapshot, response_model_exclude_none=True,
    )
    async def get_lila_continuity(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            return await store.load_continuity_snapshot(principal_id=user_id)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila continuity is temporarily unavailable") from None

    @app.get("/v1/lila/self-model", response_model=SelfModelSnapshot)
    async def get_lila_self_model(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        conversation_id: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    ):
        store = await require_lila_profile_store(request, user_id)
        runtime = RuntimeSelfModel()
        try:
            resolver = request.app.state.lila_adapter_resolver
            if conversation_id is not None and resolver is not None:
                try:
                    adapter = await resolver(user_id, conversation_id)
                except (ProviderSelectionRequired, SelectedProviderUnavailable):
                    pass
                else:
                    runtime = RuntimeSelfModel(
                        selected_provider_id=getattr(adapter, "provider_id", None),
                        selected_model_id=getattr(adapter, "model_id", None),
                    )
            return await store.load_self_model(user_id, runtime)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila self-model is temporarily unavailable") from None

    @app.get("/v1/lila/continuity/state", response_model=tuple[ContinuityRevision, ...])
    async def list_lila_continuity_state(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
        after: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            return await store.load_continuity_records(user_id, limit=limit, after=after)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila continuity state is temporarily unavailable") from None

    @app.get("/v1/lila/continuity/state/{record_id}", response_model=ContinuityRevision)
    async def get_lila_continuity_record(
        record_id: Annotated[str, Path(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9._-]+$")],
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        revision: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            record = await store.get_continuity_record(user_id, record_id, revision=revision)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila continuity state is temporarily unavailable") from None
        if record is None:
            raise HTTPException(404, "Lila continuity record not found")
        return record

    @app.put("/v1/lila/continuity/state", response_model=tuple[ContinuityRevision, ...])
    async def put_lila_continuity_state(
        transition: ContinuityTransition, request: Request, user_id: Annotated[str, Depends(current_user)],
    ):
        store = await require_lila_profile_store(request, user_id)
        if len({change.record_id for change in transition.changes}) != len(transition.changes):
            raise HTTPException(422, "Continuity records cannot repeat in a transition")
        try:
            return await store.update_continuity(user_id, transition.changes)
        except ContinuityConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila continuity state is temporarily unavailable") from None

    @app.get("/v1/lila/identity", response_model=IdentityRevision)
    async def get_lila_identity(request: Request, user_id: Annotated[str, Depends(current_user)]):
        store = await require_lila_profile_store(request, user_id)
        try:
            return await store.get_identity(user_id)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila identity is temporarily unavailable") from None

    @app.get("/v1/lila/identity/revisions/{revision}", response_model=IdentityRevision)
    async def get_lila_identity_revision(
        revision: Annotated[int, Path(ge=1, le=2**63 - 1)],
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            return await store.get_identity(user_id, revision=revision)
        except IdentityRevisionNotFound:
            raise HTTPException(404, "Lila identity revision not found") from None
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila identity is temporarily unavailable") from None

    @app.put("/v1/lila/identity", response_model=IdentityRevision)
    async def put_lila_identity(
        edit: IdentityEdit, request: Request, user_id: Annotated[str, Depends(current_user)],
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            return await store.update_identity(
                principal_id=user_id, expected_revision=edit.expected_revision, attributes=edit.attributes,
            )
        except IdentityVersionConflict:
            raise HTTPException(409, "Lila identity revision has changed") from None
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila identity is temporarily unavailable") from None

    @app.post("/v1/lila/identity/rollback", response_model=IdentityRevision)
    async def rollback_lila_identity(
        rollback: IdentityRollback, request: Request, user_id: Annotated[str, Depends(current_user)],
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            return await store.rollback_identity(
                principal_id=user_id, expected_revision=rollback.expected_revision,
                restore_revision=rollback.restore_revision,
            )
        except IdentityRevisionNotFound:
            raise HTTPException(404, "Lila identity revision not found") from None
        except IdentityVersionConflict:
            raise HTTPException(409, "Lila identity revision has changed") from None
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila identity is temporarily unavailable") from None

    @app.get("/v1/lila/identity/proposals")
    async def list_lila_identity_proposals(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        limit: Annotated[int, Query(ge=1, le=50)] = 50,
        after: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
    ):
        """Owner-only review directory; bounded scan, no inference or mutation.

        An empty page may still have a continuation because some continuity
        records are not proposals. Do not equate that page with an empty archive.
        """
        store = await require_lila_profile_store(request, user_id)
        try:
            rows = await store.load_continuity_records(user_id, limit=limit + 1, after=after)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila identity proposals are temporarily unavailable") from None
        visible = rows[:limit]
        return JSONResponse({
            "proposals": [r.model_dump(mode="json") for r in visible if r.value.kind == "identity_proposal"],
            "next_after": visible[-1].record_id if len(rows) > limit else None,
        }, headers={"Cache-Control": "no-store"})

    @app.post("/v1/lila/identity/proposals", response_model=ContinuityRevision)
    async def propose_lila_identity(
        proposal: IdentityProposalRequest, request: Request, user_id: Annotated[str, Depends(current_user)],
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            return await store.propose_identity(user_id, proposal)
        except (ContinuityConflict, IdentityVersionConflict) as exc:
            raise HTTPException(409, str(exc)) from None
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila identity is temporarily unavailable") from None

    @app.post("/v1/lila/identity/proposals/{record_id}/review", response_model=ContinuityRevision)
    async def review_lila_identity_proposal(
        record_id: Annotated[str, Path(pattern=r"^proposal-[a-f0-9]{32}$")],
        review: IdentityProposalReview,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            return await store.review_identity_proposal(user_id, record_id, accept=review.accept)
        except LookupError:
            raise HTTPException(404, "Lila identity proposal not found") from None
        except (ContinuityConflict, IdentityVersionConflict) as exc:
            raise HTTPException(409, str(exc)) from None
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila identity is temporarily unavailable") from None

    @app.get("/v1/lila/character-profile", response_model=LilaCharacterProfile)
    async def get_lila_character_profile(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            return await store.get_character_profile(user_id)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila character profile is temporarily unavailable") from None

    @app.put("/v1/lila/character-profile", response_model=LilaCharacterProfile)
    async def put_lila_character_profile(
        profile: LilaCharacterProfile,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        store = await require_lila_profile_store(request, user_id)
        try:
            await store.save_character_profile(principal_id=user_id, profile=profile)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Lila character profile is temporarily unavailable") from None
        return profile

    @app.get("/v1/lila/models")
    async def list_lila_models(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        provider_config = request.app.state.lila_provider_config
        if provider_config is None:
            raise HTTPException(status_code=503, detail="Lila model provider is not configured")
        adapter = OpenAICompatibleModelAdapter(request.app.state.lila_operator_http_client, provider_config)
        try:
            await request.app.state.lila_turn_rate_limiter.check(user_id)
            model_ids = await adapter.list_models()
        except HTTPException:
            raise
        except ModelProviderConfigurationError as exc:
            raise HTTPException(status_code=502, detail=exc.public_detail) from None
        except ModelProviderUnavailable:
            raise HTTPException(
                status_code=503,
                detail="Lila model provider is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        except ModelAdapterContractError:
            raise HTTPException(
                status_code=502, detail="Lila model provider returned an invalid catalog",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=503,
                detail="Lila model catalog is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        return {
            "provider_id": provider_config.provider_id,
            "models": [{"id": model_id} for model_id in model_ids],
        }

    @app.get("/v1/lila/turn-route-capabilities")
    async def lila_turn_route_capabilities(
        user_id: Annotated[str, Depends(current_user)],
    ):
        return {"expected_owner_route": "v1"}

    @app.post("/v1/lila/turns", response_model=CoreTurnResponse)
    async def create_lila_turn(
        payload: CoreTurnRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
    ):
        service: CoreTurnService | None = request.app.state.lila_core_service
        if service is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila Core is not configured",
            )
        try:
            await request.app.state.lila_turn_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila turn service temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from exc

        try:
            replay = await lookup_selected_turn(request, payload, user_id, idempotency_key)
            if replay is not None:
                return replay
            service = await service_for_model(request, payload, user_id)
            if service is None:
                raise HTTPException(status_code=503, detail="Lila Core is not configured")
            if idempotency_key is None:
                return await service.handle(payload, principal_id=user_id)
            return await service.handle(
                payload,
                principal_id=user_id,
                idempotency_key=str(idempotency_key),
            )
        except HTTPException:
            raise
        except IdempotencyKeyConflict:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key was already used for a different request",
            ) from None
        except IdempotentTurnInProgress:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A turn with this Idempotency-Key is still processing; retry the same request.",
                headers={"Retry-After": "2"},
            ) from None
        except ProviderSelectionRequired:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Select a model provider for this conversation before sending a message.",
            ) from None
        except ExpectedRouteMismatch:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Conversation model selection changed or is unavailable; reconfirm the intended route.",
                headers={"X-Lila-Route-Mismatch": "true"},
            ) from None
        except SelectedProviderUnavailable:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The selected provider is unavailable or disabled; choose another provider.",
            ) from None
        except ModelProviderConnectionUnavailable:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila model provider could not be reached before generation; retry is safe.",
                headers={"Retry-After": "5", "X-Lila-Retry-Safe": "true"},
            ) from None
        except ModelProviderConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=exc.public_detail,
            ) from None
        except ModelProviderUnavailable:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila model provider outcome is unknown; it may have received the request.",
                headers={
                    "Retry-After": "5",
                    "X-Lila-Outcome-Unknown": "true",
                },
            ) from None
        except (ModelAdapterContractError, ValidationError):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Lila model returned an invalid response",
                headers={"X-Lila-Outcome-Unknown": "true"},
            ) from None
        except Exception as exc:
            # Do not expose provider, memory-store, or history-store details.
            # asyncio cancellation is a BaseException and remains propagatable.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila Core is temporarily unavailable",
            ) from exc

    @app.post("/v1/lila/turns/stream")
    async def stream_lila_turn(
        payload: CoreTurnRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    ):
        service: CoreTurnService | None = request.app.state.lila_core_service
        if service is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila Core is not configured",
            )
        try:
            await request.app.state.lila_turn_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila turn service temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from exc

        replay = None
        replay_error = None
        try:
            replay = await lookup_selected_turn(request, payload, user_id, idempotency_key)
        except (IdempotencyKeyConflict, IdempotentTurnInProgress) as exc:
            replay_error = exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Lila Core is temporarily unavailable") from exc

        if replay is None and replay_error is None:
            try:
                service = await service_for_model(request, payload, user_id)
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(status_code=503, detail="Lila Core is temporarily unavailable") from None
            if service is None:
                raise HTTPException(status_code=503, detail="Lila Core is not configured")
        events: asyncio.Queue[tuple[str, object]] = asyncio.Queue(maxsize=8)

        def encode_event(event_type: str, payload: object) -> bytes:
            data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            return f"event: {event_type}\ndata: {data}\n\n".encode("utf-8")

        async def emit_delta(text: str) -> None:
            await events.put(("delta", {"text": text}))

        async def run_turn() -> None:
            try:
                if replay_error is not None:
                    raise replay_error
                if replay is not None:
                    response = replay
                    await emit_delta(replay.text)
                else:
                    response = await service.handle(
                        payload,
                        principal_id=user_id,
                        idempotency_key=str(idempotency_key),
                        emit_delta=emit_delta,
                    )
            except IdempotencyKeyConflict:
                error = {
                    "status": status.HTTP_409_CONFLICT,
                    "detail": "Idempotency-Key was already used for a different request",
                }
            except IdempotentTurnInProgress:
                error = {
                    "status": status.HTTP_409_CONFLICT,
                    "detail": "A turn with this Idempotency-Key is still processing; retry the same request.",
                }
            except ProviderSelectionRequired:
                error = {
                    "status": status.HTTP_409_CONFLICT,
                    "detail": "Select a model provider for this conversation before sending a message.",
                }
            except ExpectedRouteMismatch:
                error = {
                    "status": status.HTTP_409_CONFLICT,
                    "detail": "Conversation model selection changed or is unavailable; reconfirm the intended route.",
                    "reason": "route_mismatch",
                }
            except SelectedProviderUnavailable:
                error = {
                    "status": status.HTTP_409_CONFLICT,
                    "detail": "The selected provider is unavailable or disabled; choose another provider.",
                }
            except ModelProviderConnectionUnavailable:
                error = {
                    "status": status.HTTP_503_SERVICE_UNAVAILABLE,
                    "detail": "Lila model provider could not be reached before generation; retry is safe.",
                }
            except ModelProviderConfigurationError as exc:
                error = {"status": status.HTTP_502_BAD_GATEWAY, "detail": exc.public_detail}
            except ModelProviderUnavailable:
                error = {
                    "status": status.HTTP_503_SERVICE_UNAVAILABLE,
                    "detail": "Lila model provider is temporarily unavailable",
                }
            except (ModelAdapterContractError, ValidationError):
                error = {
                    "status": status.HTTP_502_BAD_GATEWAY,
                    "detail": "Lila model returned an invalid response",
                }
            except Exception:
                error = {
                    "status": status.HTTP_503_SERVICE_UNAVAILABLE,
                    "detail": "Lila Core is temporarily unavailable",
                }
            else:
                await events.put(("completed", {"response": response.model_dump(mode="json")}))
                return
            await events.put(("error", error))

        async def event_stream():
            producer = asyncio.create_task(run_turn())
            try:
                while True:
                    event_type, payload = await events.get()
                    yield encode_event(event_type, payload)
                    if event_type in {"completed", "error"}:
                        break
            finally:
                if not producer.done():
                    producer.cancel()
                # The response scope is cancelled on client disconnect. Shield
                # the join so it cannot interrupt the producer's HTTP cleanup
                # with a second cancellation.
                with anyio.CancelScope(shield=True):
                    try:
                        await producer
                    except asyncio.CancelledError:
                        pass

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/v1/realtime/sessions", response_model=CreateSessionResponse)
    async def create_realtime_session(
        payload: CreateSessionRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        config: Settings = request.app.state.settings
        if not config.openai_api_key or not config.safety_identifier_hmac_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Realtime provider is not configured",
            )
        if payload.character_id not in config.allowed_character_ids:
            raise HTTPException(status_code=422, detail="Requested character is not available")
        provider_voice_id = VOICE_ID_ALIASES.get(payload.voice_id, payload.voice_id)
        if provider_voice_id not in config.allowed_voices:
            raise HTTPException(status_code=422, detail="Requested voice is not available")

        await request.app.state.rate_limiter.check(user_id)
        galaxy_session_id = uuid.uuid4().hex
        try:
            reserved = await request.app.state.session_registry.reserve(user_id, galaxy_session_id)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Realtime session service temporarily unavailable", headers={"Retry-After": "5"}) from exc
        if not reserved:
            raise HTTPException(status_code=429, detail="Maximum active realtime sessions reached", headers={"Retry-After": str(config.session_lease_seconds)})

        provider_body = {
            "expires_after": {
                "anchor": "created_at",
                "seconds": config.client_secret_ttl_seconds,
            },
            "session": {
                "type": "realtime",
                "model": config.realtime_model,
                "instructions": SERVER_INSTRUCTIONS,
                "output_modalities": ["audio"],
                "audio": {"output": {"voice": provider_voice_id}},
            },
        }
        headers = {
            "Authorization": f"Bearer {config.openai_api_key}",
            "Content-Type": "application/json",
            "OpenAI-Safety-Identifier": safety_identifier(
                user_id, config.safety_identifier_hmac_key
            ),
        }

        try:
            response = await request.app.state.http_client.post(
                "https://api.openai.com/v1/realtime/client_secrets",
                json=provider_body,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
            secret = data.get("value")
            expires_at = data.get("expires_at")
            provider_session_id = (data.get("session") or {}).get("id")
            if not isinstance(secret, str) or not secret or not isinstance(expires_at, int) or not isinstance(provider_session_id, str) or not provider_session_id:
                raise ValueError("Unexpected provider response")
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            try:
                await request.app.state.session_registry.close(user_id, galaxy_session_id)
            except Exception as cleanup_exc:
                logger.error("realtime_session_cleanup_failed")
                raise HTTPException(
                    status_code=503,
                    detail="Realtime session service temporarily unavailable",
                    headers={"Retry-After": "5"},
                ) from cleanup_exc
            raise HTTPException(
                status_code=502,
                detail="Realtime session provider is temporarily unavailable",
            ) from exc

        return CreateSessionResponse(
            client_secret=secret,
            expires_at_epoch_millis=expires_at * 1000,
            session_id=galaxy_session_id,
        )

    @app.post("/v1/realtime/sessions/{session_id}/heartbeat")
    async def heartbeat_realtime_session(
        session_id: str, request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        try:
            renewed = await request.app.state.session_registry.heartbeat(user_id, session_id)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Realtime session service temporarily unavailable", headers={"Retry-After": "5"}) from exc
        if not renewed:
            raise HTTPException(status_code=404, detail="Realtime session not found")
        return {"status": "active", "lease_seconds": request.app.state.settings.session_lease_seconds}

    @app.delete("/v1/realtime/sessions/{session_id}")
    async def close_realtime_session(
        session_id: str, request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        try:
            await request.app.state.session_registry.close(user_id, session_id)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="Realtime session service temporarily unavailable", headers={"Retry-After": "5"}) from exc
        return {"status": "closed"}

    app.include_router(task_router(current_user))
    app.include_router(experience_router(current_user))
    return app


app = create_app()
