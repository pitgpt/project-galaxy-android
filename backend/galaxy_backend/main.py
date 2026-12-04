import json
import logging
import math
import time
import uuid
from uuid import UUID
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated, Any, Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .lila_core.contracts import (
    ConversationHistoryPage,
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
from .lila_core.context import AssembledContext, ContextAssembler
from .lila_core.embeddings import EmbeddingError, ManagedEmbeddingAdapter
from .lila_core.semantic_memory import SemanticMemorySearch, merge_memory_rankings
from .lila_core.identity import CanonicalIdentityRepository, IdentityRepository, IdentitySnapshot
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
    MemoryConsolidationPlan,
    MemoryCorrectionConflict,
    MemoryLink,
    MemoryLinkTargetNotFound,
    MemoryProvenance,
    MemorySnippet,
    MemoryVectorBackfillLeaseLost,
    MemoryVectorBackfillStatus,
    StoredMemoryRecord,
)
from .lila_core.provider_registry import validate_provider_endpoint
from .lila_core.provider_egress import create_provider_http_client
from .lila_core.service import CoreTurnService, ModelAdapterContractError
from .lila_core.provider_routing import (
    OwnerScopedModelAdapterResolver,
    ProviderSelectionRequired,
    SelectedFallbackProviderUnavailable,
    SelectedProviderUnavailable,
    create_provider_model_adapter,
)
from .lila_core.image_generation import (
    ComfyUiFailure,
    ComfyUiProviderConfigRequest,
    ImageGenerationHistoryResponse,
    ImageGenerationJobResponse,
    ImageGenerationRequest,
    ImageProviderConnectionTestResponse,
    ImageProviderConfigurationResponse,
    ImageProviderNotConfigured,
    ImageProviderSummary,
    ImageJobNotCancellable,
)
from .lila_core.image_store import (
    ImageIdempotencyConflict,
    ImageJobNotFound,
    SqliteLilaImageStore,
)
from .lila_core.image_generation import LilaImageGenerationService
from .lila_core.sqlite_store import (
    ProviderAlreadyExists,
    ProviderDisabled,
    ProviderLimitExceeded,
    ProviderNotFound,
    SqliteLilaStore,
)
from redis.asyncio import Redis

from .config import Settings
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


MAX_REALTIME_SESSION_RESPONSE_BYTES = 16 * 1024
LILA_MEMORY_BACKFILL_BATCHES_PER_MINUTE = 1
LILA_MEMORY_BACKFILL_BATCHES_PER_DAY = 32
LILA_MEMORY_BACKFILL_API_REQUESTS_PER_MINUTE = 30
LILA_MEMORY_BACKFILL_API_REQUESTS_PER_DAY = 1_440


async def _read_bounded_json_response(response: httpx.Response, max_bytes: int) -> Any:
    """Read and parse a small upstream JSON response without unbounded buffering."""
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except (TypeError, ValueError):
            raise ValueError("Unexpected provider response") from None
        if declared_length < 0 or declared_length > max_bytes:
            raise ValueError("Realtime provider response exceeds size limit")

    raw = bytearray()
    try:
        async for chunk in response.aiter_bytes(chunk_size=4096):
            if len(raw) + len(chunk) > max_bytes:
                raise ValueError("Realtime provider response exceeds size limit")
            raw.extend(chunk)
        return json.loads(raw)
    finally:
        raw[:] = b"\x00" * len(raw)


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
    """Owner-authenticated memory data; provenance is assigned by the server."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=4_000)
    memory_type: Literal["episodic", "semantic", "identity", "procedural"] = "semantic"
    status: Literal[
        "confirmed",
        "hypothesis",
        "preference",
        "stale",
        "superseded",
        "unreviewed",
    ] = "unreviewed"
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    valid_from_epoch_millis: int | None = Field(default=None, ge=0)
    valid_until_epoch_millis: int | None = Field(default=None, ge=0)

    @field_validator("content")
    @classmethod
    def reject_blank_memory(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("memory content must contain non-whitespace characters")
        return value


class LilaMemoryUpsertResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: str = Field(min_length=1, max_length=128)
    saved: bool = True


class LilaMemoryCorrectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    previous_memory_id: str = Field(min_length=1, max_length=128)
    memory_id: str = Field(min_length=1, max_length=128)
    corrected: bool = True


class LilaMemoryDeleteResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_id: str = Field(min_length=1, max_length=128)
    deleted: bool


class LilaMemorySearchItem(BaseModel):
    """Stable public projection; internal memory metadata stays Core-owned."""

    model_config = ConfigDict(extra="forbid")

    memory_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=4_000)


class LilaMemorySearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memories: list[LilaMemorySearchItem] = Field(default_factory=list, max_length=20)


class LilaMemoryBackfillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_size: int = Field(default=16, ge=1, le=16)


class LilaMemoryBackfillStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["not_started", "running", "busy", "complete"]
    scanned_count: int = Field(ge=0)
    remaining_count: int = Field(ge=0)
    updated_at_epoch_millis: int = Field(ge=0)


class LilaMemoryBackfillBatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["progressed", "busy", "complete"]
    scanned_count: int = Field(default=0, ge=0)
    embedded_count: int = Field(default=0, ge=0)
    skipped_count: int = Field(default=0, ge=0)
    complete: bool = False


class LilaMemoryBackfillRunResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: LilaMemoryBackfillStatusResponse
    batch: LilaMemoryBackfillBatchResponse


def create_app(
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    authenticator: JwtAuthenticator | None = None,
    rate_limiter: Any | None = None,
    session_registry: Any | None = None,
    lila_core_service: CoreTurnService | None = None,
    lila_turn_rate_limiter: Any | None = None,
    lila_turn_status_rate_limiter: Any | None = None,
    lila_history_reader: Any | None = None,
    lila_provider_adapter: OpenAICompatibleModelAdapter | None = None,
    lila_provider_registry: Any | None = None,
    lila_provider_http_client_factory: Any | None = None,
    lila_store: Any | None = None,
    lila_memory_reader: Any | None = None,
    lila_memory_writer: Any | None = None,
    lila_memory_embedding_adapter: Any | None = None,
    lila_image_store: SqliteLilaImageStore | None = None,
    lila_image_service: LilaImageGenerationService | None = None,
    lila_image_read_rate_limiter: Any | None = None,
    lila_memory_backfill_rate_limiter: Any | None = None,
    lila_memory_backfill_api_rate_limiter: Any | None = None,
    lila_identity_repository: IdentityRepository | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings or Settings.from_env()
        if app.state.lila_provider_http_client_factory is None:
            app.state.lila_provider_http_client_factory = partial(
                create_provider_http_client,
                local_allowed_ports=app.state.settings.lila_local_provider_ports,
            )
        app.state.http_client = http_client or httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0))
        app.state.owns_http_client = http_client is None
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

        # Status reconciliation has its own per-user budget so a turn quota
        # rejection cannot also block the read needed to recover a committed answer.
        if app.state.settings.environment == "production":
            app.state.lila_turn_status_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                app.state.settings.lila_turns_per_minute,
                app.state.settings.lila_turns_per_day,
                key_prefix="galaxy:lila:turn-status",
            )
        elif lila_turn_status_rate_limiter is not None:
            app.state.lila_turn_status_rate_limiter = lila_turn_status_rate_limiter
        elif app.state.redis is not None:
            app.state.lila_turn_status_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                app.state.settings.lila_turns_per_minute,
                app.state.settings.lila_turns_per_day,
                key_prefix="galaxy:lila:turn-status",
            )
        else:
            app.state.lila_turn_status_rate_limiter = InMemoryLilaTurnRateLimiter(
                app.state.settings.lila_turns_per_minute,
                app.state.settings.lila_turns_per_day,
            )

        if app.state.settings.environment == "production":
            app.state.lila_image_read_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                app.state.settings.lila_image_reads_per_minute,
                app.state.settings.lila_image_reads_per_day,
                key_prefix="galaxy:lila:image-reads",
            )
        elif lila_image_read_rate_limiter is not None:
            app.state.lila_image_read_rate_limiter = lila_image_read_rate_limiter
        elif app.state.redis is not None:
            app.state.lila_image_read_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                app.state.settings.lila_image_reads_per_minute,
                app.state.settings.lila_image_reads_per_day,
                key_prefix="galaxy:lila:image-reads",
            )
        else:
            app.state.lila_image_read_rate_limiter = InMemoryLilaTurnRateLimiter(
                app.state.settings.lila_image_reads_per_minute,
                app.state.settings.lila_image_reads_per_day,
            )

        # Backfill performs provider egress, so it has a separate owner budget:
        # at most one batch/minute and 32 batches/day (512 records at batch size 16).
        if app.state.settings.environment == "production":
            app.state.lila_memory_backfill_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                LILA_MEMORY_BACKFILL_BATCHES_PER_MINUTE,
                LILA_MEMORY_BACKFILL_BATCHES_PER_DAY,
                key_prefix="galaxy:lila:memory-backfill",
            )
        elif lila_memory_backfill_rate_limiter is not None:
            app.state.lila_memory_backfill_rate_limiter = lila_memory_backfill_rate_limiter
        elif app.state.redis is not None:
            app.state.lila_memory_backfill_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                LILA_MEMORY_BACKFILL_BATCHES_PER_MINUTE,
                LILA_MEMORY_BACKFILL_BATCHES_PER_DAY,
                key_prefix="galaxy:lila:memory-backfill",
            )
        else:
            app.state.lila_memory_backfill_rate_limiter = InMemoryLilaTurnRateLimiter(
                LILA_MEMORY_BACKFILL_BATCHES_PER_MINUTE,
                LILA_MEMORY_BACKFILL_BATCHES_PER_DAY,
            )

        # Status/control calls are bounded independently from both chat turns and
        # provider-egress batches. GET polling must remain available after chat quota
        # exhaustion, while repeated busy/complete POSTs still have an API budget.
        if app.state.settings.environment == "production":
            app.state.lila_memory_backfill_api_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                LILA_MEMORY_BACKFILL_API_REQUESTS_PER_MINUTE,
                LILA_MEMORY_BACKFILL_API_REQUESTS_PER_DAY,
                key_prefix="galaxy:lila:memory-backfill-api",
            )
        elif lila_memory_backfill_api_rate_limiter is not None:
            app.state.lila_memory_backfill_api_rate_limiter = lila_memory_backfill_api_rate_limiter
        elif app.state.redis is not None:
            app.state.lila_memory_backfill_api_rate_limiter = RedisLilaTurnRateLimiter(
                app.state.redis,
                LILA_MEMORY_BACKFILL_API_REQUESTS_PER_MINUTE,
                LILA_MEMORY_BACKFILL_API_REQUESTS_PER_DAY,
                key_prefix="galaxy:lila:memory-backfill-api",
            )
        else:
            app.state.lila_memory_backfill_api_rate_limiter = InMemoryLilaTurnRateLimiter(
                LILA_MEMORY_BACKFILL_API_REQUESTS_PER_MINUTE,
                LILA_MEMORY_BACKFILL_API_REQUESTS_PER_DAY,
            )

        app.state.lila_store = lila_store
        app.state.lila_history_reader = lila_history_reader
        app.state.lila_memory_reader = lila_memory_reader or lila_store
        app.state.lila_memory_writer = lila_memory_writer or lila_store
        app.state.lila_memory_embedding_adapter = lila_memory_embedding_adapter
        app.state.lila_semantic_memory_search = None
        app.state.lila_provider_adapter = lila_provider_adapter
        app.state.lila_provider_registry = lila_provider_registry
        app.state.lila_image_store = lila_image_store
        app.state.lila_image_service = lila_image_service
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
            store = lila_store or SqliteLilaStore(
                app.state.settings.lila_database_path,
                app.state.settings.lila_storage_encryption_key,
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
                )
                default_adapter = OpenAICompatibleModelAdapter(
                    app.state.http_client,
                    provider_config,
                )
            app.state.lila_provider_adapter = default_adapter
            adapter_resolver = OwnerScopedModelAdapterResolver(
                registry=app.state.lila_provider_registry,
                selection_store=store,
                default_adapter=default_adapter,
                system_prompt=app.state.settings.lila_system_prompt,
                http_client_factory=app.state.lila_provider_http_client_factory,
                local_allowed_ports=app.state.settings.lila_local_provider_ports,
            )
            embedding_adapter = app.state.lila_memory_embedding_adapter
            if (
                embedding_adapter is None
                and app.state.settings.lila_memory_embedding_is_configured
            ):
                embedding_config = OpenAICompatibleConfig(
                    provider_id="memory-embedding",
                    base_url=app.state.settings.lila_memory_embedding_base_url,
                    model_id=app.state.settings.lila_memory_embedding_model_id,
                    api_key=app.state.settings.lila_memory_embedding_api_key,
                    timeout_seconds=app.state.settings.lila_memory_embedding_timeout_seconds,
                    system_prompt=app.state.settings.lila_system_prompt,
                )
                embedding_adapter = ManagedEmbeddingAdapter(
                    provider_type=str(app.state.settings.lila_memory_embedding_provider_type),
                    config=embedding_config,
                    http_client_factory=app.state.lila_provider_http_client_factory,
                )
            app.state.lila_memory_embedding_adapter = embedding_adapter
            semantic_memory_search = None
            if (
                embedding_adapter is not None
                and callable(getattr(app.state.lila_memory_reader, "load_recent_memories", None))
            ):
                semantic_memory_search = SemanticMemorySearch(
                    app.state.lila_memory_reader,
                    embedding_adapter,
                )
            app.state.lila_semantic_memory_search = semantic_memory_search
            app.state.lila_core_service = CoreTurnService(
                ContextAssembler(
                    app.state.lila_history_reader,
                    app.state.lila_memory_reader,
                    app.state.lila_identity_repository,
                    semantic_memory_search=semantic_memory_search,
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

        image_store = lila_image_store
        if image_store is None and app.state.settings.lila_storage_is_configured:
            image_store = SqliteLilaImageStore(
                app.state.settings.lila_database_path,
                app.state.settings.lila_storage_encryption_key,
            )
        if image_store is not None:
            await image_store.initialize()
        app.state.lila_image_store = image_store
        app.state.lila_image_service = lila_image_service or (
            LilaImageGenerationService(image_store) if image_store is not None else None
        )

        yield
        if app.state.redis is not None:
            await app.state.redis.aclose()
        if app.state.owns_http_client:
            await app.state.http_client.aclose()

    app = FastAPI(title="Galaxy Backend", version="0.2.0", lifespan=lifespan)
    app.state.lila_core_service = lila_core_service
    app.state.lila_store = lila_store
    app.state.lila_history_reader = lila_history_reader
    app.state.lila_memory_reader = lila_memory_reader or lila_store
    app.state.lila_memory_writer = lila_memory_writer or lila_store
    app.state.lila_provider_adapter = lila_provider_adapter
    app.state.lila_provider_registry = lila_provider_registry
    app.state.lila_image_store = lila_image_store
    app.state.lila_image_service = lila_image_service
    app.state.lila_image_read_rate_limiter = lila_image_read_rate_limiter
    app.state.lila_memory_backfill_rate_limiter = lila_memory_backfill_rate_limiter
    app.state.lila_memory_backfill_api_rate_limiter = lila_memory_backfill_api_rate_limiter
    app.state.lila_provider_http_client_factory = lila_provider_http_client_factory
    app.state.lila_identity_repository = (
        lila_identity_repository
        if lila_identity_repository is not None
        else CanonicalIdentityRepository()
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

    def load_lila_identity_or_503(request: Request) -> IdentitySnapshot:
        """Resolve and validate the canonical Core identity without fallback."""
        repository: IdentityRepository | None = getattr(
            request.app.state,
            "lila_identity_repository",
            None,
        )
        if repository is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila identity is temporarily unavailable",
                headers={"Retry-After": "5"},
            )
        try:
            return IdentitySnapshot.model_validate(repository.get_primary_identity())
        except Exception:
            # Never substitute a generic, bundled, or provider-specific persona.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila identity is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get("/v1/lila/identity", response_model=IdentitySnapshot)
    async def get_lila_identity(
        request: Request,
        response: Response,
        user_id: Annotated[str, Depends(current_user)],
    ):
        """Return the one Core-owned identity snapshot to an authenticated client."""
        response.headers["Cache-Control"] = "no-store"
        return load_lila_identity_or_503(request)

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

    def get_lila_memory_component(request: Request, *, writer: bool):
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
        return component

    async def require_lila_memory_component(
        request: Request,
        user_id: str,
        *,
        writer: bool,
    ):
        component = get_lila_memory_component(request, writer=writer)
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

    async def check_lila_memory_backfill_api_budget(request: Request, user_id: str) -> None:
        try:
            await request.app.state.lila_memory_backfill_api_rate_limiter.check(user_id)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Lila memory backfill API rate limit exceeded",
                    headers=exc.headers,
                ) from None
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory backfill API budget is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory backfill API budget is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    async def check_lila_memory_consolidation_api_budget(
        request: Request,
        user_id: str,
    ) -> None:
        # Share the independent maintenance API quota without consuming chat
        # turns or provider-egress budget.
        try:
            await request.app.state.lila_memory_backfill_api_rate_limiter.check(user_id)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Lila memory consolidation API rate limit exceeded",
                    headers=exc.headers,
                ) from None
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory consolidation API budget is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory consolidation API budget is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    def require_lila_memory_backfill_profile(request: Request):
        settings = request.app.state.settings
        semantic_search = request.app.state.lila_semantic_memory_search
        embedding_adapter = request.app.state.lila_memory_embedding_adapter
        dimensions = settings.lila_memory_embedding_dimensions
        reader = request.app.state.lila_memory_reader
        status_reader = getattr(reader, "get_memory_vector_backfill_status", None)
        if (
            semantic_search is None
            or embedding_adapter is None
            or type(dimensions) is not int
            or not callable(status_reader)
        ):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory backfill is not configured",
            )
        return semantic_search, embedding_adapter, dimensions, status_reader

    def require_lila_memory_consolidation_profile(request: Request):
        settings = request.app.state.settings
        semantic_search = request.app.state.lila_semantic_memory_search
        dimensions = settings.lila_memory_embedding_dimensions
        if semantic_search is None or type(dimensions) is not int:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory consolidation review is not configured",
            )
        return semantic_search, dimensions

    def backfill_status_response(
        snapshot: MemoryVectorBackfillStatus,
    ) -> LilaMemoryBackfillStatusResponse:
        return LilaMemoryBackfillStatusResponse(
            state=snapshot.state,
            scanned_count=snapshot.scanned_count,
            remaining_count=snapshot.remaining_count,
            updated_at_epoch_millis=snapshot.updated_at_epoch_millis,
        )

    @app.get(
        "/v1/lila/memory/consolidation/proposals",
        response_model=MemoryConsolidationPlan,
    )
    async def get_lila_memory_consolidation_proposals(
        request: Request,
        response: Response,
        user_id: Annotated[str, Depends(current_user)],
        min_similarity: float = Query(default=0.985),
    ):
        """Return bounded, owner-scoped consolidation candidates without mutation."""
        if (
            not math.isfinite(min_similarity)
            or min_similarity < 0.95
            or min_similarity > 1.0
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory consolidation request is invalid",
            )
        get_lila_memory_component(request, writer=False)
        await check_lila_memory_consolidation_api_budget(request, user_id)
        semantic_search, dimensions = require_lila_memory_consolidation_profile(request)
        try:
            plan = await semantic_search.propose_consolidation(
                principal_id=user_id,
                dimensions=dimensions,
                min_similarity=min_similarity,
            )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory consolidation request is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory consolidation review is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        response.headers["Cache-Control"] = "no-store"
        return plan

    @app.get(
        "/v1/lila/memory/vector-backfill",
        response_model=LilaMemoryBackfillStatusResponse,
    )
    async def get_lila_memory_vector_backfill_status(
        request: Request,
        response: Response,
        user_id: Annotated[str, Depends(current_user)],
    ):
        get_lila_memory_component(request, writer=False)
        await check_lila_memory_backfill_api_budget(request, user_id)
        _, embedding_adapter, dimensions, status_reader = require_lila_memory_backfill_profile(request)
        try:
            snapshot = await status_reader(
                principal_id=user_id,
                provider_id=embedding_adapter.provider_id,
                model_id=embedding_adapter.model_id,
                dimensions=dimensions,
            )
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory backfill status is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        response.headers["Cache-Control"] = "no-store"
        return backfill_status_response(snapshot)

    @app.post(
        "/v1/lila/memory/vector-backfill",
        response_model=LilaMemoryBackfillRunResponse,
    )
    async def run_lila_memory_vector_backfill(
        payload: LilaMemoryBackfillRequest,
        request: Request,
        response: Response,
        user_id: Annotated[str, Depends(current_user)],
    ):
        get_lila_memory_component(request, writer=False)
        await check_lila_memory_backfill_api_budget(request, user_id)
        semantic_search, embedding_adapter, dimensions, status_reader = require_lila_memory_backfill_profile(request)
        try:
            current = await status_reader(
                principal_id=user_id,
                provider_id=embedding_adapter.provider_id,
                model_id=embedding_adapter.model_id,
                dimensions=dimensions,
            )
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory backfill status is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        # A completed or currently leased profile is idempotent and consumes no
        # provider budget. The next explicit request resumes only an expired lease.
        if current.state in {"busy", "complete"}:
            batch_state = "busy" if current.state == "busy" else "complete"
            response.headers["Cache-Control"] = "no-store"
            return LilaMemoryBackfillRunResponse(
                status=backfill_status_response(current),
                batch=LilaMemoryBackfillBatchResponse(
                    state=batch_state,
                    complete=batch_state == "complete",
                ),
            )

        try:
            await request.app.state.lila_memory_backfill_rate_limiter.check(user_id)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Lila memory backfill budget exceeded",
                    headers=exc.headers,
                ) from None
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory backfill budget is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        try:
            batch = await semantic_search.backfill_once(
                principal_id=user_id,
                dimensions=dimensions,
                batch_size=payload.batch_size,
            )
            snapshot = await status_reader(
                principal_id=user_id,
                provider_id=embedding_adapter.provider_id,
                model_id=embedding_adapter.model_id,
                dimensions=dimensions,
            )
        except MemoryVectorBackfillLeaseLost:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Lila memory changed while backfill was running; refresh status before continuing",
            ) from None
        except EmbeddingError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory embedding provider is temporarily unavailable",
                headers={"Retry-After": "60"},
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory backfill is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        response.headers["Cache-Control"] = "no-store"
        return LilaMemoryBackfillRunResponse(
            status=backfill_status_response(snapshot),
            batch=LilaMemoryBackfillBatchResponse(
                state=batch.state,
                scanned_count=batch.scanned_count,
                embedded_count=batch.embedded_count,
                skipped_count=batch.skipped_count,
                complete=batch.complete,
            ),
        )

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
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory identifier is invalid",
            )
        writer = await require_lila_memory_component(request, user_id, writer=True)
        try:
            memory = MemorySnippet(
                memory_id=memory_id,
                content=payload.content,
                memory_type=payload.memory_type,
                status=payload.status,
                confidence=payload.confidence,
                importance=payload.importance,
                provenance=MemoryProvenance(
                    source="user_statement",
                    recorded_at_epoch_millis=int(time.time() * 1000),
                ),
                valid_from_epoch_millis=payload.valid_from_epoch_millis,
                valid_until_epoch_millis=payload.valid_until_epoch_millis,
            )
        except ValidationError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory record is invalid",
            ) from None
        try:
            await writer.save_memory(principal_id=user_id, memory=memory)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory storage is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        return LilaMemoryUpsertResponse(memory_id=memory.memory_id, saved=True)

    @app.post(
        "/v1/lila/memories/{memory_id}/corrections",
        response_model=LilaMemoryCorrectionResponse,
    )
    async def correct_lila_memory(
        memory_id: str,
        payload: LilaMemoryContentRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory identifier is invalid",
            )
        if "memory_type" not in payload.model_fields_set:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="memory_type is required for a memory correction",
            )
        if payload.status == "superseded":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="A correction cannot itself be marked superseded",
            )

        writer = await require_lila_memory_component(request, user_id, writer=True)
        corrected_memory_id = uuid.uuid4().hex
        try:
            replacement = MemorySnippet(
                memory_id=corrected_memory_id,
                content=payload.content,
                memory_type=payload.memory_type,
                status=payload.status,
                confidence=payload.confidence,
                importance=payload.importance,
                provenance=MemoryProvenance(
                    source="user_statement",
                    recorded_at_epoch_millis=int(time.time() * 1000),
                ),
                valid_from_epoch_millis=payload.valid_from_epoch_millis,
                valid_until_epoch_millis=payload.valid_until_epoch_millis,
                links=(
                    MemoryLink(
                        target_memory_id=memory_id,
                        relation="supersedes",
                    ),
                ),
            )
        except ValidationError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory correction is invalid",
            ) from None

        try:
            corrected = await writer.correct_memory(
                principal_id=user_id,
                previous_memory_id=memory_id,
                replacement=replacement,
            )
        except MemoryCorrectionConflict:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Lila memory has already been corrected",
            ) from None
        except MemoryLinkTargetNotFound:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Lila memory correction references an unavailable record",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory storage is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

        if not corrected:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Lila memory not found",
            )
        return LilaMemoryCorrectionResponse(
            previous_memory_id=memory_id,
            memory_id=corrected_memory_id,
            corrected=True,
        )

    @app.get(
        "/v1/lila/memories/search",
        response_model=LilaMemorySearchResponse,
    )
    async def search_lila_memories(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        query: str = Query(default="", max_length=512),
        limit: int = Query(default=8, ge=1, le=20),
    ):
        reader = await require_lila_memory_component(request, user_id, writer=False)
        try:
            records = await reader.search_relevant_memories(
                principal_id=user_id,
                query=query.strip(),
                limit=limit,
            )
            validated_memories = [
                MemorySnippet.model_validate(record) for record in records
            ]
            semantic_search = request.app.state.lila_semantic_memory_search
            if semantic_search is not None:
                try:
                    semantic_memories = await semantic_search.search(
                        principal_id=user_id,
                        query=query.strip(),
                        limit=limit,
                    )
                    validated_memories = list(
                        merge_memory_rankings(
                            validated_memories,
                            semantic_memories,
                            limit=limit,
                        )
                    )
                except EmbeddingError:
                    # Keep lexical search available when the optional embedding
                    # provider is unavailable or violates its response contract.
                    pass
            # Keep the existing public response contract stable. Provenance,
            # confidence and links remain available inside Core context only.
            memories = [
                LilaMemorySearchItem(
                    memory_id=memory.memory_id,
                    content=memory.content,
                )
                for memory in validated_memories
            ]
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
    )
    async def get_lila_memory(
        memory_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory identifier is invalid",
            )
        reader = await require_lila_memory_component(request, user_id, writer=False)
        try:
            record = await reader.get_memory(
                principal_id=user_id,
                memory_id=memory_id,
            )
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila memory storage is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Lila memory not found",
            )
        return record

    @app.delete(
        "/v1/lila/memories/{memory_id}",
        response_model=LilaMemoryDeleteResponse,
    )
    async def delete_lila_memory(
        memory_id: str,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        if not memory_id.strip() or len(memory_id) > 128:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Lila memory identifier is invalid",
            )
        writer = await require_lila_memory_component(request, user_id, writer=True)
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

    async def require_lila_provider_registry(request: Request, user_id: str):
        registry = request.app.state.lila_provider_registry
        if registry is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila provider catalog is not configured",
            )
        try:
            await request.app.state.lila_turn_rate_limiter.check(user_id)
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
        local_allowed_ports: frozenset[int],
    ) -> dict[str, object]:
        validate_provider_endpoint(
            provider_type,
            base_url,
            local_allowed_ports=local_allowed_ports,
        )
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
        registry = await require_lila_provider_registry(request, user_id)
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
                local_allowed_ports=request.app.state.settings.lila_local_provider_ports,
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
                local_allowed_ports=request.app.state.settings.lila_local_provider_ports,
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
            validate_provider_endpoint(
                provider_type,
                str(record["base_url"]),
                local_allowed_ports=request.app.state.settings.lila_local_provider_ports,
            )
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
        # Resolve the canonical identity before reading owner-scoped provider
        # configuration or performing any provider egress.
        identity = load_lila_identity_or_503(request)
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
            validate_provider_endpoint(
                provider_type,
                config.base_url,
                local_allowed_ports=request.app.state.settings.lila_local_provider_ports,
            )
        except (KeyError, TypeError, ValueError):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Stored Lila provider configuration is invalid",
            ) from None

        context = AssembledContext(
            conversation_id="lila-provider-chat-test",
            identity=identity,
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
        await require_lila_provider_registry(request, user_id)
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
            fallback_provider_id=selection.get("fallback_provider_id"),
            fallback_model_id=selection.get("fallback_model_id"),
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
            validate_provider_endpoint(
                provider_type,
                str(record["base_url"]),
                local_allowed_ports=request.app.state.settings.lila_local_provider_ports,
            )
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

        if payload.fallback_provider_id is not None:
            fallback_model_id = payload.fallback_model_id
            if fallback_model_id is None:
                raise HTTPException(status_code=422, detail="Fallback model is required")
            try:
                fallback_record = await registry.get_provider(
                    principal_id=user_id,
                    provider_id=payload.fallback_provider_id,
                )
            except Exception:
                raise HTTPException(
                    status_code=503,
                    detail="Lila fallback provider catalog is temporarily unavailable",
                    headers={"Retry-After": "5"},
                ) from None
            if fallback_record is None:
                raise HTTPException(status_code=404, detail="Lila fallback provider not found")
            if not fallback_record.get("enabled"):
                raise HTTPException(status_code=409, detail="Lila fallback provider is disabled")
            if "chat" not in fallback_record.get("capabilities", []):
                raise HTTPException(status_code=422, detail="Lila fallback provider does not support chat")
            try:
                fallback_type = str(fallback_record["provider_type"])
                fallback_url = str(fallback_record["base_url"])
                fallback_timeout = float(fallback_record["timeout_seconds"])
                validate_provider_endpoint(
                    fallback_type,
                    fallback_url,
                    local_allowed_ports=request.app.state.settings.lila_local_provider_ports,
                )
                fallback_config = OpenAICompatibleConfig(
                    provider_id=payload.fallback_provider_id,
                    base_url=fallback_url,
                    model_id=fallback_model_id,
                    api_key=fallback_record.get("api_key"),
                    timeout_seconds=fallback_timeout,
                    system_prompt=request.app.state.settings.lila_system_prompt,
                )
                fallback_client = request.app.state.lila_provider_http_client_factory(
                    fallback_type,
                    fallback_timeout,
                )
                async with fallback_client:
                    fallback_adapter = create_provider_model_adapter(
                        fallback_client, fallback_type, fallback_config
                    )
                    fallback_discovered = await fallback_adapter.discover_models()
            except ModelProviderConfigurationError as exc:
                raise HTTPException(status_code=502, detail=exc.public_detail) from None
            except ModelProviderUnavailable:
                raise HTTPException(
                    status_code=503,
                    detail="Lila fallback model endpoint is temporarily unavailable",
                    headers={"Retry-After": "5"},
                ) from None
            except ModelAdapterContractError:
                raise HTTPException(
                    status_code=502,
                    detail="Lila fallback provider returned an invalid model catalog",
                ) from None
            except (KeyError, TypeError, ValueError):
                raise HTTPException(
                    status_code=422,
                    detail="Stored Lila fallback provider configuration is invalid",
                ) from None
            except Exception:
                raise HTTPException(
                    status_code=503,
                    detail="Lila fallback model selection is temporarily unavailable",
                    headers={"Retry-After": "5"},
                ) from None
            if fallback_discovered is not None and fallback_model_id not in fallback_discovered:
                raise HTTPException(
                    status_code=422,
                    detail="The selected fallback model is not available from this provider",
                )
        try:
            await store.set_conversation_model(
                principal_id=user_id,
                conversation_id=conversation_id,
                provider_id=payload.provider_id,
                model_id=payload.model_id,
                fallback_provider_id=payload.fallback_provider_id,
                fallback_model_id=payload.fallback_model_id,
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
            fallback_provider_id=payload.fallback_provider_id,
            fallback_model_id=payload.fallback_model_id,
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
            await request.app.state.lila_turn_status_rate_limiter.check(user_id)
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


    async def require_lila_image_service(request: Request, user_id: str):
        service = request.app.state.lila_image_service
        if service is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image generation is not configured",
            )
        return service

    async def check_lila_image_rate_limit(request: Request, user_id: str):
        try:
            await request.app.state.lila_turn_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image service is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    async def check_lila_image_read_rate_limit(request: Request, user_id: str):
        try:
            await request.app.state.lila_image_read_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image reads are temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get(
        "/v1/lila/image-providers/comfyui",
        response_model=ImageProviderSummary,
    )
    async def get_lila_comfyui_provider(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        try:
            return await service.provider_summary(principal_id=user_id)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image provider settings are temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get(
        "/v1/lila/image-providers/comfyui/config",
        response_model=ImageProviderConfigurationResponse,
    )
    async def get_lila_comfyui_provider_configuration(
        request: Request,
        response: Response,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        response.headers["Cache-Control"] = "no-store"
        try:
            return await service.provider_configuration(principal_id=user_id)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image provider configuration is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.put(
        "/v1/lila/image-providers/comfyui",
        response_model=ImageProviderSummary,
    )
    async def put_lila_comfyui_provider(
        payload: ComfyUiProviderConfigRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_rate_limit(request, user_id)
        try:
            return await service.configure_provider(principal_id=user_id, payload=payload)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="ComfyUI provider configuration is invalid or outside the local endpoint allowlist",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image provider settings could not be saved",
                headers={"Retry-After": "5"},
            ) from None

    @app.post(
        "/v1/lila/image-providers/comfyui/test",
        response_model=ImageProviderConnectionTestResponse,
    )
    async def test_lila_comfyui_provider(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_rate_limit(request, user_id)
        try:
            return await service.test_provider(principal_id=user_id)
        except ImageProviderNotConfigured:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Configure a ComfyUI endpoint and workflow before testing the provider",
            ) from None
        except ComfyUiFailure:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="ComfyUI connection test failed",
                headers={"Retry-After": "5"},
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="ComfyUI connection test is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.post(
        "/v1/lila/images",
        response_model=ImageGenerationJobResponse,
    )
    async def create_lila_image(
        payload: ImageGenerationRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_rate_limit(request, user_id)
        try:
            return await service.submit(
                principal_id=user_id,
                idempotency_key=str(idempotency_key),
                request=payload,
            )
        except ImageProviderNotConfigured:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Configure a ComfyUI image provider before generating an image",
            ) from None
        except ImageIdempotencyConflict:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key was already used for a different image request",
            ) from None
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Image generation request is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image generation is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get(
        "/v1/lila/images",
        response_model=ImageGenerationHistoryResponse,
    )
    async def get_lila_image_history(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        conversation_id: str = Query(min_length=1, max_length=128),
        limit: int = Query(default=50, ge=1, le=50),
        cursor: str | None = Query(default=None, max_length=256),
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        try:
            return await service.history(
                principal_id=user_id,
                conversation_id=conversation_id,
                limit=limit,
                cursor=cursor,
            )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Image history request is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image history is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get(
        "/v1/lila/images/{job_id}",
        response_model=ImageGenerationJobResponse,
    )
    async def get_lila_image_job(
        job_id: UUID,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        try:
            return await service.get_job(principal_id=user_id, job_id=str(job_id))
        except ImageJobNotFound:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image job not found") from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image job status is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.post(
        "/v1/lila/images/{job_id}/cancel",
        response_model=ImageGenerationJobResponse,
    )
    async def cancel_lila_image_job(
        job_id: UUID,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_rate_limit(request, user_id)
        try:
            return await service.cancel(principal_id=user_id, job_id=str(job_id))
        except ImageJobNotFound:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image job not found") from None
        except ImageJobNotCancellable:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only a confirmed queued ComfyUI image job can be cancelled",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image cancellation is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get("/v1/lila/images/{job_id}/asset")
    async def get_lila_image_asset(
        job_id: UUID,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        try:
            asset = await service.asset(principal_id=user_id, job_id=str(job_id))
        except ImageJobNotFound:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image asset not found") from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image asset is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if asset is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image asset not found")
        return Response(
            content=asset["bytes"],
            media_type=asset["mime_type"],
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Length": str(asset["byte_size"]),
            },
        )

    @app.post("/v1/lila/turns", response_model=CoreTurnResponse)
    async def create_lila_turn(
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

        try:
            return await service.handle(
                payload,
                principal_id=user_id,
                idempotency_key=str(idempotency_key),
            )
        except IdempotencyKeyConflict:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key was already used for a different request",
            ) from None
        except IdempotentTurnInProgress:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A turn with this Idempotency-Key is unresolved; query its status before retrying.",
                headers={
                    "Retry-After": "2",
                    "X-Lila-Outcome-Unknown": "true",
                },
            ) from None
        except ProviderSelectionRequired:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Select a model provider for this conversation before sending a message.",
            ) from None
        except SelectedFallbackProviderUnavailable:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The primary provider failed before generation and the configured fallback is unavailable; choose another provider or disable fallback.",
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
            async with request.app.state.http_client.stream(
                "POST",
                "https://api.openai.com/v1/realtime/client_secrets",
                json=provider_body,
                headers=headers,
            ) as response:
                response.raise_for_status()
                data = await _read_bounded_json_response(
                    response,
                    MAX_REALTIME_SESSION_RESPONSE_BYTES,
                )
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

    return app


app = create_app()
